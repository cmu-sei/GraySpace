import React from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { ROUTER_FUTURE } from '../../shell/router';
import { apiService } from '../../services/api';
import { deployment, fakeServer } from '../../testing';
import { InstanceView, ManifestHost } from '../../types/slices';
import { EnclavesPage } from './EnclavesPage';

const ref = { slug: 'residential-customer', version: 'sha256:1' };
const host = (name: string, image: string, extra: Partial<ManifestHost> = {}): ManifestHost => ({
  name, hostname: `rc-${name}`, site: 'home', segment: 'home-lan', ip: '192.168.0.10', public_ip: null, mgmt_ip: '10.0.5.20',
  fqdns: [], roles: [], labels: {}, image, status: 'running', ...extra,
});
const view: InstanceView = {
  id: 'rc', slice: ref, enclave: ref, core: null, state: 'ready', dns: [], certificates: [],
  sites: [{
    name: 'home', router: 'rog-tor', isp: 'Rogers', location: 'Toronto', wan_ip: '64.231.0.2', routed: false, public_prefix: null,
    wans: [{ router: 'rog-tor', isp: 'Rogers', asn: 812, location: 'Toronto', customer_net: '64.231.0.0/24', bridge: 'v100', ip: '64.231.0.2', gateway: '64.231.0.1' }],
    edge: 'rc-home-edge', edge_host: { hostname: 'rc-home-edge', status: 'running', mgmt_ip: '10.0.5.9', image: 'grayspace-alpine' }, segments: [{ name: 'home-lan', cidr: '192.168.0.0/24', gateway: '192.168.0.1' }],
  }],
  hosts: [host('ws-01', 'grayspace-desktop'), host('ws-02', 'grayspace-desktop', { status: 'stopped' }), host('srv', 'grayspace-ubuntu-lxc'),
    host('web', 'grayspace-ubuntu-lxc', { site: null, segment: null, ip: '203.0.113.5' })],
  created: '2026-11-16T00:00:00+00:00', updated: '2026-11-16T00:00:00+00:00', error: null, stages_done: [], jobs: [],
};

const onOpenConsole = jest.fn();
const Search: React.FC = () => <div data-testid="search">{useLocation().search}</div>;

beforeEach(() => apiService.setDeployment('ex1'));
afterEach(() => apiService.setDeployment(null));

const renderPage = (access = ['read', 'operate', 'build'], at = '/d/ex1/enclaves/rc', shown: InstanceView = view) => {
  const selected = at.split('?')[0].split('/')[4] ?? null;
  fakeServer((url) => {
    if (url.includes('/api/v1/instances/rc')) return { body: shown };
    if (url.includes('/api/v1/instances/')) return { status: 404, body: { detail: 'No such instance' } };
    if (url.includes('/api/v1/instances')) return { body: [{ id: 'rc', slice: ref, enclave: ref, state: 'ready', created: view.created, updated: view.updated, error: null, hosts: 4, sites: 1, last_job: null }] };
    if (url.includes('/api/v1/jobs')) return { body: [] };
    if (url.endsWith('/api/v1/map?instance=rc')) return {
      body: { type: 'FeatureCollection', features: [{ type: 'Feature', id: 'rc/web', geometry: { type: 'Point', coordinates: [-77, 39] }, properties: { id: 'rc/web', kind: 'internet-host', instance: 'rc', name: 'web', hostname: 'rc-web', router: 'are-ash', ip: '203.0.113.5' } }] },
    };
    if (url.endsWith('/api/v1/images')) return {
      body: [
        { name: 'grayspace-desktop', type: 'lxc', os_family: 'ubuntu', source: 'x', cores: 2, memory: 2048, disk: 16, features: ['desktop'], description: '', origin: 'shipped' },
        { name: 'grayspace-ubuntu-lxc', type: 'lxc', os_family: 'ubuntu', source: 'x', cores: 1, memory: 1024, disk: 8, features: [], description: '', origin: 'shipped' },
      ],
    };
    return undefined;
  });
  const onOpenDesktop = jest.fn();
  onOpenConsole.mockClear();
  render(
    <MemoryRouter future={ROUTER_FUTURE} initialEntries={[at]}>
      <Search />
      <EnclavesPage deployment={deployment('ex1', { my_access: access })} selectedId={selected} onSelect={() => undefined}
        onShowOnMap={() => undefined} onOpenConsole={onOpenConsole} onOpenDesktop={onOpenDesktop} />
    </MemoryRouter>,
  );
  return onOpenDesktop;
};

describe('enclave hosts', () => {
  it('open a desktop when their image has one and they run', async () => {
    const onOpenDesktop = renderPage();
    const desktops = await screen.findAllByRole('button', { name: 'Desktop' });
    expect(desktops).toHaveLength(1);  // not the stopped workstation, nor the host without a desktop
    fireEvent.click(desktops[0]);
    expect(onOpenDesktop).toHaveBeenCalledWith('rc-ws-01');
  });

  it('offer no desktop to readers', async () => {
    renderPage(['read']);
    await screen.findByText('rc-ws-01');
    expect(screen.queryByRole('button', { name: 'Desktop' })).toBeNull();
  });
});

