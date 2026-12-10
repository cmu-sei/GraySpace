import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { AuthProvider } from '../../auth/AuthProvider';
import { setToken } from '../../services/auth';
import { DeploymentsProvider } from '../../shell/DeploymentsProvider';
import { ROUTER_FUTURE } from '../../shell/router';
import { deployment, fakeServer, me, SilentWebSocket } from '../../testing';
import { Deployment } from '../../types/control';
import { CatalogImage, CatalogRole } from '../../types/slices';
import { AdminPage } from './AdminPage';
import { releasesOf } from './CatalogPage';

const image = (name: string, type: CatalogImage['type'], os_family: string, os_version: string | null, extra: Partial<CatalogImage> = {}): CatalogImage => ({
  name, type, os_family, os_version, source: `https://x/${name}.tar.zst`, cores: 1, memory: 1024, disk: 8, features: [], description: '', origin: 'shipped', ...extra,
});

const IMAGES = [
  image('grayspace-alpine', 'lxc', 'alpine', '3.24', { memory: 256, disk: 4, description: 'GraySpace Alpine: routers; core services and enclave edges' }),
  image('grayspace-debian-lxc', 'lxc', 'debian', '13'),
  image('grayspace-kali-desktop', 'lxc', 'kali', '2026.3', { features: ['desktop'], description: 'GraySpace Kali desktop: Burp Suite; Wireshark' }),
  image('grayspace-ubuntu-lxc', 'lxc', 'ubuntu', '24.04'),
  image('grayspace-ubuntu-vm', 'vm', 'ubuntu', '24.04', { cores: 2, memory: 2048, disk: 16, description: 'GraySpace Ubuntu VM: QEMU guest agent' }),
  image('ghosts-pandora', 'oci', 'oci', null, { source: 'docker.io/dustinupdyke/ghosts-pandora:latest' }),
  image('win2022', 'vm', 'windows', '2022', { source: 'template:9002', origin: 'local' }),
];

const ROLES: CatalogRole[] = [
  { name: 'dns', description: 'A site DNS server', os_families: ['ubuntu', 'debian'], variables: { zone: { description: 'The internal zone', required: false } } },
  { name: 'ad-dc', description: 'A Samba AD domain controller', os_families: ['ubuntu', 'debian'], image_types: ['vm'],
    variables: { realm: { description: 'The Kerberos realm', required: true } } },
  { name: 'ghosts-client', description: 'A GHOSTS client', os_families: ['ubuntu', 'kali', 'windows'], variables: {} },
];

beforeEach(() => {
  (global as unknown as { WebSocket: unknown }).WebSocket = SilentWebSocket;
  setToken('gss_t');
});

type Answer = { status?: number; body?: unknown } | undefined;

const app = (deployments: Deployment[] = [deployment('ex1'), deployment('ex2', { default: true })], extra: (url: string) => Answer = () => undefined) => {
  const calls = fakeServer((url) => {
    const answer = extra(url);
    if (answer) return answer;
    if (url.endsWith('/api/v1/me')) return { body: me('admin') };
    if (url.endsWith('/api/v1/deployments')) return { body: deployments };
    if (url.endsWith('/api/v1/images')) return { body: IMAGES };
    if (url.endsWith('/api/v1/roles')) return { body: ROLES };
    return undefined;
  });
  render(
    <MemoryRouter future={ROUTER_FUTURE} initialEntries={['/admin/catalog']}>
      <AuthProvider><DeploymentsProvider>
        <Routes><Route path="/admin/:tab" element={<AdminPage />} /></Routes>
      </DeploymentsProvider></AuthProvider>
    </MemoryRouter>,
  );
  return calls;
};

describe('the catalog releases', () => {
  it('puts an OS release on one row with its LXC and VM images, by group', () => {
    const releases = releasesOf(IMAGES.filter((i) => i.origin === 'shipped'));
    expect(releases.map((r) => `${r.group} ${r.label} ${r.version}`)).toEqual([
      'server Ubuntu 24.04', 'server Debian 13', 'desktop Kali desktop 2026.3', 'app ghosts-pandora latest', 'infra Alpine 3.24',
    ]);
    expect(releases[0].images.map((i) => i.type)).toEqual(['lxc', 'vm']);
  });

  it("shows no version for a container pinned by digest", () => {
    const [pinned] = releasesOf([image('app', 'oci', 'oci', null, { source: 'docker.io/org/app@sha256:abc123' })]);
    expect(pinned.version).toBe('');
  });
});

