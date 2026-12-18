"""What only admins do to a deployment (control/api.py): change its owner, remove it by force when
its backend doesn't answer, force-cancel a job; and who holds a cluster's lock (control/accounts.py)."""

import fcntl
import json
import os
import subprocess
import sys
import threading
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import uvicorn
from fastapi import FastAPI, HTTPException

from fastapi.testclient import TestClient

from control import api, registry
from control.models import CreateDeployment
from control.settings import settings
from control.supervisor import supervisor
from tests import AUTH, REPO
from tests.test_control_access import Base, wait_for
from tests.test_control_registry import control_isolate

EMPTY = {"version": 4, "resources": []}
ROUTER = {"version": 4, "resources": [{"mode": "data", "type": "local_file", "instances": [{}]},
                                       {"mode": "managed", "type": "proxmox_virtual_environment_container", "name": "router", "instances": [{}]}]}


class Admin(Base):
    def setUp(self):
        super().setUp()
        registry.create(CreateDeployment(id="d1"), owner="bob")
        registry.set_members("d1", [{"user": "uma", "access": "use"}, {"user": "carol", "access": "build"}])
        registry.create(CreateDeployment(id="d2"), owner="alice")
        self.alice, self.bob = self.login("alice"), self.login("bob")

    def audit(self, deployment="d1"):
        return self.client.get(f"/api/v1/audit?deployment={deployment}", headers=AUTH).json()[0]


class Owner(Admin):
    def change(self, owner, headers, deployment="d1"):
        return self.client.patch(f"/api/v1/deployments/{deployment}", json={"owner": owner}, headers=headers)

    def test_only_admins_change_the_owner(self):
        self.assertEqual(self.change("carol", self.bob).status_code, 403)  # not even its owner
        self.assertEqual(self.change("carol", self.login("carol")).status_code, 403)
        self.assertEqual(self.change("bob", self.bob, "d2").status_code, 404)  # nor learn of others' deployments
        self.assertEqual(registry.get("d1")["owner"], "bob")

    def test_the_new_owner_is_a_builder_who_can_sign_in(self):
        self.assertEqual(self.change("ghost", self.alice).status_code, 422)
        self.assertIn("only builders and admins own", self.change("uma", self.alice).json()["detail"])
        self.client.patch("/api/v1/users/carol", json={"disabled": True}, headers=self.alice)
        self.assertIn("disabled", self.change("carol", self.alice).json()["detail"])
        self.assertEqual(registry.get("d1")["owner"], "bob")

    def test_the_owner_before_stays_as_a_member(self):
        r = self.change("carol", self.alice)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["owner"], "carol")
        # carol was a member and is the owner now; bob built it and still does
        self.assertEqual(r.json()["members"], [{"user": "uma", "access": "use"}, {"user": "bob", "access": "build"}])
        mine = lambda h: {d["id"]: d["my_access"] for d in self.client.get("/api/v1/deployments", headers=h).json()}
        self.assertEqual(mine(self.bob), {"d1": ["read", "operate", "build"]})
        self.assertIn("delete", mine(self.login("carol"))["d1"])
        entry = self.audit()
        self.assertEqual((entry["user"], entry["method"], entry["path"], entry["detail"]),
                         ("alice", "PATCH", "/api/v1/deployments/d1", "owner carol, was bob"))

    def test_an_owner_who_is_a_member_already_keeps_that_access(self):
        self.change("carol", self.alice)
        self.client.put("/api/v1/deployments/d1/members", json={"members": [{"user": "bob", "access": "use"}]}, headers=self.alice)
        self.change("bob", self.alice)
        self.change("carol", self.alice)  # bob, the owner, wasn't a member: build again
        self.assertEqual(registry.get("d1")["members"], [{"user": "bob", "access": "build"}])
        registry.set_members("d1", [{"user": "uma", "access": "use"}])
        self.client.patch("/api/v1/users/carol", json={"role": "user"}, headers=self.alice)
        r = self.change("bob", self.alice)  # carol is a user now: use access
        self.assertEqual(r.json()["members"], [{"user": "uma", "access": "use"}, {"user": "carol", "access": "use"}])

    def test_the_same_owner_changes_nothing(self):
        r = self.change("bob", self.alice)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["members"]), 2)
        self.assertFalse(self.audit().get("detail"))