describe("a site's edge router", () => {
  const edge = async () => (await screen.findByText('rc-home-edge')).closest('.gs-edge') as HTMLElement;

  it('is the first row of its site: uplink and core router, its address on each segment, NAT, status and management', async () => {
    renderPage();
    const row = await edge();
    expect(row.parentElement).toBe(screen.getByRole('heading', { name: /^home/ }).parentElement);
    expect(within(row).getByText('Uplink').nextElementSibling).toHaveTextContent('64.231.0.2 → rog-tor (Rogers, Toronto)');
    expect(within(row).getByText('Segment').nextElementSibling).toHaveTextContent('home-lan 192.168.0.1/24');
    expect(within(row).getByText('Management').nextElementSibling).toHaveTextContent('10.0.5.9');
    expect(within(row).getByText('NAT')).toBeInTheDocument();
    expect(within(row).getByText('running')).toBeInTheDocument();
    fireEvent.click(within(row).getByRole('button', { name: 'Console' }));
    expect(onOpenConsole).toHaveBeenCalledWith('rc-home-edge');
  });

  it('says routed with the public prefix, and lists every uplink', async () => {
    const site = view.sites[0];
    renderPage(undefined, undefined, {
      ...view,
      sites: [{ ...site, routed: true, public_prefix: '64.231.9.0/24', wans: [...site.wans, { ...site.wans[0], router: 'bel-tor', isp: 'Bell', ip: '70.24.0.2' }] }],
    });
    const row = await edge();
    expect(within(row).getByText('Routed')).toHaveTextContent('Routed 64.231.9.0/24');
    expect(within(row).getByText('Uplinks').nextElementSibling).toHaveTextContent('64.231.0.2 → rog-tor (Rogers, Toronto)70.24.0.2 → bel-tor (Bell, Toronto)');
  });

  it('has no console for readers, or while it is stopped, and no status in a manifest from before 1.43', async () => {
    renderPage(['read']);
    expect(within(await edge()).queryByRole('button', { name: 'Console' })).toBeNull();
    cleanup();
    const site = view.sites[0];
    renderPage(undefined, undefined, { ...view, sites: [{ ...site, edge_host: { ...site.edge_host!, status: 'stopped' } }] });
    expect(within(await edge()).getByText('stopped')).toBeInTheDocument();
    expect(within(await edge()).queryByRole('button', { name: 'Console' })).toBeNull();
    cleanup();
    renderPage(undefined, undefined, { ...view, sites: [{ ...site, edge_host: undefined }] });
    const row = await edge();
    expect(within(row).queryByText('running')).toBeNull();
    expect(within(row).queryByText('Management')).toBeNull();
  });
});

