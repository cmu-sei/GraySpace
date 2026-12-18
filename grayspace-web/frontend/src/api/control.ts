/**
 * The control plane's API, at the server's root: sign-in, who you are, deployments, users
 * (docs/deployments.md). A deployment's own API is services/api.ts, under /deployments/{id}.
 */
import { API_BASE_URL, APIError, deploymentPath, websocketOrigin } from '../services/api';
import { CatalogImage, CatalogRole } from '../types/slices';
import { authHeaders, reportUnauthorized, withToken } from '../services/auth';
import {
  AuditEntry, ConnectionTest, CreateDeployment, CreateUser, CrucibleConnectionWrite, Deployment, DesktopAccess, DirectoryEntry, Discovery, ForceCancel, LoginResponse, Me,
  Member, NodeInfo, OidcLogoutResponse, OneTimePassword, Platform, ProxmoxConnectionWrite, PublishedEnclave, PublishedSpec, PublishRequest,
  PublishResult, SwitcherApp, SessionInfo, UpdateDeployment, UseResult, User,
} from '../types/control';

const message = (detail: unknown, fallback: string): string => {
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'message' in detail) return String((detail as { message: unknown }).message);
  if (Array.isArray(detail)) return detail.map((d) => (d && typeof d === 'object' && 'msg' in d ? d.msg : String(d))).join('; ');
  return fallback;
};

