import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { AuthProvider } from '../../auth/AuthProvider';
import { setToken } from '../../services/auth';
import { DeploymentsProvider } from '../../shell/DeploymentsProvider';
import { Header } from '../../shell/Header';
import { ROUTER_FUTURE } from '../../shell/router';
import { deployment, fakeServer, me, PLATFORM, SilentWebSocket } from '../../testing';
import { DeploymentSettings } from '../settings/DeploymentSettings';
import { AdminPage } from './AdminPage';

// Made per run, so it reads as what it is: no real password
const ONE_TIME = Math.random().toString(36).slice(2, 10);

const USERS = [
  { username: 'admin', name: 'admin', email: '', role: 'admin', source: 'local', disabled: false, must_change_password: false, last_seen: null },
  { username: 'uma', name: 'Uma', email: 'uma@x', role: 'user', source: 'local', disabled: false, must_change_password: false, last_seen: null },
];

const SAM = { ...USERS[1], username: 'sam' };
const CREATED = { user: SAM, one_time_password: ONE_TIME };

beforeEach(() => {
  (global as unknown as { WebSocket: unknown }).WebSocket = SilentWebSocket;
  setToken('gss_t');
});

const app = (path: string, who: ReturnType<typeof me>, deployments = [deployment('ex1', { owner: 'blake' })], extra: (u: string, i?: RequestInit) => { status?: number; body?: unknown } | undefined = () => undefined) => {
  const calls = fakeServer((url, init) => {
    const answer = extra(url, init);
    if (answer) return answer;
    if (url.endsWith('/api/v1/me')) return { body: who };
    if (url.endsWith('/api/v1/deployments')) return { body: deployments };
    if (url.endsWith('/api/v1/users') && init?.method === 'POST') return { status: 201, body: CREATED };
    if (url.endsWith('/api/v1/users')) return { body: USERS };
    if (url.endsWith('/api/v1/directory')) return { body: [{ username: 'blake', name: 'Blake', role: 'builder' }, { username: 'uma', name: 'Uma', role: 'user' }, { username: 'cara', name: 'Cara', role: 'builder' }] };
    if (url.endsWith('/api/v1/platform')) return { body: PLATFORM };
    if (url.endsWith('/api/v1/platform/proxmox') && init?.method === 'POST') return { status: 201, body: PLATFORM };
    if (url.endsWith('/api/v1/platform/proxmox/site/test')) return { body: { ok: false, checks: [{ name: 'api', status: 'ok', message: 'Proxmox VE 8.2 accepts the credentials' }, { name: 'node pve2', status: 'error', message: 'No node pve2' }] } };
    if (url.includes('/api/v1/nodes')) return { body: [{ connection: 'site', connection_name: 'Site', host: 'pve1.example', node: 'pve1', deployments: ['ex1'], capacity: { cpus: 64, cpu_usage: 0.5, memory_total: 100, memory_free: 10 }, locked: true, lock_holder: 'ex1', lock: { deployment: 'ex1', job: 'j9', pid: 41, since: '2026-12-18T10:00:00+00:00' } }] };
    if (url.includes('/api/v1/audit')) return { body: [{ at: new Date().toISOString(), user: 'blake', method: 'POST', path: '/deployments/ex1/api/v1/deploy', deployment: 'ex1', status: 202 }] };
    return undefined;
  });
  render(
    <MemoryRouter future={ROUTER_FUTURE} initialEntries={[path]}>
      <AuthProvider><DeploymentsProvider>
        <Header />
        <Routes>
          <Route path="/admin/:tab" element={<AdminPage />} />
          <Route path="/d/:dep/settings" element={<DeploymentSettings deployment={deployments[0]} />} />
          <Route path="*" element={<div>elsewhere</div>} />
        </Routes>
      </DeploymentsProvider></AuthProvider>
    </MemoryRouter>,
  );
  return calls;
};