class ForcedRemoval(Admin):
    """Its backend doesn't answer (none runs here), so only the state files say what is left."""

    def setUp(self):
        super().setUp()
        self.tree = registry.work_dir(registry.get("d1"))
        self.core = self.tree / "terraform" / "terraform.tfstate"
        self.instance = self.tree / "terraform" / "slice" / "terraform.tfstate.d" / "bk" / "terraform.tfstate"
        for path in (self.core, self.instance, self.tree / "terraform" / "images" / "terraform.tfstate",
                     self.tree / "terraform" / "player" / "terraform.tfstate"):
            self.write(path, EMPTY)
        # Not states: a backend's settings, and a job's copy
        self.write(self.tree / "terraform" / ".terraform" / "terraform.tfstate", ROUTER)
        self.write(self.tree / "terraform" / "grayspace-data" / "jobs" / "terraform.tfstate", ROUTER)

    def write(self, path, state):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(state if isinstance(state, str) else json.dumps(state))

    def remove(self, headers=None, force=True):
        return self.client.delete(f"/api/v1/deployments/d1{'?force=true' if force else ''}", headers=headers or self.alice)

    def refused(self, naming):
        r = self.remove()
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn(naming, r.json()["detail"])
        self.assertIsNotNone(registry.get("d1"))
        self.assertTrue(self.tree.is_dir())

    def test_without_force_a_backend_that_doesnt_answer_keeps_it(self):
        r = self.remove(force=False)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("didn't say what it has deployed", r.json()["detail"])

    def test_force_is_for_admins(self):
        self.assertEqual(self.remove(self.bob).status_code, 403)  # the owner, who may remove it otherwise
        self.assertEqual(self.remove(self.login("carol")).status_code, 403)
        self.assertEqual(self.client.delete("/api/v1/deployments/d2?force=true", headers=self.bob).status_code, 404)
        self.assertIsNotNone(registry.get("d1"))

    def test_states_without_resources_let_it_go(self):
        r = self.remove()
        self.assertEqual(r.status_code, 204, r.text)
        self.assertIsNone(registry.get("d1"))
        self.assertFalse(self.tree.exists())
        entry = self.audit()
        self.assertEqual((entry["user"], entry["method"], entry["status"]), ("alice", "DELETE", 204))
        self.assertIn("by force", entry["detail"])

    def test_a_tree_that_never_ran_terraform_goes_too(self):
        subprocess.run(["rm", "-rf", str(self.tree / "terraform")], check=True)
        self.assertEqual(self.remove().status_code, 204)

    def test_a_core_with_resources_refuses(self):
        self.write(self.core, ROUTER)
        self.refused("terraform/terraform.tfstate has 1 resource(s)")

    def test_an_enclave_instance_with_resources_refuses(self):
        self.write(self.instance, ROUTER)
        self.refused("terraform/slice/terraform.tfstate.d/bk/terraform.tfstate has 1 resource(s)")

    def test_images_and_a_player_view_refuse(self):
        self.write(self.tree / "terraform" / "images" / "terraform.tfstate", ROUTER)
        self.write(self.tree / "terraform" / "player" / "terraform.tfstate", ROUTER)
        self.refused("terraform/images/terraform.tfstate has 1 resource(s); terraform/player/terraform.tfstate has 1 resource(s)")

    def test_a_state_that_cant_be_read_refuses(self):
        for unreadable in ("", "{not json", json.dumps({"version": 4}), json.dumps([])):
            self.write(self.instance, unreadable)
            self.refused("terraform/slice/terraform.tfstate.d/bk/terraform.tfstate can't be read")
        self.write(self.instance, EMPTY)
        os.chmod(self.core, 0)
        self.addCleanup(os.chmod, self.core, 0o644)
        if os.geteuid() != 0:  # root reads it anyway
            self.refused("terraform/terraform.tfstate can't be read")

    def test_a_state_a_terraform_run_has_locked_refuses(self):
        # An apply that is running, or one that died: what it made isn't in the state yet
        self.write(self.core.parent / ".terraform.tfstate.lock.info", "{}")
        self.refused("terraform/terraform.tfstate is locked by a Terraform run")
        (self.core.parent / ".terraform.tfstate.lock.info").unlink()
        # A first apply, which has written no state yet
        self.write(self.tree / "terraform" / "slice" / "terraform.tfstate.d" / "mb" / ".terraform.tfstate.lock.info", "{}")
        self.refused("terraform/slice/terraform.tfstate.d/mb/terraform.tfstate is locked by a Terraform run")

    def test_a_job_that_wrote_resources_as_its_backend_stopped_refuses(self):
        # The backend is stopped before the last look: an apply it interrupts saves what it made
        start = MagicMock()

        async def stop(deployment_id):
            self.write(self.core, ROUTER)

        with patch.object(supervisor, "stop", stop), patch.object(supervisor, "start", start):
            self.refused("terraform/terraform.tfstate has 1 resource(s)")
        start.assert_called_once_with("d1")

    def test_a_backend_that_answers_is_asked_as_well(self):
        nothing = AsyncMock(side_effect=HTTPException(409, "Deployment 'd1' has 2 live enclave instance(s)"))
        with patch.object(api, "_answers", AsyncMock(return_value=True)), patch.object(api, "_nothing_deployed", nothing):
            self.refused("2 live enclave instance(s)")


