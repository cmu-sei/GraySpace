"""Sign-in, the signed-in user, local accounts, the audit log and the Proxmox nodes (docs/deployments.md, Sign-in).

    /api/v1/auth/providers           which sign-in sources are on (no token needed)
    /api/v1/auth/login, logout       a session for a local account
    /api/v1/auth/oidc/...            a session through Keycloak: login, callback, session, logout
    /api/v1/auth/password            change your own password
    /api/v1/auth/sessions[/{id}]     your sessions
    /api/v1/me                       who you are and what you may do
    /api/v1/users[...]               local accounts (admins)
    /api/v1/directory                who can be added to a deployment (builders and admins)
    /api/v1/audit                    every write and sign-in (admins)
    /api/v1/nodes                    the Proxmox nodes the deployments run on (admins)
"""
import asyncio
import contextlib
import fcntl
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse

from control import api, audit, auth, oidc, registry, users
from control.access import Principal
from control.models import (
    AuditEntry,
    Capacity,
    CreateUser,
    DirectoryEntry,
    LoginRequest,
    LoginResponse,
    Me,
    Node,
    OidcLogoutResponse,
    OidcSessionRequest,
    OneTimePassword,
    PasswordChange,
    Providers,
    SessionInfo,
    UpdateUser,
    Usage,
    User,
)
from control.settings import settings
from control.supervisor import supervisor

auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
me_router = APIRouter(tags=["auth"])
users_router = APIRouter(prefix="/api/v1/users", tags=["users"], dependencies=[Depends(auth.require("users:manage"))])
admin_router = APIRouter(prefix="/api/v1", tags=["admin"])


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except users.UserError as e:
        raise HTTPException(e.status, e.detail) from None


def _user(record: Dict) -> User:
    return User(**{k: v for k, v in users.public(record).items() if k in User.model_fields})


def _session(session: Dict, current: Optional[str] = None) -> SessionInfo:
    return SessionInfo(**{k: session[k] for k in ("id", "created", "last_used", "expires", "ip", "agent")}, current=session["id"] == current)


# ----- Sign-in -----

@auth_router.get("/providers", response_model=Providers)
async def providers():
    return Providers(providers=settings.provider_list)


@auth_router.post("/login", response_model=LoginResponse,
                  responses={401: {"description": "Wrong username or password, or the account is disabled"},
                             429: {"description": "Too many failed sign-ins; Retry-After says when to try again"}})
async def login(body: LoginRequest, request: Request):
    """A session for a local account. Send its token as Authorization: Bearer <token>."""
    ip = auth.client_ip(request)
    keys = [f"user:{body.username}", f"ip:{ip}"]
    if "local" not in settings.provider_list:
        raise HTTPException(403, "Local accounts are turned off on this server (GRAYSPACE_AUTH_PROVIDERS)")
    wait = auth.throttle.wait(keys)
    if wait:
        audit.record(body.username, "POST", request.url.path, 429, detail="throttled", ip=ip)
        raise HTTPException(429, f"Too many failed sign-ins; try again in {wait} s", headers={"Retry-After": str(wait)})
    record = await asyncio.to_thread(users.authenticate, body.username, body.password)
    if record is None or record.get("disabled"):
        auth.throttle.failed(keys)
        audit.record(body.username, "POST", request.url.path, 401, detail="disabled" if record else "wrong username or password", ip=ip)
        raise HTTPException(401, "Wrong username or password" if record is None else "This account is disabled; ask an admin")
    auth.throttle.succeeded(keys[:1])
    token, session = await asyncio.to_thread(users.create_session, record["username"], ip, request.headers.get("user-agent", ""))
    audit.record(record["username"], "POST", request.url.path, 200, detail="signed in", ip=ip)
    return LoginResponse(token=token, session=_session(session, session["id"]), must_change_password=bool(record.get("must_change_password")))


