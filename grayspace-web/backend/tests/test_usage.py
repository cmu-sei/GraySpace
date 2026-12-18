"""What a deployment allocates (services/usage.py): the core's guests from the tfvars, the instances'
from their allocations, and the sizes the core's Terraform sets itself, read from the .tf files."""

import json
import re
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from models.instances import Allocation, HostAllocation, InstanceRecord, SiteAllocation, SliceRef
from services import usage
from services.slices import plan, store
from services.topology_service import topology_service
from tests import AUTH, REPO
from tests.isolation import isolate

TERRAFORM = REPO / "terraform"
GUEST = re.compile(r'^resource "proxmox_virtual_environment_(?:container|vm)" "(\w+)" \{$', re.M)


def guests() -> dict:
    """Every guest the core's Terraform makes: resource name -> {cores, memory, disk} as written
    (a number, or the expression that gives it; disk None when the block has no size)."""
    found = {}
    for path in sorted(TERRAFORM.glob("*.tf")):
        text = path.read_text()
        for match in GUEST.finditer(text):
            depth, end = 1, match.end()
            while depth:
                depth += {"{": 1, "}": -1}.get(text[end], 0)
                end += 1
            body = text[match.end():end]
            disk = re.search(r"^  disk \{(.*?)^  \}", body, re.M | re.S).group(1)
            size = re.search(r"\bsize\s*=\s*(\S+)", disk)
            found[match.group(1)] = {"cores": re.search(r"cpu \{ cores = (\S+) \}", body).group(1),
                                     "memory": re.search(r"memory \{ dedicated = (\S+) \}", body).group(1),
                                     "disk": size.group(1) if size else None}
    return found


class Sizes(unittest.TestCase):
    """The calculator's constants are the .tf files' literals."""

    def test_the_guests_the_core_makes_are_the_ones_counted(self):
        # A new kind of guest in the core's Terraform has to be counted in usage.core() too
        self.assertEqual(set(guests()), {"routers", "prometheus", "core_dns", "core_ca"})

    def test_a_router(self):
        router = guests()["routers"]
        self.assertEqual((int(router["cores"]), int(router["memory"])), (usage.ROUTER["cores"], usage.ROUTER["memory"]))
        # routers.tf sets no disk size: the provider's default, 4 GiB
        self.assertEqual(router["disk"] and int(router["disk"]), None if usage.ROUTER["disk"] == 4 else usage.ROUTER["disk"])

    def test_prometheus(self):
        self.assertEqual({k: int(v) for k, v in guests()["prometheus"].items()}, usage.PROMETHEUS)

    def test_dns_servers_and_cas_take_theirs_from_the_tfvars(self):
        for kind in usage.SERVICES:
            self.assertEqual(guests()[kind], {"cores": "each.value.cores", "memory": "each.value.memory", "disk": "each.value.disk"})


def instance(iid: str, state: str = "ready", hosts=((2, 2048, 16),), sites: int = 1) -> InstanceRecord:
    allocation = Allocation(
        prefix=iid,
        sites=[SiteAllocation.model_construct(edge=f"{iid}-edge{n}") for n in range(sites)],
        hosts=[HostAllocation.model_construct(hostname=f"{iid}-h{n}", cores=c, memory=m, disk=d) for n, (c, m, d) in enumerate(hosts)],
        static_addresses=[], vnets={}, images=[])
    return InstanceRecord.model_construct(id=iid, slice=SliceRef(slug="x", version="1"), state=state, allocation=allocation, jobs=[])


class Usage(unittest.TestCase):
    def setUp(self):
        isolate(self)
        self.tfvars = json.loads((REPO / "tests" / "golden" / "tfvars-full.json").read_text())

    def test_the_core(self):
        # 134 routers, 22 DNS servers and CAs (2 cores, 512 MiB, 32 GiB each) and Prometheus
        self.assertEqual(usage.core(self.tfvars), {"guests": 157, "cores": 134 + 44 + 2, "memory_mib": 134 * 256 + 22 * 512 + 4096,
                                                   "disk_gib": 134 * 4 + 22 * 32 + 16})
        self.assertEqual(usage.core({}), {"guests": 0, "cores": 0, "memory_mib": 0, "disk_gib": 0})
        self.assertEqual(usage.core(None)["guests"], 0)

    def test_an_instance_is_its_hosts_and_an_edge_for_each_site(self):
        record = instance("bk", hosts=((2, 2048, 16), (4, 8192, 64)), sites=2)
        self.assertEqual(plan.required_capacity(record.allocation),
                         {"guests": 4, "cores": 6 + 2, "memory_mib": 10240 + 2 * 256, "disk_gib": 80 + 2 * 4})

    def test_a_deployment_is_its_core_and_its_live_instances(self):
        records = [instance("bk"), instance("mb", state="failed"), instance("zz", state="destroyed"),
                   InstanceRecord.model_construct(id="new", state="pending", allocation=None, jobs=[])]
        with patch.object(store, "list_instances", return_value=records):
            found = usage.deployment(self.tfvars)
            only = usage.deployment(None)
        # Two instances of a host and an edge each; the destroyed one and the one without an allocation have nothing
        self.assertEqual(only, {"guests": 4, "cores": 6, "memory_mib": 2 * (2048 + 256), "disk_gib": 2 * (16 + 4)})
        self.assertEqual(found, usage.add(usage.core(self.tfvars), only))

    def test_the_summary_reports_it(self):
        from main import app

        with patch.object(topology_service, "tfvars_data", self.tfvars), patch.object(store, "list_instances", return_value=[instance("bk")]):
            body = TestClient(app).get("/api/v1/summary", headers=AUTH).json()
        self.assertEqual(body["usage"], {"guests": 159, "cores": 183, "memory_mib": 49664 + 2304, "disk_gib": 1256 + 20})

    def test_nothing_deployed_allocates_nothing(self):
        from main import app

        self.assertEqual(TestClient(app).get("/api/v1/summary", headers=AUTH).json()["usage"],
                         {"guests": 0, "cores": 0, "memory_mib": 0, "disk_gib": 0})


if __name__ == "__main__":
    unittest.main()