def job_worker(test, deployment_id: str, jobs: dict, cancels=lambda job: None):
    """A worker with jobs: a cancel sets the flag and then does what cancels says."""
    app = FastAPI()
    seen = []

    @app.get("/health")
    async def health():
        return {}

    @app.get("/api/v1/jobs/{job_id}")
    async def get(job_id: str):
        if job_id not in jobs:
            raise HTTPException(404, f"No job '{job_id}'")
        return jobs[job_id]

    @app.post("/api/v1/jobs/{job_id}/cancel")
    async def cancel(job_id: str):
        if job_id not in jobs:
            raise HTTPException(404, f"No job '{job_id}'")
        if jobs[job_id]["state"] in api.JOB_FINISHED:
            raise HTTPException(409, f"Job {job_id} has {jobs[job_id]['state']}")
        jobs[job_id]["cancel_requested"] = True
        seen.append(job_id)
        cancels(jobs[job_id])
        return jobs[job_id]

    server = uvicorn.Server(uvicorn.Config(app, uds=str(registry.socket_path(deployment_id)), log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    test.addCleanup(thread.join, 5)
    test.addCleanup(setattr, server, "should_exit", True)
    assert wait_for(lambda: server.started)
    return seen


class ForceCancel(Admin):
    def setUp(self):
        super().setUp()
        self.jobs = {"j1": {"id": "j1", "kind": "rollout", "state": "running"}, "j2": {"id": "j2", "kind": "rollout", "state": "queued"},
                     "j3": {"id": "j3", "kind": "rollout", "state": "failed"}}
        self.worker = MagicMock(restart=AsyncMock(side_effect=self.restarted))
        for p in (patch.object(supervisor, "running", return_value=True), patch.object(supervisor, "worker", return_value=self.worker),
                  patch.object(api, "FORCE_CANCEL_SECONDS", 1.0)):
            p.start()
            self.addCleanup(p.stop)

    async def restarted(self):
        """What the worker's start does to a job that was running (runner.Runner.start)."""
        for job in self.jobs.values():
            if job["state"] == "running":
                job["state"] = "cancelled" if job.get("cancel_requested") else "failed"

    def force(self, job="j1", headers=None):
        return self.client.post(f"/api/v1/deployments/d1/jobs/{job}/force-cancel", headers=headers or self.alice)

    def test_only_admins(self):
        seen = job_worker(self, "d1", self.jobs)
        self.assertEqual(self.force(headers=self.bob).status_code, 403)
        self.assertEqual(self.force(headers=self.login("uma")).status_code, 403)
        self.assertEqual(self.client.post("/api/v1/deployments/d2/jobs/j1/force-cancel", headers=self.bob).status_code, 404)
        self.assertEqual(self.client.post("/api/v1/deployments/d1/jobs/j1/force-cancel").status_code, 401)
        self.assertEqual(seen, [])
        self.worker.restart.assert_not_awaited()

    def test_a_job_that_stops_on_the_cancel_needs_no_restart(self):
        seen = job_worker(self, "d1", self.jobs, lambda job: job.update(state="cancelled"))
        r = self.force()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["restarted"], r.json()["job"]["state"]), (False, "cancelled"))
        self.assertEqual(seen, ["j1"])
        self.worker.restart.assert_not_awaited()
        self.assertIn("took the cancel", self.audit()["detail"])

    def test_a_job_that_keeps_running_gets_its_backend_restarted(self):
        job_worker(self, "d1", self.jobs)
        r = self.force()
        self.assertEqual(r.status_code, 200, r.text)
        # The flag was set, so the start called it cancelled, not a stage to retry
        self.assertEqual((r.json()["restarted"], r.json()["job"]["state"]), (True, "cancelled"))
        self.worker.restart.assert_awaited_once()
        entry = self.audit()
        self.assertEqual((entry["user"], entry["path"], entry["detail"]),
                         ("alice", "/api/v1/deployments/d1/jobs/j1/force-cancel", "job j1 cancelled: its backend was restarted"))

    def test_a_queued_job_is_only_cancelled(self):
        job_worker(self, "d1", self.jobs)
        r = self.force("j2")
        self.assertEqual((r.status_code, r.json()["restarted"], r.json()["job"]["cancel_requested"]), (200, False, True))
        self.worker.restart.assert_not_awaited()

    def test_no_such_job_and_a_finished_one(self):
        job_worker(self, "d1", self.jobs)
        self.assertEqual(self.force("nope").status_code, 404)
        r = self.force("j3")
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "Job j3 has failed"))
        self.worker.restart.assert_not_awaited()

    def test_a_backend_that_doesnt_take_the_cancel_is_restarted(self):
        # Nothing listens on its socket
        r = self.force()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"job": None, "restarted": True})
        self.worker.restart.assert_awaited_once()

    def test_the_job_is_one_path_segment(self):
        seen = job_worker(self, "d1", self.jobs)
        self.assertEqual(self.force("..%2F..%2Fcore").status_code, 404)
        self.assertEqual(seen, [])


