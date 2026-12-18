"""The control plane's app: uvicorn control.main:app (docs/deployments.md).

    /api/v1/deployments[...]          the registry (control/api.py)
    /api/v1/auth, me, users, audit, nodes   sign-in, accounts and admin (control/accounts.py)
    /api/v1/platform[...]             the Proxmox and Crucible connections (control/platform_api.py)
    /api/v1/library/enclaves[...]     the enclaves published for every deployment (control/library_api.py)
    /deployments/{id}/{path}          the deployment's worker: {path} unchanged (HTTP and websockets)
    /api/apps                         the apps in the header's app switcher (settings.apps)
    /api/docs, /api/openapi.json      the contract's Swagger page and spec, without a token
    /control/docs                     the control plane's own Swagger page
    /api/{path}, /ws/{path}           the default deployment's worker (deprecated alias)
    /health                           the control plane itself, with each deployment's worker state
    /health/live                      the same without the deployments, for the container's public /health
"""
import asyncio
import copy
import json
import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

import api_docs_page
from control import accounts, api, audit, auth, library_api, oidc, platform, platform_api, proxy, registry, users
from control.models import CreateDeployment
from control.settings import SwitcherApp, settings
from control.storage_health import storage_health
from control.store import StorageError
from control.supervisor import supervisor

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("control")

METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]


def prepare():
    """First start: the site file's connections (deprecated), then the seed's new ones, then adopt the
    existing single-deployment tree (GRAYSPACE_ADOPT_PATH, a checkout's); deployments from before
    connections get a placement; then the bootstrap deployments."""
    settings.root.mkdir(parents=True, exist_ok=True)
    platform.import_site(logger.info)
    platform.seed_connections(logger.info)
    platform.seed_simulated()
    if not registry.all_records() and settings.adopt_path:
        record = registry.adopt(Path(settings.adopt_path))
        if record:
            logger.info("Adopted %s as deployment '%s' (the default)", settings.adopt_path, record["id"])
        elif str(Path(settings.adopt_path)) in registry.forgotten():
            logger.info("Not adopting %s: it was removed, and is listed in %s until its Terraform state has resources "
                        "again (remove the entry there to adopt it now)", settings.adopt_path, registry.root() / registry.FORGOTTEN)
    platform.migrate_records(logger.info)
    users.prepare(logger.info)
    owner = settings.bootstrap_admin or next((name for name, role in settings.seed_user_list if role == "admin"), None)
    for deployment_id in settings.bootstrap_ids:
        if registry.get(deployment_id) is None:
            registry.create(CreateDeployment(id=deployment_id), owner=owner)
            logger.info("Created deployment '%s'", deployment_id)
    if owner and users.get(owner):
        for deployment_id in registry.adopt_owners(owner):
            logger.info("Deployment '%s' had no owner; it is now %s's", deployment_id, owner)


def check_sign_in():
    """The sign-in sources the settings make possible. One that can't work is left out with a warning (an
    older environment file may list oidc from before it was supported); none at all stops the server, as
    does a role map naming a role GraySpace doesn't have. Swagger UI signs in at Keycloak when the realm is set."""
    for name in settings.configured_providers:
        if name not in settings.provider_list:
            reason = ("needs GRAYSPACE_OIDC_AUTHORITY (the Keycloak realm) and GRAYSPACE_PUBLIC_URL" if name == "oidc"
                      else "isn't a sign-in source (local, oidc)")
            logger.warning("GRAYSPACE_AUTH_PROVIDERS lists %s, which %s; left out", name, reason)
    if not settings.provider_list:
        raise RuntimeError(f"GRAYSPACE_AUTH_PROVIDERS is '{settings.auth_providers}', which leaves nobody a way to sign in: "
                           "local, or oidc with GRAYSPACE_OIDC_AUTHORITY and GRAYSPACE_PUBLIC_URL")
    if settings.public_url and urlsplit(settings.public_address).path != settings.base_path:
        # Keycloak returns the browser under PUBLIC_URL's path, and the flow's cookies are under the base path:
        # Keycloak sign-in can't work, which only matters when it's on
        problem = (f"GRAYSPACE_PUBLIC_URL is '{settings.public_url}', whose path ({urlsplit(settings.public_address).path}) isn't "
                   f"GRAYSPACE_BASE_PATH ({settings.base_path or 'unset, the root'}): give the origin alone, or the base path's address")
        if "oidc" in settings.provider_list:
            raise RuntimeError(problem)
        logger.warning("%s; Keycloak sign-in would fail", problem)
    roles = [*settings.oidc_role_mapping.values(), settings.oidc_default_role]
    bad = sorted({r for r in roles if r not in users.ROLES})
    if settings.oidc_enabled and bad:
        raise RuntimeError(f"GRAYSPACE_OIDC_ROLE_MAP or GRAYSPACE_OIDC_DEFAULT_ROLE names {', '.join(bad)}: "
                           f"the roles are {', '.join(users.ROLES)}")
    oidc.reset()
    app.swagger_ui_init_oauth = ({"clientId": settings.oidc_swagger_client_id, "usePkceWithAuthorizationCodeGrant": True,
                                  "scopes": "openid profile"} if settings.oidc_enabled else None)
    if settings.oidc_enabled:
        logger.info("Keycloak tokens accepted from %s for audience %s; sign-in there %s", settings.oidc_issuer, settings.oidc_audience,
                    "on" if "oidc" in settings.provider_list else "off")


