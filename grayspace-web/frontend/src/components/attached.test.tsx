import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ROUTER_FUTURE } from '../shell/router';
import { useTopologyStore } from '../stores/topologyStore';
import { fakeServer } from '../testing';
import { RouterDetail } from '../types';
import { Feature } from '../types/slices';
import { AttachedTab } from './AttachedTab';
import { RouterDetailPanel } from './RouterDetailPanel';

const point = (id: string, kind: 'site' | 'internet-host' | 'router', properties: object): Feature => ({
  type: 'Feature', id, geometry: { type: 'Point', coordinates: [-87.6, 41.9] }, properties: { id, kind, ...properties },
});

const LAYER = {
  type: 'FeatureCollection' as const,
  features: [
    point('lum-chi', 'router', { isp: 'Lumen' }),
    point('acme/hq', 'site', { instance: 'acme', name: 'hq', router: 'lum-chi', routers: ['lum-chi', 'are-chi'], wan_ip: '4.0.8.20', routed: true, edge: 'acme-hq-edge', state: 'ready' }),
    point('acme/web', 'internet-host', { instance: 'acme', name: 'web', hostname: 'acme-web', router: 'lum-chi', ip: '4.0.8.21', state: 'ready' }),
    point('rc/home', 'site', { instance: 'rc', name: 'home', router: 'lum-chi', routers: ['lum-chi'], wan_ip: '4.0.8.22', routed: false, edge: 'rc-home-edge', state: 'failed' }),
    point('far/branch', 'site', { instance: 'far', name: 'branch', router: 'rog-tor', routers: ['rog-tor'], wan_ip: '64.231.0.2', routed: false, state: 'ready' }),
  ],
};

beforeEach(() => act(() => useTopologyStore.getState().setMapLayer(LAYER)));
afterEach(() => act(() => useTopologyStore.getState().reset()));

const tab = (hostname: string) => render(
  <MemoryRouter future={ROUTER_FUTURE}><AttachedTab hostname={hostname} deploymentId="ex1" /></MemoryRouter>,
);

describe("the router pane's Enclaves tab", () => {
  it('lists the instances attached at the router, each a link to its page', () => {
    tab('lum-chi');
    const acme = screen.getByRole('link', { name: 'acme' });
    expect(acme).toHaveAttribute('href', '/d/ex1/enclaves/acme');
    expect(screen.getByRole('link', { name: 'rc' })).toHaveAttribute('href', '/d/ex1/enclaves/rc');
    expect(screen.queryByRole('link', { name: 'far' })).toBeNull();
    const card = acme.closest('.attached-tab-card') as HTMLElement;
    expect(within(card).getByText('ready')).toBeInTheDocument();
    expect(within(card).getByText('Routed site:').parentElement).toHaveTextContent('Routed site: hq · 4.0.8.20');
    expect(within(card).getByText('Internet host:').parentElement).toHaveTextContent('Internet host: acme-web · 4.0.8.21');
    expect(screen.getByText('NAT site:').parentElement).toHaveTextContent('NAT site: home · 4.0.8.22');
    expect(screen.getByText('failed')).toBeInTheDocument();
  });

  it("lists a site at its second router, without the first uplink's address", () => {
    tab('are-chi');
    expect(screen.getByText('Routed site:').parentElement).toHaveTextContent(/^Routed site: hq$/);
    expect(screen.queryByText('Internet host:')).toBeNull();
  });

  it('says so when nothing is attached', () => {
    tab('nyc-core');
    expect(screen.getByText('No enclaves attached here.')).toBeInTheDocument();
  });

  it('is named Enclaves, with how many, in the router pane', async () => {
    fakeServer((url) => (url.endsWith('/state') ? { body: { bgp_peers: [], ospf_neighbors: [], interfaces: [] } } : undefined));
    const router = { hostname: 'lum-chi', isp_name: 'Lumen', asn: 3356, location: { name: 'Chicago', latitude: 41.9, longitude: -87.6 }, loopback_ip: '10.0.0.1', roles: [], ospf_areas: [], neighbors: [] } as unknown as RouterDetail;
    render(<MemoryRouter future={ROUTER_FUTURE}><RouterDetailPanel router={router} deploymentId="ex1" onClose={() => undefined} onOpenConsole={() => undefined} /></MemoryRouter>);
    expect(screen.queryByRole('button', { name: 'Attached' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Enclaves (2)' }));
    expect(await screen.findByRole('link', { name: 'acme' })).toBeInTheDocument();
  });
});
