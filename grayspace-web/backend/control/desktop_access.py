"""Opening a desktop through Player (docs/deployments.md, The Player view, Desktops).

Player opens a deployment's desktop hosts in GraySpace's desktop page (services/player.py). Who
does is usually a trainee: signed in through Keycloak, in the realm Player uses, but no member of
the deployment. They may open a desktop, and nothing else of the deployment, when Player says they
are on a team that sees it:

- their account is a Keycloak one (source oidc), not disabled; Player's user ID is its subject
- the deployment has a Player view, and the worker's GET /api/v1/player lists the host among its
  desktops with the team IDs that see it (what the player stage applied)
- Player's API, with the deployment's Crucible connection, puts them on one of those teams
  (GET /users/{subject}/views/{view}/teams)

Answers are kept for CACHE_SECONDS, so a reconnecting viewer doesn't ask Player each time; a
failure to ask is never kept. Teams changed in Player itself apply within that time; who sees a
desktop is what the player stage applied, not later changes to its Player VM.
"""
import logging
import time
from typing import Dict, FrozenSet, Optional, Tuple

import httpx

from control import registry, supervisor, users
from control.access import Principal
from control.settings import settings
from services import crucible_api

logger = logging.getLogger(__name__)

CACHE_SECONDS = 60.0
# (deployment, subject, view) -> (when, the user's team IDs in the view)
_teams: Dict[Tuple[str, str, str], Tuple[float, FrozenSet[str]]] = {}
# deployment -> (when, the worker's applied view)
_views: Dict[str, Tuple[float, Dict]] = {}


def clear() -> None:
    _teams.clear()
    _views.clear()


def subject(principal: Principal) -> Optional[str]:
    """The Keycloak subject of a signed-in Keycloak user; None for anyone else."""
    if principal.kind != "user":
        return None
    user = users.get(principal.username)
    if not user or user.get("source") != "oidc" or user.get("disabled"):
        return None
    return user.get("oidc_sub") or None


async def _applied(deployment_id: str) -> Dict:
    """The worker's GET /api/v1/player: the view's ID and the desktops' team IDs; {} without a view."""
    found = _views.get(deployment_id)
    if found and time.monotonic() - found[0] < CACHE_SECONDS:
        return found[1]
    headers = {"Authorization": f"Bearer {settings.api_token}"} if settings.api_token else {}
    try:
        async with supervisor.client(deployment_id, timeout=10) as c:
            r = await c.get("/api/v1/player", headers=headers)
    except (httpx.HTTPError, OSError) as e:
        logger.warning(f"[{deployment_id}] Couldn't read the Player view to check a desktop: {e}")
        return {}
    if r.status_code != 200:
        # 503: the deployment has no Player option
        return {}
    try:
        view = r.json()
    except ValueError:
        return {}
    view = view if isinstance(view, dict) else {}
    _views[deployment_id] = (time.monotonic(), view)
    return view


async def _user_teams(deployment_id: str, record: Dict, sub: str, view_id: str) -> Optional[FrozenSet[str]]:
    key = (deployment_id, sub, view_id)
    found = _teams.get(key)
    if found and time.monotonic() - found[0] < CACHE_SECONDS:
        return found[1]
    cfg = crucible_api.from_env(registry.effective_env(record))
    if not cfg.get("player_api_url") or not cfg.get("token_url"):
        logger.warning(f"[{deployment_id}] Its Crucible connection has no Player API, so Player teams can't open its desktops")
        return None
    try:
        teams = await crucible_api.user_teams(cfg, sub, view_id)
    except crucible_api.CrucibleError as e:
        logger.warning(f"[{deployment_id}] Couldn't ask Player which teams a user is on: {e}")
        return None
    ids = frozenset(str(t["id"]) for t in teams if t.get("id"))
    _teams[key] = (time.monotonic(), ids)
    return ids


async def allows(principal: Principal, record: Dict, hostname: str) -> bool:
    """Whether Player lets the principal open the deployment's desktop host."""
    if settings.simulate or not (record.get("options") or {}).get("player"):
        return False
    sub = subject(principal)
    if not sub:
        return False
    view = await _applied(record["id"])
    view_id = view.get("view_id")
    seeing = set((view.get("desktops") or {}).get(hostname) or [])
    if not view_id or not seeing:
        return False
    mine = await _user_teams(record["id"], record, sub, view_id)
    return bool(mine and mine & seeing)
