"""The deployments resource (/api/v1/deployments)."""
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from models.slices import SLUG, Finding, LibraryRef, SliceSpec

ID_PATTERN = r"^[a-z][a-z0-9]{0,3}$"
CONNECTION_ID = r"^[a-z][a-z0-9-]{0,31}$"


# ----- Platform connections (control/platform.py): Proxmox and Crucible, defined once by admins -----

class ProxmoxNode(BaseModel):
    """A node deployments can run on, with the storage and bridges they use there."""
    name: str = Field(..., min_length=1, description="The Proxmox node (TF_VAR_proxmox_node)")
    blockstore: Optional[str] = Field(None, description="Block storage for disks (TF_VAR_proxmox_blockstore)")
    filestore: Optional[str] = Field(None, description="File storage for templates and snippets (TF_VAR_proxmox_filestore)")
    mgmt_bridge: Optional[str] = Field(None, description="Management bridge (TF_VAR_proxmox_mgmt_bridge)")
    vm_bridge: Optional[str] = Field(None, description="VLAN bridge (TF_VAR_proxmox_vm_bridge)")


class ProxmoxConnectionFields(BaseModel):
    name: Optional[str] = Field(None, description="Display name; the ID when unset")
    host: Optional[str] = Field(None, description="The API host (TF_VAR_proxmox_host_addr)")
    port: Optional[int] = Field(None, ge=1, le=65535, description="The API port; 8006 when unset")
    verify_ssl: Optional[bool] = Field(None, description="Check the API's certificate in the server's own probes")
    auth: Optional[Literal["token", "password"]] = Field(None, description="token: api_token; password: username and password")
    username: Optional[str] = Field(None, description="user@realm, for password auth (PROXMOX_VE_USERNAME)")
    ssh_username: Optional[str] = Field(None, description="SSH user on the nodes (PROXMOX_VE_SSH_USERNAME)")
    nodes: Optional[List[ProxmoxNode]] = None
    default_node: Optional[str] = Field(None, description="The node new deployments get; the first when unset")
    apply_parallelism: Optional[int] = Field(None, ge=0, le=100, description=(
        "Terraform's -parallelism for applies and destroys of the deployments on this cluster: how many guests are created at once. "
        "Creates contend for the storage lock, and too many time out. 0 clears it (the server's default, 10)"))
    plan_parallelism: Optional[int] = Field(None, ge=0, le=100, description=(
        "Terraform's -parallelism for plans, which only read. 0 clears it (the server's default, 30)"))
    proxy_mode: Optional[Literal["site", "none", "custom"]] = Field(None, description=(
        "The proxy the guests of this cluster's deployments install packages through: site, the site file's TF_VAR_proxy (the "
        "default); none, no proxy even where the site has one; custom, proxy and no_proxy here"))
    proxy: Optional[str] = Field(None, pattern=r"^(https?://\S+)?$", description=(
        "http://host:port, for proxy_mode custom (TF_VAR_proxy). Empty clears it"))
    no_proxy: Optional[str] = Field(None, description=(
        "Hosts and networks the guests reach directly, comma-separated, for proxy_mode custom (TF_VAR_no_proxy). Empty clears it"))
    management_firewall: Optional[Literal["off", "audit", "enforce"]] = Field(None, description=(
        "The Proxmox firewall on the management NIC of every guest of this cluster's deployments, so users of the simulation can't "
        "reach the management network (TF_VAR_mgmt_firewall): enforce, the default for a new connection (since 1.29), which then needs "
        "management_sources; audit, rules in place and what enforce would drop logged; off, users of the simulation reach management "
        "from any guest. A connection made before 1.29 without it is off. Needs the datacenter firewall on, an admin's step"))
    management_sources: Optional[List[str]] = Field(None, description=(
        "Addresses or CIDRs GraySpace reaches the management network from, as the guests see it: a NAT's address when there is one "
        "(TF_VAR_mgmt_sources). Required for audit and enforce, so for a new connection unless it is off. Empty clears it"))
    management_allow: Optional[List[str]] = Field(None, description=(
        "What guests may reach on the management network while GraySpace configures them (and only then), as "
        "address[/prefix][:port][/udp], e.g. the proxy 192.0.2.10:3128 and the management resolver 10.0.0.1:53/udp (TF_VAR_mgmt_allow). "
        "Empty clears it"))
    ghosts_api: Optional[List[str]] = Field(None, description=(
        "Where ghosts-client hosts may report over the management network, as address[/prefix][:port], e.g. the GHOSTS API "
        "192.0.2.20:5000 (GRAYSPACE_GHOSTS_API). With the management firewall on, an enclave's ghosts-client hosts get a rule to "
        "their spec's api_url (or api_host) only when it is one of these; otherwise none, and validation says so. Empty clears it"))
    management_proxy: Optional[str] = Field(None, description=(
        "A SOCKS5 proxy, socks5://host:port, that GraySpace reaches the guests on this cluster's management network through: "
        "Ansible's SSH, the server's own SSH, Prometheus and desktops (GRAYSPACE_MGMT_PROXY). For a server that reaches the "
        "cluster only over HTTPS, e.g. a tunnel's client beside it (docs/deployments.md, Reaching management through a tunnel). "
        "No credentials in the URL. The Proxmox API is reached directly as before. Empty clears it (since 1.35)"))
    api_token: Optional[str] = Field(None, description="user@realm!name=secret (PROXMOX_VE_API_TOKEN). Write-only; empty clears it")
    password: Optional[str] = Field(None, description="PROXMOX_VE_PASSWORD. Write-only; empty clears it")
    ssh_password: Optional[str] = Field(None, description="PROXMOX_VE_SSH_PASSWORD. Write-only; empty clears it")


