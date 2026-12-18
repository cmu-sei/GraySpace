import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../../auth/AuthProvider';
import { apiService } from '../../services/api';
import { clearToken, setToken } from '../../services/auth';
import { ROUTER_FUTURE } from '../../shell/router';
import { DeploymentsProvider } from '../../shell/DeploymentsProvider';
import { deployment, fakeServer, me, SilentWebSocket } from '../../testing';
import { EnclaveSpec } from '../../types/build';
import { BuildWizard } from './BuildWizard';
import { newNames } from './CertificatesStep';
import { DnsStep } from './DnsStep';
import { ReadinessChecks } from './ReadinessChecks';
import { Builder } from './useBuilder';
import { EnclaveEditor } from './EnclaveEditor';
import { missingRoleVars, RoleVariables, withoutRole, withRoleVar } from './RoleVariables';

// The preview's map (react-leaflet doesn't load in jest): what it would draw
jest.mock('../../components/MapView', () => ({
  MapView: ({ layer }: { layer: { features: unknown[] } }) => <div data-testid="preview-map">{layer.features.length} features</div>,
}));

const CAPS = {
  core: { name: 'grayspace/2026.11', csv_sha256: 'x', scope: 'full' },
  images: [{ name: 'grayspace-ubuntu-lxc', type: 'lxc', os_family: 'ubuntu', description: '' }],
  roles: [
    { name: 'web', description: 'nginx', os_families: ['ubuntu'] },
    { name: 'ad-dc', description: 'Samba AD', os_families: ['ubuntu'], variables: {
      realm: { description: 'The realm', required: true },
      admin_password: { description: 'The Administrator password', required: true },
    } },
    { name: 'file', description: 'Samba share', os_families: ['ubuntu'], variables: {
      share_name: { description: 'Name of the share', default: 'shared' },
      guest_ok: { description: 'Allow guests', default: true },
    } },
  ],
  dns: { tlds: ['com'], hosting: [{ hostname: 'dns-cloudflare', isp: 'Lumen' }], resolvers: [] },
  cas: [{ hostname: 'ca-graytrust', name: 'GrayTrust', isp: 'Lumen' }],
  isps: [{ name: 'Lumen', asn: 3356, locations: ['Chicago', 'New York'] }, { name: 'Comcast', asn: 7922, locations: ['New York'] }],
  capacity: { cpus: 64, cpu_usage: 0.1, memory_total: 100, memory_free: 40, storage_total: 100, storage_free: 90 },
  jobs: true,
};
const BANK: EnclaveSpec = {
  apiVersion: 'grayspace/v1', kind: 'Slice', slug: 'meridian-bank', prefix: 'mb', description: 'A bank',
  sites: [{ name: 'hq', attach: { isp: 'Lumen', location: 'Chicago' }, segments: [{ name: 'hq-lan' }] }],
  hosts: [{ name: 'web01', segment: 'hq-lan', image: 'grayspace-ubuntu-lxc', roles: ['web'] }],
  role_vars: { web: { port: 8080 } },
};

beforeEach(() => {
  (global as unknown as { WebSocket: unknown }).WebSocket = SilentWebSocket;
  apiService.setDeployment('ex1');
});
afterEach(() => apiService.setDeployment(null));

