"""Management isolation (services/mgmt_firewall.py): the core's output, enclave inputs, the egress window,
the IP filter following the leases."""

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
        with patch.object(mgmt_firewall, "_address", return_value="192.0.2.50"), \
             patch.object(mgmt_firewall, "allowed_ghosts", return_value=[{"dest": "192.0.2.50", "dport": "5000", "proto": "tcp"}]):
            out = mgmt_firewall.instance_tfvars(alloc, IMAGES, role_vars, OUTPUT)
        self.assertEqual(sorted(out["mgmt_rules"]), sorted(clients))
        for rules in out["mgmt_rules"].values():
            self.assertEqual(rules, [{"type": "out", "dest": "192.0.2.50", "proto": "tcp", "dport": "5000", "comment": "GHOSTS API"}])

    def test_api_host_wins_and_https_defaults_to_443(self):
        with patch.object(mgmt_firewall, "_address", side_effect=lambda h: {"10.9.0.5": "10.9.0.5"}.get(h)):
            rule = mgmt_firewall.ghosts_rule({"ghosts-client": {"api_url": "https://ghosts.example/api", "api_host": "10.9.0.5"}},
                                             [{"dest": "10.9.0.0/24", "proto": "tcp"}])
        self.assertEqual((rule["dest"], rule["dport"]), ("10.9.0.5", "443"))

    def test_only_to_a_ghosts_api_the_connection_allows(self):
        # A spec is a builder's: its GHOSTS API can't open management to any address and port
        role_vars = {"ghosts-client": {"api_url": "https://pve.example:8006/api"}}
        allowed = [{"dest": "192.0.2.20", "dport": "5000", "proto": "tcp"}, {"dest": "198.51.100.0/24", "dport": "5000:5010", "proto": "tcp"}]
        with patch.object(mgmt_firewall, "_address", return_value="192.0.2.20"):
            self.assertIsNone(mgmt_firewall.ghosts_rule(role_vars, allowed), "the right address, another port")
            self.assertIsNone(mgmt_firewall.ghosts_rule(role_vars, []), "nothing allowed")
            self.assertIsNotNone(mgmt_firewall.ghosts_rule({"ghosts-client": {"api_url": "http://g:5000/api"}}, allowed))
        with patch.object(mgmt_firewall, "_address", return_value="198.51.100.7"):
            self.assertIsNotNone(mgmt_firewall.ghosts_rule({"ghosts-client": {"api_url": "http://g:5007/api"}}, allowed))
            self.assertIsNone(mgmt_firewall.ghosts_rule({"ghosts-client": {"api_url": "http://g:5011/api"}}, allowed))
        with patch.object(environment, "job_env", return_value={"GRAYSPACE_GHOSTS_API": json.dumps(allowed)}):
            self.assertEqual(mgmt_firewall.allowed_ghosts(), allowed)
        with patch.object(environment, "job_env", return_value={}):
            self.assertEqual(mgmt_firewall.allowed_ghosts(), [])

    def test_a_ghosts_api_the_connection_doesnt_allow_is_a_finding(self):
        _, alloc = allocate("meridian-bank")
        role_vars = {"ghosts-client": {"api_url": "http://ghosts.example:5000/api"}}
        env = {"TF_VAR_mgmt_firewall": "enforce", "GRAYSPACE_GHOSTS_API": json.dumps([{"dest": "192.0.2.20", "dport": "5000", "proto": "tcp"}])}
        with patch.object(mgmt_firewall, "_address", return_value="192.0.2.99"), patch.object(environment, "job_env", return_value=env):
            found = mgmt_firewall.ghosts_findings(alloc, role_vars)
        self.assertEqual([(f.code, f.severity) for f in found], [("GHOSTS_API_NOT_ALLOWED", "warning")])
        with patch.object(mgmt_firewall, "_address", return_value="192.0.2.20"), patch.object(environment, "job_env", return_value=env):
            self.assertEqual(mgmt_firewall.ghosts_findings(alloc, role_vars), [])
        # Off: nothing to allow
        with patch.object(mgmt_firewall, "_address", return_value="192.0.2.99"), patch.object(environment, "job_env", return_value={}), \
             patch.object(mgmt_firewall, "core_output", return_value=None):
            self.assertEqual(mgmt_firewall.ghosts_findings(alloc, role_vars), [])

    def test_unresolvable_api_gets_no_rule(self):
        with patch.object(mgmt_firewall, "_address", return_value=None):
            self.assertIsNone(mgmt_firewall.ghosts_rule({"ghosts-client": {"api_url": "http://nowhere.invalid/api"}}))