class CreateProxmoxConnection(ProxmoxConnectionFields):
    id: str = Field(..., pattern=CONNECTION_ID, description="1-32 lowercase letters, digits and hyphens, starting with a letter")
    host: str = Field(..., min_length=1)
    nodes: List[ProxmoxNode] = Field(..., min_length=1)


class ProxmoxConnection(BaseModel):
    id: str
    name: str
    host: str
    port: int = 8006
    verify_ssl: bool = False
    auth: Literal["token", "password"] = "token"
    username: Optional[str] = None
    ssh_username: Optional[str] = None
    nodes: List[ProxmoxNode]
    default_node: str
    apply_parallelism: Optional[int] = Field(None, description="Unset: the server's default")
    plan_parallelism: Optional[int] = Field(None, description="Unset: the server's default")
    proxy_mode: Literal["site", "none", "custom"] = Field("site", description="site: the site file's TF_VAR_proxy")
    proxy: Optional[str] = None
    no_proxy: Optional[str] = None
    management_firewall: Literal["off", "audit", "enforce"] = Field("off", description=(
        "Always present. A new connection is enforce unless it says otherwise; off for one made before 1.29 without it"))
    management_sources: List[str] = Field(default_factory=list)
    management_allow: List[str] = Field(default_factory=list)
    ghosts_api: List[str] = Field(default_factory=list)
    management_proxy: Optional[str] = Field(None, description="Unset: guests are reached directly")
    secrets: List[str] = Field(default_factory=list, description="Which write-only settings are set")
    deployments: List[str] = Field(default_factory=list, description="The deployments that run on it")


class CrucibleConnectionFields(BaseModel):
    name: Optional[str] = None
    auth_url: Optional[str] = Field(None, description="Keycloak's authorization endpoint (TF_VAR_crucible_auth_url)")
    token_url: Optional[str] = Field(None, description="Keycloak's token endpoint (TF_VAR_crucible_token_url)")
    client_id: Optional[str] = Field(None, description="The OAuth client of the Terraform provider (TF_VAR_crucible_client_id)")
    client_scopes: Optional[List[str]] = Field(None, description="OAuth scopes, e.g. vm-api, player-api")
    username: Optional[str] = Field(None, description="The service account (TF_VAR_crucible_username)")
    vm_api_url: Optional[str] = None
    player_api_url: Optional[str] = None
    caster_api_url: Optional[str] = None
    service_user_id: Optional[str] = Field(None, description="The Player user made admin of every view (TF_VAR_crucible_user_id)")
    player_url: Optional[str] = Field(None, description="Player's UI, when it isn't the Player API URL without /api (the views' links)")
    password: Optional[str] = Field(None, description="The service account's password. Write-only; empty clears it")