@auth_router.post("/logout", status_code=204)
async def logout(principal: Principal = Depends(auth.current_pending)):
    if principal.session_id:
        users.end_session(principal.session_id)
    return Response(status_code=204)


# ----- Signing in at Keycloak (control/oidc.py) -----

# The flow's state (state, nonce, PKCE verifier, where to return), then the session handed to the page
FLOW_COOKIE = "grayspace_oidc"
HANDOFF_COOKIE = "grayspace_oidc_handoff"
# The routes the cookies go to, as the server sees them; the browser sees them under the base path (cookie_path)
OIDC_ROUTES = "/api/v1/auth/oidc"
FLOW_TTL = 600
HANDOFF_TTL = 60
# Sessions waiting for their sign-in page: (token, expires) by the hash of the one-time code. The cookie
# holds only that hash, so neither the cookie nor the URL carries the session token
_handoffs: Dict[str, tuple] = {}
# Failed code trades, apart from local sign-in's throttle so they can't lock a network out of it
oidc_throttle = auth.Throttle()


def _oidc_on() -> None:
    if "oidc" not in settings.provider_list or not settings.oidc_enabled:
        raise HTTPException(404, "Keycloak sign-in is off on this server (GRAYSPACE_AUTH_PROVIDERS, GRAYSPACE_OIDC_AUTHORITY)")


def public_url(request: Request) -> str:
    """The address people open GraySpace at, GRAYSPACE_PUBLIC_URL, which Keycloak sign-in needs (the
    server's checks drop oidc without it). Never from the request's headers, which a caller chooses."""
    return settings.public_address or str(request.base_url).rstrip("/") + settings.base_path


def cookie_path() -> str:
    """Where the browser sends the flow's cookies: the OIDC routes under GRAYSPACE_BASE_PATH, the path it sees them at."""
    return settings.base_path + OIDC_ROUTES


def local_path(value: Optional[str]) -> str:
    """value when it's a path on this site, else /: never another site (//evil, /\\evil)."""
    if value and value.startswith("/") and not value.startswith(("//", "/\\")) and not any(c in value for c in "\r\n\t"):
        return value
    return "/"


def _cookie(response: Response, name: str, value: str, ttl: int, request: Request) -> None:
    response.set_cookie(name, value, max_age=ttl, path=cookie_path(), httponly=True, samesite="lax",
                        secure=public_url(request).startswith("https:"))


@auth_router.get("/oidc/login", response_class=RedirectResponse, status_code=302,
                 responses={302: {"description": "To Keycloak's sign-in page"}, 404: {"description": "Keycloak sign-in is off"},
                            503: {"description": "Keycloak can't be reached"}})
async def oidc_login(request: Request, return_to: str = Query("/", description="Where to go once signed in: a path on this site")):
    """Sign in at Keycloak: open this in the browser (no token needed). Keycloak returns to
    /api/v1/auth/oidc/callback, which hands the page a session (POST /api/v1/auth/oidc/session)."""
    _oidc_on()
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    verifier, challenge = oidc.pkce()
    redirect_uri = f"{public_url(request)}{OIDC_ROUTES}/callback"
    try:
        url = await asyncio.to_thread(oidc.authorize_url, state, nonce, challenge, redirect_uri)
    except oidc.OidcError as e:
        raise HTTPException(503, e.detail) from None
    response = RedirectResponse(url, status_code=302)
    flow = {"state": state, "nonce": nonce, "verifier": verifier, "redirect_uri": redirect_uri, "return_to": local_path(return_to)}
    _cookie(response, FLOW_COOKIE, oidc.sign(flow, FLOW_TTL), FLOW_TTL, request)
    return response


