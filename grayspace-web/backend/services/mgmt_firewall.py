"""Management isolation: the Proxmox firewall on guests' management NICs (docs/deployments.md).

The core's Terraform owns the deployment's security groups (terraform/mgmt_firewall.tf) and says,
in its state's "mgmt_firewall" output, which mode it applied. This module reads that output for
the jobs:

- enclave instances follow the core: their tfvars carry the mode and groups (instance_tfvars), so
  an instance never names groups the core hasn't made;
- jobs that run Ansible open the egress group for the run (egress_window): what guests may reach
  on management (management_allow: the proxy, the resolver; and the internet on 80 and 443 for
  installs without a proxy) is reachable only then;
- the check stage verifies, under enforce, that a guest can't reach management;
- under enforce, the IP filter follows the guests' DHCP leases (refresh_ipfilters): a guest whose
  management address changes would otherwise be cut off until the next Terraform apply.
"""

import asyncio
import contextlib
import ipaddress
import json
import logging
import re
import socket
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from models.capabilities import Image
from models.instances import Allocation
from models.slices import Finding
from services.slices import desktop, environment

logger = logging.getLogger(__name__)


def core_output() -> Optional[dict]:
    """The core state's mgmt_firewall output ({mode, groups, sources, prometheus}), or None when the
    core runs without it or nothing is deployed. Read from the state file: no Terraform run."""
    try:
        state = json.loads((environment.base_module() / "terraform.tfstate").read_text())
    except (OSError, ValueError):
        return None
    value = state.get("outputs", {}).get("mgmt_firewall", {}).get("value")
    return value if isinstance(value, dict) and value.get("mode") in ("audit", "enforce") else None


def mode() -> str:
    out = core_output()
    return out["mode"] if out else "off"


def _address(host: str) -> Optional[str]:
    try:
        return socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
    except (OSError, IndexError):
        return None


def allowed_ghosts() -> List[dict]:
    """Where ghosts-client hosts may report, as the Proxmox connection's admins set it (ghosts_api,
    exported as GRAYSPACE_GHOSTS_API): mgmt_allow-style rules, {dest, dport?, proto}."""
    try:
        found = json.loads(environment.job_env().get("GRAYSPACE_GHOSTS_API") or "[]")
    except ValueError:
        logger.warning("GRAYSPACE_GHOSTS_API isn't JSON; ghosts-client hosts get no rule")
        return []
    return [r for r in found if isinstance(r, dict) and r.get("dest")] if isinstance(found, list) else []


def _permits(rule: dict, ip: str, port: int) -> bool:
    try:
        if ipaddress.ip_address(ip) not in ipaddress.ip_network(rule["dest"], strict=False):
            return False
    except ValueError:
        return False
    if not rule.get("dport"):
        return True
    low, _, high = str(rule["dport"]).partition(":")
    return int(low) <= port <= int(high or low)


def ghosts_target(role_vars: dict) -> Optional[Tuple[str, Optional[str], int]]:
    """The GHOSTS API a spec's ghosts-client hosts report to: (host, its address or None when it
    doesn't resolve here, port). None without one."""
    ghosts = role_vars.get("ghosts-client") or {}
    url = urlparse(ghosts.get("api_url") or "")
    host = ghosts.get("api_host") or url.hostname
    if not host:
        return None
    return host, _address(host), url.port or (443 if url.scheme == "https" else 80)


def ghosts_rule(role_vars: dict, allowed: Optional[List[dict]] = None) -> Optional[dict]:
    """The outbound rule a ghosts-client host needs for its GHOSTS API: api_url's address and port
    (api_host's address when it is set). Only to a destination the connection's admins allow
    (ghosts_api): a spec is a builder's, and its rule would otherwise open management to any address
    and port. None when it isn't allowed or doesn't resolve here."""
    target = ghosts_target(role_vars)
    if target is None:
        return None
    host, ip, port = target
    if ip is None:
        logger.warning("The GHOSTS API %s doesn't resolve; ghosts-client hosts get no rule for it", host)
        return None
    allowed = allowed_ghosts() if allowed is None else allowed
    if not any(_permits(r, ip, port) for r in allowed):
        logger.warning("The GHOSTS API %s (%s:%s) isn't one the Proxmox connection allows (ghosts_api); ghosts-client hosts get no rule",
                       host, ip, port)
        return None
    return {"type": "out", "dest": ip, "proto": "tcp", "dport": str(port), "comment": "GHOSTS API"}


def ghosts_findings(alloc: Allocation, role_vars: dict) -> List[Finding]:
    """With the management firewall on (configured or applied): a warning when the spec's
    ghosts-client hosts would get no rule to their GHOSTS API, so they couldn't report."""
    if not any(h.managed and "ghosts-client" in h.roles for h in alloc.hosts):
        return []
    configured = (environment.job_env().get("TF_VAR_mgmt_firewall") or "off").strip()
    if configured not in ("audit", "enforce") and mode() == "off":
        return []
    target = ghosts_target(role_vars)
    if target is None:
        return []
    host, ip, port = target
    allowed = allowed_ghosts()
    if ip is not None and any(_permits(r, ip, port) for r in allowed):
        return []
    listed = ", ".join(r.get("comment") or r["dest"] for r in allowed) or "none"
    why = f"{host} doesn't resolve" if ip is None else f"{host} ({ip}:{port}) isn't a GHOSTS API the Proxmox connection allows ({listed})"
    return [Finding(code="GHOSTS_API_NOT_ALLOWED", severity="warning", path="role_vars.ghosts-client.api_url",
                    message=f"The management firewall is on and {why}: the ghosts-client hosts get no rule to it and can't report "
                    "under enforce. Use the GHOSTS API an admin set for the connection (Admin > Platform, GHOSTS API)")]