class ForceCancelWithARealWorker(unittest.TestCase):
    """The whole way: a simulated deployment's job that doesn't stop on a cancel (its stage sleeps),
    so its worker is restarted, and the worker's start calls the job cancelled."""

    @classmethod
    def setUpClass(cls):
        control_isolate(cls, site="", cleanup=cls.addClassCleanup)
        patches = [patch.object(settings, key, value) for key, value in {
            "simulate": True, "simulate_tfvars": str(REPO / "tests" / "golden" / "tfvars-full.json"), "bootstrap": "a",
            "source_path": str(REPO)}.items()]
        patches += [patch.dict(os.environ, {"DEV_SIMULATION_STAGE_SECONDS": "300"}), patch.object(api, "FORCE_CANCEL_SECONDS", 1.0)]
        for p in patches:
            p.start()
            cls.addClassCleanup(p.stop)
        from control.main import app

        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        assert wait_for(lambda: supervisor.running("a"), 90), supervisor.status("a")

    def test_the_job_is_cancelled_by_a_restart(self):
        r = self.client.post("/deployments/a/api/v1/core/configure", headers=AUTH)
        self.assertEqual(r.status_code, 202, r.text)
        job = r.json()["job"]["id"]
        state = lambda: self.client.get(f"/deployments/a/api/v1/jobs/{job}", headers=AUTH).json()["state"]
        self.assertTrue(wait_for(lambda: state() == "running", 30))
        before = supervisor.status("a").pid
        r = self.client.post(f"/api/v1/deployments/a/jobs/{job}/force-cancel", headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["restarted"])
        self.assertEqual(r.json()["job"]["state"], "cancelled")
        self.assertNotEqual(supervisor.status("a").pid, before)
        self.assertEqual(state(), "cancelled")
        # Nothing holds the cluster's lock any more
        node = self.client.get("/api/v1/nodes", headers=AUTH).json()[0]
        self.assertEqual((node["locked"], node["lock"]), (False, None))