@auth_router.get("/oidc/callback", include_in_schema=False)
async def oidc_callback(request: Request, code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None):
    """Where Keycloak returns the browser. On to the UI's /signin/sso with a one-time code in the fragment,
    or to /signin?sso_error=<reason>."""
    base, ip, path = public_url(request), auth.client_ip(request), request.url.path

    def fail(reason: str, detail: str, user: Optional[str] = None) -> RedirectResponse:
        audit.record(user, "GET", path, 401, detail=f"keycloak sign-in failed: {detail}"[:300], ip=ip)
        response = RedirectResponse(f"{base}/signin?{urlencode({'sso_error': reason})}", status_code=302)
        response.delete_cookie(FLOW_COOKIE, path=cookie_path())
        return response

    if "oidc" not in settings.provider_list or not settings.oidc_enabled:
        return fail("unavailable", "Keycloak sign-in is off")
    flow = oidc.unsign(request.cookies.get(FLOW_COOKIE))
    if error:
        return fail("denied", error)
    if not flow or not code or not state or not hmac.compare_digest(state, str(flow.get("state", ""))):
        return fail("state", "no sign-in in progress in this browser, or it expired")
    try:
        tokens = await oidc.exchange(code, flow["verifier"], flow["redirect_uri"])
        id_claims = await asyncio.to_thread(oidc.verify, tokens["id_token"], audience=settings.oidc_client_id, nonce=flow["nonce"],
                                            id_token=True, fetch=True)
        access_claims = await asyncio.to_thread(oidc.verify, tokens["access_token"], fetch=True)
    except oidc.OidcError as e:
        return fail(e.reason, e.detail)
    except jwt.InvalidTokenError as e:
        return fail("token", str(e))
    subject = str(id_claims.get("sub") or "")
    if subject != str(access_claims.get("sub") or ""):
        return fail("token", "the ID and access tokens are for different users")
    username = oidc.username_of(id_claims) or oidc.username_of(access_claims)
    name, email = oidc.profile_of(id_claims)
    try:
        record = await asyncio.to_thread(users.upsert_oidc, username, subject, settings.oidc_issuer, name, email, oidc.role_of(access_claims),
                                         settings.oidc_adopt_local)
    except users.UserError as e:
        return fail(e.reason or "username", e.detail, username or None)
    if record.get("disabled"):
        return fail("disabled", "the account is disabled", username)
    token, session = await asyncio.to_thread(users.create_session, username, ip, request.headers.get("user-agent", ""), tokens["id_token"])
    audit.record(username, "GET", path, 200, detail=f"signed in (keycloak, {record['role']})", ip=ip)
    handoff = secrets.token_urlsafe(24)
    t = time.time()
    for k in [k for k, (_, until) in _handoffs.items() if until <= t]:
        del _handoffs[k]
    _handoffs[oidc.code_hash(handoff)] = (token, t + HANDOFF_TTL)
    response = RedirectResponse(f"{base}/signin/sso#{urlencode({'code': handoff, 'return_to': flow['return_to']})}", status_code=302)
    response.delete_cookie(FLOW_COOKIE, path=cookie_path())
    _cookie(response, HANDOFF_COOKIE, oidc.sign({"code": oidc.code_hash(handoff)}, HANDOFF_TTL), HANDOFF_TTL, request)
    return response


@auth_router.post("/oidc/session", response_model=LoginResponse,
                  responses={400: {"description": "The code is unknown, used or expired, or isn't this browser's"},
                             429: {"description": "Too many failures; Retry-After says when to try again"}})