def instance_tfvars(alloc: Allocation, images: Dict[str, Image], role_vars: dict, out: Optional[dict] = None) -> dict:
    """The slice module's management firewall inputs (terraform/slice/mgmt_firewall.tf): empty when
    the core applied none, so the rendered tfvars don't change."""
    out = core_output() if out is None else out
    if not out:
        return {}
    rules: Dict[str, List[dict]] = {}
    ghosts = ghosts_rule(role_vars)
    if ghosts:
        for h in alloc.hosts:
            if h.managed and "ghosts-client" in h.roles:
                rules[h.hostname] = [ghosts]
    return {
        "mgmt_firewall": out["mode"],
        "mgmt_groups": out["groups"],
        "mgmt_desktops": sorted(desktop.desktop_hosts(alloc, images)),
        "mgmt_rules": rules,
    }


def _set_group(group: str, open_: bool) -> bool:
    from services.proxmox_client import proxmox_client

    rules = proxmox_client.get_firewall_group_rules(group)
    if not rules:
        logger.error("Security group %s has no rules to %s", group, "open" if open_ else "close")
        return False
    return all([proxmox_client.set_firewall_group_rule(group, r["pos"], open_) for r in rules])


async def set_egress(open_: bool, out: Optional[dict] = None) -> bool:
    """Open or close every rule of the deployment's egress group. False when there are none or one
    can't be set."""
    out = core_output() if out is None else out
    if not out:
        return False
    return await asyncio.to_thread(_set_group, out["groups"]["egress"], open_)


@contextlib.asynccontextmanager
async def egress_window(ctx=None):
    """Around an Ansible run, with the firewall on: let guests reach management_allow (the proxy, the
    resolver) and the internet on 80 and 443 for the run (the egress group, terraform/mgmt_firewall.tf),
    and close it after, whatever happens."""
    out = core_output()
    if not out:
        yield
        return
    # A guest whose lease changed since the IP filter last followed it would be unreachable to the run
    for guest, old, new in await refresh_ipfilters_async():
        if ctx is not None:
            ctx.log(f"Management firewall: {guest}'s management address is now {new} (was {old}); its IP filter follows")
    if await set_egress(True, out):
        if ctx is not None:
            ctx.log(f"Management firewall: guests may reach the proxy, the resolver and the internet on 80 and 443 for this run ({out['groups']['egress']})")
    elif ctx is not None:
        ctx.log("Management firewall: couldn't open the egress window; package installs may fail")
    try:
        yield
    finally:
        if not await set_egress(False, out):
            logger.error("Couldn't close the egress rule of %s; the worker closes it at its next start", out["groups"]["egress"])
        elif ctx is not None:
            ctx.log("Management firewall: egress closed")


async def close_egress_on_start():
    """A job that died with the egress rule open leaves it open: close it when the worker starts."""
    try:
        if core_output():
            await set_egress(False)
    except Exception as e:
        logger.warning("Couldn't check the management firewall's egress rule: %s", e)


def datacenter_enabled() -> Optional[bool]:
    """Whether the datacenter firewall is on (without it, no guest rule applies), or None when the
    options can't be read."""
    from services.proxmox_client import proxmox_client

    options = proxmox_client.get_cluster_firewall_options()
    if options is None:
        return None
    return str(options.get("enable", 0)) == "1"


# The IP filter follows the leases (docs/deployments.md, Management isolation). Under enforce, a
# guest's ipfilter-net<N> holds the management address Terraform last saw, and the IP filter drops
# whatever the guest sends from any other: a lease that changes cuts the guest off (SSH, DNS, the
# desktop) until Terraform applies again. The core's cluster sets hold guests' addresses too
# (<env>-rtr, the scrape targets; <env>-prom). So the worker checks each guest's reported address
# (Proxmox reads it from the container or the guest agent, not over the network) and replaces the
# stale entry wherever it is. What it writes is what the next plan reads back from Proxmox, so
# Terraform sees no change.

IPFILTER_SET = re.compile(r"^ipfilter-(net\d+)$")
PLACEHOLDER = "0.0.0.0"  # terraform/modules/mgmt-firewall: a guest without an address yet
MAC = re.compile(r"(?:hwaddr|virtio|e1000|rtl8139|vmxnet3)=([0-9A-Fa-f:]{17})")
REDISCOVER_SECONDS = 600


@dataclass
class _Filtered:
    """A guest with an IP filter set: its management NIC's MAC, and the address last confirmed in it."""
    node: str
    kind: str
    iface: str
    mac: str
    address: Optional[str]


