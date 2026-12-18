"""A job's progress (services/progress.py): what Terraform and Ansible print, read into a state for each guest."""
import asyncio
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from models.instances import JobRecord
from routers import jobs as jobs_router
from services import progress
from services.slices import runner, store
from tests import AUTH
from tests.test_rollout import BANK, Simulated

# As a core apply and its configure print them (colour codes included, as in a job's log)
TERRAFORM = """\
proxmox_virtual_environment_container.routers["lum-for"]: Refreshing state... [id=120]
\x1b[0m\x1b[1mproxmox_virtual_environment_container.routers["lum-for"]: Creating...\x1b[0m\x1b[0m
proxmox_virtual_environment_container.routers["lum-seo"]: Creating...
proxmox_virtual_environment_container.core_dns["root-a"]: Creating...
proxmox_virtual_environment_container.prometheus: Creating...
proxmox_virtual_environment_container.routers["lum-for"]: Still creating... [10s elapsed]
proxmox_virtual_environment_container.routers["lum-for"]: Creation complete after 12s [id=120]
proxmox_virtual_environment_container.prometheus: Creation complete after 14s [id=101]
proxmox_virtual_environment_sdn_vnet.links["v100"]: Creating...
╷
│ Error: error creating container: error waiting for container creation: got lock request timeout
│ 
│   with proxmox_virtual_environment_container.routers["lum-seo"],
│   on routers.tf line 55, in resource "proxmox_virtual_environment_container" "routers":
│   55: resource "proxmox_virtual_environment_container" "routers" {
│ 
╵
"""
ANSIBLE = """\
PLAY [Configure routers] *******************************************************

TASK [Install FRR] *************************************************************
ok: [lum-for]
changed: [lum-seo]
skipping: [root-a]
changed: [localhost]
TASK [Write frr.conf] **********************************************************
changed: [lum-for] => (item=frr.conf)
fatal: [lum-seo]: FAILED! => {"changed": false, "msg": "Failed to connect to the host via ssh: \\"timed out\\""}
fatal: [root-a]: FAILED! => {"changed": false, "msg": "apk exited 1"}
...ignoring

PLAY RECAP *********************************************************************
lum-for                    : ok=2    changed=1    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0
lum-seo                    : ok=1    changed=1    unreachable=0    failed=1    skipped=0    rescued=0    ignored=0
root-a                     : ok=0    changed=0    unreachable=0    failed=0    skipped=1    rescued=0    ignored=1
"""
GUESTS = {"lum-for": {"kind": "router", "group": "Lumen"}, "lum-seo": {"kind": "router", "group": "Lumen"},
          "root-a": {"kind": "service", "group": "Arelion"}, "prometheus": {"kind": "service", "group": None}}


def tracker():
    return progress.Tracker("j1", {"id": "core", "kind": "core", "label": "Core"}, GUESTS)


def states(t):
    return {name: g["state"] for name, g in t.guests.items()}


class Lines(unittest.TestCase):
    def test_terraform(self):
        t = tracker()
        for line in TERRAFORM.splitlines():
            t.feed(line)
        self.assertEqual(states(t), {"lum-for": "created", "lum-seo": "error", "root-a": "creating", "prometheus": "created"})
        self.assertIn("got lock request timeout", t.guests["lum-seo"]["error"])
        # converge applies again: what failed is made after all
        t.feed('proxmox_virtual_environment_container.routers["lum-seo"]: Creating...')
        self.assertEqual((t.guests["lum-seo"]["state"], t.guests["lum-seo"]["error"]), ("creating", None))

    def test_an_error_without_a_guest_is_nobodys(self):
        t = tracker()
        for line in ("╷", "│ Error: Unsupported argument", "│ ", "│   on main.tf line 3:", "╵",
                     'proxmox_virtual_environment_container.routers["lum-for"]: Creating...'):
            t.feed(line)
        self.assertEqual(states(t)["lum-for"], "creating")
        self.assertNotIn("error", states(t).values())

    def test_ansible(self):
        t = tracker()
        t.at_least("created")
        lines = ANSIBLE.splitlines()
        for line in lines[:lines.index("...ignoring")]:
            t.feed(line)
        self.assertEqual(states(t), {"lum-for": "configuring", "lum-seo": "error", "root-a": "error", "prometheus": "created"})
        self.assertEqual(t.guests["lum-seo"]["error"], 'Failed to connect to the host via ssh: "timed out"')
        self.assertEqual(t.guests["lum-for"]["tasks"], 2)
        for line in lines[lines.index("...ignoring"):]:
            t.feed(line)
        # An ignored failure isn't one; the recap has the last word
        self.assertEqual(states(t), {"lum-for": "done", "lum-seo": "error", "root-a": "done", "prometheus": "created"})
        self.assertEqual(t.guests["lum-seo"]["error"], 'Failed to connect to the host via ssh: "timed out"')

    def test_an_unreachable_host(self):
        t = tracker()
        t.feed('fatal: [lum-for]: UNREACHABLE! => {"changed": false, "msg": "Connection timed out", "unreachable": true}')
        self.assertEqual(t.guests["lum-for"]["error"], "unreachable: Connection timed out")