class FakeProxmox:
    """The egress group: management_allow's rules and direct 80/443, all off."""

    def __init__(self):
        self.rules = {"abc-egress": [{"pos": 0, "enable": 0}, {"pos": 1, "enable": 0}, {"pos": 2, "enable": 0}]}
        self.history = []

    def get_firewall_group_rules(self, group):
        return self.rules.get(group)

    def set_firewall_group_rule(self, group, pos, enabled):
        self.history.append((group, pos, enabled))
        self.rules[group][pos]["enable"] = int(enabled)
        return True

    def state(self):
        return [r["enable"] for r in self.rules["abc-egress"]]

    def get_deployment_containers(self):
        return []


class EgressWindow(unittest.TestCase):
    def setUp(self):
        isolate(self)
        self.pve = FakeProxmox()
        p = patch("services.proxmox_client.proxmox_client", self.pve)
        p.start()
        self.addCleanup(p.stop)

    def run_window(self, fail=False, out=OUTPUT):
        async def body():
            async with mgmt_firewall.egress_window():
                self.during = self.pve.state()
                if fail:
                    raise RuntimeError("ansible failed")
        with patch.object(mgmt_firewall, "core_output", return_value=out):
            asyncio.run(body())

    def test_opens_every_rule_for_the_run_and_closes_them(self):
        self.run_window()
        self.assertEqual(self.during, [1, 1, 1])
        self.assertEqual(self.pve.state(), [0, 0, 0])

    def test_opens_with_a_proxy_too(self):
        # The proxy and the resolver are in the window: outside a job guests reach neither
        with patch.object(environment, "job_env", return_value={"TF_VAR_proxy": "http://proxy.example:3128"}):
            self.run_window()
        self.assertEqual(self.during, [1, 1, 1])

    def test_closes_when_the_run_fails(self):
        with self.assertRaises(RuntimeError):
            self.run_window(fail=True)
        self.assertEqual(self.pve.state(), [0, 0, 0])

    def test_off_does_nothing(self):
        self.run_window(out=None)
        self.assertEqual(self.pve.history, [])

    def test_startup_closes_a_window_left_open(self):
        self.pve.rules["abc-egress"][1]["enable"] = 1
        with patch.object(mgmt_firewall, "core_output", return_value=OUTPUT):
            asyncio.run(mgmt_firewall.close_egress_on_start())
        self.assertEqual(self.pve.state(), [0, 0, 0])


class LeasePve:
    """Guests with an IP filter set on their management NIC, the cluster's sets, and the leases."""

    def __init__(self):
        self.guests = [
            {"vmid": 101, "name": "rtr1", "node": "pve", "status": "running", "resource_type": "lxc"},
            {"vmid": 102, "name": "host1", "node": "pve", "status": "running", "resource_type": "lxc"},
            {"vmid": 103, "name": "vm1", "node": "pve2", "status": "running", "resource_type": "qemu"},
            {"vmid": 104, "name": "off1", "node": "pve", "status": "stopped", "resource_type": "lxc"},
            {"vmid": 105, "name": "oci1", "node": "pve", "status": "running", "resource_type": "lxc"},
        ]
        self.config = {101: {"net0": "name=eth0,bridge=abcv100,hwaddr=BC:24:11:00:00:01", "net2": "name=eth2,bridge=vmbr0,firewall=1,hwaddr=BC:24:11:00:00:02"},
                       102: {"net1": "name=eth1,bridge=vmbr0,firewall=1,hwaddr=BC:24:11:00:01:02"},
                       103: {"net1": "virtio=BC:24:11:00:02:02,bridge=vmbr0,firewall=1"},
                       105: {}}
        self.sets = {(101, "ipfilter-net2"): ["10.0.0.11"], (102, "ipfilter-net1"): ["10.0.0.12"], (103, "ipfilter-net1"): ["0.0.0.0"],
                     (None, "abc-rtr"): ["10.0.0.11", "127.255.0.2"], (None, "abc-prom"): ["10.0.0.5"], (None, "abc-ctl"): ["10.0.0.2"]}
        self.leases = {101: {"bc:24:11:00:00:01": ["198.18.0.1"], "bc:24:11:00:00:02": ["10.0.0.11"]},
                       102: {"bc:24:11:00:01:02": ["10.0.0.12"]}, 103: {"bc:24:11:00:02:02": ["10.0.0.13"]}, 105: {}}
        self.calls = []

    def get_deployment_containers(self):
        return [dict(g) for g in self.guests]

    def get_ipsets(self, node=None, vmid=None, resource_type="lxc"):
        return [name for (v, name) in self.sets if v == vmid]

    def get_ipset_entries(self, name, node=None, vmid=None, resource_type="lxc"):
        self.calls.append(("entries", vmid, name))
        return list(self.sets[(vmid, name)])

    def replace_ipset_entry(self, name, old, new, comment, node=None, vmid=None, resource_type="lxc"):
        self.calls.append(("replace", vmid, name, old, new, comment))
        entries = self.sets[(vmid, name)]
        entries.append(new)
        if old is not None:
            entries.remove(old)
        return True

    def get_guest_config(self, node, vmid, resource_type="lxc"):
        return self.config[vmid]

    def get_guest_addresses(self, node, vmid, resource_type="lxc"):
        self.calls.append(("addresses", vmid))
        return self.leases[vmid]


