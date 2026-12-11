"""The deployed base version and its health."""
import asyncio
import logging
from typing import Any, Dict, List, Optional

from models.base import BaseVersionRef, BgpHealth, BgpPeer, DeployedBase, RouterHealth
from services.prometheus_client import prometheus_client
from services.proxmox_client import proxmox_client
from services.topology_service import topology_service

logger = logging.getLogger(__name__)

# How long the core's health waits for BGP state. The deployments list asks for it with every page
# (control/api.py's summary, 5s), so a Prometheus that is slow or down (not configured yet, behind a
# proxy that waits for it) must not take longer: BGP health is unknown instead.
BGP_WAIT = 2.5
_bgp_task: Optional[asyncio.Task] = None


def version_ref(tfvars: Dict[str, Any]):
    """The deployed base version recorded in the tfvars, or None."""
    base = tfvars.get("base")
    return BaseVersionRef(**base) if base else None


async def _router_health(expected: List[str]) -> RouterHealth:
    try:
        containers = await asyncio.to_thread(proxmox_client.get_deployment_containers)
    except Exception as e:
        logger.warning(f"Proxmox unavailable for core health: {e}")
        containers = []
    # The client returns [] when listing fails, which can't be told apart from nothing deployed.
    if not containers:
        return RouterHealth(expected=len(expected), running=None)
    running = {c["name"] for c in containers if c.get("status") == "running"}
    not_running = [h for h in expected if h not in running]
    return RouterHealth(expected=len(expected), running=len(expected) - len(not_running), not_running=not_running)


async def _bgp_health() -> BgpHealth:
    peers = await prometheus_client.get_bgp_peer_states()
    if not peers:
        return BgpHealth(total=None, established=None)
    down = [BgpPeer(router=p["router"], peer_address=p["peer_address"], state=p["state"]) for p in peers if p["state"] != "up"]
    return BgpHealth(total=len(peers), established=len(peers) - len(down), not_established=down)


async def _bgp_health_within(wait: Optional[float]) -> BgpHealth:
    """_bgp_health, or unknown after wait seconds. One query at a time: callers that come while one
    runs wait for it, and one that outlives a caller's wait runs on, so its answer (or Prometheus
    being down, services/prometheus_client.py) is there for the next caller."""
    global _bgp_task
    if _bgp_task is None or _bgp_task.done() or _bgp_task.get_loop() is not asyncio.get_running_loop():
        _bgp_task = asyncio.ensure_future(_bgp_health())
    task = _bgp_task
    try:
        return await asyncio.wait_for(asyncio.shield(task), wait)
    except asyncio.TimeoutError:
        logger.info(f"No BGP state from Prometheus within {wait:g}s; the core's BGP health is unknown")
        return BgpHealth(total=None, established=None)


async def get_deployed_base(bgp_wait: Optional[float] = BGP_WAIT) -> DeployedBase:
    """bgp_wait: seconds to wait for BGP state (None: as long as the query takes)."""
    tfvars = topology_service.tfvars_data
    expected = list(tfvars.get("routers", {}))
    routers, bgp = await asyncio.gather(_router_health(expected), _bgp_health_within(bgp_wait))

    if not tfvars:
        status = "not_deployed"
    elif not expected or routers.running is None or bgp.total is None:
        status = "unknown"
    elif not routers.not_running and not bgp.not_established:
        status = "healthy"
    else:
        status = "degraded"
    return DeployedBase(version=version_ref(tfvars), status=status, routers=routers, bgp=bgp)