class Stages(unittest.TestCase):
    def setUp(self):
        from tests.isolation import isolate

        isolate(self)
        p = patch.dict(progress.TRACKERS, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.sources = patch.dict(progress.SOURCES, {k: lambda job: ({"id": "core", "kind": "core", "label": "Core"}, GUESTS) for k in progress.SOURCES})
        self.sources.start()
        self.addCleanup(self.sources.stop)

    def job(self, kind, stages):
        return JobRecord(id="j1", kind=kind, target="base", state="running", stages=stages, created="2026-12-18T10:00:00+00:00")

    def test_a_job_is_tracked_from_the_stage_that_makes_its_guests(self):
        job = self.job("deploy_base", ["preflight", "parse", "apply", "configure", "refresh"])
        progress.on_stage(job, "parse")
        self.assertIsNone(progress.tree(job))
        progress.on_stage(job, "apply")
        self.assertEqual(progress.tree(job)["state"], "pending")
        progress.feed("j1", 'proxmox_virtual_environment_container.routers["lum-for"]: Creating...')
        self.assertEqual(progress.tree(job)["state"], "creating")
        # Apply converged: every guest is there, whatever its lines said
        progress.on_stage(job, "configure")
        self.assertEqual({g["state"] for g in progress.TRACKERS["j1"].guests.values()}, {"created"})
        progress.on_stage(job, "refresh")
        self.assertEqual(progress.tree(job)["state"], "done")

    def test_a_configure_starts_with_what_exists(self):
        job = self.job("configure_base", ["configure", "refresh"])
        progress.on_stage(job, "configure")
        self.assertEqual(progress.tree(job)["state"], "created")

    def test_a_destroy_has_no_progress(self):
        job = self.job("destroy_base", ["guard", "destroy", "refresh"])
        progress.on_stage(job, "destroy")
        self.assertIsNone(progress.tree(job))

    def test_the_tree_groups_guests_and_is_kept_when_the_job_ends(self):
        job = self.job("deploy_base", ["apply", "configure"])
        progress.on_stage(job, "apply")
        for line in TERRAFORM.splitlines():
            progress.feed("j1", line)
        progress.finish("j1", succeeded=False)
        self.assertNotIn("j1", progress.TRACKERS)
        tree = progress.tree(job)  # from its file now
        self.assertEqual((tree["kind"], tree["state"], tree["done"], tree["total"]), ("core", "error", 0, 4))
        self.assertEqual([(c["label"], c["kind"], c["state"], c["total"]) for c in tree["children"]],
                         [("Arelion", "group", "creating", 1), ("Lumen", "group", "error", 2), ("prometheus", "service", "created", 1)])
        lumen = tree["children"][1]["children"]
        self.assertEqual([(g["id"], g["state"], g["job"]) for g in lumen], [("lum-for", "created", "j1"), ("lum-seo", "error", "j1")])
        self.assertIn("lock request timeout", lumen[1]["error"])

    def test_a_job_that_succeeds_ends_with_everything_done(self):
        job = self.job("deploy_base", ["apply"])  # deployed without configure
        progress.on_stage(job, "apply")
        progress.finish("j1", succeeded=True)
        self.assertEqual((progress.tree(job)["state"], progress.tree(job)["done"]), ("done", 4))


class SimulatedProgress(Simulated):
    """Simulated jobs print what Terraform and Ansible would, so the simulation has progress to show."""

    def setUp(self):
        super().setUp()
        store.put_slice(BANK)
        app = FastAPI()
        app.include_router(jobs_router.router)
        self.client = TestClient(app)

    def progress(self, job_id):
        r = self.client.get(f"/api/v1/jobs/{job_id}/progress", headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["tree"]

    def test_a_rollout_has_a_branch_for_the_core_and_each_enclave(self):
        job = self.deploy()
        self.assertEqual(job.state, "succeeded", job.error)
        tree = self.progress(job.id)
        self.assertEqual((tree["kind"], tree["state"]), ("deployment", "done"))
        core, enclave = tree["children"]
        self.assertEqual((core["kind"], core["stage"], core["job"], core["state"]), ("core", "base", job.children[0], "done"))
        self.assertEqual(core["done"], core["total"])
        self.assertGreater(core["total"], 100)
        lumen = next(c for c in core["children"] if c["label"] == "Lumen")
        self.assertEqual(lumen["kind"], "group")
        self.assertIn("lum-seo", [g["id"] for g in lumen["children"]])
        self.assertEqual((enclave["kind"], enclave["id"], enclave["stage"], enclave["state"]), ("enclave", "mb", "create:mb", "done"))
        self.assertIn("mb-web01", [g["id"] for group in enclave["children"] for g in (group["children"] or [group])])
        # What it read is in the log, for whoever looks at one guest's lines
        self.assertIn('routers["lum-seo"]: Creation complete', store.job_log(job.children[0]).read_text())
        self.assertEqual(self.client.get("/api/v1/jobs/nope/progress", headers=AUTH).status_code, 404)

    def test_a_failure_marks_a_guest_and_leaves_the_rest_of_the_rollout_pending(self):
        with patch.dict(os.environ, {"DEV_SIMULATION_FAIL": "deploy_base:configure"}):
            job = self.deploy()
        self.assertEqual(job.state, "failed")
        core, enclave = self.progress(job.id)["children"]
        self.assertEqual(core["state"], "error")
        failed = [g for group in core["children"] for g in (group["children"] or [group]) if g["state"] == "error"]
        self.assertEqual([g["error"] for g in failed], ["simulated failure"])
        self.assertEqual((enclave["state"], enclave["total"], enclave["job"]), ("pending", 0, None))
        # The retry resumes at configure, on guests that exist
        retry = runner.new_job(job.kind, job.target, job.stages, resume_from=job.stage, retry_of=job.id, result=job.result)
        retried = self.run_job(retry)
        self.assertEqual(retried.state, "succeeded", retried.error)
        self.assertEqual(self.progress(retried.id)["state"], "done")


if __name__ == "__main__":
    unittest.main()
