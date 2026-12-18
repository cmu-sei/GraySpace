"""What a deployment allocates on its Proxmox node: its guests, and the cores, memory and disk they
were given.

Allocations, not use: what Terraform asked Proxmox for when it made each guest, whatever the guest
does with it (Proxmox overcommits cores and thin-provisions disks). The node's actual use is
Proxmox's to say (services/capabilities.py capacity). One calculator, for the core preflight's
capacity check (what a core would add), an enclave's (services/slices/plan.py required_capacity),
and the summary the control plane shows per deployment and per node (routers/summary.py).

Every figure is {guests, cores, memory_mib, disk_gib}, as a plan's capacity_required.
"""
from typing import Dict, Iterable, Optional

# The sizes the core's Terraform sets itself: a router (terraform/routers.tf; no disk size there, so
# the provider's default) and Prometheus (terraform/main.tf). DNS servers and CAs get theirs from the
# tfvars (core_dns.tf, core_ca.tf). tests/test_usage.py reads the .tf files and fails when these differ
ROUTER = {"cores": 1, "memory": 256, "disk": 4}
PROMETHEUS = {"cores": 2, "memory": 4096, "disk": 16}
SERVICES = ("core_dns", "core_ca")


def total(guests: Iterable[Dict]) -> Dict[str, int]:
    """The sum of guests' {cores, memory (MiB), disk (GiB)}."""
    guests = list(guests)
    return {
        "guests": len(guests),
        "cores": sum(int(g.get("cores") or 0) for g in guests),
        "memory_mib": sum(int(g.get("memory") or 0) for g in guests),
        "disk_gib": sum(int(g.get("disk") or 0) for g in guests),
    }


def add(*parts: Dict[str, int]) -> Dict[str, int]:
    return {key: sum(part[key] for part in parts) for key in ("guests", "cores", "memory_mib", "disk_gib")}


def core(tfvars: Optional[Dict]) -> Dict[str, int]:
    """What the core of these tfvars allocates: its routers, DNS servers, CAs and Prometheus. Nothing without tfvars."""
    if not tfvars:
        return total([])
    guests = [ROUTER for _ in tfvars.get("routers") or {}]
    for kind in SERVICES:
        guests.extend((tfvars.get(kind) or {}).values())
    guests.append(PROMETHEUS)
    return total(guests)


def instances(records: Optional[Iterable] = None) -> Dict[str, int]:
    """What the enclave instances allocate (records: the stored ones unless given): every one that
    isn't destroyed and has its allocation, so also one that is being made or failed partway, whose
    guests may exist."""
    from services.slices import plan, store

    records = store.list_instances() if records is None else records
    return add(total([]), *(plan.required_capacity(r.allocation) for r in records if r.live and r.allocation))


def deployment(tfvars: Optional[Dict], records: Optional[Iterable] = None) -> Dict[str, int]:
    """What this deployment allocates now: its deployed core (the tfvars) and its instances."""
    return add(core(tfvars), instances(records))