# scripts/environment.template's value, which task env replaces with a random token. A file copied by
# hand (a container's, a Helm values file) would otherwise make it everyone's token
TOKEN_PLACEHOLDER = "generate"


def check_token():
    if (settings.api_token or "").strip().lower() == TOKEN_PLACEHOLDER:
        raise RuntimeError(f"GRAYSPACE_API_TOKEN is '{TOKEN_PLACEHOLDER}', the template's placeholder that task env replaces with a "
                           "random token: set a token of your own (e.g. openssl rand -hex 32)")


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_token()
    await storage_health.check()
    check_sign_in()
    if settings.oidc_enabled:
        asyncio.get_running_loop().run_in_executor(None, oidc.warm)
    prepare()
    supervisor.listeners.append(api.worker_changed)
    supervisor.start_all()
    logger.info("GraySpace control plane: %d deployment(s) in %s, default %s; sign-in %s%s", len(registry.all_records()), settings.root,
                registry.default_id() or "none", settings.auth_providers,
                f" (Keycloak {settings.oidc_authority})" if settings.oidc_enabled else "")
    checking = asyncio.create_task(storage_health.run())
    yield
    checking.cancel()
    await supervisor.stop_all()
    await proxy.close_clients()


app = FastAPI(title="GraySpace control plane", lifespan=lifespan, docs_url=None, openapi_url="/control/openapi.json")
_openapi = app.openapi

DOCS_URL = "/control/docs"
DOCS_REDIRECT_URL = "/control/docs/oauth2-redirect"
DOCS_ASSETS_URL = "/control/docs/assets"
SWAGGER_CDN = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5"


def _swagger_assets() -> Optional[Path]:
    path = Path(settings.swagger_ui_path) if settings.swagger_ui_path else None
    return path if path and (path / "swagger-ui-bundle.js").is_file() else None


@app.get(DOCS_ASSETS_URL + "/{name}", include_in_schema=False)
async def swagger_ui_asset(name: str):
    """One of Swagger UI's files, from the same SWAGGER_UI_PATH the page reads; a name, never a path."""
    assets = _swagger_assets()
    path = assets / name if assets and not any(c in name for c in "/\\\x00") and not name.startswith(".") else None
    try:
        found = path is not None and path.resolve().parent == assets.resolve() and path.is_file()
    except (OSError, ValueError):
        found = False
    if not found:
        raise HTTPException(404, "Not found")
    return FileResponse(path)


@app.get(DOCS_URL, include_in_schema=False)
async def swagger_ui() -> HTMLResponse:
    """The control plane's Swagger UI, with Swagger UI's files from the image when it ships them (as the
    contract's /api/docs, routers/api_docs.py) and Keycloak sign-in when the realm is set."""
    prefix = settings.base_path  # The browser's URLs are under the base path, nginx strips it
    base = prefix + DOCS_ASSETS_URL if _swagger_assets() else SWAGGER_CDN
    return get_swagger_ui_html(openapi_url=prefix + app.openapi_url, title=f"{app.title} - Swagger UI",
                               oauth2_redirect_url=prefix + DOCS_REDIRECT_URL,
                               init_oauth=app.swagger_ui_init_oauth, swagger_js_url=f"{base}/swagger-ui-bundle.js",
                               swagger_css_url=f"{base}/swagger-ui.css", swagger_favicon_url=f"{base}/favicon-32x32.png")


# The contract's Swagger page, before the /api alias, which would send it to the default deployment
# behind a session that a browser opening the page doesn't send. The contract is every deployment's,
# so the committed one (openapi/grayspace-v1.json, which a test keeps current) needs no deployment.
CONTRACT = "openapi/grayspace-v1.json"


@lru_cache(maxsize=1)
def _contract() -> dict:
    return json.loads((Path(settings.source_path) / CONTRACT).read_text())


@app.get(api_docs_page.SPEC_URL, include_in_schema=False)
async def contract_spec():
    """The Terrain API contract, with its servers under the base path; no token needed."""
    return JSONResponse(api_docs_page.served_spec(_contract(), settings.base_path))


@app.get("/api/docs", include_in_schema=False)
async def contract_docs() -> HTMLResponse:
    """Swagger for the contract (docs/api.md), with the control plane's copy of Swagger UI's files; no
    token needed to view it, Authorize for Try it out."""
    prefix = settings.base_path
    return api_docs_page.page(_contract(), prefix, prefix + DOCS_ASSETS_URL if _swagger_assets() else SWAGGER_CDN, settings.api_docs_writes)


@app.get(DOCS_REDIRECT_URL, include_in_schema=False)
async def swagger_ui_redirect() -> HTMLResponse:
    return get_swagger_ui_oauth2_redirect_html()