async def oidc_session(body: OidcSessionRequest, request: Request, response: Response):
    """The session a Keycloak sign-in made, for the sign-in page: the code from its URL fragment, sent by the
    browser that signed in (it carries the callback's cookie). Each code works once, for a minute."""
    keys = [f"ip:{auth.client_ip(request)}"]
    wait = oidc_throttle.wait(keys)
    if wait:
        raise HTTPException(429, f"Too many failures; try again in {wait} s", headers={"Retry-After": str(wait)})
    handoff = oidc.unsign(request.cookies.get(HANDOFF_COOKIE))
    digest = oidc.code_hash(body.code)
    waiting = _handoffs.get(digest)
    if not handoff or not hmac.compare_digest(str(handoff.get("code", "")), digest) or waiting is None or waiting[1] <= time.time():
        oidc_throttle.failed(keys)
        raise HTTPException(400, "That sign-in code is unknown, used or expired; sign in again")
    del _handoffs[digest]
    oidc_throttle.succeeded(keys)
    response.delete_cookie(HANDOFF_COOKIE, path=cookie_path())
    token = waiting[0]
    session = users.resolve_session(token)
    if session is None:
        raise HTTPException(400, "That session has ended; sign in again")
    return LoginResponse(token=token, session=_session(session, session["id"]), must_change_password=False)


@auth_router.post("/oidc/logout", response_model=OidcLogoutResponse)
async def oidc_logout(request: Request, principal: Principal = Depends(auth.current_pending)):
    """End this session, and say where to send the browser to sign out of Keycloak too."""
    id_token = None
    if principal.session_id:
        session = users.get_session(principal.session_id)
        id_token = session.get("id_token") if session else None
        users.end_session(principal.session_id)
    url = None
    if settings.oidc_enabled:
        url = await asyncio.to_thread(oidc.end_session_url, id_token, f"{public_url(request)}/signin?signed_out=1")
    return OidcLogoutResponse(end_session_url=url)


def _is_oidc(username: str) -> bool:
    return (users.get(username) or {}).get("source") == "oidc"


@auth_router.post("/password", status_code=204, responses={403: {"description": "The current password is wrong"}})
async def change_password(body: PasswordChange, principal: Principal = Depends(auth.current_pending)):
    """Change your own password. Your other sessions end."""
    if principal.kind != "user":
        raise HTTPException(400, "The service token has no password; change GRAYSPACE_API_TOKEN in the environment file")
    if _is_oidc(principal.username):
        raise HTTPException(400, "Your password is Keycloak's; change it there")
    record = await asyncio.to_thread(users.authenticate, principal.username, body.current_password)
    if record is None:
        raise HTTPException(403, "The current password is wrong")
    if body.new_password == body.current_password:
        raise HTTPException(422, "Choose a password other than the current one")
    await asyncio.to_thread(_call, users.set_password, principal.username, body.new_password)
    users.end_sessions(principal.username, keep=principal.session_id)
    return Response(status_code=204)


@auth_router.get("/sessions", response_model=List[SessionInfo])
async def my_sessions(principal: Principal = Depends(auth.current)):
    return [_session(s, principal.session_id) for s in users.user_sessions(principal.username)]


@auth_router.delete("/sessions/{session_id}", status_code=204)
async def end_my_session(session_id: str, principal: Principal = Depends(auth.current)):
    if not users.end_session(session_id, principal.username):
        raise HTTPException(404, f"No session '{session_id}'")
    return Response(status_code=204)


@me_router.get("/api/v1/me", response_model=Me)
async def me(principal: Principal = Depends(auth.current_pending)):
    """Who you are, your role and server-wide permissions. A deployment's permissions are its my_access."""
    record = users.get(principal.username) if principal.kind == "user" else None
    return Me(user=_user(record) if record else None, kind=principal.kind, role=principal.role, permissions=principal.permissions,
              must_change_password=principal.must_change_password, providers=settings.provider_list)


# ----- Who can be a member -----

@admin_router.get("/directory", response_model=List[DirectoryEntry], dependencies=[Depends(auth.require("deployments:create"))])
async def directory():
    """The accounts a deployment's owner can add as members: username, name and role, without the rest. Disabled ones are left out."""
    return [DirectoryEntry(username=u["username"], name=u.get("name") or u["username"], role=u["role"]) for u in users.all_users() if not u.get("disabled")]


# ----- Local accounts -----

@users_router.get("", response_model=List[User])
async def list_users():
    return [_user(u) for u in users.all_users()]