class CreateCrucibleConnection(CrucibleConnectionFields):
    id: str = Field(..., pattern=CONNECTION_ID)
    token_url: str = Field(..., min_length=1)
    player_api_url: str = Field(..., min_length=1)


class CrucibleConnection(BaseModel):
    id: str
    name: str
    auth_url: str = ""
    token_url: str
    client_id: str = ""
    client_scopes: List[str] = Field(default_factory=list)
    username: str = ""
    vm_api_url: str = ""
    player_api_url: str
    caster_api_url: str = ""
    service_user_id: str = ""
    player_url: str = Field("", description="Player's UI; the Player API URL without /api when empty")
    secrets: List[str] = Field(default_factory=list)
    deployments: List[str] = Field(default_factory=list, description="The deployments with a Player view through it")


class Platform(BaseModel):
    proxmox: List[ProxmoxConnection]
    crucible: List[CrucibleConnection]
    default_proxmox: Optional[str] = Field(None, description="The connection new deployments get when they don't say")
    imported_from: Optional[str] = Field(None, description="The site environment file the first connections came from")


class PlatformDefaults(BaseModel):
    default_proxmox: Optional[str] = None


# The platform seed (GRAYSPACE_PLATFORM_SEED, control/platform.seed_connections): the connections the
# API's POSTs make, as a file. Unknown keys are refused, so that a misspelled one isn't silently dropped.

class SeedProxmoxNode(ProxmoxNode):
    model_config = ConfigDict(extra="forbid")


class SeedProxmoxConnection(CreateProxmoxConnection):
    model_config = ConfigDict(extra="forbid")
    nodes: List[SeedProxmoxNode] = Field(..., min_length=1)


class SeedCrucibleConnection(CreateCrucibleConnection):
    model_config = ConfigDict(extra="forbid")


class SeedProxmoxSecrets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_token: Optional[str] = None
    password: Optional[str] = None
    ssh_password: Optional[str] = None


class SeedCrucibleSecrets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: Optional[str] = None


