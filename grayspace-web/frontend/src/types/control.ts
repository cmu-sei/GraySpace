/**
 * The control plane's resources: sign-in, users, deployments, the audit log and nodes
 * (openapi/grayspace-v1.json, docs/deployments.md).
 */
import { EnclaveSpec } from './build';
import { Finding, LibraryRef } from './slices';

export type Role = 'admin' | 'builder' | 'user';

export interface User {
  username: string;
  name: string;
  email: string;
  role: Role;
  source: 'local' | 'oidc';
  disabled: boolean;
  must_change_password: boolean;
  created?: string | null;
  last_seen?: string | null;
}

export interface Me {
  user: User | null;
  kind: 'user' | 'service';
  role: Role;
  permissions: string[];
  must_change_password: boolean;
  providers: string[];
}

export interface SessionInfo {
  id: string;
  created: string;
  last_used: number;
  expires: number;
  ip: string;
  agent: string;
  current: boolean;
}

/** An app in the header's app switcher (GET /api/apps); without a url it isn't shown. */
export interface SwitcherApp {
  id: string;
  name: string;
  url?: string;
}

export interface LoginResponse {
  token: string;
  session: SessionInfo;
  must_change_password: boolean;
}

/** POST /api/v1/auth/oidc/logout: where to send the browser to sign out of Keycloak too. */
export interface OidcLogoutResponse {
  end_session_url: string | null;
}

export interface WorkerStatus {
  state: 'stopped' | 'starting' | 'running' | 'crashed';
  pid?: number | null;
  started?: string | null;
  restarts: number;
  error?: string | null;
}

export interface BaseSummary {
  status: string;
  version?: { name: string | null; csv_sha256: string; scope: string } | null;
  scope?: string | null;
  routers?: number | null;
}

export interface JobBrief {
  id: string;
  kind: string;
  state: string;
  stage?: string | null;
  attempt?: string | null;
  finished?: string | null;
  /** An automatic retry: which one, of how many, and when it starts */
  retry_number?: number | null;
  retry_limit?: number | null;
  not_before?: string | null;
}

export interface DeploymentSummary {
  instances_live: number;
  instances_failed: number;
  active_job?: JobBrief | null;
  last_core_job?: JobBrief | null;
  updated?: string | null;
  draft?: { saved: boolean; changes: boolean | null } | null;
  /** What it allocates now (1.48); null from a backend that doesn't say */
  usage?: Usage | null;
}

/** What a deployment's guests were given on its node: allocations, not what they use (contract 1.48). */
export interface Usage {
  guests: number;
  cores: number;
  memory_mib: number;
  disk_gib: number;
}

export interface Member {
  user: string;
  access: 'build' | 'use';
}

export interface ProxmoxSettings {
  host_addr?: string | null;
  node?: string | null;
  blockstore?: string | null;
  filestore?: string | null;
  mgmt_bridge?: string | null;
  vm_bridge?: string | null;
}

/** Platform connections (Admin > Platform, GET /api/v1/platform): defined once, chosen by deployments. */
export interface ProxmoxNode {
  name: string;
  blockstore?: string | null;
  filestore?: string | null;
  mgmt_bridge?: string | null;
  vm_bridge?: string | null;
}

export interface ProxmoxConnection {
  id: string;
  name: string;
  host: string;
  port: number;
  verify_ssl: boolean;
  auth: 'token' | 'password';
  username?: string | null;
  ssh_username?: string | null;
  nodes: ProxmoxNode[];
  default_node: string;
  /** Terraform's -parallelism for applies and destroys (concurrent creates); unset: the server's default (10) */
  apply_parallelism?: number | null;
  /** Terraform's -parallelism for plans; unset: the server's default (30) */
  plan_parallelism?: number | null;
  /** The proxy its deployments' guests install packages through: site, the site file's (TF_VAR_proxy); none; custom, proxy and no_proxy */
  proxy_mode?: 'site' | 'none' | 'custom';
  proxy?: string | null;
  no_proxy?: string | null;
  /** The Proxmox firewall on every guest's management NIC (contract 1.28): off, audit (logs what enforce would drop) or enforce, the default for a new connection (1.29) */
  management_firewall?: 'off' | 'audit' | 'enforce';
  /** Where GraySpace reaches the guests from, as they see it (a NAT's address when there is one); required unless off */
  management_sources?: string[];
  /** What guests may reach on management while GraySpace configures them: address[/prefix][:port][/udp], e.g. the proxy and the management resolver */
  management_allow?: string[];
  /** Where ghosts-client hosts may report (the GHOSTS API), as address[/prefix][:port]: an enclave's GHOSTS API gets a rule only when it is one of these (1.29) */
  ghosts_api?: string[];
  /** The SOCKS5 proxy (socks5://host:port) GraySpace reaches the guests on management through; unset: directly (1.35) */
  management_proxy?: string | null;
  secrets: string[];
  deployments: string[];
}

