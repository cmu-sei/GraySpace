"""Base changes as actions (services/base_changes.py): the web UI's routes, POST /base/actions and
presets make each change through the same handler, so they check, track and answer alike."""

import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from models.network import AddDNSRecordResult, CreateDomainResult, CustomerInterfaceInfo, SDNApplyResult
from models.presets import PresetAction
from routers import base_actions, dns, interface_zones
from services import base_changes, dev_simulation
from services.mutation_tracker import mutation_tracker
from services.slices import service, stages
from tests import test_slice_api

TFVARS = test_slice_api.TFVARS
ROUTER, OTHER = [h for h, r in TFVARS["routers"].items() if r.get("customer_net")][:2]


class Base(test_slice_api.Api):
    # Actions' helpers without its tests
    ready, link = test_slice_api.Actions.ready, test_slice_api.Actions.link

    def setUp(self):
        super().setUp()
        for r in (base_actions, dns, interface_zones):
            self.client.app.include_router(r.router)
        self.proxmox = MagicMock()
        self.proxmox.get_container_by_hostname.return_value = {"name": ROUTER, "resource_type": "lxc"}
        for p in (patch("services.topology_service.topology_service.tfvars_data", TFVARS),
                  patch("services.topology_service.topology_service.get_deployed_hostnames", return_value={ROUTER, OTHER}),
                  patch("services.proxmox_client.proxmox_client", self.proxmox),
                  patch("services.base_changes.asyncio.sleep", AsyncMock()),
                  patch.object(mutation_tracker, "traffic_configs", {}),
                  patch.object(mutation_tracker, "zone_changes", {}), patch.object(mutation_tracker, "interfaces_down", []),
                  patch.object(mutation_tracker, "changes", [])):
            p.start()
            self.addCleanup(p.stop)

    def post(self, action, target=None, **params):
        return self.client.post("/api/v1/core/actions", json={"action": action, "target": target, "params": params})


class Actions(Base):
    def test_changing_a_zone_twice_keeps_the_first_original(self):
        key = f"{ROUTER}:eth1"
        zones = iter(["z0", "z1"])  # what the interface is on before each change

        def info(*_):
            return MagicMock(zone=next(zones), vlan_tag=None)

        with patch("services.network_service.network_service.get_customer_interface_network_info", side_effect=info), \
             patch("services.network_service.network_service.change_customer_interface_zone", return_value=SDNApplyResult(success=True, message="moved")):
            self.post("interface.zone", key, zone_id="z1")
            self.post("interface.zone", key, zone_id="z2")
            self.assertEqual((mutation_tracker.zone_changes[key]["zone_id"], mutation_tracker.zone_changes[key]["original_zone_id"]), ("z2", "z0"))
            zones = iter(["z2"])
            self.post("interface.zone", key, zone_id="z0")
        self.assertNotIn(key, mutation_tracker.zone_changes)

    def test_client_moves_are_gone(self):
        """Base clients were retired (contract 1.18): a client.move is no action, and a stored preset
        that has one names it among its problems."""
        r = self.post("client.move", "lum-svc", router=ROUTER)
        self.assertEqual(r.status_code, 422)
        self.assertIn("isn't a core action", r.json()["detail"])
        found = base_changes.problems([PresetAction(action="client.move", target="lum-svc", params={"router": ROUTER})], TFVARS)
        self.assertEqual(found, ["client.move lum-svc: core clients were retired (contract 1.18)"])

    def test_a_preset_checks_what_the_route_checks(self):
        self.proxmox.get_container_by_hostname.return_value = None
        r = self.post("interface.zone", f"{ROUTER}:eth9", zone_id="z1")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, f"Container {ROUTER} not found or not in this deployment"))

    def test_params_are_checked_as_the_routes_check_bodies(self):
        link = self.link()
        self.assertEqual(self.post("link.condition", link, latency_ms=-1).status_code, 422)
        self.assertEqual(self.post("link.condition", link, colour=1).status_code, 422)
        self.assertEqual(self.post("interface.zone", f"{ROUTER}:eth1", zone_id="z", vlan_tag=5000).status_code, 422)
        self.assertEqual(self.post("host.stop", "x").status_code, 422)
        self.assertEqual(self.post("dns.record.set", None, server="nope", zone="com", name="a", type="A", data="1.2.3.4").status_code, 404)
        dns_server = next(iter(TFVARS["core_dns"]))
        r = self.post("dns.record.set", None, server=dns_server, zone="com", name="a", type="BOGUS", data="x")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.post("dns.domain.create", None, domain="not a domain").status_code, 400)

    def test_links_from_the_route_and_as_actions(self):
        link = self.link()
        tc = AsyncMock(return_value=(True, "applied"))
        with patch("services.traffic_service.traffic_service.apply_link_traffic_config", tc):
            by_route = self.client.put(f"/api/v1/links/{link}/traffic", json={"latency_ms": 80})
            by_action = self.post("link.condition", link, latency_ms=80)
        self.assertEqual(by_route.status_code, 200, by_route.text)
        self.assertEqual(by_action.json(), by_route.json())
        self.assertEqual(mutation_tracker.traffic_configs[link]["latency_ms"], 80)
        with patch("services.traffic_service.traffic_service.clear_link_traffic_config", AsyncMock(return_value=(True, "cleared"))):
            self.assertEqual(self.client.delete(f"/api/v1/links/{link}/traffic").json()["message"], "cleared")
        self.assertEqual(mutation_tracker.traffic_configs, {})
        self.assertEqual(self.post("link.condition", "nope:nada", latency_ms=1).status_code, 404)

    def test_zones_and_dns_answer_with_the_service_result(self):
        info = MagicMock(zone="z0", vlan_tag=None)
        with patch("services.network_service.network_service.get_customer_interface_network_info", return_value=info), \
             patch("services.network_service.network_service.change_customer_interface_zone", return_value=SDNApplyResult(success=True, message="moved")):
            r = self.client.put(f"/api/v1/router/{ROUTER}/interface/eth1/zone", json={"zone_id": "z1", "vlan_tag": 7})
        self.assertEqual(r.json(), {"success": True, "message": "moved", "warnings": []})
        self.assertEqual(mutation_tracker.zone_changes[f"{ROUTER}:eth1"]["original_zone_id"], "z0")
        dns_server = next(iter(TFVARS["core_dns"]))
        with patch("services.dns_service.dns_service.add_record", AsyncMock(return_value=AddDNSRecordResult(success=True, message="added"))) as add, \
             patch("services.dns_service.dns_service.create_domain", AsyncMock(return_value=CreateDomainResult(success=True, message="made"))) as make:
            self.assertEqual(self.client.post(f"/api/v1/dns/{dns_server}/records", json={"zone": "com", "name": "x", "type": "a", "data": "1.2.3.4"}).json()["message"], "added")
            self.assertEqual(self.client.post("/api/v1/dns/domains", json={"domain": "example.com."}).json()["message"], "made")
        self.assertEqual(add.await_args.kwargs["rtype"], "A")
        self.assertEqual(make.await_args.kwargs["domain"], "example.com")