describe('the readiness checks', () => {
  const checks = [
    { name: 'jobs', status: 'ok', message: 'This GraySpace can run core jobs' },
    { name: 'version', status: 'ok', message: 'grayspace/2026.11 at full scope' },
    { name: 'proxmox', status: 'ok', message: "Node 'pve' answers" },
    { name: 'bridges', status: 'error', message: "Bridge 'vmbr9' doesn't exist" },
  ] as const;

  it('are one line per group, opened to see each check; the server only when something is wrong', () => {
    render(<ReadinessChecks preflight={{ ready: false, version: 'grayspace/2026.11', scope: 'full', checks: [...checks] }} />);
    expect(screen.getByText('Core version')).toBeInTheDocument();
    expect(screen.getByText("Bridge 'vmbr9' doesn't exist")).toBeInTheDocument();
    expect(screen.queryByText('GraySpace server')).not.toBeInTheDocument();
    expect(screen.queryByText("Node 'pve' answers")).not.toBeInTheDocument();
    expect(screen.getByText('Contact your administrator.')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Proxmox'));
    expect(screen.getByText("Node 'pve' answers")).toBeInTheDocument();
  });

  it('gives a check its detail as a tooltip, on its group while closed', () => {
    const ssh = { name: 'ssh', status: 'warning', message: 'SSH to pve:22 is closed', detail: 'Only uploads need SSH' } as const;
    render(<ReadinessChecks preflight={{ ready: true, version: 'grayspace/2026.11', scope: 'full', checks: [checks[0], ssh] }} />);
    expect(screen.getByText('SSH to pve:22 is closed')).toBeInTheDocument();
    expect(screen.getByRole('note', { name: 'Only uploads need SSH' })).toBeInTheDocument();
    fireEvent.click(screen.getByText('Proxmox'));
    expect(screen.getAllByRole('note', { name: 'Only uploads need SSH' })).toHaveLength(1);
  });
});

describe('the DNS step', () => {
  const spec: EnclaveSpec = { ...BANK, dns: {
    domains: [{ domain: 'bank.com', hosting_server: 'dns-cloudflare' }, { domain: 'corp.net', hosting_server: 'dns-cloudflare' }],
    records: [{ name: 'www.bank.com', host: 'web01' }, { name: 'mail.corp.net', type: 'MX', data: '10 mx.corp.net' }, { name: 'stray.org', type: 'TXT', data: 'x' }],
  } };
  const Harness: React.FC<{ onChange: (s: EnclaveSpec) => void }> = ({ onChange }) => {
    const [current, setCurrent] = React.useState(spec);
    const b = { capabilities: CAPS, enclaves: [{ slug: spec.slug, prefix: 'mb', version: null }], specs: { [spec.slug]: current },
      readOnly: () => false, updateSpec: (s: EnclaveSpec) => { setCurrent(s); onChange(s); } } as unknown as Builder;
    return <DnsStep b={b} readOnly={false} />;
  };

  it('lists each domain with its records, and renaming a domain renames its records', () => {
    const changes: EnclaveSpec[] = [];
    render(<Harness onChange={(s) => changes.push(s)} />);
    const names = () => screen.getAllByLabelText('Record name').map((e) => (e as HTMLInputElement).value);
    expect(names()).toEqual(['www.bank.com', 'mail.corp.net', 'stray.org']);
    expect(screen.getByText("Records outside the enclave's domains")).toBeInTheDocument();
    fireEvent.change(screen.getAllByLabelText('Domain')[0], { target: { value: 'meridian.com' } });
    expect(changes[changes.length - 1].dns!.records!.map((r) => r.name)).toEqual(['www.meridian.com', 'mail.corp.net', 'stray.org']);
  });
});

describe('a new certificate', () => {
  const domains = [{ domain: 'bank.com', hosting_server: 'dns-cloudflare' }];
  it('names a record the enclave has, the host\'s own first', () => {
    // www.<domain> without a www record was a name nothing resolved (UNREACHABLE_RECORD)
    const records = [{ name: '*.bank.com', host: 'web01' }, { name: 'portal.bank.com', host: 'web02' }, { name: 'web.bank.com', host: 'web01' }];
    expect(newNames({ ...BANK, dns: { domains, records } }, 'web01')).toEqual(['web.bank.com']);
    expect(newNames({ ...BANK, dns: { domains, records } }, 'db01')).toEqual(['portal.bank.com']);
    expect(newNames({ ...BANK, dns: { domains, records: [] } }, 'web01')).toEqual(['www.bank.com']);
    expect(newNames({ ...BANK, dns: undefined }, 'web01')).toEqual([]);
  });
});

describe('the enclave editor', () => {
  const Harness: React.FC<{ onChange: (s: EnclaveSpec) => void }> = ({ onChange }) => {
    const [spec, setSpec] = React.useState(BANK);
    return <EnclaveEditor spec={spec} caps={CAPS as never} readOnly={false} onChange={(s) => { setSpec(s); onChange(s); }} />;
  };

  it('has the Player view checkbox for hosts only when the deployment has a Player view', () => {
    const marked = { ...BANK, hosts: [{ ...BANK.hosts![0], crucible: true }] };
    const changes: EnclaveSpec[] = [];
    const { unmount } = render(<EnclaveEditor spec={marked} caps={CAPS as never} readOnly={false} onChange={(s) => changes.push(s)} />);
    expect(screen.queryByLabelText('Player view')).not.toBeInTheDocument();
    // Hidden, not dropped: the spec is shared with deployments that have a view
    fireEvent.change(screen.getAllByLabelText('Host name')[0], { target: { value: 'web9' } });
    expect(changes[changes.length - 1].hosts![0]).toMatchObject({ name: 'web9', crucible: true });
    unmount();
    render(<EnclaveEditor spec={marked} caps={CAPS as never} readOnly={false} player onChange={() => undefined} />);
    expect(screen.getAllByLabelText('Player view')[0]).toBeChecked();
    expect(screen.queryByLabelText('Crucible')).not.toBeInTheDocument();
  });

  it('edits one spec in the form and as YAML, keeping what the form does not show', () => {
    const changes: EnclaveSpec[] = [];
    render(<Harness onChange={(s) => changes.push(s)} />);
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'A bank!' } });
    expect(changes[changes.length - 1].description).toBe('A bank!');
    fireEvent.click(screen.getByRole('button', { name: 'YAML' }));
    const yaml = screen.getByLabelText('YAML') as HTMLTextAreaElement;
    expect(yaml.value).toContain('prefix: mb');
    expect(yaml.value).toContain('port: 8080');
    fireEvent.change(yaml, { target: { value: yaml.value.replace('description: A bank!', 'description: A big bank') } });
    expect(changes[changes.length - 1].description).toBe('A big bank');
    expect(changes[changes.length - 1].role_vars).toEqual({ web: { port: 8080 } });
    fireEvent.click(screen.getByRole('button', { name: 'Form' }));
    expect((screen.getByLabelText('Description') as HTMLInputElement).value).toBe('A big bank');
  });

  it('adds and removes a site\'s segments as chips', () => {
    const changes: EnclaveSpec[] = [];
    render(<Harness onChange={(s) => changes.push(s)} />);
    fireEvent.click(screen.getAllByRole('button', { name: '＋ Segment' })[0]);
    const input = screen.getByLabelText('New segment');
    fireEvent.change(input, { target: { value: 'dmz=10.9.0.0/24' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    const segments = () => changes[changes.length - 1].sites![0].segments;
    expect(segments()[segments().length - 1]).toEqual({ name: 'dmz', cidr: '10.9.0.0/24' });
    fireEvent.click(screen.getByRole('button', { name: 'Remove segment dmz' }));
    expect(segments().some((g) => g.name === 'dmz')).toBe(false);
  });

  it('keeps the last site: an enclave has at least one', () => {
    render(<Harness onChange={() => undefined} />);
    expect(screen.queryByTitle('Remove the site')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '＋ Site' }));
    fireEvent.click(screen.getAllByTitle('Remove the site')[0]);
    expect(screen.getAllByLabelText('Site name')).toHaveLength(1);
    expect(screen.queryByTitle('Remove the site')).toBeNull();
  });

  it('refuses YAML that removes the last site', () => {
    const changes: EnclaveSpec[] = [];
    render(<Harness onChange={(s) => changes.push(s)} />);
    fireEvent.click(screen.getByRole('button', { name: 'YAML' }));
    const yaml = screen.getByLabelText('YAML') as HTMLTextAreaElement;
    const original = yaml.value;
    const withoutSites = original.replace(/^sites:\n(?:[ -].*\n)*/m, '');
    expect(withoutSites).not.toContain('sites:');
    for (const text of [withoutSites, `${withoutSites}sites: []\n`, `${withoutSites}sites: temporary\n`]) {
      fireEvent.change(yaml, { target: { value: text } });
      expect(screen.getByText('An enclave has at least one site')).toBeInTheDocument();
    }
    expect(changes).toHaveLength(0);
  });

  it("refuses YAML that doesn't parse or renames the enclave", () => {
    const changes: EnclaveSpec[] = [];
    render(<Harness onChange={(s) => changes.push(s)} />);
    fireEvent.click(screen.getByRole('button', { name: 'YAML' }));
    const yaml = screen.getByLabelText('YAML') as HTMLTextAreaElement;
    fireEvent.change(yaml, { target: { value: yaml.value.replace('slug: meridian-bank', 'slug: other') } });
    expect(screen.getByText(/save a copy under another name/)).toBeInTheDocument();
    fireEvent.change(yaml, { target: { value: 'sites: [' } });
    expect(changes).toHaveLength(0);
  });

  it('asks for the variables of the roles the hosts use, once per role, and opens when one is required', () => {
    const changes: EnclaveSpec[] = [];
    render(<Harness onChange={(s) => changes.push(s)} />);
    // web declares no variables: nothing to show
    expect(screen.queryByRole('button', { name: /Role variables/ })).toBeNull();
    const last = () => changes[changes.length - 1];
    fireEvent.click(screen.getByRole('button', { name: '＋ Role' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'ad-dc' }));
    expect(screen.getByRole('button', { name: /Role variables/ })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('2 required values not set')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('ad-dc realm'), { target: { value: 'corp.example.com' } });
    expect(last().role_vars).toEqual({ web: { port: 8080 }, 'ad-dc': { realm: 'corp.example.com' } });
    const password = screen.getByLabelText('ad-dc admin_password');
    expect(password).toHaveAttribute('type', 'password');
    fireEvent.click(screen.getByRole('button', { name: 'Show ad-dc admin_password' }));
    expect(password).toHaveAttribute('type', 'text');
    fireEvent.change(password, { target: { value: 'pw' } });
    expect(screen.getByText('1 role, all set')).toBeInTheDocument();
    // An emptied value is removed, not saved as ""
    fireEvent.change(screen.getByLabelText('ad-dc realm'), { target: { value: '' } });
    expect(last().role_vars!['ad-dc']).toEqual({ admin_password: 'pw' });
  });

  it('shows defaults, and keeps the values of a role no host uses until cleared', () => {
    const changes: EnclaveSpec[] = [];
    render(<Harness onChange={(s) => changes.push(s)} />);
    const last = () => changes[changes.length - 1];
    fireEvent.click(screen.getByRole('button', { name: 'Remove web' }));
    fireEvent.click(screen.getByRole('button', { name: '＋ Role' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'file' }));
    // Nothing required: collapsed
    const toggle = screen.getByRole('button', { name: /Role variables/ });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(screen.getByLabelText('file share_name')).toHaveAttribute('placeholder', 'shared');
    fireEvent.change(screen.getByLabelText('file guest_ok'), { target: { value: 'false' } });
    expect(last().role_vars!.file).toEqual({ guest_ok: false });
    fireEvent.change(screen.getByLabelText('file guest_ok'), { target: { value: '' } });
    expect(last().role_vars!.file).toBeUndefined();
    // web's port stays, shown as unused, until cleared
    expect(screen.getByText(/unused: no host has this role \(port\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear the variables of web' }));
    expect(last().role_vars).toBeUndefined();
  });

  it("opens a host's own variables under its row, the enclave's value behind each, and resets one", () => {
    const files: EnclaveSpec = {
      ...BANK,
      hosts: [
        { name: 'files', segment: 'hq-lan', image: 'grayspace-ubuntu-lxc', roles: ['file'] },
        { name: 'archive', count: 3, segment: 'hq-lan', image: 'grayspace-ubuntu-lxc', roles: ['file'] },
        { name: 'web01', segment: 'hq-lan', image: 'grayspace-ubuntu-lxc', roles: ['web'] },
      ],
      role_vars: { file: { share_name: 'office' } },
    };
    const changes: EnclaveSpec[] = [];
    const Editor: React.FC = () => {
      const [spec, setSpec] = React.useState(files);
      return <EnclaveEditor spec={spec} caps={CAPS as never} readOnly={false} onChange={(next) => { setSpec(next); changes.push(next); }} />;
    };
    render(<Editor />);
    const last = () => changes[changes.length - 1];
    // web has no variables: no button for web01
    expect(screen.queryByRole('button', { name: 'Vars of web01' })).toBeNull();
    const button = screen.getByRole('button', { name: 'Vars of archive' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText(/archive's own values \(all 3 copies\)/)).toBeInTheDocument();
    const share = screen.getByLabelText('archive file share_name');
    expect(share).toHaveAttribute('placeholder', 'office');
    expect(screen.getByRole('option', { name: 'default (true)' })).toBeInTheDocument();
    fireEvent.change(share, { target: { value: 'archive' } });
    expect(last().hosts![1].role_vars).toEqual({ file: { share_name: 'archive' } });
    expect(last().hosts![0].role_vars).toBeUndefined();
    expect(last().role_vars).toEqual({ file: { share_name: 'office' } });
    expect(button).toHaveTextContent('Vars (1)');
    fireEvent.click(screen.getByRole('button', { name: "Reset archive file share_name to the enclave's value" }));
    expect(last().hosts![1].role_vars).toBeUndefined();
    expect(button).toHaveTextContent(/^Vars$/);
  });

  it("offers a host only the variables a role doesn't keep for the enclave, and clears those of a role it lost", () => {
    const caps = { ...CAPS, roles: [...CAPS.roles, { name: 'ghosts-client', description: 'GHOSTS', os_families: ['ubuntu'], variables: {
      api_url: { description: 'The API', required: true, per_host: false },
      client_url: { description: 'The client', required: true },
      timeline: { description: 'A timeline' },
    } }] };
    const spec: EnclaveSpec = {
      ...BANK,
      hosts: [{ name: 'ws', segment: 'hq-lan', image: 'grayspace-ubuntu-lxc', roles: ['ghosts-client'],
        role_vars: { file: { share_name: 'x' }, 'ghosts-client': { timeline: { Status: 'Run' } } } }],
      role_vars: { 'ghosts-client': { api_url: 'http://ghosts/api' } },
    };
    const changes: EnclaveSpec[] = [];
    render(<EnclaveEditor spec={spec} caps={caps as never} readOnly={false} onChange={(next) => changes.push(next)} />);
    fireEvent.click(screen.getByRole('button', { name: 'Vars of ws' }));
    expect(screen.queryByLabelText('ws ghosts-client api_url')).toBeNull();
    expect(screen.getByText('(api_url: one value for the enclave)')).toBeInTheDocument();
    expect(screen.getByLabelText('ws ghosts-client client_url')).toBeInTheDocument();
    // Structured values stay in YAML
    expect(screen.getByLabelText('ws ghosts-client timeline')).toHaveTextContent('{"Status":"Run"} (YAML)');
    fireEvent.click(screen.getByRole('button', { name: "Clear ws's variables of file" }));
    expect(changes[changes.length - 1].hosts![0].role_vars).toEqual({ 'ghosts-client': { timeline: { Status: 'Run' } } });
  });

  it('finds the required variables missing as the server does: per host, from the enclave or the host', () => {
    const roles = [{ name: 'ghosts-client', description: '', os_families: ['ubuntu'], variables: {
      api_url: { description: '', required: true, per_host: false },
      client_url: { description: '', required: true },
    } }];
    const host = (name: string, own?: Record<string, unknown>) => ({
      name, segment: 'hq-lan', image: 'grayspace-ubuntu-lxc', roles: ['ghosts-client'], ...(own ? { role_vars: { 'ghosts-client': own } } : {}),
    });
    const spec = (hosts: EnclaveSpec['hosts'], vars?: Record<string, unknown>): EnclaveSpec =>
      ({ ...BANK, hosts, role_vars: vars ? { 'ghosts-client': vars } : undefined });
    // No host has one: the enclave's to set
    expect(missingRoleVars(spec([host('a'), host('b')], { api_url: 'u' }), roles)).toEqual(['ghosts-client.client_url']);
    // Every host has its own
    expect(missingRoleVars(spec([host('a', { client_url: 'x' }), host('b', { client_url: 'y' })], { api_url: 'u' }), roles)).toEqual([]);
    // One has, one hasn't: the host's
    expect(missingRoleVars(spec([host('a', { client_url: 'x' }), host('b')], { api_url: 'u' }), roles)).toEqual(['b: ghosts-client.client_url']);
    // A host's value doesn't stand in for an enclave-wide variable
    expect(missingRoleVars(spec([host('a', { client_url: 'x', api_url: 'u' })]), roles)).toEqual(['ghosts-client.api_url']);
    // The enclave's value is every host's
    expect(missingRoleVars(spec([host('a'), host('b', { client_url: 'x' })], { api_url: 'u', client_url: 'c' }), roles)).toEqual([]);
  });

  it("sets and removes a host's variable without touching the enclave's", () => {
    const spec: EnclaveSpec = { ...BANK, hosts: [{ ...BANK.hosts![0] }, { name: 'b', segment: 'hq-lan', image: 'i', roles: ['file'] }] };
    const set = withRoleVar(spec, 'file', 'share_name', 's', 1);
    expect(set.hosts![1].role_vars).toEqual({ file: { share_name: 's' } });
    expect(set.hosts![0]).toEqual(spec.hosts![0]);
    expect(set.role_vars).toEqual(spec.role_vars);
    expect('role_vars' in withRoleVar(set, 'file', 'share_name', undefined, 1).hosts![1]).toBe(false);
    expect('role_vars' in withoutRole(set, 'file', 1).hosts![1]).toBe(false);
    expect(withoutRole(set, 'web').role_vars).toBeUndefined();
  });

  it("sets a host's login user under its row: a name, an optional masked password and sudo", () => {
    const changes: EnclaveSpec[] = [];
    render(<Harness onChange={(s) => changes.push(s)} />);
    const last = () => changes[changes.length - 1].hosts![0];
    const button = screen.getByRole('button', { name: 'Login user of web01' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(button);
    // Nothing set: no login in the spec, and nothing to give a password or sudo to
    expect(screen.getByLabelText('web01 login password')).toBeDisabled();
    expect(screen.getByLabelText('web01 login sudo')).toBeDisabled();
    fireEvent.change(screen.getByLabelText('web01 login user'), { target: { value: 'Analyst' } });
    expect(screen.getByText(/A name of lowercase letters/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('web01 login user'), { target: { value: 'analyst' } });
    expect(screen.queryByText(/A name of lowercase letters/)).toBeNull();
    expect(last().login).toEqual({ user: 'analyst' });
    expect(button).toHaveTextContent('Login: analyst');
    const password = screen.getByLabelText('web01 login password');
    expect(password).toHaveAttribute('type', 'password');
    expect(password).toHaveAttribute('placeholder', 'the router password');
    fireEvent.change(password, { target: { value: 'hunter22' } });
    fireEvent.click(screen.getByRole('button', { name: 'Show web01 login password' }));
    expect(password).toHaveAttribute('type', 'text');
    fireEvent.click(screen.getByLabelText('web01 login sudo'));
    expect(last().login).toEqual({ user: 'analyst', password: 'hunter22', sudo: true });
    // Emptied and unticked, they leave the spec: the account takes the router password
    fireEvent.change(password, { target: { value: '' } });
    fireEvent.click(screen.getByLabelText('web01 login sudo'));
    expect(last().login).toEqual({ user: 'analyst' });
    fireEvent.click(screen.getByRole('button', { name: 'Remove the login user of web01' }));
    expect('login' in last()).toBe(false);
    expect(last()).toMatchObject({ name: 'web01', roles: ['web'] });
  });

  it("keeps a login user's SSH keys, edited in YAML, and offers none for Windows and OCI hosts", () => {
    const caps = { ...CAPS, images: [...CAPS.images, { name: 'windows-2022', type: 'vm', os_family: 'windows', description: '' },
      { name: 'ghosts-pandora', type: 'oci', os_family: 'oci', description: '' }] };
    const spec: EnclaveSpec = { ...BANK, hosts: [
      { name: 'ws', segment: 'hq-lan', image: 'grayspace-ubuntu-lxc', login: { user: 'teller', ssh_keys: ['ssh-ed25519 AAAA teller'] } },
      { name: 'win', segment: 'hq-lan', image: 'windows-2022' },
      { name: 'news', segment: 'hq-lan', image: 'ghosts-pandora' },
    ] };
    const changes: EnclaveSpec[] = [];
    render(<EnclaveEditor spec={spec} caps={caps as never} readOnly={false} onChange={(s) => changes.push(s)} />);
    expect(screen.queryByRole('button', { name: 'Login user of win' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Login user of news' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Login user of ws' }));
    expect(screen.getByText('1 SSH key (YAML)')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('ws login sudo'));
    expect(changes[changes.length - 1].hosts![0].login).toEqual({ user: 'teller', ssh_keys: ['ssh-ed25519 AAAA teller'], sudo: true });
  });

  it('offers the base ISPs and their locations', () => {
    render(<Harness onChange={() => undefined} />);
    fireEvent.change(screen.getByLabelText('ISP'), { target: { value: 'Comcast' } });
    expect((screen.getByLabelText('Location') as HTMLSelectElement).value).toBe('');
    expect(Array.from((screen.getByLabelText('Location') as HTMLSelectElement).options).map((o) => o.value)).toEqual(['', 'New York']);
  });

  it('keeps a place the core no longer offers, marked, until it is changed', () => {
    const options = (label: string) => Array.from((screen.getByLabelText(label) as HTMLSelectElement).options).map((o) => [o.value, o.text]);
    const at = (attach: { isp?: string; location?: string }): EnclaveSpec => ({ ...BANK, sites: [{ ...BANK.sites![0], attach }] });
    const { unmount } = render(<EnclaveEditor spec={at({ isp: 'Lumen', location: 'Portland' })} caps={CAPS as never} readOnly={false} onChange={() => undefined} />);
    expect(screen.getByLabelText('Location')).toHaveValue('Portland');
    expect(options('Location')).toEqual([['', 'Any'], ['Chicago', 'Chicago'], ['New York', 'New York'], ['Portland', 'Portland (no customer network)']]);
    expect(options('ISP').map(([, text]) => text)).toEqual(['Any', 'Lumen', 'Comcast']);
    unmount();

    const changes: EnclaveSpec[] = [];
    const gone = render(<EnclaveEditor spec={at({ isp: 'Telia', location: 'Chicago' })} caps={CAPS as never} readOnly={false} onChange={(s) => changes.push(s)} />);
    expect(screen.getByLabelText('ISP')).toHaveValue('Telia');
    expect(options('ISP')).toContainEqual(['Telia', 'Telia (no customer network)']);
    expect(options('Location')).toEqual([['', 'Any'], ['Chicago', 'Chicago (no customer network)']]);
    fireEvent.change(screen.getByLabelText('ISP'), { target: { value: 'Comcast' } });
    expect(changes[0].sites![0].attach).toEqual({ isp: 'Comcast', location: undefined });
    gone.unmount();

    // Any ISP: a location some ISP offers is fine; nothing is known before the capabilities load
    const any = render(<EnclaveEditor spec={at({ location: 'Chicago' })} caps={CAPS as never} readOnly={false} onChange={() => undefined} />);
    expect(options('Location')).toEqual([['', 'Any'], ['Chicago', 'Chicago']]);
    any.unmount();
    render(<EnclaveEditor spec={at({ isp: 'Lumen', location: 'Chicago' })} caps={null} readOnly={false} onChange={() => undefined} />);
    expect(options('ISP')).toEqual([['', 'Any'], ['Lumen', 'Lumen']]);
    expect(options('Location')).toEqual([['', 'Any'], ['Chicago', 'Chicago']]);
  });
});

const serve = (extra: (url: string, init?: RequestInit) => { status?: number; body?: unknown } | undefined = () => undefined) =>
  fakeServer((url, init) => {
    const answer = extra(url, init);
    if (answer) return answer;
    if (url.endsWith('/api/v1/draft') && init?.method === 'PUT') return { body: { ...JSON.parse(String(init.body)), updated: new Date().toISOString(), updated_by: 'blake' } };
    if (url.endsWith('/api/v1/draft')) return { body: { core: null, enclaves: [], adopted: true } };
    if (url.endsWith('/api/v1/core/versions')) return { body: [{ name: 'grayspace/2026.11', csv_sha256: 'x', deployed: false, problems: [], summary: { isps: 15, locations: 30, routers: 134, links: 200, core_services: 22, clients: 0 } }] };
    if (url.endsWith('/api/v1/enclaves')) return { body: [{ slug: 'base', kind: 'base', description: '', versions: [], instances: [] }, { slug: 'meridian-bank', kind: 'slice', description: 'A bank', versions: [], instances: [] }] };
    if (url.endsWith('/api/v1/enclaves/meridian-bank')) return { body: { slug: 'meridian-bank', kind: 'slice', description: '', versions: [], instances: [], spec: BANK } };
    if (url.includes('/validate')) return { body: { valid: true, version: 'sha256:1', findings: [] } };
    if (url.includes('/api/v1/capabilities')) return { body: CAPS };
    if (url.includes('/api/v1/core/preflight')) return { body: { ready: true, version: 'grayspace/2026.11', scope: 'full', checks: [{ name: 'version', status: 'ok', message: 'fine' }] } };
    if (url.endsWith('/api/v1/deploy/plan')) return { body: { core: { action: 'deploy', deployed: null, version: 'grayspace/2026.11', scope: 'full', configure: true }, instances: [{ id: 'mb', slug: 'meridian-bank', version: 'sha256:1', action: 'create', state: null }], unmanaged: [], problems: [], stages: ['base', 'create:mb'], changes: true, capacity: CAPS.capacity } };
    if (url.includes('/api/v1/jobs?')) return { body: [] };
    if (url.endsWith('/api/v1/deployments')) return { body: [] };
    return undefined;
  });

const wizard = (step: string, d = deployment('ex1')) => render(
  <MemoryRouter future={ROUTER_FUTURE}><DeploymentsProvider><BuildWizard deployment={d} step={step} /></DeploymentsProvider></MemoryRouter>,
);

describe('the GHOSTS client', () => {
  // As the server's catalog has them: client_url isn't required, and one image has the client built in
  const roles = [{ name: 'ghosts-client', description: 'A GHOSTS client', os_families: ['ubuntu'], variables: {
    client_url: { description: 'URL of the client release archive' },
    api_url: { description: 'The GHOSTS API root', required: true },
  } }];
  const images = [
    { name: 'grayspace-ubuntu-lxc', type: 'lxc', os_family: 'ubuntu', description: '', features: [] },
    { name: 'grayspace-ghosts-lxc', type: 'lxc', os_family: 'ubuntu', description: '', features: ['ghosts-client'] },
  ];
  const ghosts = (image: string, vars: Record<string, unknown> = { api_url: 'http://ghosts:5000/api' }): EnclaveSpec => ({
    ...BANK, hosts: [{ name: 'ws', segment: 'hq-lan', image, roles: ['ghosts-client'] }], role_vars: { 'ghosts-client': vars },
  });

  it('needs client_url only for hosts whose image has no client built in', () => {
    expect(missingRoleVars(ghosts('grayspace-ghosts-lxc'), roles, images)).toEqual([]);
    expect(missingRoleVars(ghosts('grayspace-ubuntu-lxc'), roles, images)).toEqual(['ghosts-client.client_url']);
    expect(missingRoleVars(ghosts('grayspace-ubuntu-lxc', { api_url: 'a', client_url: 'http://x/c.zip' }), roles, images)).toEqual([]);
    expect(missingRoleVars(ghosts('grayspace-ghosts-lxc', {}), roles, images)).toEqual(['ghosts-client.api_url']);
    // An image the catalog doesn't have is the server's finding, not this one
    expect(missingRoleVars(ghosts('gone'), roles, images)).toEqual([]);
  });

  it("shows no placeholder for a variable whose default is null", () => {
    const web: typeof roles = [{ name: 'web', description: '', image_types: ['lxc'], os_families: ['ubuntu'], variables: { site_title: { description: 'Title', default: null } } } as never];
    const spec: EnclaveSpec = { ...BANK, hosts: [{ name: 'www', segment: 'hq-dmz', image: 'grayspace-ubuntu-lxc', roles: ['web'] }] };
    render(<RoleVariables spec={spec} roles={web} images={images} disabled={false} onChange={() => undefined} />);
    fireEvent.click(screen.getByRole('button', { name: /Role variables/ }));
    expect(screen.getByLabelText('web site_title')).toHaveAttribute('placeholder', '');
  });

  it("takes a host's own client_url for one whose image has no client built in", () => {
    const ws = (name: string, image: string, own?: string) =>
      ({ name, segment: 'hq-lan', image, roles: ['ghosts-client'], ...(own ? { role_vars: { 'ghosts-client': { client_url: own } } } : {}) });
    const of = (...hosts: ReturnType<typeof ws>[]): EnclaveSpec => ({ ...BANK, hosts, role_vars: { 'ghosts-client': { api_url: 'http://ghosts:5000/api' } } });
    expect(missingRoleVars(of(ws('a', 'grayspace-ubuntu-lxc', 'http://x/c.zip'), ws('b', 'grayspace-ghosts-lxc')), roles, images)).toEqual([]);
    // One host without, while another sets its own: that host's to set
    expect(missingRoleVars(of(ws('a', 'grayspace-ubuntu-lxc', 'http://x/c.zip'), ws('b', 'grayspace-ubuntu-lxc'), ws('c', 'grayspace-ghosts-lxc')), roles, images))
      .toEqual(['b: ghosts-client.client_url']);
  });

  it('says which image has it built in, while client_url is missing', () => {
    const { rerender } = render(<RoleVariables spec={ghosts('grayspace-ubuntu-lxc')} roles={roles} images={images} disabled={false} onChange={() => undefined} />);
    expect(screen.getByText('1 required value not set')).toBeInTheDocument();
    expect(screen.getByRole('note')).toHaveTextContent('Needed for ws. grayspace-ghosts-lxc has it built in: hosts on it need none.');
    rerender(<RoleVariables spec={ghosts('grayspace-ghosts-lxc')} roles={roles} images={images} disabled={false} onChange={() => undefined} />);
    expect(screen.getByText('1 role, all set')).toBeInTheDocument();
    expect(screen.queryByRole('note')).toBeNull();
  });
});

describe('the builder', () => {
  it('starts on the shipped versions with their preflight', async () => {
    serve();
    wizard('core');
    expect(await screen.findByText('grayspace/2026.11')).toBeInTheDocument();
    expect(screen.getByText('134 routers')).toBeInTheDocument();
    expect(await screen.findByText('Ready to deploy')).toBeInTheDocument();
    expect(screen.getByText(/Nothing is deployed on ex1 yet/)).toBeInTheDocument();
  });

  it('sets the router password, then checks again', async () => {
    const calls = serve((url, init) => (init?.method === 'PATCH' && url.endsWith('/api/v1/deployments/ex1')
      ? { body: deployment('ex1', { secrets: ['router_password'] }) } : undefined));
    wizard('core');
    expect(await screen.findByText('not set')).toBeInTheDocument();
    const set = screen.getByRole('button', { name: 'Set' });
    fireEvent.change(screen.getByLabelText('Router password'), { target: { value: 'abc' } });
    expect(screen.getByText('At least 5 characters')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Router password'), { target: { value: 's3cret;)(*&' } });
    fireEvent.change(screen.getByLabelText('Confirm router password'), { target: { value: 's3cret;)(*' } });
    expect(screen.getByText("The passwords don't match")).toBeInTheDocument();
    expect(set).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Confirm router password'), { target: { value: 's3cret;)(*&' } });
    const checked = calls.filter((c) => c.url.includes('/core/preflight')).length;
    await act(async () => fireEvent.click(set));
    const patch = calls.find((c) => c.init?.method === 'PATCH')!;
    expect(JSON.parse(String(patch.init!.body))).toEqual({ router_password: 's3cret;)(*&' });
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    await waitFor(() => expect(calls.filter((c) => c.url.includes('/core/preflight')).length).toBeGreaterThan(checked));
  });

  it("locks the router password once the core is deployed, while that can't be told, and without build access", async () => {
    serve();
    const { unmount } = wizard('core', deployment('ex1', { secrets: ['router_password'], core: { status: 'healthy' } }));
    expect(await screen.findByText('set')).toBeInTheDocument();
    expect(screen.getByLabelText('Router password')).toBeDisabled();
    expect(screen.getByText(/destroy it to change the password/)).toBeInTheDocument();
    unmount();
    const { unmount: unmount2 } = wizard('base', deployment('ex1', { my_access: ['read', 'operate'] }));
    expect(await screen.findByLabelText('Router password')).toBeDisabled();
    unmount2();
    wizard('base', deployment('ex1', { name: 'Exercise 1', core: { status: 'unreachable' }, summary: null }));
    expect(await screen.findByLabelText('Router password')).toBeDisabled();
    expect(screen.getByText("Can't reach Exercise 1's backend. Its status is unknown until it responds. An admin can check the server logs.")).toBeInTheDocument();
    expect(screen.getByText(/Can't reach the deployment's backend, so the password can't be changed/)).toBeInTheDocument();
  });

  it('previews a version: its map, and its ISPs with their routers', async () => {
    const router = (id: string, isp: string, location: string) => ({ type: 'Feature', id, geometry: { type: 'Point', coordinates: [0, 0] }, properties: { id, kind: 'router', isp, asn: 1, location } });
    serve((url) => (url.includes('/api/v1/core/preview?version=grayspace%2F2026.11&scope=full')
      ? { body: { type: 'FeatureCollection', features: [router('lum-chi', 'Lumen', 'Chicago'), router('lum-nyc', 'Lumen', 'New York'), router('ntt-tok', 'NTT', 'Tokyo')] } } : undefined));
    wizard('core');
    fireEvent.click(await screen.findByRole('button', { name: 'Preview' }));
    expect(await screen.findByTestId('preview-map')).toHaveTextContent('3 features');
    expect(screen.getByText('Lumen').closest('tr')!).toHaveTextContent('Lumen122');
    expect(screen.getByText(/2 ISPs · 3 routers · 0 links/)).toBeInTheDocument();
  });

  it('saves the draft when moving on, with the chosen enclaves and their prefixes', async () => {
    const calls = serve();
    wizard('enclaves');
    fireEvent.click(await screen.findByLabelText('Build meridian-bank'));
    fireEvent.change(screen.getByLabelText('meridian-bank prefix'), { target: { value: 'bank' } });
    fireEvent.click(screen.getByRole('button', { name: 'Next: DNS' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/v1/draft') && c.init?.method === 'PUT')).toBe(true));
    const put = calls.find((c) => c.url.endsWith('/api/v1/draft') && c.init?.method === 'PUT')!;
    expect(JSON.parse(String(put.init?.body))).toEqual({ core: { version: 'grayspace/2026.11', scope: 'full', configure: true }, enclaves: [{ slug: 'meridian-bank', prefix: 'bank', version: null }] });
  });

  it('checks each enclave as the draft\'s instance, so the one already built is not a conflict', async () => {
    const calls = serve((url) => (url.endsWith('/api/v1/draft')
      ? { body: { core: { version: 'grayspace/2026.11', scope: 'full', configure: true }, enclaves: [{ slug: 'meridian-bank', prefix: 'mb', version: null }] } } : undefined));
    wizard('enclaves');
    const validations = () => calls.filter((c) => c.url.includes('/api/v1/enclaves/meridian-bank/validate')).map((c) => c.url);
    await waitFor(() => expect(validations().some((u) => u.includes('instance=mb'))).toBe(true));
    fireEvent.change(await screen.findByLabelText('meridian-bank prefix'), { target: { value: 'bank' } });
    await waitFor(() => expect(validations().some((u) => u.includes('instance=bank'))).toBe(true));
  });

  it('deploys from Review as one rollout', async () => {
    const calls = serve((url, init) => (url.endsWith('/api/v1/deploy') && init?.method === 'POST'
      ? { status: 202, body: { instance: null, job: { id: 'r1', kind: 'rollout', target: 'deployment', state: 'queued', stages: ['base', 'create:mb'], stage: null, created: new Date().toISOString(), children: [], stage_titles: {} } } }
      : url.endsWith('/api/v1/jobs/r1') ? { body: { id: 'r1', kind: 'rollout', target: 'deployment', state: 'running', stages: ['base', 'create:mb'], stage: 'base', created: new Date().toISOString(), started: new Date().toISOString(), children: [], result: { children: {} }, stage_titles: { base: 'Deploy or update the core', 'create:mb': 'Create instance mb' } } }
        : undefined));
    wizard('review');
    const button = await screen.findByRole('button', { name: 'Deploy the core and 1 enclave' });
    await act(async () => { fireEvent.click(button); });
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/v1/deploy') && c.init?.method === 'POST')).toBe(true));
    expect(await screen.findByText('Create instance mb')).toBeInTheDocument();
  });

  describe('Review, under each enclave', () => {
    const wan = { router: 'lum-chi', isp: 'Lumen', asn: 3356, location: 'Chicago', customer_net: '209.151.130.0/24', bridge: 'v332', ip: '209.151.130.2', gateway: '209.151.130.1' };
    const planned = (name: string, extra: object = {}) => ({ name, hostname: `mb-${name}`, site: 'hq', segment: 'hq-lan', ip: `192.168.0.${10 + Number(name.slice(-2))}`, public_ip: null, image: 'grayspace-ubuntu-lxc', roles: [], fqdns: [], ...extra });
    const PREVIEW = {
      sites: [{ name: 'hq', edge: 'mb-hq-edge', routed: false, public_prefix: null, wans: [wan], segments: [{ name: 'hq-lan', cidr: '192.168.0.0/24', gateway: '192.168.0.1' }] }],
      hosts: [planned('web01', { roles: ['web'], public_ip: '209.151.130.3', fqdns: ['www.bank.com'] }), ...[2, 3, 4, 5, 6, 7].map((n) => planned(`ws-0${n}`))],
    };
    const SPEC = { ...BANK, dns: { domains: [{ domain: 'bank.com', hosting_server: 'dns-cloudflare' }], records: [{ name: 'www.bank.com', host: 'web01' }, { name: 'bank.com', type: 'TXT', data: 'v=spf1 -all' }] },
      tls: [{ host: 'web01', names: ['www.bank.com'], ca: 'ca-graytrust' }] };
    const review = (action: string, checked = 'sha256:1') => {
      const calls = serve((url, init) => (url.endsWith('/api/v1/draft') && !init?.method
        ? { body: { core: { version: 'grayspace/2026.11', scope: 'full', configure: true }, enclaves: [{ slug: 'meridian-bank', prefix: 'mb', version: 'sha256:1' }] } }
        : url.endsWith('/api/v1/enclaves/meridian-bank') ? { body: { slug: 'meridian-bank', kind: 'slice', description: '', versions: [], instances: [], spec: SPEC } }
          : url.includes('/validate') ? { body: { valid: true, version: checked, findings: [], preview: PREVIEW } }
            : url.endsWith('/api/v1/deploy/plan') ? { body: { core: { action: 'none', deployed: { name: 'grayspace/2026.11', scope: 'full' }, version: 'grayspace/2026.11', scope: 'full', configure: true },
              instances: [{ id: 'mb', slug: 'meridian-bank', version: 'sha256:1', action, state: action === 'keep' ? 'ready' : null }], unmanaged: [], problems: [], stages: [], changes: action !== 'keep', capacity: CAPS.capacity } }
              : undefined));
      wizard('review');
      return calls;
    };

    it('lists what it creates: each edge router, the hosts with planned addresses and roles, DNS and certificates', async () => {
      const calls = review('create');
      const edge = (await screen.findByText('mb-hq-edge', undefined, { timeout: 3000 })).closest('.gs-edge') as HTMLElement;
      expect(within(edge).getByText('Uplink').nextElementSibling).toHaveTextContent('209.151.130.2 → lum-chi (Lumen, Chicago)');
      expect(within(edge).getByText('NAT')).toBeInTheDocument();
      expect(within(edge).queryByRole('button', { name: 'Console' })).toBeNull();
      const web = screen.getAllByRole('cell', { name: 'mb-web01' })[0].closest('tr') as HTMLElement;
      expect(web).toHaveTextContent('mb-web01hq · hq-lan192.168.0.11 · 209.151.130.3 publicgrayspace-ubuntu-lxcweb');
      // Long lists start with their first rows
      expect(screen.getByRole('cell', { name: 'mb-ws-05' })).toBeInTheDocument();
      expect(screen.queryByRole('cell', { name: 'mb-ws-06' })).toBeNull();
      fireEvent.click(screen.getByRole('button', { name: 'Show all 7 hosts' }));
      expect(screen.getByRole('cell', { name: 'mb-ws-07' })).toBeInTheDocument();
      // DNS and certificates are the spec's; a record that names a host gets its reachable address
      expect(screen.getByText('bank.com', { selector: 'span' }).parentElement).toHaveTextContent('bank.com on dns-cloudflare');
      expect(screen.getAllByRole('cell', { name: 'www.bank.com' })[0].closest('tr')).toHaveTextContent('www.bank.comA209.151.130.3 (mb-web01)');
      expect(screen.getByRole('cell', { name: 'v=spf1 -all' })).toBeInTheDocument();
      expect(screen.getByRole('cell', { name: 'ca-graytrust' }).closest('tr')).toHaveTextContent('mb-web01www.bank.comca-graytrust');
      // From the validation the builder already runs: once for the enclave
      expect(calls.filter((c) => c.url.includes('/validate') && c.url.includes('instance=mb'))).toHaveLength(1);
      expect(calls.some((c) => c.url.includes('/api/v1/instances'))).toBe(false);
    });

    it('draws its planned network when asked, as a picture with nothing to select', async () => {
      review('create');
      await screen.findByText('mb-hq-edge', undefined, { timeout: 3000 });
      expect(screen.queryByRole('group', { name: 'Planned network of meridian-bank' })).toBeNull();
      fireEvent.click(screen.getByRole('button', { name: 'Show the network' }));
      const drawn = screen.getByRole('group', { name: 'Planned network of meridian-bank' });
      expect(within(drawn).getByRole('img', { name: 'Core router lum-chi, Lumen, Chicago' })).toBeInTheDocument();
      expect(within(drawn).getByRole('img', { name: /^Edge router mb-hq-edge, site hq, NAT, uplink 209.151.130.2 to lum-chi/ })).toBeInTheDocument();
      expect(within(drawn).getByRole('img', { name: 'Host mb-web01, on hq-lan, roles web, 192.168.0.11, public 209.151.130.3' })).toBeInTheDocument();
      expect(within(drawn).getAllByRole('img', { name: /^Host / })).toHaveLength(7);  // all of them, not the list's first rows
      expect(within(drawn).queryByRole('button')).toBeNull();
      fireEvent.click(screen.getByRole('button', { name: 'Hide the network' }));
      expect(screen.queryByRole('group', { name: 'Planned network of meridian-bank' })).toBeNull();
    });

    it('keeps it folded for an instance the plan keeps, with a link to its page', async () => {
      review('keep');
      const summary = await screen.findByText('What it is made of', undefined, { timeout: 3000 });
      expect(summary.closest('details')).not.toHaveAttribute('open');
      expect(screen.getByRole('link', { name: 'its page' })).toHaveAttribute('href', '/d/ex1/enclaves/mb');
    });

    it("shows nothing when the plan builds another version than the one checked", async () => {
      const calls = review('create', 'sha256:2');
      await waitFor(() => expect(calls.some((c) => c.url.includes('/validate'))).toBe(true), { timeout: 3000 });
      await screen.findByText('+ create');
      await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
      expect(screen.queryByText('mb-hq-edge')).toBeNull();
    });
  });

  it("shows a failed rollout only while retrying it would deploy the draft", async () => {
    const failed = { id: 'r0', kind: 'rollout', target: 'deployment', state: 'failed', stages: ['create:old'], stage: 'create:old', error: 'Instance old is destroyed',
      created: new Date().toISOString(), children: [], result: { children: {} }, stage_titles: { 'create:old': 'Create instance old' } };
    const plan = (resumable: string | null) => (url: string) => (url.includes('/api/v1/jobs?') ? { body: [failed] }
      : url.endsWith('/api/v1/jobs/r0') ? { body: failed }
        : url.endsWith('/api/v1/deploy/plan') ? { body: { core: { action: 'none', deployed: { name: 'grayspace/2026.11', scope: 'full' }, version: 'grayspace/2026.11', scope: 'full', configure: true },
          instances: [], unmanaged: [], problems: [], stages: [], changes: false, capacity: CAPS.capacity, resumable_rollout: resumable } } : undefined);
    serve(plan(null));
    const view = wizard('review');
    expect(await screen.findByText('Nothing to change.')).toBeInTheDocument();
    expect(screen.queryByText('Instance old is destroyed')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Retry/ })).not.toBeInTheDocument();
    view.unmount();

    serve(plan('r0'));
    wizard('review');
    expect(await screen.findByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.getByText('Instance old is destroyed')).toBeInTheDocument();
  });

  it('says changes are pending instead of the last deploy\'s "succeeded"', async () => {
    const done = { id: 'r0', kind: 'rollout', target: 'deployment', state: 'succeeded', stages: ['base'], stage: null, created: new Date().toISOString(),
      finished: new Date().toISOString(), children: [], result: { children: {} }, stage_titles: { base: 'Deploy or update the core' } };
    const plan = (changes: boolean) => (url: string) => (url.includes('/api/v1/jobs?') ? { body: [done] }
      : url.endsWith('/api/v1/jobs/r0') ? { body: done }
        : url.endsWith('/api/v1/deploy/plan') ? { body: { core: { action: 'none', deployed: { name: 'grayspace/2026.11', scope: 'full' }, version: 'grayspace/2026.11', scope: 'full', configure: true },
          instances: changes ? [{ id: 'mb', slug: 'meridian-bank', action: 'create', version: 'sha256:1', state: null }] : [], unmanaged: [], problems: [],
          stages: changes ? ['create:mb'] : [], changes, capacity: CAPS.capacity, resumable_rollout: null } } : undefined);
    serve(plan(true));
    const view = wizard('review');
    expect(await screen.findByText('Changes pending')).toBeInTheDocument();
    expect(screen.getByText(/Last deploy succeeded just now/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'job r0' })).toHaveAttribute('href', '/d/ex1/jobs/r0');
    expect(screen.queryByText('succeeded')).not.toBeInTheDocument();
    view.unmount();

    serve(plan(false));
    wizard('review');
    expect(await screen.findByText('Nothing to change.')).toBeInTheDocument();
    expect(screen.queryByText('Changes pending')).not.toBeInTheDocument();
    expect(await screen.findByText('succeeded')).toBeInTheDocument();
  });

  it('deletes an enclave from the library and the draft', async () => {
    const calls = serve((url, init) => (init?.method === 'DELETE' ? { status: 204 }
      : url.endsWith('/api/v1/enclaves') ? { body: [{ slug: 'meridian-bank', kind: 'slice', description: 'A bank', versions: [{ version: 'sha256:1', created: '' }], instances: [] }] }
        : undefined));
    jest.spyOn(window, 'confirm').mockReturnValue(true);
    wizard('enclaves');
    fireEvent.click(await screen.findByLabelText('Build meridian-bank'));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Delete meridian-bank' })); });
    expect(calls.some((c) => c.url.endsWith('/api/v1/enclaves/meridian-bank') && c.init?.method === 'DELETE')).toBe(true);
    expect(screen.queryByLabelText('Build meridian-bank')).not.toBeInTheDocument();
  });

  it("can't delete an enclave with instances", async () => {
    serve((url) => (url.endsWith('/api/v1/enclaves') ? { body: [{ slug: 'meridian-bank', kind: 'slice', description: '', versions: [], instances: ['mb'] }] } : undefined));
    wizard('enclaves');
    expect(await screen.findByRole('button', { name: 'Delete meridian-bank' })).toBeDisabled();
  });

  it('is read-only with use access', async () => {
    serve();
    wizard('enclaves', deployment('ex1', { my_access: ['read', 'operate'] }));
    expect(await screen.findByLabelText('Build meridian-bank')).toBeDisabled();
    expect(screen.getByText(/building needs build access/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '＋ New enclave' })).not.toBeInTheDocument();
  });
});

describe('published enclaves', () => {
  const HOSPITAL: EnclaveSpec = { ...BANK, slug: 'city-hospital', prefix: 'ch', description: 'A hospital' };
  const version = (number: number, extra = {}) => ({ number, version: `sha256:h${number}`, published_by: 'blake', published: '2026-12-01T10:00:00+00:00',
    note: number === 2 ? 'With the lab network' : '', core: 'grayspace/2026.11', scope: 'full', deployment: 'ex2', description: 'A hospital', sites: 1, hosts: 1, ...extra });
  const published = (slug = 'city-hospital', versions = [version(2), version(1)]) => ({ slug, publisher: 'blake', mine: false, latest: versions[0].number, versions });
  const summary = (slug: string, from: string, number: number) => ({ slug, kind: 'slice', description: 'A hospital', latest: `sha256:h${number}`,
    library: { slug: from, number }, versions: [{ version: `sha256:h${number}`, created: '', library: { slug: from, number } }], instances: [] });
  const body = (c: { init?: RequestInit }) => JSON.parse(String(c.init!.body));

  /** The server's library, and a deployment that stores what it is given: copied[slug] is the published enclave and version it has. */
  const library = (list: unknown[], copied: Record<string, [string, number]> = {}, extra: Parameters<typeof serve>[0] = () => undefined) => serve((url, init) => {
    const answer = extra(url, init);
    if (answer) return answer;
    if (url.endsWith('/api/v1/library/enclaves')) return { body: list };
    const found = url.match(/\/api\/v1\/library\/enclaves\/([a-z-]+)\/versions\/(\d+)(\/use)?$/);
    if (found && found[3]) {
      const slug = body({ init }).store_as || found[1];
      copied[slug] = [found[1], Number(found[2])];
      return { body: { deployment: 'ex1', slug, version: `sha256:h${found[2]}`, created: true, library: { slug: found[1], number: Number(found[2]) }, findings: [] } };
    }
    if (found) return { body: { ...version(Number(found[2])), slug: found[1], spec: { ...HOSPITAL, slug: found[1] } } };
    const own = [{ slug: 'meridian-bank', kind: 'slice', description: 'A bank', versions: [{ version: 'sha256:1', created: '' }], instances: [] }];
    if (url.endsWith('/api/v1/enclaves')) return { body: [...own, ...Object.entries(copied).map(([slug, [from, n]]) => summary(slug, from, n))] };
    const stored = Object.keys(copied).find((slug) => url.endsWith(`/api/v1/enclaves/${slug}`));
    if (stored) return { body: { ...summary(stored, ...copied[stored]), version: `sha256:h${copied[stored][1]}`, spec: { ...HOSPITAL, slug: stored } } };
    if (init?.method === 'PUT' && url.includes('/api/v1/enclaves/')) return { body: { slug: body({ init }).slug, version: 'sha256:1', created: true, findings: [] } };
    return undefined;
  });

  it('are listed with their versions, checked against this core, and added as a copy the draft pins', async () => {
    const calls = library([published()]);
    wizard('enclaves');
    fireEvent.click(await screen.findByRole('button', { name: 'Open published city-hospital' }));
    expect(screen.getByText('With the lab network').parentElement)
      .toHaveTextContent(/Published by blake on .* from ex2 · 1 sites · 1 hosts · valid on grayspace\/2026.11 when published/);
    expect(await screen.findByText('Valid')).toBeInTheDocument();
    const checked = calls.find((c) => c.url.includes('/api/v1/enclaves/city-hospital/validate'))!;
    expect(checked.url).toContain('core=grayspace%2F2026.11');
    expect(checked.url).toContain('core_only=true');
    // An older version is one choice away
    fireEvent.change(screen.getByLabelText('city-hospital version'), { target: { value: '1' } });
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/library/enclaves/city-hospital/versions/1'))).toBe(true));
    fireEvent.change(screen.getByLabelText('city-hospital version'), { target: { value: '2' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add' })); });
    const use = calls.find((c) => c.url.endsWith('/library/enclaves/city-hospital/versions/2/use'))!;
    expect(body(use)).toEqual({ deployment: 'ex1' });
    // It is the deployment's now: chosen, read-only, and said to be a copy
    expect(await screen.findByLabelText('Build city-hospital')).toBeChecked();
    expect(screen.getByText('Published v2')).toBeInTheDocument();
    expect(screen.getByText('A copy of the published city-hospital, version 2')).toBeInTheDocument();
    expect(screen.getAllByLabelText('Host name')[0]).toBeDisabled();
    expect(screen.getByText('In this deployment')).toBeInTheDocument();
    // Without publishing rights (no builder signed in here), nothing is offered to publish
    expect(screen.queryByRole('button', { name: 'Publish meridian-bank' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Next: DNS' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/v1/draft') && c.init?.method === 'PUT')).toBe(true));
    expect(body(calls.find((c) => c.url.endsWith('/api/v1/draft') && c.init?.method === 'PUT')!).enclaves)
      .toEqual([{ slug: 'city-hospital', prefix: 'ch', version: 'sha256:h2' }]);
    // The copy was stored by the server: the builder saved no spec
    expect(calls.some((c) => c.init?.method === 'PUT' && c.url.includes('/api/v1/enclaves/'))).toBe(false);
  });

  it('asks for another name when the deployment has the slug for something else', async () => {
    const calls = library([published('meridian-bank')]);
    wizard('enclaves');
    fireEvent.click(await screen.findByRole('button', { name: 'Open published meridian-bank' }));
    const name = screen.getByLabelText('This deployment has an enclave named meridian-bank already. Name the copy:');
    expect(name).toHaveValue('meridian-bank-2');
    fireEvent.change(name, { target: { value: 'meridian-bank' } });
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled();
    fireEvent.change(name, { target: { value: 'their-bank' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add' })); });
    expect(body(calls.find((c) => c.url.endsWith('/versions/2/use'))!)).toEqual({ deployment: 'ex1', store_as: 'their-bank' });
    expect(await screen.findByLabelText('Build their-bank')).toBeChecked();
    expect(screen.getByText('In this deployment as their-bank')).toBeInTheDocument();
  });

  it('says why the server refused a copy', async () => {
    library([published()], {}, (url) => (url.endsWith('/use') ? { status: 409, body: { detail: "An enclave 'city-hospital' is here already" } } : undefined));
    wizard('enclaves');
    fireEvent.click(await screen.findByRole('button', { name: 'Open published city-hospital' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add' })); });
    expect(await screen.findByText("An enclave 'city-hospital' is here already")).toBeInTheDocument();
    expect(screen.queryByLabelText('Build city-hospital')).not.toBeInTheDocument();
  });

  it('offers a newer version to a copy, and Customize makes an enclave of your own from it', async () => {
    const calls = library([published()], { 'city-hospital': ['city-hospital', 1] }, (url) => (url.endsWith('/api/v1/draft')
      ? { body: { core: { version: 'grayspace/2026.11', scope: 'full', configure: true }, enclaves: [{ slug: 'city-hospital', prefix: 'hosp', version: 'sha256:h1' }] } } : undefined));
    wizard('enclaves');
    expect(await screen.findByText('Published v1')).toBeInTheDocument();
    expect(screen.getByText('v1 here')).toBeInTheDocument();
    // A copy can be removed from the deployment, though not edited
    expect(screen.getByRole('button', { name: 'Delete city-hospital' })).toBeEnabled();
    expect(screen.getAllByLabelText('Host name')[0]).toBeDisabled();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Use v2' })); });
    expect(calls.some((c) => c.url.endsWith('/library/enclaves/city-hospital/versions/2/use'))).toBe(true);
    expect(await screen.findByText('Published v2')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Use v2' })).not.toBeInTheDocument();
    // Customize: an editable enclave under a new slug, in the draft in the copy's place
    fireEvent.click(screen.getByRole('button', { name: 'Customize' }));
    expect(screen.getByLabelText('Slug of your copy')).toHaveValue('city-hospital-custom');
    fireEvent.change(screen.getByLabelText('Slug of your copy'), { target: { value: 'my-hospital' } });
    fireEvent.click(screen.getByRole('button', { name: 'Make my copy' }));
    expect(screen.getByLabelText('Build my-hospital')).toBeChecked();
    expect(screen.getByLabelText('Build city-hospital')).not.toBeChecked();
    expect(screen.getAllByLabelText('Host name')[0]).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Next: DNS' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/v1/draft') && c.init?.method === 'PUT')).toBe(true));
    const stored = calls.find((c) => c.init?.method === 'PUT' && c.url.endsWith('/api/v1/enclaves/my-hospital'))!;
    expect(body(stored)).toMatchObject({ slug: 'my-hospital', prefix: 'ch' });
    expect(body(calls.find((c) => c.url.endsWith('/api/v1/draft') && c.init?.method === 'PUT')!).enclaves).toEqual([{ slug: 'my-hospital', prefix: 'hosp', version: 'sha256:1' }]);
  });

  describe('publishing', () => {
    const DRY = { slug: 'meridian-bank', number: 1, version: 'sha256:1', core: 'grayspace/2026.11', scope: 'full', valid: true, findings: [], published: null,
      sensitive: [{ path: 'role_vars.ad-dc.admin_password', kind: 'secret', value: null, count: 1 },
        { path: 'role_vars.ghosts-client.timeline', kind: 'address', value: 'http://10.4.0.20:5000/api', count: 3 }] };
    const signedIn = (role: 'builder' | 'user', extra: Parameters<typeof serve>[0] = () => undefined) => {
      setToken('gss_t');
      const calls = library([], {}, (url, init) => extra(url, init) || (url.endsWith('/api/v1/me') ? { body: me(role, 'blake') }
        : url.includes('/api/v1/library/enclaves?dry_run=true') ? { body: DRY }
          : url.endsWith('/api/v1/library/enclaves') && init?.method === 'POST' ? { status: 201, body: { ...DRY, published: version(1) } } : undefined));
      render(<MemoryRouter future={ROUTER_FUTURE}><AuthProvider><DeploymentsProvider><BuildWizard deployment={deployment('ex1')} step="enclaves" /></DeploymentsProvider></AuthProvider></MemoryRouter>);
      return calls;
    };
    afterEach(() => clearToken());

    it('shows what looks like a secret or a site address first, then publishes with the note', async () => {
      const calls = signedIn('builder');
      fireEvent.click(await screen.findByRole('button', { name: 'Publish meridian-bank' }));
      expect(await screen.findByText(/Everyone who signs in to this GraySpace can read a published enclave/)).toBeInTheDocument();
      expect(await screen.findByText('Version 1 of meridian-bank, not published before.')).toBeInTheDocument();
      expect(screen.getByText('role_vars.ad-dc.admin_password').closest('div')).toHaveTextContent('looks like a secret');
      expect(screen.getByText('role_vars.ghosts-client.timeline').closest('div')).toHaveTextContent('an address http://10.4.0.20:5000/api (3 values)');
      const dry = calls.find((c) => c.url.includes('dry_run=true'))!;
      expect(body(dry)).toEqual({ deployment: 'ex1', slug: 'meridian-bank' });
      fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'As built for the spring exercise' } });
      await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Publish' })); });
      const post = calls.find((c) => c.url.endsWith('/api/v1/library/enclaves') && c.init?.method === 'POST')!;
      expect(body(post)).toEqual({ deployment: 'ex1', slug: 'meridian-bank', note: 'As built for the spring exercise' });
      await waitFor(() => expect(screen.queryByLabelText('Publish as')).not.toBeInTheDocument());
    });

    it("can't publish a spec with errors, or under a slug that is someone else's", async () => {
      const calls = signedIn('builder', (url, init) => (!url.includes('dry_run=true') ? undefined
        : body({ init }).publish_as === 'city-hospital' ? { status: 403, body: { detail: "'city-hospital' was published by cara: only they and admins publish new versions of it" } }
          : { body: { ...DRY, valid: false, sensitive: [], findings: [{ code: 'UNKNOWN_IMAGE', severity: 'error', path: 'hosts[0].image', message: "No image 'nope'" }] } }));
      fireEvent.click(await screen.findByRole('button', { name: 'Publish meridian-bank' }));
      expect(await screen.findByText("No image 'nope'")).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Publish' })).toBeDisabled();
      // What is published is what is stored: the unsaved draft was saved first
      expect(calls.some((c) => c.url.endsWith('/api/v1/draft') && c.init?.method === 'PUT')).toBe(true);
      fireEvent.change(screen.getByLabelText('Publish as'), { target: { value: 'city-hospital' } });
      expect(await screen.findByText(/was published by cara/)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Publish' })).toBeDisabled();
      expect(calls.some((c) => c.url.endsWith('/api/v1/library/enclaves') && c.init?.method === 'POST')).toBe(false);
    });

    it('is for builders and admins', async () => {
      signedIn('user');
      expect(await screen.findByLabelText('Build meridian-bank')).toBeInTheDocument();
      await waitFor(() => expect((global.fetch as jest.Mock).mock.calls.some(([u]) => String(u).endsWith('/api/v1/me'))).toBe(true));
      expect(screen.queryByRole('button', { name: 'Publish meridian-bank' })).not.toBeInTheDocument();
    });
  });
});
