"""Management isolation (services/mgmt_firewall.py): the core's output, enclave inputs, the egress window."""

import asyncio
import json
import unittest
from unittest.mock import patch

from services import mgmt_firewall
from services.slices import environment
from tests.isolation import isolate
from tests.test_slice_render import IMAGES, allocate

OUTPUT = {"mode": "enforce", "sources": ["10.0.0.2"], "prometheus": "10.0.5.2",
          "groups": {"mgmt": "abc-mgmt", "exporter": "abc-exp", "prom": "abc-prom", "desktop": "abc-dsk", "egress": "abc-egress"}}


class CoreOutput(unittest.TestCase):
    def setUp(self):
        self.root = isolate(self)
        p = patch.object(environment, "base_module", return_value=self.root)
        p.start()
        self.addCleanup(p.stop)

    def write_state(self, value):
        (self.root / "terraform.tfstate").write_text(json.dumps({"outputs": {"mgmt_firewall": {"value": value}}}))

    def test_none_without_a_state(self):
        self.assertIsNone(mgmt_firewall.core_output())
        self.assertEqual(mgmt_firewall.mode(), "off")

    def test_none_when_the_core_runs_without_it(self):
        self.write_state(None)
        self.assertIsNone(mgmt_firewall.core_output())

    def test_reads_the_applied_mode(self):
        self.write_state(OUTPUT)
        self.assertEqual(mgmt_firewall.mode(), "enforce")
        self.assertEqual(mgmt_firewall.core_output()["groups"]["egress"], "abc-egress")


class InstanceInputs(unittest.TestCase):
    def setUp(self):
        isolate(self)

    def test_nothing_when_off(self):
        _, alloc = allocate("residential-customer")
        with patch.object(mgmt_firewall, "core_output", return_value=None):
            self.assertEqual(mgmt_firewall.instance_tfvars(alloc, IMAGES, {}), {})

    def test_mode_groups_and_desktops(self):
        _, alloc = allocate("residential-customer")
        out = mgmt_firewall.instance_tfvars(alloc, IMAGES, {}, OUTPUT)
        self.assertEqual(out["mgmt_firewall"], "enforce")
        self.assertEqual(out["mgmt_groups"], OUTPUT["groups"])
        self.assertEqual(out["mgmt_desktops"], [h.hostname for h in alloc.hosts if h.image == "grayspace-desktop"])
        self.assertEqual(out["mgmt_rules"], {})

    def test_ghosts_clients_reach_their_api(self):
        spec, alloc = allocate("meridian-bank")
        role_vars = {"ghosts-client": {"api_url": "http://ghosts.example:5000/api"}}
        clients = [h.hostname for h in alloc.hosts if h.managed and "ghosts-client" in h.roles]
        self.assertTrue(clients)
        with patch.object(mgmt_firewall, "_address", return_value="192.0.2.50"):
            out = mgmt_firewall.instance_tfvars(alloc, IMAGES, role_vars, OUTPUT)
        self.assertEqual(sorted(out["mgmt_rules"]), sorted(clients))
        for rules in out["mgmt_rules"].values():
            self.assertEqual(rules, [{"type": "out", "dest": "192.0.2.50", "proto": "tcp", "dport": "5000", "comment": "GHOSTS API"}])

    def test_api_host_wins_and_https_defaults_to_443(self):
        with patch.object(mgmt_firewall, "_address", side_effect=lambda h: {"10.9.0.5": "10.9.0.5"}.get(h)):
            rule = mgmt_firewall.ghosts_rule({"ghosts-client": {"api_url": "https://ghosts.example/api", "api_host": "10.9.0.5"}})
        self.assertEqual((rule["dest"], rule["dport"]), ("10.9.0.5", "443"))

    def test_unresolvable_api_gets_no_rule(self):
        with patch.object(mgmt_firewall, "_address", return_value=None):
            self.assertIsNone(mgmt_firewall.ghosts_rule({"ghosts-client": {"api_url": "http://nowhere.invalid/api"}}))


class FakeProxmox:
    def __init__(self):
        self.rules = {"abc-egress": [{"pos": 0, "enable": 0}]}
        self.history = []

    def get_firewall_group_rules(self, group):
        return self.rules.get(group)

    def set_firewall_group_rule(self, group, pos, enabled):
        self.history.append((group, pos, enabled))
        self.rules[group][pos]["enable"] = int(enabled)
        return True


class EgressWindow(unittest.TestCase):
    def setUp(self):
        isolate(self)
        self.pve = FakeProxmox()
        for target, value in (("services.proxmox_client.proxmox_client", self.pve),):
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)

    def run_window(self, env, fail=False):
        async def body():
            async with mgmt_firewall.egress_window():
                self.during = self.pve.rules["abc-egress"][0]["enable"]
                if fail:
                    raise RuntimeError("ansible failed")
        with patch.object(mgmt_firewall, "core_output", return_value=OUTPUT), patch.object(environment, "job_env", return_value=env):
            asyncio.run(body())

    def test_opens_for_the_run_without_a_proxy(self):
        self.run_window({"TF_VAR_proxy": ""})
        self.assertEqual(self.during, 1)
        self.assertEqual(self.pve.history, [("abc-egress", 0, True), ("abc-egress", 0, False)])

    def test_closes_when_the_run_fails(self):
        with self.assertRaises(RuntimeError):
            self.run_window({}, fail=True)
        self.assertEqual(self.pve.rules["abc-egress"][0]["enable"], 0)

    def test_stays_closed_with_a_proxy(self):
        self.run_window({"TF_VAR_proxy": "http://proxy.example:3128"})
        self.assertEqual(self.pve.history, [])

    def test_the_controllers_proxy_counts_when_tf_var_proxy_is_unset(self):
        self.run_window({"http_proxy": "http://proxy.example:3128"})
        self.assertEqual(self.pve.history, [])

    def test_off_does_nothing(self):
        async def body():
            async with mgmt_firewall.egress_window():
                pass
        with patch.object(mgmt_firewall, "core_output", return_value=None):
            asyncio.run(body())
        self.assertEqual(self.pve.history, [])

    def test_startup_closes_a_window_left_open(self):
        self.pve.rules["abc-egress"][0]["enable"] = 1
        with patch.object(mgmt_firewall, "core_output", return_value=OUTPUT):
            asyncio.run(mgmt_firewall.close_egress_on_start())
        self.assertEqual(self.pve.rules["abc-egress"][0]["enable"], 0)


if __name__ == "__main__":
    unittest.main()
