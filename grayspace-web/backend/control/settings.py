"""The control plane's settings, from the environment (container/entrypoint.sh, the Aspire AppHost)."""
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

import base_path

# grayspace-web/backend/control/settings.py -> the GraySpace tree
CHECKOUT = Path(__file__).resolve().parents[3]


class SwitcherApp(BaseModel):
    """An app in the header's app switcher. The config spells the keys Id, Name, Url (or id, name, url)."""
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(validation_alias=AliasChoices("Id", "id"))
    name: str = Field(validation_alias=AliasChoices("Name", "name"))
    # Without one, the switcher leaves the app out
    url: Optional[str] = Field(None, validation_alias=AliasChoices("Url", "url"))


# The apps, in the switcher's order; GRAYSPACE_APPS (a JSON array of the same) replaces them
DEFAULT_APPS = [
    {"Id": "scenario-builder", "Name": "Scenario Builder", "Url": "http://localhost:4310"},
    {"Id": "grayspace", "Name": "GraySpace"},
    {"Id": "chronicle", "Name": "Chronicle", "Url": "http://localhost:4320"},
    {"Id": "ghosts", "Name": "GHOSTS"},
]


class ControlSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    # The tree new deployments' work trees are copied from (the image's code in the container)
    source_path: str = Field(str(CHECKOUT), validation_alias="GRAYSPACE_SOURCE_PATH")
    # Where deployments live: <id>/deployment.json, environment, work/, run/; locks/
    deployments_path: Optional[str] = Field(None, validation_alias="GRAYSPACE_DEPLOYMENTS_PATH")
    # The site's environment file: Proxmox credentials and defaults every deployment's file sources
    site_environment: Optional[str] = Field(None, validation_alias="GRAYSPACE_SITE_ENVIRONMENT")
    # An existing single-deployment tree to adopt as the default deployment on first start: a
    # checkout that already has a deployment (the repo's Aspire AppHost). The container doesn't.
    adopt_path: Optional[str] = Field(None, validation_alias="GRAYSPACE_ADOPT_PATH")
    # Connections to make on start (control/platform.seed_connections), and their secrets by ID
    platform_seed: Optional[str] = Field(None, validation_alias="GRAYSPACE_PLATFORM_SEED")
    platform_seed_secrets: Optional[str] = Field(None, validation_alias="GRAYSPACE_PLATFORM_SEED_SECRETS")
    # The Python environment Taskfile's tasks use (linked as .venv into new work trees)
    ops_venv: Optional[str] = Field(None, validation_alias="GRAYSPACE_OPS_VENV")

    # The server's service credential: scripts, task, GHOSTS, and the proxy's calls to workers
    api_token: Optional[str] = Field(None, validation_alias="GRAYSPACE_API_TOKEN")
    # Sign-in (control/auth.py): which sources are on, the first admin, how long a session lasts unused
    auth_providers: str = Field("local", validation_alias="GRAYSPACE_AUTH_PROVIDERS")
    bootstrap_admin: Optional[str] = Field(None, validation_alias="GRAYSPACE_BOOTSTRAP_ADMIN")
    session_ttl: int = Field(12 * 3600, validation_alias="GRAYSPACE_SESSION_TTL")
    # Development: <username>:<role>,... created on startup if missing, all with seed_password
    seed_users: str = Field("", validation_alias="GRAYSPACE_SEED_USERS")
    seed_password: Optional[str] = Field(None, validation_alias="GRAYSPACE_SEED_PASSWORD")

    # Keycloak (OIDC, control/oidc.py). With an authority, Keycloak access tokens for the audience are
    # accepted as bearer tokens; with oidc in GRAYSPACE_AUTH_PROVIDERS, people sign in at Keycloak too.
    # The realm: its issuer, e.g. https://keycloak.example/realms/crucible
    oidc_authority: Optional[str] = Field(None, validation_alias="GRAYSPACE_OIDC_AUTHORITY")
    # A public client with PKCE whose redirect URIs cover public_url; sign-in goes through the UI's origin
    oidc_client_id: str = Field("grayspace.ui", validation_alias="GRAYSPACE_OIDC_CLIENT_ID")
    # Only for a confidential client
    oidc_client_secret: Optional[str] = Field(None, validation_alias="GRAYSPACE_OIDC_CLIENT_SECRET")
    # The audience a bearer token must carry
    oidc_audience: str = Field("grayspace", validation_alias="GRAYSPACE_OIDC_AUDIENCE")
    # The client Swagger UI (/control/docs) signs in as; its redirect URIs cover the API's own origin
    oidc_swagger_client_id: str = Field("grayspace.api", validation_alias="GRAYSPACE_OIDC_SWAGGER_CLIENT_ID")
    oidc_scopes: str = Field("openid profile email", validation_alias="GRAYSPACE_OIDC_SCOPES")
    # The claim that names the user, and the dotted path to their roles in an access token
    oidc_username_claim: str = Field("preferred_username", validation_alias="GRAYSPACE_OIDC_USERNAME_CLAIM")
    oidc_roles_claim: str = Field("realm_access.roles", validation_alias="GRAYSPACE_OIDC_ROLES_CLAIM")
    # <Keycloak role>=<admin|builder|user>,...: any case; the highest a user has wins, else the default
    oidc_role_map: str = Field("Administrator=admin,Content Developer=builder", validation_alias="GRAYSPACE_OIDC_ROLE_MAP")
    oidc_default_role: str = Field("user", validation_alias="GRAYSPACE_OIDC_DEFAULT_ROLE")
    # A CA file, or a directory of them, for reaching Keycloak, on top of the system's trust store
    oidc_ca_bundle: Optional[str] = Field(None, validation_alias="GRAYSPACE_OIDC_CA_BUNDLE")
    # A first Keycloak sign-in may take over the local account of the same name (its password goes)
    oidc_adopt_local: bool = Field(False, validation_alias="GRAYSPACE_OIDC_ADOPT_LOCAL")
    # Keycloak's endpoints when the browser reaches them at other addresses than the server; else discovery's
    oidc_authorization_url: Optional[str] = Field(None, validation_alias="GRAYSPACE_OIDC_AUTHORIZATION_URL")
    oidc_token_url: Optional[str] = Field(None, validation_alias="GRAYSPACE_OIDC_TOKEN_URL")
    oidc_end_session_url: Optional[str] = Field(None, validation_alias="GRAYSPACE_OIDC_END_SESSION_URL")
    # The address people open GraySpace at, e.g. https://grayspace.example or https://example/grayspace:
    # Keycloak returns them there. Keycloak sign-in needs it (oidc is left out without it); never taken
    # from request headers. One naming only the origin gets base_path (public_address)
    public_url: Optional[str] = Field(None, validation_alias="GRAYSPACE_PUBLIC_URL")
    # The path GraySpace is served under (base_path.py): "" at the root of its host, else e.g. /grayspace
    base_path: str = Field("", validation_alias="GRAYSPACE_BASE_PATH")
    # Swagger UI's files, which the container ships (sites without internet access); unset, the CDN's
    swagger_ui_path: Optional[str] = Field(None, validation_alias="SWAGGER_UI_PATH")
    # The contract's Swagger page (/api/docs): Try it out sends only GET requests unless this is true
    api_docs_writes: bool = Field(False, validation_alias="GRAYSPACE_API_DOCS_WRITES")

    cors_origins: str = Field("", validation_alias="GRAYSPACE_CORS_ORIGINS")
    worker_python: str = Field(sys.executable, validation_alias="BACKEND_PYTHON")
    worker_start_timeout: float = Field(90.0, validation_alias="GRAYSPACE_WORKER_START_TIMEOUT")
    # Workers' output also goes to the control plane's, prefixed with the deployment (control/worker_log.py)
    worker_log_stdout: bool = Field(True, validation_alias="GRAYSPACE_WORKER_LOG_STDOUT")

    # Development: workers simulate their deployment (services/dev_simulation.py) on this tfvars
    simulate: bool = Field(False, validation_alias="GRAYSPACE_SIMULATE")
    simulate_tfvars: Optional[str] = Field(None, validation_alias="GRAYSPACE_SIMULATE_TFVARS")
    # The first bootstrap deployment's stopped-guests file, which aspire/simulator/router_metrics.py reads
    simulate_state_file: Optional[str] = Field(None, validation_alias="GRAYSPACE_SIMULATE_STATE_FILE")
    # Comma-separated deployment IDs to create on startup if missing (development)
    bootstrap: str = Field("", validation_alias="GRAYSPACE_BOOTSTRAP_DEPLOYMENTS")
    # <id>:<port>: run that deployment's worker under debugpy, listening on the port (development)
    worker_debug: Optional[str] = Field(None, validation_alias="GRAYSPACE_WORKER_DEBUG")

    # The header's app switcher (GET /api/apps): the apps, this one included
    apps: List[SwitcherApp] = Field(default_factory=lambda: [SwitcherApp.model_validate(a) for a in DEFAULT_APPS],
                                  validation_alias="GRAYSPACE_APPS")

    @property
    def root(self) -> Path:
        return Path(self.deployments_path) if self.deployments_path else Path(self.source_path) / "deployments"

    @property
    def site_environment_file(self) -> Optional[Path]:
        if self.site_environment:
            path = Path(self.site_environment)
            return path if path.is_file() else None
        for name in (".environment", "environment"):
            path = Path(self.source_path) / name
            if path.is_file():
                return path
        return None

    @field_validator("base_path", mode="before")
    @classmethod
    def _base_path(cls, value) -> str:
        return base_path.normalize(value or "")

    @property
    def public_address(self) -> Optional[str]:
        """GRAYSPACE_PUBLIC_URL without a trailing slash, with base_path added when it names only the origin."""
        if not self.public_url:
            return None
        url = self.public_url.strip().rstrip("/")
        if self.base_path and urlsplit(url).path in ("", "/"):
            url += self.base_path
        return url

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def bootstrap_ids(self) -> List[str]:
        return [i.strip() for i in self.bootstrap.split(",") if i.strip()]

    @property
    def configured_providers(self) -> List[str]:
        return [p.strip() for p in self.auth_providers.split(",") if p.strip()]

    @property
    def provider_list(self) -> List[str]:
        """The sign-in sources in force: local, and oidc only with the realm and GRAYSPACE_PUBLIC_URL to return to
        (control/main.py, check_sign_in, says why one is left out)."""
        keep = {"local"} | ({"oidc"} if self.oidc_authority and self.public_url else set())
        return [p for p in self.configured_providers if p in keep]

    @property
    def oidc_enabled(self) -> bool:
        """Whether Keycloak access tokens are accepted (and people may sign in there, with oidc a provider)."""
        return bool(self.oidc_authority)

    @property
    def oidc_issuer(self) -> str:
        return (self.oidc_authority or "").rstrip("/")

    @property
    def oidc_role_mapping(self) -> Dict[str, str]:
        """Keycloak role, lowercased, to GraySpace role."""
        pairs = [p.partition("=") for p in self.oidc_role_map.split(",") if p.strip()]
        return {name.strip().lower(): role.strip() for name, _, role in pairs if name.strip() and role.strip()}

    @property
    def seed_user_list(self) -> List[Tuple[str, str]]:
        pairs = [u.strip().partition(":") for u in self.seed_users.split(",") if u.strip()]
        return [(name, role or "user") for name, _, role in pairs]


settings = ControlSettings()