class SeedPlatform(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proxmox: List[SeedProxmoxConnection] = Field(default_factory=list)
    crucible: List[SeedCrucibleConnection] = Field(default_factory=list)
    default_proxmox: Optional[str] = Field(None, description="The connection new deployments get, when the seed makes it")


class SeedSecrets(BaseModel):
    """GRAYSPACE_PLATFORM_SEED_SECRETS: the seed's write-only settings, by connection ID, kept apart from
    the rest so that they can come from a Kubernetes Secret."""
    model_config = ConfigDict(extra="forbid")
    proxmox: Dict[str, SeedProxmoxSecrets] = Field(default_factory=dict)
    crucible: Dict[str, SeedCrucibleSecrets] = Field(default_factory=dict)


class ConnectionCheck(BaseModel):
    name: str
    status: Literal["ok", "warning", "error"]
    message: str


class ConnectionTest(BaseModel):
    ok: bool
    checks: List[ConnectionCheck]


class DiscoveredNode(BaseModel):
    name: str
    status: Optional[str] = None
    storages: List[Dict[str, Any]] = Field(default_factory=list, description="{storage, type, content}")
    bridges: List[str] = Field(default_factory=list)


class Discovery(BaseModel):
    version: Optional[str] = None
    nodes: List[DiscoveredNode]
    vnets: List[str] = Field(default_factory=list)


class ConnectionChange(BaseModel):
    restart_pending: List[str] = Field(default_factory=list, description="Deployments whose worker restarts once their job ends")


class Placement(BaseModel):
    connection: str = Field(..., description="A Proxmox connection (GET /api/v1/platform)")
    node: Optional[str] = Field(None, description="One of its nodes; its default when unset")


class ProxmoxSettings(BaseModel):
    """Where the deployment runs, resolved from its placement. Read-only: give a placement."""
    host_addr: Optional[str] = Field(None, description="Proxmox API host (TF_VAR_proxmox_host_addr); another cluster than the site's")
    node: Optional[str] = Field(None, description="Proxmox node (TF_VAR_proxmox_node)")
    blockstore: Optional[str] = Field(None, description="Block storage for disks (TF_VAR_proxmox_blockstore)")
    filestore: Optional[str] = Field(None, description="File storage for templates and snippets (TF_VAR_proxmox_filestore)")
    mgmt_bridge: Optional[str] = Field(None, description="Management bridge (TF_VAR_proxmox_mgmt_bridge)")
    vm_bridge: Optional[str] = Field(None, description="VLAN bridge (TF_VAR_proxmox_vm_bridge)")


class ProxmoxCredentials(BaseModel):
    """Deprecated: credentials are the connection's (Admin > Platform). Refused when set."""
    api_token: Optional[str] = Field(None, description="PROXMOX_VE_API_TOKEN")
    username: Optional[str] = Field(None, description="PROXMOX_VE_USERNAME")
    password: Optional[str] = Field(None, description="PROXMOX_VE_PASSWORD")
    ssh_username: Optional[str] = Field(None, description="PROXMOX_VE_SSH_USERNAME")
    ssh_password: Optional[str] = Field(None, description="PROXMOX_VE_SSH_PASSWORD")


class DeploymentOptions(BaseModel):
    deploy_ghosts: Optional[bool] = Field(
        None, deprecated=True,
        description="Deprecated (contract 1.25), ignored: the core has no GHOSTS VM. Enclave hosts run GHOSTS clients (the ghosts-client role)")
    use_custom_image: Optional[bool] = Field(
        None, deprecated=True,
        description="Deprecated (contract 1.12), ignored: every deployment's Alpine guests use the GraySpace image")
    player: Optional[bool] = Field(None, description="Give the deployment a Player view")
    player_connection: Optional[str] = Field(None, description="The Crucible connection; the only one when unset")
    auto_retry: Optional[bool] = Field(None, description="Retry a rollout that failed without being asked: after a minute, then "
                                       "every five, resuming at the stage that failed. Off unless set. Changes any time, without a restart")
    auto_retry_attempts: Optional[int] = Field(None, ge=1, le=5, description="How many automatic retries a failed rollout gets (2 unless set)")


ROUTER_PASSWORD = ("Root password of the core's containers: routers, core DNS and CAs, Prometheus (TF_VAR_router_password). "
                   "Write-only. Set when they are created, so it changes only while nothing is deployed")


def _check_router_password(value: Optional[str], clear: bool = False) -> Optional[str]:
    """Proxmox refuses a container password under 5 characters; control characters would break the
    environment file's lines and the tfvars."""
    if value is None or (clear and value == ""):
        return value
    if len(value) < 5:
        raise ValueError("The router password needs at least 5 characters (Proxmox's minimum)")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("The router password can't have control characters")
    return value


class CreateDeployment(BaseModel):
    id: str = Field(..., pattern=ID_PATTERN, description="The deployment's environment_id: 1-4 lowercase letters and digits, "
                    "starting with a letter. It prefixes every Proxmox resource the deployment creates")
    name: Optional[str] = Field(None, description="Display name; the ID when unset")
    description: str = ""
    placement: Optional[Placement] = Field(None, description="Where it runs; the default connection and its default node when unset")
    proxmox: ProxmoxSettings = Field(default_factory=ProxmoxSettings, deprecated=True,
                                     description="Deprecated: give placement. Refused when set")
    credentials: Optional[ProxmoxCredentials] = Field(None, deprecated=True, description="Deprecated: the connection's. Refused when set")
    options: DeploymentOptions = Field(default_factory=DeploymentOptions)
    router_password: Optional[str] = Field(None, description=ROUTER_PASSWORD)
    default: bool = Field(False, description="Make it the default deployment, which the un-prefixed /api routes reach")

    @field_validator("router_password")
    @classmethod
    def _router_password(cls, value: Optional[str]) -> Optional[str]:
        return _check_router_password(value)


class UpdateDeployment(BaseModel):
    """name and description change any time (owner); default (admins); the rest only while nothing is deployed."""
    name: Optional[str] = None
    description: Optional[str] = None
    default: Optional[bool] = None
    placement: Optional[Placement] = None
    proxmox: Optional[ProxmoxSettings] = Field(None, deprecated=True, description="Deprecated: give placement. Refused when set")
    credentials: Optional[ProxmoxCredentials] = Field(None, deprecated=True, description="Deprecated: the connection's. Refused when set")
    options: Optional[DeploymentOptions] = None
    router_password: Optional[str] = Field(None, description=ROUTER_PASSWORD + ". Members with build access may set it on its "
                                           "own; empty clears it, and the site's TF_VAR_router_password applies")
    owner: Optional[str] = Field(None, description="Admins only (since 1.48): hand the deployment to this builder or admin. The owner "
                                 "before becomes a member, with build access (use for a user), unless they are one already")

    @field_validator("router_password")
    @classmethod
    def _router_password(cls, value: Optional[str]) -> Optional[str]:
        return _check_router_password(value, clear=True)


class WorkerStatus(BaseModel):
    state: Literal["stopped", "starting", "running", "crashed"]
    pid: Optional[int] = None
    started: Optional[str] = None
    restarts: int = 0
    error: Optional[str] = None


class DesktopAccess(BaseModel):
    """May the caller open a deployment's desktop host (GET /api/v1/deployments/{id}/desktops/{hostname}, since 1.36)."""
    deployment: str
    name: str = Field(..., description="The deployment's name")
    hostname: str
    access: Literal["deployment", "player"] = Field(..., description="deployment: the caller may operate the deployment; player: "
                                                    "a member of a Player team that sees the desktop, who may open only the desktop")
    worker: WorkerStatus


class BaseSummary(BaseModel):
    status: str = Field(..., description="The deployed core's status (GET /deployments/{id}/api/v1/core: not_deployed, healthy, "
                        "degraded, or unknown when its health can't be read), or unreachable when the deployment's backend didn't "
                        "answer, so whether anything is deployed can't be told (since 1.34; unknown before)")
    version: Optional[Any] = None
    scope: Optional[str] = Field(None, description="full or tier1, when deployed")
    routers: Optional[int] = Field(None, description="Routers in the deployed core")


class JobBrief(BaseModel):
    id: str
    kind: str
    state: str
    stage: Optional[str] = None
    attempt: Optional[str] = None
    finished: Optional[str] = None
    retry_number: Optional[int] = Field(None, description="An automatic retry: which one")
    retry_limit: Optional[int] = None
    not_before: Optional[str] = Field(None, description="An automatic retry waits until then")


class DraftState(BaseModel):
    saved: bool = Field(..., description="Whether anyone saved a draft (PUT /deployments/{id}/api/v1/draft)")
    changes: Optional[bool] = Field(None, description="Whether deploying the draft would change anything")


class Usage(BaseModel):
    """What a deployment allocates on its node (since 1.48): the guests of its deployed core and of its
    enclave instances, and what they were given. Allocations, not use: Proxmox overcommits cores and
    thin-provisions disks, and says what the node actually uses (a node's `capacity`)."""
    guests: int
    cores: int
    memory_mib: int
    disk_gib: int


class ForceCancel(BaseModel):
    """What POST /api/v1/deployments/{id}/jobs/{job}/force-cancel did (since 1.48)."""
    job: Optional[Dict[str, Any]] = Field(None, description="The job afterwards, as GET /deployments/{id}/api/v1/jobs/{job} gives it; "
                                          "null when the deployment's backend hasn't answered since")
    restarted: bool = Field(..., description="Whether the deployment's backend was restarted: the job was still running after the "
                            "cancel, or the backend didn't take the cancel. Every job running in it stopped with it")


class DeploymentSummary(BaseModel):
    """What the deployments list shows of each: its enclave instances and jobs (GET /deployments/{id}/api/v1/summary)."""
    instances_live: int = 0
    instances_failed: int = 0
    active_job: Optional[JobBrief] = Field(None, description="The job that is queued or running, as it was started: a rollout and not the job of the stage it is at "
                                           "(its `stage` says which: `base`, `create:<id>`), an enclave's job only when started on its own")
    last_base_job: Optional[JobBrief] = Field(None, description="Deprecated (contract 1.26): the same as `last_core_job`", json_schema_extra={"deprecated": True})
    updated: Optional[str] = Field(None, description="When its newest job changed")
    draft: Optional[DraftState] = None
    usage: Optional[Usage] = Field(None, description="What it allocates now (since 1.48); null from a backend that doesn't say")

    @computed_field(description="The newest core job (deploy, configure, destroy)")
    @property
    def last_core_job(self) -> Optional[JobBrief]:
        return self.last_base_job


class Member(BaseModel):
    user: str = Field(..., description="A username")
    access: Literal["build", "use"] = Field(..., description="build: build and deploy (builders only); use: view and act at runtime")


class Members(BaseModel):
    members: List[Member]


class Deployment(BaseModel):
    id: str
    name: str
    description: str = ""
    kind: Literal["managed", "external"] = Field(..., description="managed: a work tree the control plane made; external: an "
                                                  "existing GraySpace tree it adopted, which it never re-syncs or deletes")
    default: bool
    created: str
    url: str = Field(..., description="The deployment's base URL, a path from the server's origin (under its base path when it "
                                      "has one): the Terrain API is at {url}/api/v1")
    placement: Optional[Placement] = Field(None, description="The Proxmox connection and node; null for an adopted tree that matches none")
    proxmox: ProxmoxSettings = Field(..., description="Where it runs, resolved: the connection's host and the node's settings")
    options: DeploymentOptions
    secrets: List[str] = Field(default_factory=list, description="Which write-only settings are set")
    worker: WorkerStatus
    base: Optional[BaseSummary] = Field(None, description="Deprecated (contract 1.26): the same as `core`", json_schema_extra={"deprecated": True})

    @computed_field(description="The deployed core and its health; null when the worker isn't running")
    @property
    def core(self) -> Optional[BaseSummary]:
        return self.base

    summary: Optional[DeploymentSummary] = Field(None, description="Null when the worker isn't running")
    owner: Optional[str] = Field(None, description="The user who created it; null when the service token did, or it predates owners")
    members: List[Member] = Field(default_factory=list)
    my_access: List[str] = Field(default_factory=list, description="What the caller may do here: read, operate, build, "
                                 "members:manage, delete")
    warnings: List[str] = Field(default_factory=list)


class DeploymentDetail(Deployment):
    work_dir: str
    log: List[str] = Field(default_factory=list, description="The worker log's last lines")


def secret_names(credentials: Optional[Dict[str, Any]], router_password: Optional[str]) -> List[str]:
    names = [f"credentials.{k}" for k, v in (credentials or {}).items() if v]
    if router_password:
        names.append("router_password")
    return names


class DeploymentEvent(BaseModel):
    """A message on the /api/v1/deployments/events websocket (after a {"type": "hello"} greeting)."""
    type: Literal["deployment.created", "deployment.updated", "deployment.deleted", "deployment.worker"]
    id: str = Field(..., description="The deployment")
    deployment: Optional[Deployment] = Field(None, description="Its state now; null once deleted")


# ----- Sign-in, users, the audit log and nodes -----

class LoginRequest(BaseModel):
    username: str
    password: str


class SessionInfo(BaseModel):
    id: str
    created: str
    last_used: float = Field(..., description="Unix time")
    expires: float = Field(..., description="Unix time; slides forward while the session is used")
    ip: str = ""
    agent: str = ""
    current: bool = False


class LoginResponse(BaseModel):
    token: str = Field(..., description="Send as Authorization: Bearer <token> (or ?token= on websockets)")
    session: SessionInfo
    must_change_password: bool = Field(..., description="Only /me, /auth/password and /auth/logout work until it is changed")


class OidcSessionRequest(BaseModel):
    code: str = Field(..., description="The one-time code /api/v1/auth/oidc/callback put in the sign-in page's URL fragment")


class OidcLogoutResponse(BaseModel):
    end_session_url: Optional[str] = Field(None, description="Send the browser here to sign out of Keycloak too; null when there's none")


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class Providers(BaseModel):
    providers: List[str] = Field(..., description="Sign-in sources: local, oidc")


class User(BaseModel):
    username: str
    name: str = ""
    email: str = ""
    role: Literal["admin", "builder", "user"]
    source: Literal["local", "oidc"] = "local"
    disabled: bool = False
    must_change_password: bool = False
    created: Optional[str] = None
    last_seen: Optional[str] = None


class DirectoryEntry(BaseModel):
    username: str
    name: str
    role: Literal["admin", "builder", "user"]


class Me(BaseModel):
    user: Optional[User] = Field(None, description="Null for the service token")
    kind: Literal["user", "service"]
    role: str
    permissions: List[str] = Field(..., description="Server-wide; a deployment's are its my_access")
    must_change_password: bool = False
    providers: List[str]


class CreateUser(BaseModel):
    username: str = Field(..., description="1-32 lowercase letters, digits, '.', '_' or '-', starting with a letter")
    name: str = ""
    email: str = ""
    role: Literal["admin", "builder", "user"] = "user"
    deployments: List[str] = Field(default_factory=list, description="Deployments to add the user to, with use access")


class UpdateUser(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    role: Optional[Literal["admin", "builder", "user"]] = None
    disabled: Optional[bool] = Field(None, description="A disabled user can't sign in; their sessions end")


class OneTimePassword(BaseModel):
    user: User
    one_time_password: str = Field(..., description="Shown once. The user must change it at first sign-in")


class AuditEntry(BaseModel):
    at: str
    user: Optional[str] = Field(None, description="Null when the request had no valid token")
    method: str
    path: str
    deployment: Optional[str] = None
    status: int
    detail: str = ""
    ip: str = ""


class Capacity(BaseModel):
    cpus: Optional[int] = None
    cpu_usage: Optional[float] = None
    memory_total: Optional[int] = None
    memory_free: Optional[int] = None
    storage: Optional[str] = None
    storage_total: Optional[int] = None
    storage_free: Optional[int] = None
    filestore: Optional[str] = Field(None, description="The node's file storage, for images and templates (since 1.48)")
    filestore_total: Optional[int] = Field(None, description="Bytes; null when Proxmox wasn't asked or didn't say")
    filestore_free: Optional[int] = None


class LockHolder(BaseModel):
    """Who holds a cluster's lock, as they wrote into the lock file after taking it (since 1.48)."""
    deployment: Optional[str] = Field(None, description="The deployment whose job or task it is")
    job: Optional[str] = Field(None, description="The job (GET /deployments/{deployment}/api/v1/jobs/{job}); null for a task run "
                               "from the command line (task apply, destroy, configure)")
    command: Optional[str] = Field(None, description="What a command line's task runs, e.g. `task apply`")
    pid: Optional[int] = None
    since: Optional[str] = Field(None, description="When it took the lock")


class Node(BaseModel):
    connection: Optional[str] = Field(None, description="The Proxmox connection; null for an adopted tree that matches none")
    connection_name: Optional[str] = None
    host: Optional[str] = Field(None, description="The Proxmox API host (TF_VAR_proxmox_host_addr)")
    node: Optional[str] = Field(None, description="The Proxmox node (TF_VAR_proxmox_node)")
    deployments: List[str]
    capacity: Optional[Capacity] = Field(None, description="From Proxmox, or a running deployment's capabilities; null when neither answers")
    usage: Dict[str, Optional[Usage]] = Field(default_factory=dict, description="What each of `deployments` allocates on the node (since "
                                              "1.48); null for one whose backend didn't answer: unknown, not nothing")
    locked: bool = Field(..., description="Whether a job holds the cluster's lock now (locks/<host>.lock)")
    lock_holder: Optional[str] = Field(None, description="The deployment that holds the lock (`lock.deployment`). Before 1.48, a guess: "
                                       "a deployment on the node with a running job, which could be one waiting for the lock")
    lock: Optional[LockHolder] = Field(None, description="Who holds the lock; null when nobody does, or the holder left no record "
                                       "that can be believed (its process is gone, or it is an older GraySpace's)")


# ----- The enclave library (control/library.py): enclaves published for every deployment -----

VERSION_HASH = r"^sha256:[0-9a-f]{64}$"


class PublishedVersion(BaseModel):
    number: int = Field(..., description="1, 2, …: never used twice for a slug, also after unpublishing")
    version: str = Field(..., description="sha256:<hex> of the spec: the version a deployment gets when it stores the copy under the same slug")
    published_by: str
    published: str
    note: str = ""
    core: str = Field(..., description="The core version it resolved on without errors when it was published, e.g. grayspace/2026.11. "
                      "On another core, validate it there first")
    scope: str = Field(..., description="That core's scope: full or tier1")
    deployment: str = Field(..., description="The deployment it was published from")
    description: str = ""
    sites: int = 0
    hosts: int = 0


class PublishedEnclave(BaseModel):
    slug: str
    publisher: str = Field(..., description="Who published it first. Only they and admins publish new versions of it or unpublish it; "
                           "`service` for the service token, whose enclaves are the admins' alone")
    mine: bool = Field(..., description="Whether that is you (or you are an admin)")
    latest: int = Field(..., description="The newest version's number")
    versions: List[PublishedVersion] = Field(..., description="Newest first")


class PublishedSpec(PublishedVersion):
    slug: str
    spec: SliceSpec


class PublishRequest(BaseModel):
    deployment: str = Field(..., pattern=ID_PATTERN, description="A deployment you can build")
    slug: str = Field(..., pattern=SLUG, description="One of its stored enclaves")
    version: Optional[str] = Field(None, pattern=VERSION_HASH, description="A stored version; the latest when unset")
    publish_as: Optional[str] = Field(None, pattern=SLUG, description="The slug to publish it under, when not its own: a new version of "
                                      "a published enclave from a copy that was renamed, or a name that is free")
    note: str = Field("", max_length=500, description="What this version is, or what changed")


class SensitiveValue(BaseModel):
    path: str = Field(..., description="The variable, e.g. role_vars.ghosts-client.api_url, hosts[2].env.DB_PASSWORD, "
                      "hosts[0].role_vars.mail.users or hosts[1].login.password")
    kind: Literal["secret", "address"] = Field(..., description="secret: its name (or a key inside it) says password, secret, token, key "
                                               "or credential. address: its value has a URL or an IP address")
    value: Optional[str] = Field(None, description="The first address found; a secret's value is never returned")
    count: int = Field(1, description="How many values inside the variable look so")


class PublishResult(BaseModel):
    slug: str = Field(..., description="The slug in the library")
    number: int = Field(..., description="The version it became, or with dry_run would become")
    version: str = Field(..., description="sha256:<hex> of the published spec")
    core: str = Field(..., description="The deployment's core it was checked against (its draft's)")
    scope: str
    valid: bool = Field(..., description="No errors on that core. Publishing needs it")
    findings: List[Finding]
    sensitive: List[SensitiveValue] = Field(..., description="Variables that look like secrets or site addresses. Everyone who signs in "
                                            "can read a published spec: a warning, nothing is refused for it")
    published: Optional[PublishedVersion] = Field(None, description="Null for a dry run")


class UseRequest(BaseModel):
    deployment: str = Field(..., pattern=ID_PATTERN, description="A deployment you can build")
    store_as: Optional[str] = Field(None, pattern=SLUG, description="The slug to store the copy under, when the deployment uses the "
                                    "published one for something else. A renamed copy is another spec, so its version (hash) differs")


class UseResult(BaseModel):
    deployment: str
    slug: str = Field(..., description="The slug the copy is stored under in the deployment")
    version: str = Field(..., description="The stored version, for the draft to pin")
    created: bool = Field(..., description="False when the deployment had this content under that slug already")
    library: LibraryRef
    findings: List[Finding] = Field(..., description="The copy's findings against the deployment's deployed core")