def openapi_with_keycloak():
    """With Keycloak on, Swagger UI may sign in there too: every route taking the bearer token takes a
    Keycloak access token. Only the live app's: the contract (contract.py) is the same everywhere. Under a
    base path, the server is there."""
    spec = _openapi()
    if not settings.oidc_enabled and not settings.base_path:
        return spec
    spec = copy.deepcopy(spec)
    if settings.base_path:
        # Try it out calls the routes where the browser reaches them
        spec["servers"] = [{"url": settings.base_path, "description": "The GraySpace server"}]
    if not settings.oidc_enabled:
        return spec
    realm = settings.oidc_issuer
    flow = {"authorizationUrl": settings.oidc_authorization_url or f"{realm}/protocol/openid-connect/auth",
            "tokenUrl": settings.oidc_token_url or f"{realm}/protocol/openid-connect/token",
            "scopes": {"openid": "Sign in", "profile": "Your name"}}
    spec.setdefault("components", {}).setdefault("securitySchemes", {})["Keycloak"] = {
        "type": "oauth2", "description": f"Sign in at Keycloak ({settings.oidc_swagger_client_id})", "flows": {"authorizationCode": flow}}
    for item in spec.get("paths", {}).values():
        for op in item.values():
            if isinstance(op, dict) and {"GrayspaceToken": []} in op.get("security", []):
                op["security"] = [*op["security"], {"Keycloak": []}]
    return spec


app.openapi = openapi_with_keycloak


@app.exception_handler(StorageError)
async def storage_unavailable(request: Request, e: StorageError):
    """The deployments root failed under a request (store.py logged it): 503, not a 500 or an empty
    answer, and the storage check runs again so /health says so too."""
    asyncio.ensure_future(storage_health.check())
    return JSONResponse({"detail": "GraySpace's storage isn't working, so this can't be done right now. An administrator "
                         "should check the volume the server keeps its data on (its log says what failed)."},
                        status_code=503, headers={"Retry-After": "30"})
# Audit is added first so CORS wraps it: preflights aren't writes, and 401s still carry CORS headers
app.add_middleware(audit.AuditMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=True, allow_methods=["*"],
                   allow_headers=["*"])
app.include_router(api.router)
app.include_router(api.events_router)
app.include_router(accounts.auth_router)
app.include_router(accounts.me_router)
app.include_router(accounts.users_router)
app.include_router(accounts.admin_router)
app.include_router(platform_api.router)
app.include_router(library_api.router)


@app.get("/health", include_in_schema=False)
async def health():
    try:
        deployments = {r["id"]: supervisor.status(r["id"]).state for r in registry.all_records()}
    except StorageError:
        deployments = None
    return {"status": "healthy", "storage": storage_health.report(), "deployments": deployments}


@app.get("/health/live", include_in_schema=False)
async def health_live():
    """What nginx serves unauthenticated at the container's /health: the process is up (always 200, so a
    liveness probe doesn't restart it for a volume a restart won't fix) and whether its storage works."""
    return {"status": "healthy", "storage": "ok" if storage_health.ok is not False else "failing"}


@app.get("/health/ready", include_in_schema=False)
async def health_ready():
    """The container's /health/ready, for a readiness probe: 503 while its storage can't be written."""
    if storage_health.ok is False:
        return JSONResponse({"status": "unavailable", "storage": "failing"}, status_code=503)
    return {"status": "ready", "storage": "ok"}


@app.get("/api/apps", response_model=List[SwitcherApp], response_model_exclude_none=True, tags=["shell"],
         dependencies=[Depends(auth.current)])
async def switcher_apps():
    """The switcher's apps in the configured order, this one included; url only where one is configured.
    Before the /api alias below, which would send it to the default deployment."""
    return settings.apps


@app.api_route("/deployments/{deployment_id}/{path:path}", methods=METHODS, include_in_schema=False)
async def deployment_http(request: Request, deployment_id: str, path: str):
    principal = proxy.authorize(auth.header_token(request.headers.raw), deployment_id, request.method, path)
    return await proxy.forward(request, deployment_id, path, principal)


@app.websocket("/deployments/{deployment_id}/{path:path}")
async def deployment_websocket(websocket: WebSocket, deployment_id: str, path: str):
    await proxy.relay(websocket, deployment_id, path)


@app.api_route("/api/{path:path}", methods=METHODS, include_in_schema=False)
async def default_http(request: Request, path: str):
    deployment_id = proxy.default_or_404()
    principal = proxy.authorize(auth.header_token(request.headers.raw), deployment_id, request.method, f"api/{path}")
    return await proxy.forward(request, deployment_id, f"api/{path}", principal, alias=True)


@app.websocket("/api/{path:path}")
async def default_api_websocket(websocket: WebSocket, path: str):
    await _default_websocket(websocket, f"api/{path}")


@app.websocket("/ws/{path:path}")
async def default_ws_websocket(websocket: WebSocket, path: str):
    await _default_websocket(websocket, f"ws/{path}")


async def _default_websocket(websocket: WebSocket, path: str):
    deployment_id = registry.default_id()
    if deployment_id is None:
        await websocket.close(code=1008)
        return
    await proxy.relay(websocket, deployment_id, path)