async function call<T>(path: string, options: RequestInit = {}, quiet401 = false): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...authHeaders(), ...options.headers },
  });
  if (!response.ok) {
    if (response.status === 401 && !quiet401) reportUnauthorized();
    let detail: unknown = response.statusText;
    try {
      detail = (await response.json()).detail;
    } catch {
      // not JSON
    }
    throw new APIError(response.status, message(detail, `${response.status} ${response.statusText}`), detail);
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

const json = (body: unknown): RequestInit => ({ body: JSON.stringify(body) });

export const control = {
  providers: () => call<{ providers: string[] }>('/api/v1/auth/providers'),
  // The header's app switcher; a failure leaves it empty rather than signing out
  apps: () => call<SwitcherApp[]>('/api/apps', {}, true),
  // A wrong password is a 401 too; the sign-in page shows it rather than starting over
  login: (username: string, password: string) =>
    call<LoginResponse>('/api/v1/auth/login', { method: 'POST', ...json({ username, password }) }, true),
  logout: () => call<void>('/api/v1/auth/logout', { method: 'POST' }, true),
  // Keycloak (docs/deployments.md, Sign-in): the browser goes to oidcLoginUrl, Keycloak returns it to
  // /signin/sso with a one-time code, and oidcSession trades the code for a session. The API must be
  // on this page's origin (the dev server's proxy, or nginx), since the flow's cookies are the API's.
  oidcLoginUrl: (returnTo: string) => `${API_BASE_URL}/api/v1/auth/oidc/login?${new URLSearchParams({ return_to: returnTo })}`,
  oidcSession: (code: string) => call<LoginResponse>('/api/v1/auth/oidc/session', { method: 'POST', ...json({ code }) }, true),
  oidcLogout: () => call<OidcLogoutResponse>('/api/v1/auth/oidc/logout', { method: 'POST' }, true),
  me: () => call<Me>('/api/v1/me', {}, true),
  changePassword: (current_password: string, new_password: string) =>
    call<void>('/api/v1/auth/password', { method: 'POST', ...json({ current_password, new_password }) }),
  sessions: () => call<SessionInfo[]>('/api/v1/auth/sessions'),
  endSession: (id: string) => call<void>(`/api/v1/auth/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  deployments: () => call<Deployment[]>('/api/v1/deployments'),
  deployment: (id: string) => call<Deployment>(`/api/v1/deployments/${encodeURIComponent(id)}`),
  // Whether you may open a deployment's desktop: as one who operates it, or as a Player team's member (contract 1.36)
  desktop: (id: string, hostname: string) =>
    call<DesktopAccess>(`/api/v1/deployments/${encodeURIComponent(id)}/desktops/${encodeURIComponent(hostname)}`),
  createDeployment: (body: CreateDeployment) => call<Deployment>('/api/v1/deployments', { method: 'POST', ...json(body) }),
  setMembers: (id: string, members: Member[]) =>
    call<Deployment>(`/api/v1/deployments/${encodeURIComponent(id)}/members`, { method: 'PUT', ...json({ members }) }),
  deploymentEvents: () => new WebSocket(withToken(`${websocketOrigin()}/api/v1/deployments/events`)),

  updateDeployment: (id: string, body: UpdateDeployment) =>
    call<Deployment>(`/api/v1/deployments/${encodeURIComponent(id)}`, { method: 'PATCH', ...json(body) }),
  // force (admins): though its backend doesn't answer, when its Terraform state files hold no resources
  deleteDeployment: (id: string, force = false) =>
    call<void>(`/api/v1/deployments/${encodeURIComponent(id)}${force ? '?force=true' : ''}`, { method: 'DELETE' }),
  // Admins: cancel a job, restarting the deployment's backend if the job doesn't stop
  forceCancelJob: (id: string, job: string) =>
    call<ForceCancel>(`/api/v1/deployments/${encodeURIComponent(id)}/jobs/${encodeURIComponent(job)}/force-cancel`, { method: 'POST' }),
  // A deployment's enclave instances and then its core, from the admin area: the jobs, the core's last
  destroyResources: (id: string) => call<{ id: string }[]>(`${deploymentPath(id)}/api/v1/core?destroy_instances=true`, { method: 'DELETE' }),
  restartDeployment: (id: string) => call<Deployment>(`/api/v1/deployments/${encodeURIComponent(id)}/restart`, { method: 'POST' }),
  directory: () => call<DirectoryEntry[]>('/api/v1/directory'),

  users: () => call<User[]>('/api/v1/users'),
  createUser: (body: CreateUser) => call<OneTimePassword>('/api/v1/users', { method: 'POST', ...json(body) }),
  updateUser: (username: string, body: Partial<Pick<User, 'name' | 'email' | 'role' | 'disabled'>>) =>
    call<User>(`/api/v1/users/${encodeURIComponent(username)}`, { method: 'PATCH', ...json(body) }),
  deleteUser: (username: string) => call<void>(`/api/v1/users/${encodeURIComponent(username)}`, { method: 'DELETE' }),
  resetPassword: (username: string) => call<OneTimePassword>(`/api/v1/users/${encodeURIComponent(username)}/reset-password`, { method: 'POST' }),
  audit: (filter: { deployment?: string; user?: string; limit?: number } = {}) => {
    const params = new URLSearchParams(Object.entries(filter).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)]));
    return call<AuditEntry[]>(`/api/v1/audit${params.toString() ? `?${params}` : ''}`);
  },
  nodes: () => call<NodeInfo[]>('/api/v1/nodes'),

  // Platform connections (Admin > Platform); builders read them for the new-deployment form
  platform: () => call<Platform>('/api/v1/platform'),
  setDefaultProxmox: (id: string | null) => call<Platform>('/api/v1/platform/defaults', { method: 'PUT', ...json({ default_proxmox: id }) }),
  createProxmox: (body: ProxmoxConnectionWrite & { id: string }) => call<Platform>('/api/v1/platform/proxmox', { method: 'POST', ...json(body) }),
  updateProxmox: (id: string, body: ProxmoxConnectionWrite) =>
    call<{ restart_pending: string[] }>(`/api/v1/platform/proxmox/${encodeURIComponent(id)}`, { method: 'PATCH', ...json(body) }),
  deleteProxmox: (id: string) => call<void>(`/api/v1/platform/proxmox/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  testProxmox: (id: string) => call<ConnectionTest>(`/api/v1/platform/proxmox/${encodeURIComponent(id)}/test`, { method: 'POST' }),
  discoverProxmox: (id: string) => call<Discovery>(`/api/v1/platform/proxmox/${encodeURIComponent(id)}/discover`),
  createCrucible: (body: CrucibleConnectionWrite & { id: string }) => call<Platform>('/api/v1/platform/crucible', { method: 'POST', ...json(body) }),
  updateCrucible: (id: string, body: CrucibleConnectionWrite) =>
    call<{ restart_pending: string[] }>(`/api/v1/platform/crucible/${encodeURIComponent(id)}`, { method: 'PATCH', ...json(body) }),
  deleteCrucible: (id: string) => call<void>(`/api/v1/platform/crucible/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  testCrucible: (id: string) => call<ConnectionTest>(`/api/v1/platform/crucible/${encodeURIComponent(id)}/test`, { method: 'POST' }),

  // The enclave library: enclaves published for every deployment (contract 1.47)
  library: () => call<PublishedEnclave[]>('/api/v1/library/enclaves'),
  publishedSpec: (slug: string, number: number) => call<PublishedSpec>(`/api/v1/library/enclaves/${encodeURIComponent(slug)}/versions/${number}`),
  // dryRun: what publishing would do, with the findings and what looks like a secret or a site address
  publishEnclave: (body: PublishRequest, dryRun = false) =>
    call<PublishResult>(`/api/v1/library/enclaves${dryRun ? '?dry_run=true' : ''}`, { method: 'POST', ...json(body) }),
  // A copy in the deployment's own store, under storeAs when it has the slug for something else
  copyPublished: (slug: string, number: number, deployment: string, storeAs?: string) =>
    call<UseResult>(`/api/v1/library/enclaves/${encodeURIComponent(slug)}/versions/${number}/use`,
      { method: 'POST', ...json({ deployment, ...(storeAs ? { store_as: storeAs } : {}) }) }),
  unpublish: (slug: string, number?: number) =>
    call<void>(`/api/v1/library/enclaves/${encodeURIComponent(slug)}${number === undefined ? '' : `/versions/${number}`}`, { method: 'DELETE' }),

  // A deployment's catalog, from the admin area (outside the deployment's own views)
  images: (id: string) => call<CatalogImage[]>(`${deploymentPath(id)}/api/v1/images`),
  roles: (id: string) => call<CatalogRole[]>(`${deploymentPath(id)}/api/v1/roles`),
  deleteImage: (id: string, name: string) => call<void>(`${deploymentPath(id)}/api/v1/images/${encodeURIComponent(name)}`, { method: 'DELETE' }),
};