describe('Admin > Images & roles', () => {
  it('reads the default running deployment, with no deployment picker', async () => {
    const calls = app();
    expect(await screen.findByRole('option', { name: /Ubuntu 24\.04/ })).toBeInTheDocument();
    expect(calls.some((c) => c.url.endsWith('/deployments/ex2/api/v1/images'))).toBe(true);
    expect(screen.queryByLabelText('Deployment')).not.toBeInTheDocument();
  });

  it("shows the selected release's images and the roles each takes", async () => {
    app();
    await screen.findByRole('option', { name: /Ubuntu 24\.04/ });
    const lxc = screen.getByTestId('image grayspace-ubuntu-lxc');
    const vm = screen.getByTestId('image grayspace-ubuntu-vm');
    expect(within(lxc).queryByText('ad-dc')).not.toBeInTheDocument();
    expect(within(vm).getByText('ad-dc')).toBeInTheDocument();
    expect(within(vm).getByText('2c · 2G · 16G')).toBeInTheDocument();
    expect(within(vm).getByText('QEMU guest agent')).toBeInTheDocument();
    expect(screen.queryByText(/shipped/i)).not.toBeInTheDocument();
  });

  it('shows a dash for the roles of an image that takes none', async () => {
    app();
    expect(await screen.findByText('Core Infrastructure')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('option', { name: /Alpine 3\.24/ }));
    const alpine = screen.getByTestId('image grayspace-alpine');
    expect(within(alpine).getByText('—')).toBeInTheDocument();
    expect(within(alpine).getByText('routers, core services and enclave edges')).toBeInTheDocument();
  });

  it('lists the roles with the images they run on and their required variables', async () => {
    app();
    await screen.findByRole('option', { name: /Ubuntu 24\.04/ });
    fireEvent.click(screen.getByRole('tab', { name: 'Roles' }));
    for (const header of ['Role', 'Function', 'Supported images']) expect(screen.getByRole('columnheader', { name: header })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /Variables \* required/ })).toBeInTheDocument();
    const adDc = screen.getByText('ad-dc').closest('tr')!;
    // Only Ubuntu's VM, and Debian has no VM here
    expect(within(adDc).getByText('Ubuntu')).toHaveTextContent('UbuntuVM');
    expect(within(adDc).queryByText(/Debian/)).not.toBeInTheDocument();
    expect(within(adDc).getByTitle('The Kerberos realm')).toHaveClass('required');
    const ghosts = screen.getByText('ghosts-client').closest('tr')!;
    expect(within(ghosts).getByText('Kali desktop')).toBeInTheDocument();
    expect(within(ghosts).queryByText(/Windows/)).not.toBeInTheDocument();
  });

  it('filters the list', async () => {
    app();
    await screen.findByRole('option', { name: /Ubuntu 24\.04/ });
    fireEvent.change(screen.getByLabelText('Filter images'), { target: { value: 'burp' } });
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([expect.stringContaining('Kali desktop')]);
    fireEvent.change(screen.getByLabelText('Filter images'), { target: { value: 'nothing' } });
    expect(screen.getByText('No images match.')).toBeInTheDocument();
  });

  it('moves the selection with the arrow keys, and keeps it across the tabs', async () => {
    app();
    const ubuntu = await screen.findByRole('option', { name: /Ubuntu 24\.04/ });
    expect(ubuntu).toHaveAttribute('tabindex', '0');
    expect(screen.getByRole('option', { name: /Debian 13/ })).toHaveAttribute('tabindex', '-1');
    fireEvent.keyDown(ubuntu, { key: 'ArrowDown' });
    const debian = screen.getByRole('option', { name: /Debian 13/ });
    expect(debian).toHaveAttribute('aria-selected', 'true');
    expect(debian).toHaveFocus();
    fireEvent.keyDown(debian, { key: 'End' });
    expect(screen.getByRole('option', { name: /Alpine 3\.24/ })).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('tab', { name: 'Roles' }));
    fireEvent.click(screen.getByRole('tab', { name: 'Images' }));
    expect(screen.getByRole('option', { name: /Alpine 3\.24/ })).toHaveAttribute('aria-selected', 'true');
  });

  it("leaves out a deployment's own images", async () => {
    app();
    await screen.findByRole('option', { name: /Ubuntu 24\.04/ });
    expect(screen.queryByRole('option', { name: /Windows/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Roles' }));
    expect(within(screen.getByText('ghosts-client').closest('tr')!).queryByText(/Windows/)).not.toBeInTheDocument();
  });

  it("shows the catalog's error", async () => {
    app(undefined, (url) => (url.endsWith('/api/v1/images') ? { status: 500, body: { detail: 'catalog unreadable' } } : undefined));
    expect(await screen.findByText(/catalog unreadable/)).toBeInTheDocument();
    expect(screen.queryByText('No images match.')).not.toBeInTheDocument();
  });

  it("shows the deployment list's error rather than saying none is running", async () => {
    app(undefined, (url) => (url.endsWith('/api/v1/deployments') ? { status: 500, body: { detail: 'registry unreadable' } } : undefined));
    expect(await screen.findByText(/registry unreadable/)).toBeInTheDocument();
    expect(screen.queryByText(/No deployment is running/)).not.toBeInTheDocument();
  });

  it('says so when no deployment is running', async () => {
    const calls = app([deployment('ex1', { worker: { state: 'stopped', restarts: 0 } })]);
    expect(await screen.findByText(/No deployment is running/)).toBeInTheDocument();
    expect(calls.some((c) => c.url.endsWith('/api/v1/deployments'))).toBe(true);
    expect(calls.some((c) => c.url.includes('/api/v1/images'))).toBe(false);
  });
});
