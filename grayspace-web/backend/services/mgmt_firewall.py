"""Management isolation: the Proxmox firewall on guests' management NICs (docs/deployments.md).

The core's Terraform owns the deployment's security groups (terraform/mgmt_firewall.tf) and says,
in its state's "mgmt_firewall" output, which mode it applied. This module reads that output for
the jobs:

- enclave instances follow the core: their tfvars carry the mode and groups (instance_tfvars), so
  an instance never names groups the core hasn't made;
- jobs that run Ansible open the egress group's rule for the run when the guests have no proxy
  (egress_window), since package installs then go straight out through the management gateway;
- the check stage verifies, under enforce, that a guest can't reach management.
"""

import asyncio
import contextlib
import json
import logging
import socket
from typing import Dict, List, Optional
from urllib.parse import urlparse

from models.capabilities import Image
from models.instances import Allocation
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


def ghosts_rule(role_vars: dict) -> Optional[dict]:
    """The outbound rule a ghosts-client host needs for its GHOSTS API: api_url's address and port
    (api_host's address when it is set). None when the address doesn't resolve here."""
    ghosts = role_vars.get("ghosts-client") or {}
    url = urlparse(ghosts.get("api_url") or "")
    host = ghosts.get("api_host") or url.hostname
    if not host:
        return None
    ip = _address(host)
    if ip is None:
        logger.warning("The GHOSTS API %s doesn't resolve; ghosts-client hosts get no rule for it", host)
        return None
    port = url.port or (443 if url.scheme == "https" else 80)
    return {"type": "out", "dest": ip, "proto": "tcp", "dport": str(port), "comment": "GHOSTS API"}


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


def guests_have_proxy() -> bool:
    """Whether guests install packages through a proxy, as ansible/inventory/proxy.ini decides:
    TF_VAR_proxy when it is set (even empty), else the controller's http_proxy."""
    env = environment.job_env()
    if "TF_VAR_proxy" in env:
        return bool(env["TF_VAR_proxy"].strip())
    return bool((env.get("http_proxy") or env.get("HTTP_PROXY") or "").strip())


def _egress_rule(group: str) -> Optional[int]:
    from services.proxmox_client import proxmox_client

    rules = proxmox_client.get_firewall_group_rules(group)
    if not rules:
        return None
    return min(r["pos"] for r in rules)


async def set_egress(open_: bool, out: Optional[dict] = None) -> bool:
    """Open or close the deployment's egress rule. False when there is none or it can't be set."""
    from services.proxmox_client import proxmox_client

    out = core_output() if out is None else out
    if not out:
        return False
    group = out["groups"]["egress"]
    pos = await asyncio.to_thread(_egress_rule, group)
    if pos is None:
        logger.error("Security group %s has no rule to %s", group, "open" if open_ else "close")
        return False
    return await asyncio.to_thread(proxmox_client.set_firewall_group_rule, group, pos, open_)


@contextlib.asynccontextmanager
async def egress_window(ctx=None):
    """Around an Ansible run: with the firewall on and no proxy for the guests, let them reach the
    internet on 80 and 443 for the run (the egress group, terraform/mgmt_firewall.tf)."""
    out = core_output()
    if not out or guests_have_proxy():
        yield
        return
    if await set_egress(True, out):
        if ctx is not None:
            ctx.log(f"Management firewall: guests may reach the internet on 80 and 443 for this run ({out['groups']['egress']})")
    elif ctx is not None:
        ctx.log("Management firewall: couldn't open the egress rule; package installs without a proxy may fail")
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