class Interfaces(Base):
    """interface.down and interface.up: one end of a backbone link, tracked, and undone by Reset changes."""

    act = test_slice_api.Actions.act

    def end(self):
        link_id = self.link()
        link = service.context().links[link_id]
        return link_id, f"{link['source']}:{link['source_interface']}", f"{link['target']}:{link['target_interface']}"

    def ssh(self, result=(0, "", "")):
        ssh = AsyncMock(return_value=result)
        for p in (patch("services.ssh_client.ssh_client.execute_command", ssh),
                  patch.object(stages, "base_mgmt_ip", AsyncMock(return_value="10.0.8.1"))):
            p.start()
            self.addCleanup(p.stop)
        return ssh

    def test_down_and_up_one_end(self):
        ssh = self.ssh()
        link_id, key, _ = self.end()
        r = self.post("interface.down", key)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["link"], r.json()["admin_down"]), (link_id, True))
        self.assertEqual(ssh.await_args.args, ("10.0.8.1", f"ip link set {key.split(':')[1]} down"))
        self.assertEqual(ssh.await_count, 1)  # the peer is left alone
        self.assertEqual(mutation_tracker.interfaces_down, [key])
        self.assertEqual([(c["kind"], c["key"]) for c in mutation_tracker.changes], [("interface_down", key)])
        self.assertEqual([(a.action, a.target) for a in base_changes.from_tracker()], [("interface.down", key)])
        self.assertEqual(self.post("interface.up", key).json()["admin_down"], False)
        self.assertEqual((mutation_tracker.interfaces_down, mutation_tracker.changes), ([], []))

    def test_the_router_state_says_which_were_shut_down(self):
        from routers import topology

        self.client.app.include_router(topology.router)
        self.ssh()
        key = self.end()[1]
        hostname, _, iface = key.partition(":")
        self.post("interface.down", key)
        state = {"bgp_peers": [], "ospf_neighbors": [], "interfaces": [{"interface": iface, "state": "down"}, {"interface": "eth99", "state": "down"}]}
        with patch("routers.topology.prometheus_client.get_router_state", AsyncMock(return_value=state)), \
             patch("services.topology_service.topology_service.get_deployed_hostnames", return_value={hostname}):
            r = self.client.get(f"/api/v1/topology/router/{hostname}/state")
        self.assertEqual([(i["interface"], i["admin_down"]) for i in r.json()["interfaces"]], [(iface, True), ("eth99", False)])

    def customer(self, hostname):
        bridge = next(b for b in (i.get("bridge") for i in TFVARS["routers"][hostname]["interfaces"])
                      if b == service.context().routers[hostname].customer_bridge)
        index = [i.get("bridge") for i in TFVARS["routers"][hostname]["interfaces"]].index(bridge)
        return f"{hostname}:eth{index}"

    def test_backbone_and_customer_interfaces_only(self):
        self.ssh()
        mgmt = f"{ROUTER}:eth{len(TFVARS['routers'][ROUTER]['interfaces'])}"
        for target in (mgmt, f"{ROUTER}:lo", "nope:eth0", None):
            self.assertEqual(self.post("interface.down", target).status_code, 404, target)
        self.assertEqual(self.post("interface.down", self.end()[1], now=True).status_code, 422)
        self.assertEqual(mutation_tracker.interfaces_down, [])
        found = base_changes.problems([PresetAction(action="interface.down", target=mgmt),
                                       PresetAction(action="interface.down", target=self.end()[1]),
                                       PresetAction(action="interface.down", target=self.customer(ROUTER))], TFVARS)
        self.assertEqual(found, [f"No router interface {mgmt}"])

    def test_a_customer_interface_names_the_enclaves_it_cuts_off(self):
        ssh = self.ssh()
        rec = self.ready()
        hostname = rec.allocation.sites[0].wans[0].router
        key = self.customer(hostname)
        r = self.post("interface.down", key)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["link"], r.json()["attached_instances"]), (None, ["mb"]))
        self.assertIn("mb are cut off", r.json()["message"])
        self.assertEqual(ssh.await_args.args[1], f"ip link set {key.split(':')[1]} down")
        self.assertEqual(mutation_tracker.interfaces_down, [key])
        info = CustomerInterfaceInfo(hostname=hostname, interface_name=key.split(":")[1], customer_net="198.51.100.0/24", bridge="v1")
        with patch("services.network_service.network_service.get_customer_interfaces", return_value=[info]), \
             patch.object(interface_zones, "proxmox_client", self.proxmox):
            listed = self.client.get(f"/api/v1/router/{hostname}/customer-interfaces")
        self.assertEqual([i["attached_instances"] for i in listed.json()], [["mb"]])
        other = next(h for h in TFVARS["routers"] if h != hostname and service.context().routers[h].customer_bridge)
        self.assertEqual(self.post("interface.down", self.customer(other)).json()["attached_instances"], [])

    def test_a_failure_is_not_tracked(self):
        self.ssh((1, "", "RTNETLINK answers: Operation not permitted"))
        r = self.post("interface.down", self.end()[1])
        self.assertEqual(r.status_code, 502)
        self.assertIn("Operation not permitted", r.json()["detail"])
        self.assertEqual(mutation_tracker.interfaces_down, [])

    def test_the_core_and_instances_hold_the_link_in_turn(self):
        self.ssh()
        link_id, key, _ = self.end()
        self.ready()
        self.assertEqual(self.act("link.down", link_id).status_code, 200)
        r = self.post("interface.down", key)
        self.assertEqual(r.status_code, 409)
        self.assertIn("slice instance mb", r.json()["detail"])
        self.assertEqual(self.act("link.up", link_id).status_code, 200)
        self.assertEqual(self.post("interface.down", key).status_code, 200)
        r = self.act("link.condition", link_id, latency_ms=5)
        self.assertEqual(r.json()["detail"]["code"], "LINK_OWNED")
        self.assertIn(link_id, service.taken().links)

    def test_reset_brings_it_up(self):
        ssh = self.ssh()
        key = self.end()[1]
        self.post("interface.down", key)
        with patch("services.mutation_tracker.MutationTracker.clear") as clear:
            errors = asyncio.run(base_changes.revert_all())
        self.assertEqual(errors, [])
        self.assertTrue(ssh.await_args.args[1].endswith(" up"))
        clear.assert_called_once_with(keep_preset=True)

    def test_simulated_in_development(self):
        key = self.end()[1]
        state = Path(tempfile.mkdtemp()) / "stopped.json"
        with patch.object(dev_simulation, "enabled", return_value=True), patch.object(dev_simulation, "_stopped", None), \
             patch.object(dev_simulation, "state_file", return_value=state):
            self.assertEqual(self.post("interface.down", key).status_code, 200)
            self.assertEqual(json.loads(state.read_text()), [key])
            self.assertEqual(self.post("interface.up", key).status_code, 200)
            self.assertEqual(json.loads(state.read_text()), [])