class IpfilterFollowsLeases(unittest.TestCase):
    def setUp(self):
        self.pve = LeasePve()
        p = patch("services.proxmox_client.proxmox_client", self.pve)
        p.start()
        self.addCleanup(p.stop)
        mgmt_firewall._filtered.clear()
        self.addCleanup(mgmt_firewall._filtered.clear)

    def refresh(self, out=OUTPUT):
        with patch.object(mgmt_firewall, "core_output", return_value=out):
            return mgmt_firewall.refresh_ipfilters()

    def test_unchanged_leases_change_nothing_and_cost_one_call_a_guest(self):
        self.assertEqual(self.refresh(), [])
        self.assertFalse([c for c in self.pve.calls if c[0] == "replace"])
        self.pve.calls.clear()
        self.assertEqual(self.refresh(), [])
        # Confirmed: only the addresses are read, for the running guests with a filter
        self.assertEqual(sorted(self.pve.calls), [("addresses", 101), ("addresses", 102), ("addresses", 103)])

    def test_a_new_lease_moves_the_guests_filter_and_the_cluster_sets(self):
        self.refresh()
        self.pve.leases[101]["bc:24:11:00:00:02"] = ["10.0.0.21"]
        self.assertEqual(self.refresh(), [("rtr1", "10.0.0.11", "10.0.0.21")])
        self.assertEqual(self.pve.sets[(101, "ipfilter-net2")], ["10.0.0.21"])
        self.assertEqual(sorted(self.pve.sets[(None, "abc-rtr")]), ["10.0.0.21", "127.255.0.2"])
        self.assertEqual(self.pve.sets[(None, "abc-ctl")], ["10.0.0.2"], "the controller's set holds no guest")
        # The guest's entry as the module writes it; the cluster's without a comment, as the core's
        self.assertIn(("replace", 101, "ipfilter-net2", "10.0.0.11", "10.0.0.21", "The guest's management address"), self.pve.calls)
        self.assertIn(("replace", None, "abc-rtr", "10.0.0.11", "10.0.0.21", None), self.pve.calls)
        self.assertEqual(self.refresh(), [], "followed once")

    def test_only_the_management_nics_address_counts(self):
        self.pve.leases[101]["bc:24:11:00:00:01"] = ["10.0.0.99"]  # a simulated NIC, whatever it holds
        self.assertEqual(self.refresh(), [])

    def test_a_guest_without_an_address_yet_is_left_to_terraform(self):
        # vm1's set holds the placeholder: its IP filter is off until the next apply sets both
        self.assertEqual(self.refresh(), [])
        self.assertEqual(self.pve.sets[(103, "ipfilter-net1")], ["0.0.0.0"])

    def test_no_lease_reported_keeps_the_entry(self):
        self.pve.leases[102] = {}
        self.assertEqual(self.refresh(), [])
        self.assertEqual(self.pve.sets[(102, "ipfilter-net1")], ["10.0.0.12"])

    def test_audit_and_off_have_no_filter_to_follow(self):
        self.pve.leases[102]["bc:24:11:00:01:02"] = ["10.0.0.22"]
        self.assertEqual(self.refresh(out={**OUTPUT, "mode": "audit"}), [])
        self.assertEqual(self.refresh(out=None), [])
        self.assertEqual(self.pve.calls, [])

    def test_the_egress_window_follows_the_leases_first(self):
        self.pve.leases[102]["bc:24:11:00:01:02"] = ["10.0.0.22"]
        self.pve.get_firewall_group_rules = lambda group: [{"pos": 0}]
        self.pve.set_firewall_group_rule = lambda group, pos, enabled: True
        logged = []

        class Ctx:
            def log(self, line):
                logged.append(line)

        async def body():
            async with mgmt_firewall.egress_window(Ctx()):
                pass
        with patch.object(mgmt_firewall, "core_output", return_value=OUTPUT):
            asyncio.run(body())
        self.assertEqual(self.pve.sets[(102, "ipfilter-net1")], ["10.0.0.22"])
        self.assertIn("host1's management address is now 10.0.0.22 (was 10.0.0.12)", logged[0])


if __name__ == "__main__":
    unittest.main()