class LockHolder(Admin):
    def setUp(self):
        super().setUp()
        p = patch("control.probes.capacity", AsyncMock(return_value=None))
        p.start()
        self.addCleanup(p.stop)
        self.lock = registry.lock_file("pve-n1.example")

    def node(self):
        nodes = self.client.get("/api/v1/nodes", headers=AUTH).json()
        self.assertEqual(len(nodes), 1)
        return nodes[0]

    def test_the_holder_is_the_one_on_record_not_a_job_that_waits(self):
        # d1 has a running job, which waits for the lock that d2's job holds
        summaries = {"d1": {"active_job": {"id": "w1", "kind": "rollout", "state": "running"}}, "d2": {}}
        record = {"deployment": "d2", "job": "j9", "pid": os.getpid(), "since": "2026-12-18T10:00:00+00:00"}
        with patch("control.accounts._worker_summary", AsyncMock(side_effect=lambda i: summaries[i])), open(self.lock, "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(json.dumps(record))
            f.flush()
            node = self.node()
        self.assertEqual((node["locked"], node["lock_holder"], node["lock"]), (True, "d2", {**record, "command": None}))

    def test_a_task_from_the_command_line(self):
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        with open(self.lock, "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(json.dumps({"deployment": "d1", "job": None, "command": "task apply", "pid": sleeper.pid, "since": "t"}))
            f.flush()
            lock = self.node()["lock"]
        self.assertEqual((lock["deployment"], lock["job"], lock["command"]), ("d1", None, "task apply"))

    def test_a_record_isnt_believed_when_the_lock_is_free_or_its_process_is_gone(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        self.lock.write_text(json.dumps({"deployment": "d2", "job": "j9", "pid": os.getpid(), "since": "t"}))
        node = self.node()  # a killed holder's record, the lock free
        self.assertEqual((node["locked"], node["lock_holder"], node["lock"]), (False, None, None))
        with open(self.lock, "a+") as f:  # held by one that wrote nothing (older code), over a dead holder's record
            fcntl.flock(f, fcntl.LOCK_EX)
            self.lock.write_text(json.dumps({"deployment": "d2", "job": "j9", "pid": gone.pid, "since": "t"}))
            node = self.node()
            self.assertEqual((node["locked"], node["lock_holder"], node["lock"]), (True, None, None))
            self.lock.write_text("not json")
            self.assertEqual(self.node()["lock"], None)


USAGE = {"guests": 159, "cores": 183, "memory_mib": 51968, "disk_gib": 1276}


class NodeUsage(Admin):
    """What each deployment allocates on its node, beside the node's own figures (GET /api/v1/nodes)."""

    def nodes(self, summaries, **patches):
        with patch("control.accounts._worker_summary", AsyncMock(side_effect=lambda i: summaries[i])), \
                patch("control.probes.capacity", patches.get("capacity", AsyncMock(return_value=None))), \
                patch("control.probes.filestore", patches.get("filestore", AsyncMock(return_value={}))):
            r = self.client.get("/api/v1/nodes", headers=AUTH)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_backend_that_doesnt_answer_is_unknown_not_nothing(self):
        node = self.nodes({"d1": {"usage": USAGE}, "d2": None})[0]
        self.assertEqual(node["deployments"], ["d1", "d2"])
        self.assertEqual(node["usage"], {"d1": USAGE, "d2": None})
        # One that answers and has nothing: zeros, which is known
        nothing = {"guests": 0, "cores": 0, "memory_mib": 0, "disk_gib": 0}
        self.assertEqual(self.nodes({"d1": {"usage": nothing}, "d2": {}})[0]["usage"], {"d1": nothing, "d2": None})

    def test_the_list_carries_it_and_says_nothing_for_a_backend_that_is_down(self):
        summary = AsyncMock(return_value={"base": {"status": "healthy"}, "instances_live": 1, "usage": USAGE})
        with patch.object(supervisor, "running", side_effect=lambda i: i == "d1"), patch.object(api, "worker_get", summary), \
                patch.dict(api._summary_cache, clear=True):
            found = {d["id"]: d["summary"] for d in self.client.get("/api/v1/deployments", headers=AUTH).json()}
        self.assertEqual(found["d1"]["usage"], USAGE)
        self.assertIsNone(found["d2"])

    def test_the_file_store_is_asked_of_proxmox(self):
        from control import platform
        platform.put_proxmox("site", {"nodes": [{"name": "pve", "blockstore": "local-lvm", "filestore": "local"}]}, False)
        capacity = {"node": "pve", "cpus": 64, "cpu_usage": 0.2, "memory_total": 512, "memory_free": 256, "storage": "local-lvm",
                    "storage_total": 4000, "storage_free": 3000}
        files = AsyncMock(return_value={"filestore": "local", "filestore_total": 100, "filestore_free": 60})
        node = self.nodes({"d1": {"usage": USAGE, "capacity": capacity}, "d2": None}, filestore=files)[0]
        self.assertEqual((node["capacity"]["storage_free"], node["capacity"]["filestore"], node["capacity"]["filestore_total"],
                          node["capacity"]["filestore_free"]), (3000, "local", 100, 60))
        files.assert_awaited_once()
        # No worker said: all of it from the probe
        probed = AsyncMock(return_value={**capacity, "filestore": "local", "filestore_total": 100, "filestore_free": 50})
        node = self.nodes({"d1": None, "d2": None}, capacity=probed)[0]
        self.assertEqual((node["capacity"]["memory_free"], node["capacity"]["filestore_free"]), (256, 50))

    def test_the_probe_reads_both_storages(self):
        import asyncio

        import httpx

        from control import probes

        routes = {"/api2/json/nodes/pve/status": {"cpu": 0.5, "cpuinfo": {"cpus": 8}, "memory": {"total": 64, "free": 8, "available": 16}},
                  "/api2/json/nodes/pve/storage/local-lvm/status": {"total": 1000, "avail": 400},
                  "/api2/json/nodes/pve/storage/local/status": {"total": 200, "avail": 150}}
        handler = lambda request: httpx.Response(200, json={"data": routes[request.url.path]}) if request.url.path in routes else httpx.Response(500)
        conn = {"host": "pve.test", "auth": "token", "api_token": "a@pve!t=1"}
        real = httpx.AsyncClient
        with patch.object(probes.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler))):
            both = asyncio.run(probes.capacity(conn, {"name": "pve", "blockstore": "local-lvm", "filestore": "local"}))
            only = asyncio.run(probes.filestore(conn, {"name": "pve", "filestore": "local"}))
            missing = asyncio.run(probes.capacity(conn, {"name": "pve", "blockstore": "local-lvm", "filestore": "gone"}))
        self.assertEqual(both, {"cpus": 8, "cpu_usage": 0.5, "memory_total": 64, "memory_free": 16, "storage": "local-lvm", "storage_total": 1000,
                                "storage_free": 400, "filestore": "local", "filestore_total": 200, "filestore_free": 150})
        self.assertEqual(only, {"filestore": "local", "filestore_total": 200, "filestore_free": 150})
        self.assertEqual((missing["storage_free"], missing["filestore_total"]), (400, None))  # unknown, and the rest still there


if __name__ == "__main__":
    unittest.main()
