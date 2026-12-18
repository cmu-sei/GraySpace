import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { TERRAIN_EVENT } from '../hooks/useTerrainEvents';
import { ROUTER_FUTURE } from '../shell/router';
import { apiService } from '../services/api';
import { fakeServer } from '../testing';
import { InstanceView, ManifestHost } from '../types/slices';
import { EnclaveDetailPanel } from './EnclaveDetailPanel';

const ref = { slug: 'meridian-bank', version: 'sha256:0123456789abcdef0123' };
const host = (name: string, extra: Partial<ManifestHost> = {}): ManifestHost => ({
  name, hostname: `mb-${name}`, site: 'hq', segment: 'hq-lan', ip: '192.168.0.10', public_ip: null, mgmt_ip: '10.0.5.20',
  fqdns: [], roles: [], labels: {}, image: 'grayspace-ubuntu-lxc', status: 'running', ...extra,
});
const VIEW: InstanceView = {
  id: 'mb', slice: ref, enclave: ref, core: { name: 'grayspace/2026.11', csv_sha256: 'x', scope: 'full' }, state: 'ready',
  sites: [{
    name: 'hq', router: 'lum-chi', isp: 'Lumen', location: 'Chicago', wan_ip: '209.151.130.2', routed: false, public_prefix: null,
    wans: [{ router: 'lum-chi', isp: 'Lumen', asn: 3356, location: 'Chicago', customer_net: '209.151.130.0/24', bridge: 'v332', ip: '209.151.130.2', gateway: '209.151.130.1' }],
    edge: 'mb-hq-edge', edge_host: { hostname: 'mb-hq-edge', status: 'running', mgmt_ip: '10.0.5.9', image: 'grayspace-alpine' },
    segments: [{ name: 'hq-lan', cidr: '192.168.0.0/24', gateway: '192.168.0.1' }],
  }],
  hosts: [host('web01', { roles: ['web'], public_ip: '209.151.130.3', fqdns: ['www.meridian-bank.com'] }), host('desk', { image: 'grayspace-desktop' }),
    host('news', { site: null, segment: null, ip: '203.0.113.5' })],
  dns: [{ name: 'www.meridian-bank.com', type: 'A', data: '209.151.130.3' }],
  certificates: [{ host: 'mb-web01', names: ['www.meridian-bank.com'], ca: 'ca-graytrust', serial: null }],
  created: '2026-11-16T00:00:00+00:00', updated: '2026-11-16T00:00:00+00:00', error: null, stages_done: [], jobs: [],
};

beforeEach(() => apiService.setDeployment('ex1'));
afterEach(() => apiService.setDeployment(null));

const open = (id = 'mb', current: { view: InstanceView } = { view: VIEW }, canOperate = true) => {
  const handlers = { onClose: jest.fn(), onOpenConsole: jest.fn(), onOpenDesktop: jest.fn() };
  const calls = fakeServer((url, init) => {
    if (url.endsWith('/api/v1/instances/mb/actions') && init?.method === 'POST') return { body: { action: 'host.stop', target: 'mb-web01', message: 'Stopped', instance: 'mb' } };
    if (url.endsWith('/api/v1/instances/mb')) return { body: current.view };
    if (url.endsWith('/api/v1/images')) return { body: [{ name: 'grayspace-desktop', type: 'lxc', os_family: 'ubuntu', source: 'x', cores: 2, memory: 2048, disk: 16, features: ['desktop'], description: '', origin: 'shipped' }] };
    return undefined;
  });
  render(<MemoryRouter future={ROUTER_FUTURE}><EnclaveDetailPanel instanceId={id} deploymentId="ex1" canOperate={canOperate} {...handlers} /></MemoryRouter>);
  return { calls, ...handlers };
};