describe('an instance', () => {
  it('opens on its hosts under their sites', async () => {
    renderPage();
    await screen.findByText('rc-ws-01');
    expect(screen.getByRole('heading', { name: /^home/ })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /^Internet/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Destroy' })).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Jobs' })).toBeNull();
  });

  it('keeps jobs and Destroy under Manage', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: '⚙ Manage' }));
    expect(screen.getByRole('heading', { name: 'Jobs' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Destroy' })).toBeInTheDocument();
    expect(screen.queryByText('rc-ws-01')).toBeNull();
  });

  it('opens on Manage with ?view=manage', async () => {
    renderPage(undefined, '/d/ex1/enclaves/rc?view=manage');
    expect(await screen.findByRole('heading', { name: 'Jobs' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '⚙ Manage' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Hosts' }));
    expect(await screen.findByText('rc-ws-01')).toBeInTheDocument();
  });

  it("says so when the URL's enclave doesn't exist, and keeps the list", async () => {
    renderPage(undefined, '/d/ex1/enclaves/gone');
    expect(await screen.findByText('gone')).toBeInTheDocument();
    expect(screen.getByText(/^No enclave/)).toHaveTextContent('No enclave gone.');
    expect(screen.getByRole('cell', { name: 'rc' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '⚙ Manage' })).toBeNull();
  });
});

describe("an instance's network", () => {
  const diagram = () => screen.findByRole('group', { name: 'Network of rc' });
  const search = () => screen.getByTestId('search').textContent;

  it('opens with ?view=network: the diagram of its routers, edge, segment and hosts instead of the cards', async () => {
    renderPage(undefined, '/d/ex1/enclaves/rc?view=network');
    const drawn = await diagram();
    expect(within(drawn).getAllByRole('button').map((b) => b.getAttribute('aria-label')?.split(',')[0])).toEqual(expect.arrayContaining([
      'Core router rog-tor', 'Edge router rc-home-edge', 'Segment home-lan', 'Host rc-ws-01', 'Host rc-ws-02', 'Host rc-srv', 'Internet host rc-web']));
    expect(screen.getByRole('button', { name: 'Network' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Hosts' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByRole('heading', { name: /^home/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Desktop' })).toBeNull();
    // Where the internet host is comes from the map layer
    expect(await within(drawn).findByRole('button', { name: 'Core router are-ash' })).toBeInTheDocument();
  });

  it("shows the selected host's card with its actions, and takes it away when the node is chosen again", async () => {
    const onOpenDesktop = renderPage(undefined, '/d/ex1/enclaves/rc?view=network');
    const drawn = await diagram();
    fireEvent.click(within(drawn).getByRole('button', { name: /^Host rc-ws-01/ }));
    const card = screen.getByRole('region', { name: 'Selected: rc-ws-01' });
    expect(within(drawn).getByRole('button', { name: /^Host rc-ws-01/ })).toHaveAttribute('aria-pressed', 'true');
    expect(within(card).getByText('10.0.5.20')).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Desktop' }));
    expect(onOpenDesktop).toHaveBeenCalledWith('rc-ws-01');
    fireEvent.click(within(card).getByRole('button', { name: 'Console' }));
    expect(onOpenConsole).toHaveBeenCalledWith('rc-ws-01');
    expect(within(card).getByRole('button', { name: 'Stop' })).toBeInTheDocument();
    // Another node replaces it; the same one again clears it
    fireEvent.keyDown(within(drawn).getByRole('button', { name: /^Host rc-ws-02/ }), { key: 'Enter' });
    expect(within(screen.getByRole('region', { name: 'Selected: rc-ws-02' })).getByRole('button', { name: 'Start' })).toBeInTheDocument();
    fireEvent.click(within(drawn).getByRole('button', { name: /^Host rc-ws-02/ }));
    expect(screen.queryByRole('region')).toBeNull();
    expect(screen.getByText(/^Select a host/)).toBeInTheDocument();
  });

  it("shows the edge router's row for the edge, and what a segment or a core router is", async () => {
    renderPage(undefined, '/d/ex1/enclaves/rc?view=network');
    const drawn = await diagram();
    fireEvent.click(within(drawn).getByRole('button', { name: /^Edge router rc-home-edge/ }));
    const row = screen.getByRole('region', { name: 'Selected: rc-home-edge' }).querySelector('.gs-edge') as HTMLElement;
    expect(within(row).getByText('Uplink').nextElementSibling).toHaveTextContent('64.231.0.2 → rog-tor (Rogers, Toronto)');
    fireEvent.click(within(row).getByRole('button', { name: 'Console' }));
    expect(onOpenConsole).toHaveBeenCalledWith('rc-home-edge');
    fireEvent.click(within(drawn).getByRole('button', { name: /^Segment home-lan/ }));
    expect(screen.getByRole('region', { name: 'Selected: home-lan' })).toHaveTextContent('Segment home-lan, of site home, 192.168.0.0/24, gateway 192.168.0.1');
    fireEvent.click(screen.getByRole('button', { name: 'Clear the selection' }));
    expect(screen.queryByRole('region')).toBeNull();
  });

  it('offers readers the diagram, without actions', async () => {
    renderPage(['read'], '/d/ex1/enclaves/rc?view=network');
    fireEvent.click(within(await diagram()).getByRole('button', { name: /^Host rc-ws-01/ }));
    const card = screen.getByRole('region', { name: 'Selected: rc-ws-01' });
    expect(within(card).getByText('rc-ws-01')).toBeInTheDocument();
    expect(within(card).queryByRole('button', { name: 'Desktop' })).toBeNull();
    expect(within(card).queryByRole('button', { name: 'Stop' })).toBeNull();
  });

  it('keeps List or Network in the URL, and Hosts goes back to the one last shown', async () => {
    renderPage();
    await screen.findByText('rc-ws-01');
    expect(screen.getByRole('button', { name: 'List' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Network' }));
    await diagram();
    expect(search()).toBe('?view=network');
    fireEvent.click(screen.getByRole('button', { name: '⚙ Manage' }));
    expect(await screen.findByRole('heading', { name: 'Jobs' })).toBeInTheDocument();
    expect(search()).toBe('?view=manage');
    expect(screen.queryByRole('button', { name: 'Network' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Hosts' }));
    await diagram();
    expect(search()).toBe('?view=network');
    fireEvent.click(screen.getByRole('button', { name: 'List' }));
    expect(await screen.findByRole('heading', { name: /^home/ })).toBeInTheDocument();
    expect(search()).toBe('?view=hosts');
    expect(screen.queryByRole('group', { name: 'Network of rc' })).toBeNull();
  });

  it('says so while there is nothing to draw', async () => {
    renderPage(undefined, '/d/ex1/enclaves/rc?view=network', { ...view, state: 'provisioning', sites: [], hosts: [] });
    expect(await screen.findByText('Its network appears here once the instance is built.')).toBeInTheDocument();
  });
});