@users_router.post("", response_model=OneTimePassword, status_code=201, responses={409: {"description": "The username is taken"}})
async def create_user(body: CreateUser):
    """A local account with a one-time password, shown once; the user changes it at first sign-in.
    deployments: add them to these with use access."""
    if "local" not in settings.provider_list:
        raise HTTPException(409, "Local accounts are off on this server (GRAYSPACE_AUTH_PROVIDERS); people sign in at Keycloak")
    for deployment_id in body.deployments:
        if registry.get(deployment_id) is None:
            raise HTTPException(422, f"No deployment '{deployment_id}'")
    record, one_time = await asyncio.to_thread(_call, users.create, body.username, body.role, body.name, body.email)
    for deployment_id in body.deployments:
        existing = registry.get(deployment_id)
        members = [m for m in existing.get("members") or [] if m.get("user") != body.username]
        registry.set_members(deployment_id, members + [{"user": body.username, "access": "use"}])
        api.publish("deployment.updated", deployment_id)
    return OneTimePassword(user=_user(record), one_time_password=one_time)


@users_router.get("/{username}", response_model=User)
async def get_user(username: str):
    record = users.get(username)
    if record is None:
        raise HTTPException(404, f"No user '{username}'")
    return _user(record)


@users_router.patch("/{username}", response_model=User)
async def update_user(username: str, body: UpdateUser, principal: Principal = Depends(auth.current)):
    """Name, email, role, and disabling (their sessions end). You can't demote or disable yourself."""
    fields = body.model_dump(exclude_none=True)
    if username == principal.username and (fields.get("disabled") or fields.get("role", "admin") != "admin"):
        raise HTTPException(409, "You can't disable or demote yourself; ask another admin")
    record = users.get(username)
    if record and record.get("source") == "oidc" and fields.get("role", record["role"]) != record["role"]:
        raise HTTPException(409, "A Keycloak user's role is Keycloak's (GRAYSPACE_OIDC_ROLE_MAP); change their roles there")
    return _user(await asyncio.to_thread(_call, users.update, username, **fields))


@users_router.delete("/{username}", status_code=204)
async def delete_user(username: str, principal: Principal = Depends(auth.current)):
    if username == principal.username:
        raise HTTPException(409, "You can't delete yourself; ask another admin")
    await asyncio.to_thread(_call, users.delete, username)
    await asyncio.to_thread(registry.remove_member, username)
    return Response(status_code=204)


@users_router.post("/{username}/reset-password", response_model=OneTimePassword)
async def reset_password(username: str):
    """A new one-time password, shown once. Their sessions end; they change it at next sign-in."""
    if _is_oidc(username):
        raise HTTPException(409, "A Keycloak user's password is Keycloak's")
    one_time = await asyncio.to_thread(_call, users.reset_password, username)
    return OneTimePassword(user=_user(users.get(username)), one_time_password=one_time)


# ----- The audit log and nodes -----

@admin_router.get("/audit", response_model=List[AuditEntry], dependencies=[Depends(auth.require("audit:read"))])
async def get_audit(deployment: Optional[str] = Query(None), user: Optional[str] = Query(None), limit: int = Query(100, ge=1, le=5000)):
    """Every write through the server and every sign-in, newest first."""
    return await asyncio.to_thread(audit.entries, deployment, user, limit)