describe('the admin area', () => {
  it('is in the user menu for admins only', async () => {
    app('/', me('admin'));
    fireEvent.click(await screen.findByTitle('admin'));
    for (const name of ['Platform', 'Deployments', 'Users & roles', 'API keys', 'Images & roles', 'Enclave library', 'Audit log']) expect(screen.getByRole('link', { name })).toBeInTheDocument();
  });

  it("isn't for builders", async () => {
    app('/admin/users', me('builder', 'blake'));
    fireEvent.click(await screen.findByTitle('blake'));
    expect(screen.queryByRole('link', { name: 'Users & roles' })).not.toBeInTheDocument();
    expect(screen.getByText('The admin area is for admins.')).toBeInTheDocument();
  });

  it('makes a local user and shows the one-time password once', async () => {
    const calls = app('/admin/users', me('admin'));
    expect(await screen.findByText('Uma')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '＋ Local user' }));
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'Sam' } });
    fireEvent.click(screen.getByRole('checkbox'));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Create user' })); });
    expect(await screen.findByTestId('one-time-password')).toHaveTextContent(ONE_TIME);
    const post = calls.find((c) => c.url.endsWith('/api/v1/users') && c.init?.method === 'POST')!;
    expect(JSON.parse(String(post.init?.body))).toEqual({ username: 'sam', name: '', email: '', role: 'user', deployments: ['ex1'] });
  });

  it('finds users by name, username or email', async () => {
    app('/admin/users', me('admin'));
    expect(await screen.findByText('Uma')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search users'), { target: { value: 'UMA@' } });
    expect(screen.queryByLabelText('admin role')).not.toBeInTheDocument();
    expect(screen.getByLabelText('uma role')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search users'), { target: { value: 'nobody' } });
    expect(screen.getByText('No users match.')).toBeInTheDocument();
  });

  it("can't demote or disable yourself", async () => {
    app('/admin/users', me('admin'));
    expect(await screen.findByLabelText('admin role')).toBeDisabled();
    expect(screen.getByLabelText('uma role')).toBeEnabled();
  });

  it("colors a node by how full it is, opens its capacity and lock, and shows the audit log", async () => {
    app('/admin/platform', me('admin'));
    await waitFor(() => expect(screen.getByRole('button', { name: 'pve1 ★' })).toHaveClass('warn'));
    expect(screen.getByRole('button', { name: 'pve1 ★' }).title).toContain('Memory 90% used');
    fireEvent.click(screen.getByRole('button', { name: 'pve1 ★' }));
    expect(screen.getByText(/held by ex1's/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'job j9' })).toHaveAttribute('href', '/d/ex1/jobs/j9');
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    fireEvent.click(screen.getByRole('link', { name: 'Audit log' }));
    expect(await screen.findByText('POST /deployments/ex1/api/v1/deploy')).toBeInTheDocument();
  });
});

describe('the enclave library', () => {
  const version = (number: number, by: string, note = '') => ({ number, version: `sha256:${number}`, published_by: by, published: '2026-12-01T10:00:00+00:00', note,
    core: 'grayspace/2026.11', scope: 'full', deployment: 'ex1', description: 'A hospital', sites: 2, hosts: 12 });
  const serveLibrary = () => {
    let published = [{ slug: 'city-hospital', publisher: 'blake', mine: true, latest: 2, versions: [version(2, 'cara', 'With the lab network'), version(1, 'blake')] }];
    return (url: string, init?: RequestInit) => {
      if (url.endsWith('/api/v1/library/enclaves')) return { body: published };
      if (init?.method !== 'DELETE' || !url.includes('/api/v1/library/enclaves/city-hospital')) return undefined;
      published = url.endsWith('/versions/2') ? [{ ...published[0], latest: 1, versions: [version(1, 'blake')] }] : [];
      return { status: 204 };
    };
  };

  it('lists who published what, when and from where, and unpublishes a version or an enclave', async () => {
    const calls = app('/admin/library', me('admin'), undefined, serveLibrary());
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(true);
    const row = (await screen.findByText('With the lab network')).closest('tr')!;
    expect(row).toHaveTextContent(/v2 2 sites · 12 hosts.*cara.*ex1.*grayspace\/2026.11.*With the lab network/);
    expect(screen.getByText('city-hospital').closest('tr')!).toHaveTextContent('2 published');
    expect(screen.getByText(/Unpublishing leaves the copies deployments have made/)).toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Unpublish city-hospital version 2' })); });
    expect(confirm).toHaveBeenCalledWith('Unpublish version 2 of city-hospital? Deployments that copied it keep their copies.');
    expect(calls.some((c) => c.init?.method === 'DELETE' && c.url.endsWith('/api/v1/library/enclaves/city-hospital/versions/2'))).toBe(true);
    await waitFor(() => expect(screen.queryByText('With the lab network')).not.toBeInTheDocument());
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Unpublish city-hospital' })); });
    expect(calls.some((c) => c.init?.method === 'DELETE' && c.url.endsWith('/api/v1/library/enclaves/city-hospital'))).toBe(true);
    expect(await screen.findByText(/Nothing is published yet/)).toBeInTheDocument();
    confirm.mockRestore();
  });

  it('unpublishes nothing without a yes, and says when the server refuses', async () => {
    const library = serveLibrary();
    const calls = app('/admin/library', me('admin'), undefined, (url, init) => (init?.method === 'DELETE' ? { status: 403, body: { detail: 'Only its publisher and admins unpublish it' } } : library(url, init)));
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(false);
    fireEvent.click(await screen.findByRole('button', { name: 'Unpublish city-hospital' }));
    expect(calls.some((c) => c.init?.method === 'DELETE')).toBe(false);
    confirm.mockReturnValue(true);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Unpublish city-hospital' })); });
    expect(await screen.findByText('Only its publisher and admins unpublish it')).toBeInTheDocument();
    expect(screen.getByText('city-hospital')).toBeInTheDocument();
    confirm.mockRestore();
  });
});

describe('every deployment', () => {
  const EX1 = deployment('ex1', { name: 'Exercise', owner: 'blake', members: [{ user: 'uma', access: 'use' }], placement: { connection: 'site', node: 'pve1' },
    proxmox: { node: 'pve1' }, core: { status: 'healthy' },
    summary: { instances_live: 2, instances_failed: 1, active_job: { id: 'j9', kind: 'rollout', state: 'running', stage: 'create:mb' }, draft: { saved: true, changes: true } } });
  const LAB = deployment('lab', { name: 'Lab', owner: 'cara', placement: { connection: 'site', node: 'pve2' }, proxmox: { node: 'pve2' },
    worker: { state: 'crashed', restarts: 3 }, core: null, summary: null });
  const row = (id: string) => screen.getByRole('link', { name: `${id} members` }).closest('tr')!;

  it('lists them all with their owner, where they run, their state and their job', async () => {
    app('/admin/deployments', me('admin'), [LAB, EX1]);
    expect(await screen.findByRole('link', { name: 'Exercise' })).toHaveAttribute('href', '/d/ex1');
    expect(row('ex1')).toHaveTextContent('blake');
    expect(row('ex1')).toHaveTextContent('site · pve1');
    expect(row('ex1')).toHaveTextContent('Deploying');
    expect(row('ex1')).toHaveTextContent('2 live · 1 failed');
    expect(screen.getByRole('link', { name: 'Deploy: create mb' })).toHaveAttribute('href', '/d/ex1/jobs/j9');
    expect(row('lab')).toHaveTextContent('Worker down');
    expect(row('lab')).toHaveTextContent('unknown');
    // By ID at first; a header sorts
    expect(screen.getAllByRole('link', { name: /members$/ }).map((a) => a.getAttribute('aria-label'))).toEqual(['ex1 members', 'lab members']);
    fireEvent.click(screen.getByRole('button', { name: 'Owner' }));
    fireEvent.click(screen.getByRole('button', { name: 'Owner ▴' }));
    expect(screen.getAllByRole('link', { name: /members$/ }).map((a) => a.getAttribute('aria-label'))).toEqual(['lab members', 'ex1 members']);
    fireEvent.change(screen.getByLabelText('Search deployments'), { target: { value: 'pve2' } });
    expect(screen.queryByRole('link', { name: 'Exercise' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Lab' })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search deployments'), { target: { value: 'nothing' } });
    expect(screen.getByText('No deployments match.')).toBeInTheDocument();
  });

  it('says what each allocates, and unknown for one whose backend is down', async () => {
    app('/admin/deployments', me('admin'), [LAB, { ...EX1, summary: { ...EX1.summary!, usage: { guests: 159, cores: 183, memory_mib: 51968, disk_gib: 1276 } } }]);
    await screen.findByRole('link', { name: 'Exercise' });
    expect(row('ex1')).toHaveTextContent('159 guests · 183 cores · 50.8 GiB memory · 1.2 TiB disk');
    expect(row('lab').querySelectorAll('td')[6]).toHaveTextContent('unknown');
  });

  it("says who holds a cluster's lock", async () => {
    app('/admin/deployments', me('admin'), [EX1]);
    expect(await screen.findByRole('link', { name: 'job j9' })).toHaveAttribute('href', '/d/ex1/jobs/j9');
    expect(screen.getByText(/held by ex1's/)).toBeInTheDocument();
  });

  it("isn't for builders", async () => {
    app('/admin/deployments', me('builder', 'blake'), [EX1]);
    expect(await screen.findByText('The admin area is for admins.')).toBeInTheDocument();
  });

  it('hands one to another builder', async () => {
    const calls = app('/admin/deployments', me('admin'), [EX1], (url, init) =>
      (url.endsWith('/api/v1/deployments/ex1') && init?.method === 'PATCH' ? { body: { ...EX1, owner: 'cara' } } : undefined));
    fireEvent.click(await screen.findByRole('button', { name: "Change ex1's owner" }));
    expect(screen.getByRole('dialog')).toHaveTextContent('blake stays as a member with build access');
    expect(screen.getByRole('button', { name: 'Change the owner' })).toBeDisabled();
    // Users don't own deployments, and blake owns it already
    await waitFor(() => expect(Array.from((screen.getByLabelText('New owner') as HTMLSelectElement).options).map((o) => o.value)).toEqual(['', 'cara']));
    fireEvent.change(screen.getByLabelText('New owner'), { target: { value: 'cara' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Change the owner' })); });
    const patch = calls.find((c) => c.url.endsWith('/api/v1/deployments/ex1') && c.init?.method === 'PATCH')!;
    expect(JSON.parse(String(patch.init?.body))).toEqual({ owner: 'cara' });
    expect(await screen.findByText('cara owns ex1 now')).toBeInTheDocument();
  });

  it('destroys what one has deployed, once its ID is typed', async () => {
    const idle = { ...EX1, summary: { ...EX1.summary!, active_job: null } };
    const calls = app('/admin/deployments', me('admin'), [idle, LAB], (url, init) =>
      (url.includes('/deployments/ex1/api/v1/core') && init?.method === 'DELETE' ? { status: 202, body: [{ id: 'j1' }, { id: 'j2' }, { id: 'j3' }] } : undefined));
    // What a backend that doesn't answer has can't be destroyed through it
    expect(await screen.findByRole('button', { name: "Destroy lab's resources" })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: "Destroy ex1's resources" }));
    expect(screen.getByRole('button', { name: 'Destroy' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'ex1' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Destroy' })); });
    expect(calls.find((c) => c.init?.method === 'DELETE')!.url).toMatch(/\/deployments\/ex1\/api\/v1\/core\?destroy_instances=true$/);
    expect(await screen.findByText('Destroying ex1: 3 jobs queued')).toBeInTheDocument();
  });

  it("removes one by force when its backend doesn't answer, and says why it can't", async () => {
    let refuse = true;
    const calls = app('/admin/deployments', me('admin'), [EX1, LAB], (url, init) => {
      if (!(url.includes('/api/v1/deployments/lab') && init?.method === 'DELETE')) return undefined;
      if (refuse) return { status: 409, body: { detail: 'terraform/terraform.tfstate has 3 resource(s)' } };
      return { status: 204 };
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Remove lab' }));
    expect(screen.getByText("Its backend isn't answering, so it can't say what is deployed.")).toBeInTheDocument();
    expect(screen.getByRole('checkbox')).toBeChecked();
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'lab' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Remove by force' })); });
    expect(await screen.findByText('terraform/terraform.tfstate has 3 resource(s)')).toBeInTheDocument();
    refuse = false;
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Remove by force' })); });
    expect(calls.filter((c) => c.init?.method === 'DELETE').map((c) => c.url.split('/api/v1/')[1])).toEqual(['deployments/lab?force=true', 'deployments/lab?force=true']);
    expect(await screen.findByText('Removed lab')).toBeInTheDocument();
  });

  it('removes one whose backend answers the usual way', async () => {
    const calls = app('/admin/deployments', me('admin'), [EX1], (url, init) =>
      (url.endsWith('/api/v1/deployments/ex1') && init?.method === 'DELETE' ? { status: 204 } : undefined));
    fireEvent.click(await screen.findByRole('button', { name: 'Remove ex1' }));
    expect(screen.getByRole('checkbox')).not.toBeChecked();
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'ex1' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Remove' })); });
    expect(calls.find((c) => c.init?.method === 'DELETE')!.url).toMatch(/\/api\/v1\/deployments\/ex1$/);
  });

  it('force-cancels a job', async () => {
    const calls = app('/admin/deployments', me('admin'), [EX1], (url, init) =>
      (url.endsWith('/force-cancel') && init?.method === 'POST' ? { body: { job: { id: 'j9', state: 'cancelled' }, restarted: true } } : undefined));
    fireEvent.click(await screen.findByRole('button', { name: "Force-cancel ex1's job" }));
    expect(screen.getByRole('dialog')).toHaveTextContent("the deployment's backend is restarted");
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Force-cancel' })); });
    expect(calls.find((c) => c.init?.method === 'POST')!.url).toMatch(/\/api\/v1\/deployments\/ex1\/jobs\/j9\/force-cancel$/);
    expect(await screen.findByText("ex1's job is cancelled; its backend was restarted")).toBeInTheDocument();
  });
});

describe('the platform', () => {
  it("shows a connection's resources: what its nodes use, and what each deployment allocates there", async () => {
    const GIB = 2 ** 30;
    const nodes = [{ connection: 'site', connection_name: 'Site', host: 'pve1.example', node: 'pve1', deployments: ['ex1', 'lab', 'old'], locked: false, lock_holder: null, lock: null,
      capacity: { cpus: 64, cpu_usage: 0.25, memory_total: 256 * GIB, memory_free: 64 * GIB, storage: 'local-lvm', storage_total: 4000 * GIB, storage_free: 1000 * GIB,
        filestore: 'local', filestore_total: 100 * GIB, filestore_free: 40 * GIB },
      usage: { ex1: { guests: 159, cores: 183, memory_mib: 51968, disk_gib: 1276 }, lab: { guests: 5, cores: 9, memory_mib: 8192 + 512, disk_gib: 100 }, old: null } }];
    app('/admin/platform', me('admin'), undefined, (url) => (url.includes('/api/v1/nodes') ? { body: nodes } : undefined));
    fireEvent.click(await screen.findByRole('button', { name: 'Resources of site' }));
    const pve1 = await screen.findByRole('group', { name: 'Resources of pve1' });
    // The node's own figures, and that they are something else than the allocations
    expect(pve1).toHaveTextContent('In use now, from Proxmox');
    expect(pve1).toHaveTextContent('75% · 192 GiB of 256 GiB');
    expect(pve1).toHaveTextContent('Images and templates (local)');
    expect(pve1).toHaveTextContent('Allocated to deployments: what their guests were given');
    const cells = (id: string) => Array.from(within(pve1).getByRole('link', { name: id }).closest('tr')!.querySelectorAll('td')).map((td) => td.textContent);
    // Its share of the node's 64 CPUs, 256 GiB and 4000 GiB: allocations can pass 100%
    expect(cells('ex1')).toEqual(['ex1', '159', '183 · 286%', '50.8 GiB · 20%', '1.2 TiB · 32%']);
    expect(cells('lab')).toEqual(['lab', '5', '9 · 14%', '8.5 GiB · 3%', '100 GiB · 3%']);
    expect(cells('old')).toEqual(['old', "unknown: its backend isn't answering"]);
    expect(within(pve1).getByText('Allocated').closest('tr')).toHaveTextContent('Allocated (without 1 unknown)164192 · 300%59.3 GiB · 23%1.3 TiB · 34%');
    // A node nothing reported
    expect(screen.getByText(/not listed by the nodes' report yet/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Resources of site' }));
    expect(screen.queryByRole('group', { name: 'Resources of pve1' })).not.toBeInTheDocument();
  });

  it('shows the connections, tests one, and adds one with its nodes', async () => {
    const calls = app('/admin/platform', me('admin'));
    expect(await screen.findByText('pve1.example:8006')).toBeInTheDocument();
    expect(screen.getByText('https://c/player/api')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Test' })[0]);
    expect(await screen.findByText('No node pve2')).toBeInTheDocument();
    expect(screen.getByText('failed')).toBeInTheDocument();
    // In use: not deletable
    expect(screen.getAllByRole('button', { name: 'Delete' })[0]).toBeDisabled();

    fireEvent.click(screen.getAllByRole('button', { name: '＋ Connection' })[0]);
    fireEvent.change(screen.getByLabelText('ID'), { target: { value: 'Lab' } });
    fireEvent.change(screen.getByLabelText('API host'), { target: { value: 'pve-lab.example' } });
    fireEvent.change(screen.getByLabelText(/API token/), { target: { value: 'lab@pve!t=1' } });
    fireEvent.change(screen.getByLabelText('Node name'), { target: { value: 'lab1' } });
    fireEvent.change(screen.getByLabelText('VM bridge'), { target: { value: 'vmbr9' } });
    // A new cluster isolates management: enforce, which needs the addresses GraySpace reaches guests from
    expect(screen.getByRole('button', { name: 'Enforce' })).toHaveClass('on');
    expect(screen.getByRole('button', { name: 'Add the connection' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('GraySpace reaches guests from'), { target: { value: '10.0.0.2' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add the connection' })); });
    const post = calls.find((c) => c.url.endsWith('/api/v1/platform/proxmox') && c.init?.method === 'POST')!;
    expect(JSON.parse(String(post.init?.body))).toEqual({ id: 'lab', host: 'pve-lab.example', port: 8006, auth: 'token', ssh_username: 'root',
      proxy_mode: 'site', management_firewall: 'enforce', management_sources: ['10.0.0.2'], management_allow: [], ghosts_api: [], api_token: 'lab@pve!t=1',
      nodes: [{ name: 'lab1', vm_bridge: 'vmbr9' }] });
    expect(await screen.findByText('Added lab')).toBeInTheDocument();
  });

  it("sets a cluster's parallelism, and clears it back to the server's default", async () => {
    const saved = { ...PLATFORM, proxmox: [{ ...PLATFORM.proxmox[0], plan_parallelism: 40 }] };
    const patched = (u: string, i?: RequestInit) => (u.endsWith('/api/v1/platform/proxmox/site') && i?.method === 'PATCH' ? { body: { restart_pending: [] } }
      : u.endsWith('/api/v1/platform') ? { body: saved } : undefined);
    const calls = app('/admin/platform', me('admin'), undefined, patched);
    expect(await screen.findByText(/40 parallel reads/)).toBeInTheDocument();
    fireEvent.click((await screen.findAllByRole('button', { name: 'Edit' }))[0]);
    expect(screen.getByLabelText('Guests created at once')).toHaveValue(null);
    expect(screen.getByLabelText('Parallel reads in a plan')).toHaveValue(40);

    fireEvent.change(screen.getByLabelText('Guests created at once'), { target: { value: '0' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(screen.getByText('A whole number from 1 to 100')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Guests created at once'), { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText('Parallel reads in a plan'), { target: { value: '' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save' })); });
    const patch = calls.find((c) => c.url.endsWith('/api/v1/platform/proxmox/site') && c.init?.method === 'PATCH')!;
    const body = JSON.parse(String(patch.init?.body));
    // Emptied: 0, which clears the saved value
    expect([body.apply_parallelism, body.plan_parallelism]).toEqual([5, 0]);
  });

  it("chooses a cluster's proxy for its guests", async () => {
    const patched = (u: string, i?: RequestInit) => (u.endsWith('/api/v1/platform/proxmox/site') && i?.method === 'PATCH' ? { body: { restart_pending: [] } }
      : undefined);
    const calls = app('/admin/platform', me('admin'), undefined, patched);
    fireEvent.click((await screen.findAllByRole('button', { name: 'Edit' }))[0]);
    expect(screen.getByRole('button', { name: "The site's" })).toHaveClass('on');
    expect(screen.queryByLabelText('Proxy')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'This one' }));
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();  // needs a URL
    fireEvent.change(screen.getByLabelText('Proxy'), { target: { value: 'proxy.example:3128' } });
    expect(screen.getByText('An http:// or https:// URL')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Proxy'), { target: { value: 'http://proxy.example:3128' } });
    fireEvent.change(screen.getByLabelText('Reached without it'), { target: { value: '10.0.0.0/8' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save' })); });
    const patch = calls.find((c) => c.url.endsWith('/api/v1/platform/proxmox/site') && c.init?.method === 'PATCH')!;
    const body = JSON.parse(String(patch.init?.body));
    expect([body.proxy_mode, body.proxy, body.no_proxy]).toEqual(['custom', 'http://proxy.example:3128', '10.0.0.0/8']);
  });

  it("turns on a cluster's management firewall", async () => {
    const patched = (u: string, i?: RequestInit) => (u.endsWith('/api/v1/platform/proxmox/site') && i?.method === 'PATCH' ? { body: { restart_pending: [] } }
      : undefined);
    const calls = app('/admin/platform', me('admin'), undefined, patched);
    // An existing cluster without it: off, and flagged
    expect(await screen.findByText('management open')).toBeInTheDocument();
    fireEvent.click((await screen.findAllByRole('button', { name: 'Edit' }))[0]);
    expect(screen.getByRole('button', { name: 'Off' })).toHaveClass('on');
    expect(screen.queryByLabelText('GraySpace reaches guests from')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Enforce' }));
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();  // needs the controller's sources
    fireEvent.change(screen.getByLabelText('GraySpace reaches guests from'), { target: { value: '10.0.0.2' } });
    fireEvent.change(screen.getByLabelText('Guests may reach'), { target: { value: '192.0.2.10:3128, 10.0.0.1:53/udp' } });
    fireEvent.change(screen.getByLabelText('GHOSTS API'), { target: { value: '192.0.2.20:5000' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save' })); });
    const patch = calls.find((c) => c.url.endsWith('/api/v1/platform/proxmox/site') && c.init?.method === 'PATCH')!;
    const body = JSON.parse(String(patch.init?.body));
    expect([body.management_firewall, body.management_sources, body.management_allow, body.ghosts_api])
      .toEqual(['enforce', ['10.0.0.2'], ['192.0.2.10:3128', '10.0.0.1:53/udp'], ['192.0.2.20:5000']]);
  });

  it("reaches a cluster's management network through a SOCKS5 proxy", async () => {
    const patched = (u: string, i?: RequestInit) => (u.endsWith('/api/v1/platform/proxmox/site') && i?.method === 'PATCH' ? { body: { restart_pending: [] } }
      : undefined);
    const calls = app('/admin/platform', me('admin'), undefined, patched);
    fireEvent.click((await screen.findAllByRole('button', { name: 'Edit' }))[0]);
    const field = screen.getByLabelText('Management network through');
    expect(field).toHaveValue('');
    fireEvent.change(field, { target: { value: 'http://127.0.0.1:1080' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(screen.getByText('socks5://host:port, without credentials')).toBeInTheDocument();
    fireEvent.change(field, { target: { value: 'socks5://user:pw@127.0.0.1:1080' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.change(field, { target: { value: 'socks5://127.0.0.1:1080' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save' })); });
    const patch = calls.find((c) => c.url.endsWith('/api/v1/platform/proxmox/site') && c.init?.method === 'PATCH')!;
    expect(JSON.parse(String(patch.init?.body)).management_proxy).toBe('socks5://127.0.0.1:1080');
  });

  it('never shows a secret, only whether it is set', async () => {
    app('/admin/platform', me('admin'));
    fireEvent.click((await screen.findAllByRole('button', { name: 'Edit' }))[0]);
    expect(screen.getByLabelText(/API token/)).toHaveValue('');
    expect(screen.getByLabelText(/API token/)).toHaveAttribute('placeholder', 'set; type to replace');
  });
});

describe("a deployment's settings", () => {
  it('adds members, with build only for builders', async () => {
    const d = deployment('ex1', { owner: 'blake', members: [{ user: 'uma', access: 'use' }] });
    const calls = app('/d/ex1/settings', me('builder', 'blake'), [d], (url, init) =>
      (url.endsWith('/members') ? { body: { ...d, members: JSON.parse(String(init?.body)).members } } : undefined));
    const access = await screen.findByLabelText('uma access');
    await waitFor(() => expect((access.querySelector('option[value=build]') as HTMLOptionElement).disabled).toBe(true));
    fireEvent.change(screen.getByLabelText('Add a member'), { target: { value: 'cara' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add with use access' })); });
    const put = calls.find((c) => c.url.endsWith('/api/v1/deployments/ex1/members'))!;
    expect(JSON.parse(String(put.init?.body))).toEqual({ members: [{ user: 'uma', access: 'use' }, { user: 'cara', access: 'use' }] });
    expect(screen.getByRole('link', { name: 'Settings' })).toBeInTheDocument();
  });

  it('links to the Player view once there is one', async () => {
    const d = deployment('ex1', { options: { player: true, player_connection: 'cru' } });
    app('/d/ex1/settings', me('builder'), [d], (url) =>
      (url.endsWith('/api/v1/player') ? { body: { view: 'ex1-grayspace', view_id: 'v-1', url: 'https://c/player/view/v-1' } } : undefined));
    expect(await screen.findByRole('link', { name: 'Open in Player ↗' })).toHaveAttribute('href', 'https://c/player/view/v-1');
  });

  it("locks where it runs, and removing it, while it's deployed", async () => {
    const d = deployment('ex1', { core: { status: 'healthy' }, placement: { connection: 'site', node: 'pve1' } });
    app('/d/ex1/settings', me('builder'), [d]);
    expect(await screen.findByLabelText('Node')).toBeDisabled();
    expect(screen.getByLabelText('Proxmox connection')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Remove the deployment' })).toBeDisabled();
  });

  it('turns automatic retry on while it is deployed', async () => {
    const d = deployment('ex1', { core: { status: 'healthy' }, placement: { connection: 'site', node: 'pve1' } });
    const calls = app('/d/ex1/settings', me('builder'), [d], (url, init) => (init?.method === 'PATCH' ? { body: d } : undefined));
    const box = await screen.findByLabelText('Retry a failed deploy automatically');
    expect(box).not.toBeDisabled();
    fireEvent.click(box);
    expect(screen.getByLabelText('up to')).toHaveValue('2');
    const save = screen.getAllByRole('button', { name: 'Save' }).find((b) => !(b as HTMLButtonElement).disabled && b.closest('.gs-box')?.textContent?.includes('Deploys'))!;
    await act(async () => { fireEvent.click(save); });
    const patch = calls.find((c) => c.init?.method === 'PATCH')!;
    expect(JSON.parse(String(patch.init?.body))).toEqual({ options: { auto_retry: true, auto_retry_attempts: 2 } });
  });
});