/** What a form sends: secrets are write-only (empty clears one; left out keeps it). */
export type ProxmoxConnectionWrite = Partial<Omit<ProxmoxConnection, 'secrets' | 'deployments'>> & {
  api_token?: string; password?: string; ssh_password?: string;
};

export interface CrucibleConnection {
  id: string;
  name: string;
  auth_url: string;
  token_url: string;
  client_id: string;
  client_scopes: string[];
  username: string;
  vm_api_url: string;
  player_api_url: string;
  caster_api_url: string;
  service_user_id: string;
  /** Player's UI, when it isn't the Player API URL without /api */
  player_url?: string;
  secrets: string[];
  deployments: string[];
}

export type CrucibleConnectionWrite = Partial<Omit<CrucibleConnection, 'secrets' | 'deployments'>> & { password?: string };

export interface Platform {
  proxmox: ProxmoxConnection[];
  crucible: CrucibleConnection[];
  default_proxmox: string | null;
  imported_from?: string | null;
}

export interface ConnectionTest {
  ok: boolean;
  checks: { name: string; status: 'ok' | 'warning' | 'error'; message: string }[];
}

export interface Discovery {
  version?: string | null;
  nodes: { name: string; status?: string | null; storages: { storage: string; type?: string; content?: string }[]; bridges: string[] }[];
  vnets: string[];
}

export interface Placement {
  connection: string;
  node?: string | null;
}

export interface DeploymentOptions {
  /** @deprecated Ignored since contract 1.25: the base has no GHOSTS VM */
  deploy_ghosts?: boolean | null;
  /** @deprecated Ignored since contract 1.12: every Alpine guest uses the GraySpace image */
  use_custom_image?: boolean | null;
  /** A Crucible Player view */
  player?: boolean | null;
  player_connection?: string | null;
  /** Retry a failed rollout without being asked (contract 1.44); changes any time */
  auto_retry?: boolean | null;
  /** How many automatic retries (2 unless set, at most 5) */
  auto_retry_attempts?: number | null;
}

/** GET /api/v1/deployments/{id}/desktops/{hostname}: deployment, one who may operate it; player, a Player team's member who may open only the desktop. */
export interface DesktopAccess {
  deployment: string;
  name: string;
  hostname: string;
  access: 'deployment' | 'player';
  worker: WorkerStatus;
}

export interface Deployment {
  id: string;
  name: string;
  description: string;
  kind: 'managed' | 'external';
  default: boolean;
  created: string;
  url: string;
  /** The Proxmox connection and node; null for an adopted tree that matches no connection */
  placement?: Placement | null;
  /** Where it runs, resolved from the placement */
  proxmox: ProxmoxSettings;
  options: DeploymentOptions;
  secrets: string[];
  worker: WorkerStatus;
  core?: BaseSummary | null;
  summary?: DeploymentSummary | null;
  owner?: string | null;
  members: Member[];
  my_access: string[];
  warnings: string[];
}

export interface CreateDeployment {
  id: string;
  name?: string;
  description?: string;
  placement?: Placement;
  options?: DeploymentOptions;
  router_password?: string;
}

export interface DeploymentEvent {
  type: 'hello' | 'pong' | 'deployment.created' | 'deployment.updated' | 'deployment.deleted' | 'deployment.worker';
  id?: string;
  deployment?: Deployment | null;
}