# vmid → (when it was looked at, its filter or None: it has none). Looked at again after
# REDISCOVER_SECONDS, since an instance's guests get the firewall when it is applied
_filtered: Dict[int, Tuple[float, Optional[_Filtered]]] = {}
_refresh_lock = threading.Lock()  # the background loop and an egress window, one at a time


def _discover(guest: dict) -> Optional[_Filtered]:
    """A guest's ipfilter-net<N> set and its net<N>'s MAC, or None when it has no set."""
    from services.proxmox_client import proxmox_client

    node, vmid, kind = guest["node"], guest["vmid"], guest.get("resource_type", "lxc")
    names = proxmox_client.get_ipsets(node, vmid, kind)
    if names is None:
        raise LookupError(f"the IP sets of {guest.get('name') or vmid} can't be read")
    iface = next((m.group(1) for m in map(IPFILTER_SET.match, names) if m), None)
    if iface is None:
        return None
    mac = MAC.search(str((proxmox_client.get_guest_config(node, vmid, kind) or {}).get(iface, "")))
    if mac is None:
        raise LookupError(f"{guest.get('name') or vmid} has ipfilter-{iface} but no MAC on {iface}")
    return _Filtered(node=node, kind=kind, iface=iface, mac=mac.group(1).lower(), address=None)


def _cluster_sets(out: dict) -> List[str]:
    """The core's cluster IP sets that hold guests' addresses (not ctl, the controller's)."""
    from services.proxmox_client import proxmox_client

    prefix = out["groups"]["mgmt"][: -len("-mgmt")]
    names = proxmox_client.get_ipsets() or []
    return [n for n in (f"{prefix}-rtr", f"{prefix}-prom") if n in names]


def refresh_ipfilters() -> List[Tuple[str, Optional[str], str]]:
    """Under enforce: each running guest's IP filter set, and the cluster sets, made to hold the
    management address the guest has now. Returns what changed, as (guest, old, new). Blocking: run
    it in a thread."""
    with _refresh_lock:
        return _refresh_ipfilters()


def _refresh_ipfilters() -> List[Tuple[str, Optional[str], str]]:
    from services.proxmox_client import proxmox_client

    out = core_output()
    if not out or out["mode"] != "enforce":
        _filtered.clear()
        return []
    guests = [g for g in proxmox_client.get_deployment_containers() if g.get("status") == "running"]
    live = {g["vmid"] for g in guests}
    for vmid in [v for v in _filtered if v not in live]:
        del _filtered[vmid]
    cluster: Optional[Dict[str, List[str]]] = None
    changed = []
    now = time.monotonic()
    for guest in guests:
        name, vmid = guest.get("name") or str(guest["vmid"]), guest["vmid"]
        seen, f = _filtered.get(vmid, (None, None))
        if seen is None or now - seen > REDISCOVER_SECONDS:
            try:
                f = _discover(guest)
            except LookupError as e:
                logger.warning("Management firewall: %s", e)
                continue
            _filtered[vmid] = (now, f)
        if f is None:
            continue
        addresses = (proxmox_client.get_guest_addresses(f.node, vmid, f.kind) or {}).get(f.mac) or []
        addresses = [a for a in addresses if not a.startswith(("127.", "169.254."))]
        if not addresses or f.address in addresses:
            continue  # no lease to follow, or the one already confirmed
        set_name = f"ipfilter-{f.iface}"
        entries = proxmox_client.get_ipset_entries(set_name, f.node, vmid, f.kind)
        if entries is None:
            continue
        held = next((a for a in addresses if a in entries), None)
        if held is not None:
            f.address = held
            continue
        new = addresses[0]
        stale = [e for e in entries if e != PLACEHOLDER]
        old = stale[0] if stale else None
        if old is None:
            # Never had an address: its IP filter is off (the module's options), and the next apply
            # turns it on with the address. Nothing is cut off meanwhile, and the set needn't be read
            # again for this address
            f.address = new
            continue
        if not proxmox_client.replace_ipset_entry(set_name, old, new, "The guest's management address", f.node, vmid, f.kind):
            continue
        f.address = new
        changed.append((name, old, new))
        logger.warning("Management firewall: %s's management address changed from %s to %s; its IP filter follows", name, old, new)
        if cluster is None:
            cluster = {n: proxmox_client.get_ipset_entries(n) or [] for n in _cluster_sets(out)}
        for set_name, held_by in cluster.items():
            if old in held_by and new not in held_by:
                # No comment, as the core's Terraform writes them (terraform/mgmt_firewall.tf)
                if proxmox_client.replace_ipset_entry(set_name, old, new, None):
                    held_by[held_by.index(old)] = new
    return changed


async def refresh_ipfilters_async() -> List[Tuple[str, Optional[str], str]]:
    try:
        return await asyncio.to_thread(refresh_ipfilters)
    except Exception as e:
        logger.warning("Management firewall: couldn't refresh the IP filters: %s", e)
        return []


async def ipfilter_loop(interval: float):
    """The worker's background refresh: leases change between jobs too."""
    while True:
        await refresh_ipfilters_async()
        await asyncio.sleep(interval)