def _locked(host: Optional[str]) -> bool:
    """Whether a job holds the cluster's lock: try a shared lock without waiting, and let go at once."""
    with contextlib.suppress(OSError):
        with open(registry.lock_file(host), "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(f, fcntl.LOCK_UN)
    return False


def _lock_holder(host: Optional[str]) -> Optional[Dict]:
    """Who holds the cluster's lock, by the record they wrote into the file after taking it
    (services/slices/runner.py node_lock, scripts/with-node-lock.sh). Believed only while its process
    lives: a holder that was killed leaves its record, and one from before the record (an adopted tree
    on older code) writes none, so what is there may be the holder before it. Call it while the lock is held."""
    try:
        record = json.loads(registry.lock_file(host).read_text())
        pid = int(record["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not Path(f"/proc/{pid}").exists():
        return None
    return {k: record.get(k) or None for k in ("deployment", "job", "command", "since")} | {"pid": pid}


async def _worker_summary(deployment_id: str) -> Optional[Dict]:
    if not supervisor.running(deployment_id):
        return None
    try:
        return await api.worker_get(deployment_id, "/api/v1/summary", timeout=15, params={"capacity": "true"})
    except (httpx.HTTPError, OSError, ValueError):
        return None


@admin_router.get("/nodes", response_model=List[Node], dependencies=[Depends(auth.require("nodes:read"))])
async def get_nodes():
    """The Proxmox nodes: every node of every connection (Admin > Platform), and where adopted trees
    run; their capacity, which deployments and what each allocates there, and who holds the cluster's lock."""
    from control import platform, probes

    groups: Dict[tuple, List[str]] = {}
    hosts: Dict[tuple, Optional[str]] = {}
    for c in platform.view()["proxmox"]:
        for n in c["nodes"]:
            groups.setdefault((c["id"], n["name"]), [])
            hosts[(c["id"], n["name"])] = c["host"]
    for record in registry.all_records():
        placement = record.get("placement") or {}
        conn = platform.proxmox(placement.get("connection")) if record["kind"] == "managed" else None
        if conn is not None:
            key = (conn["id"], (platform.node(conn, placement.get("node")) or {}).get("name"))
            hosts[key] = conn["host"]
        else:
            env = {}
            with contextlib.suppress(Exception):
                env = registry.effective_env(record)
            found = platform.placement_for_host(env.get("TF_VAR_proxmox_host_addr"))
            key = (found["connection"] if found else None, env.get("TF_VAR_proxmox_node"))
            hosts.setdefault(key, env.get("TF_VAR_proxmox_host_addr"))
        groups.setdefault(key, []).append(record["id"])
    ids = [i for members in groups.values() for i in members]
    found = dict(zip(ids, await asyncio.gather(*(_worker_summary(i) for i in ids)), strict=True))

    async def capacity(key, members):
        reported = next((found[i]["capacity"] for i in members if found[i] and found[i].get("capacity")), None)
        conn = platform.proxmox(key[0]) if key[0] is not None else None
        node = platform.node(conn, key[1]) if conn else None
        if reported is None and node:
            reported = await probes.capacity(conn, node)
        elif reported and node and node.get("filestore") and not settings.simulate:
            # A worker reports the storage its guests' disks are on; the images' is the connection's to ask
            reported = {**reported, **await probes.filestore(conn, node)}
        return Capacity(**{k: v for k, v in reported.items() if k in Capacity.model_fields}) if reported else None

    def usage(deployment_id):
        """What the deployment's worker says it allocates; None when it didn't answer (or is too old to say)."""
        reported = (found[deployment_id] or {}).get("usage")
        return Usage(**reported) if reported else None

    keys = list(groups)
    capacities = await asyncio.gather(*(capacity(k, groups[k]) for k in keys))
    names = {c["id"]: c["name"] for c in platform.view()["proxmox"]}
    nodes = []
    for (connection, node), cap in zip(keys, capacities, strict=True):
        members = groups[(connection, node)]
        host = hosts.get((connection, node))
        locked = _locked(host)
        # Not guessed from the deployments' running jobs: one of those may be waiting for the lock
        holder = _lock_holder(host) if locked else None
        nodes.append(Node(connection=connection, connection_name=names.get(connection), host=host, node=node, deployments=members,
                          locked=locked, lock_holder=(holder or {}).get("deployment"), lock=holder, capacity=cap,
                          usage={i: usage(i) for i in members}))
    return nodes