/** What the switcher and the home page say about a deployment. */
export type DeploymentState = 'none' | 'draft' | 'deploying' | 'destroying' | 'configuring' | 'adding' | 'removing' | 'live' | 'degraded' | 'failed' | 'down' | 'unreachable';

export interface DirectoryEntry {
  username: string;
  name: string;
  role: Role;
}

export interface OneTimePassword {
  user: User;
  one_time_password: string;
}

export interface CreateUser {
  username: string;
  name?: string;
  email?: string;
  role: Role;
  deployments?: string[];
}

export interface AuditEntry {
  at: string;
  user: string | null;
  method: string;
  path: string;
  deployment: string | null;
  status: number;
  detail?: string;
  ip?: string;
}

/** The enclave library (GET /api/v1/library/enclaves, contract 1.47): enclaves published for every deployment. */
export interface PublishedVersion {
  number: number;
  /** sha256:<hex> of the spec */
  version: string;
  published_by: string;
  published: string;
  note: string;
  /** The core version it was valid on when published, and its scope */
  core: string;
  scope: string;
  deployment: string;
  description: string;
  sites: number;
  hosts: number;
}

export interface PublishedEnclave {
  slug: string;
  publisher: string;
  /** You may publish new versions of it and unpublish it: its publisher, or an admin */
  mine: boolean;
  latest: number;
  /** Newest first */
  versions: PublishedVersion[];
}

export interface PublishedSpec extends PublishedVersion {
  slug: string;
  spec: EnclaveSpec;
}

export interface SensitiveValue {
  path: string;
  kind: 'secret' | 'address';
  /** The first address found; never a secret's value */
  value?: string | null;
  count: number;
}

export interface PublishRequest {
  deployment: string;
  slug: string;
  version?: string | null;
  publish_as?: string | null;
  note?: string;
}

export interface PublishResult {
  slug: string;
  number: number;
  version: string;
  core: string;
  scope: string;
  valid: boolean;
  findings: Finding[];
  sensitive: SensitiveValue[];
  /** Null for a dry run */
  published?: PublishedVersion | null;
}

export interface UseResult {
  deployment: string;
  slug: string;
  version: string;
  created: boolean;
  library: LibraryRef;
  findings: Finding[];
}

export interface NodeInfo {
  connection?: string | null;
  connection_name?: string | null;
  host: string | null;
  node: string | null;
  deployments: string[];
  capacity: {
    cpus: number | null; cpu_usage: number | null; memory_total: number | null; memory_free: number | null;
    storage?: string | null; storage_total?: number | null; storage_free?: number | null;
    /** The file storage, for images and templates (1.48) */
    filestore?: string | null; filestore_total?: number | null; filestore_free?: number | null;
  } | null;
  /** What each of its deployments allocates there (1.48); null for one whose backend didn't answer: unknown, not nothing */
  usage?: Record<string, Usage | null>;
  locked: boolean;
  /** The deployment that holds the lock, by the holder's own record (1.48; a guess before) */
  lock_holder: string | null;
  /** Who holds the lock; null when nobody does, or the holder left no record that can be believed */
  lock?: LockHolder | null;
}

/** What a cluster lock's holder wrote into the lock file: an API job, or a task from the command line (job null). */
export interface LockHolder {
  deployment: string | null;
  job: string | null;
  command?: string | null;
  pid?: number | null;
  since?: string | null;
}

/** POST /api/v1/deployments/{id}/jobs/{job}/force-cancel: the job afterwards, and whether its backend was restarted to stop it. */
export interface ForceCancel {
  job: { id: string; state: string } | null;
  restarted: boolean;
}

export interface UpdateDeployment {
  name?: string;
  description?: string;
  default?: boolean;
  placement?: Placement;
  options?: DeploymentOptions;
  /** Write-only; empty clears it. Build access may send it alone, while nothing is deployed. */
  router_password?: string;
  /** Admins: hand it to this builder or admin; the owner before stays as a member (1.48) */
  owner?: string;
}