describe("the map's enclave pane", () => {
  it('shows the enclave, its state, each site with its edge router and hosts, DNS names and certificates', async () => {
    open();
    expect(await screen.findByText('meridian-bank')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'mb' })).toBeInTheDocument();
    expect(screen.getByText('ready')).toBeInTheDocument();
    expect(screen.getByText('0123456789ab')).toBeInTheDocument();
    const site = screen.getByRole('heading', { name: 'Site hq' }).parentElement as HTMLElement;
    const edge = within(site).getByText('mb-hq-edge').closest('.gs-edge') as HTMLElement;
    expect(within(edge).getByText('Uplink').nextElementSibling).toHaveTextContent('209.151.130.2 → lum-chi (Lumen, Chicago)');
    expect(within(site).getByText('mb-web01')).toBeInTheDocument();
    expect(within(site).queryByText('mb-news')).toBeNull();
    expect(within(screen.getByRole('heading', { name: 'Internet hosts' }).parentElement as HTMLElement).getByText('mb-news')).toBeInTheDocument();
    expect(within(screen.getByRole('heading', { name: 'DNS names' }).parentElement as HTMLElement).getByText('www.meridian-bank.com')).toBeInTheDocument();
    expect(within(screen.getByRole('heading', { name: 'Certificates' }).parentElement as HTMLElement).getByText('ca-graytrust')).toBeInTheDocument();
  });

  it('leads to its Manage panel on the Enclaves page', async () => {
    open();
    expect(await screen.findByRole('link', { name: '⚙ Manage' })).toHaveAttribute('href', '/d/ex1/enclaves/mb?view=manage');
  });

  it('opens consoles and desktops, stops a host, and closes', async () => {
    const { calls, onClose, onOpenConsole, onOpenDesktop } = open();
    const edge = (await screen.findByText('mb-hq-edge')).closest('.gs-edge') as HTMLElement;
    fireEvent.click(within(edge).getByRole('button', { name: 'Console' }));
    expect(onOpenConsole).toHaveBeenCalledWith('mb-hq-edge');
    fireEvent.click(screen.getByRole('button', { name: 'Desktop' }));
    expect(onOpenDesktop).toHaveBeenCalledWith('mb-desk');
    await act(async () => { fireEvent.click(screen.getAllByRole('button', { name: 'Stop' })[0]); });
    const action = calls.find((c) => c.url.endsWith('/api/v1/instances/mb/actions'));
    expect(JSON.parse(String(action?.init?.body))).toEqual({ action: 'host.stop', target: 'mb-web01' });
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalled();
  });

  it('offers readers no console, desktop or stop', async () => {
    open('mb', undefined, false);
    await screen.findByText('mb-desk');
    expect(screen.queryByRole('button', { name: 'Console' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Desktop' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
    expect(screen.getByRole('link', { name: '⚙ Manage' })).toBeInTheDocument();
  });

  it("refreshes on the instance's events, not on another's", async () => {
    const current = { view: VIEW };
    const { calls } = open('mb', current);
    await screen.findByText('ready');
    const fetched = () => calls.filter((c) => c.url.endsWith('/api/v1/instances/mb')).length;
    const emit = (detail: object) => act(() => { window.dispatchEvent(new CustomEvent(TERRAIN_EVENT, { detail })); });
    emit({ type: 'instance.update', id: 'other', state: 'failed' });
    expect(fetched()).toBe(1);
    current.view = { ...VIEW, state: 'destroying' };
    emit({ type: 'instance.update', id: 'mb', state: 'destroying' });
    expect(await screen.findByText(/destroying/)).toBeInTheDocument();
    emit({ type: 'action.applied', instance: 'mb', action: 'host.stop' });
    await waitFor(() => expect(fetched()).toBe(3));
  });

  it("opens a site's network on the map, and closes the one that is open", async () => {
    const onToggleSite = jest.fn();
    fakeServer((url) => (url.endsWith('/api/v1/instances/mb') ? { body: VIEW } : url.endsWith('/api/v1/images') ? { body: [] } : undefined));
    const pane = (expandedSites: string[]) => (
      <MemoryRouter future={ROUTER_FUTURE}>
        <EnclaveDetailPanel instanceId="mb" deploymentId="ex1" onClose={() => undefined} onOpenConsole={() => undefined} onOpenDesktop={() => undefined}
          expandedSites={expandedSites} onToggleSite={onToggleSite} />
      </MemoryRouter>
    );
    const { rerender } = render(pane([]));
    const show = await screen.findByRole('button', { name: 'Show network' });
    expect(show).toHaveAttribute('aria-pressed', 'false');
    expect(show.closest('h3')).toHaveTextContent(/^Site hq/);
    expect(screen.getAllByRole('button', { name: /network$/ })).toHaveLength(1);  // not for the internet hosts
    fireEvent.click(show);
    expect(onToggleSite).toHaveBeenLastCalledWith('mb/hq');
    rerender(pane(['other/hq', 'mb/hq']));
    const hide = screen.getByRole('button', { name: 'Hide network' });
    expect(hide).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(hide);
    expect(onToggleSite).toHaveBeenCalledTimes(2);
  });

  it("offers no network where there is no map to open it on", async () => {
    open();
    await screen.findByText('mb-hq-edge');
    expect(screen.queryByRole('button', { name: 'Show network' })).toBeNull();
  });

  it("says so when the instance isn't there", async () => {
    open('gone');
    expect(await screen.findByText('No enclave gone.')).toBeInTheDocument();
  });
});
