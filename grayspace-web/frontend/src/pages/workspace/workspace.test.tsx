import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom';
import { ROUTER_FUTURE } from '../../shell/router';
import { Section } from '../../shell/sections';
import { apiService } from '../../services/api';
import { useTopologyStore } from '../../stores/topologyStore';
import { deployment, fakeServer, SilentWebSocket } from '../../testing';
import { Workspace } from './Workspace';

// Leaflet doesn't load in jest: the map's markers as buttons, and what it is told is selected
jest.mock('../../components/MapView', () => ({
  MapView: ({ onRouterSelect, onLinkSelect, onEnclaveSelect, onMapClick, selectedEnclave, selectedRouterHostname, centerOn, fitTo, expandedSites, onToggleSite }: {
    onRouterSelect: (h: string) => void; onLinkSelect: (l: object) => void; onEnclaveSelect: (i: string) => void; onMapClick: () => void;
    selectedEnclave: string | null; selectedRouterHostname: string | null; centerOn: object | null; fitTo: object | null;
    expandedSites: string[]; onToggleSite: (site: string) => void;
  }) => (
    <div>
      <button onClick={() => onEnclaveSelect('one')}>site one/hq</button>
      <button onClick={() => onEnclaveSelect('two')}>internet host two/news</button>
      <button onClick={() => onRouterSelect('lum-chi')}>router lum-chi</button>
      <button onClick={() => onLinkSelect({ id: 'lum-chi:are-chi', source_hostname: 'lum-chi', target_hostname: 'are-chi', type: 'PEERS_WITH', subnet: '', source_ip: '', target_ip: '' })}>link</button>
      <button onClick={onMapClick}>empty map</button>
      <div data-testid="highlighted">{selectedEnclave ?? 'none'} {selectedRouterHostname ?? 'none'}</div>
      <div data-testid="shown">{JSON.stringify(centerOn ?? fitTo)}</div>
      <button onClick={() => { onEnclaveSelect('one'); onToggleSite('one/branch'); }}>double-click site one/branch</button>
      {expandedSites.map((site) => <button key={site} onClick={() => onToggleSite(site)}>collapse {site}</button>)}
      <div data-testid="expanded">{expandedSites.join(' ') || 'none'}</div>
    </div>
  ),
}));

const ref = { slug: 'residential-customer', version: 'sha256:1' };
const summary = (id: string) => ({ id, slice: ref, enclave: ref, state: 'ready', created: '2026-11-16T00:00:00+00:00', updated: '2026-11-16T00:00:00+00:00', error: null, hosts: 0, sites: 0, last_job: null });
const site = (name: string, router: string) => ({
  name, router, isp: 'Lumen', location: 'Chicago', wan_ip: '209.151.130.2', routed: false, public_prefix: null, edge: `one-${name}-edge`,
  wans: [{ router, isp: 'Lumen', asn: 3356, location: 'Chicago', customer_net: '209.151.130.0/24', bridge: 'v332', ip: '209.151.130.2', gateway: '209.151.130.1' }],
  segments: [{ name: `${name}-lan`, cidr: '192.168.0.0/24', gateway: '192.168.0.1' }],
});
const instance = (id: string) => ({ ...summary(id), core: null, sites: id === 'one' ? [site('hq', 'lum-chi'), site('branch', 'com-nyc')] : [], hosts: [], dns: [], certificates: [], stages_done: [], jobs: [] });

const marker = (id: string, kind: string, lng: number, lat: number, properties: object) => (
  { type: 'Feature', id, geometry: { type: 'Point', coordinates: [lng, lat] }, properties: { id, kind, state: 'ready', ...properties } });
const FEATURES = [
  marker('one/hq', 'site', -88, 42, { instance: 'one', slug: 'meridian-bank', name: 'hq', router: 'lum-chi', routers: ['lum-chi'] }),
  marker('one/branch', 'site', -74, 40.5, { instance: 'one', slug: 'meridian-bank', name: 'branch', router: 'com-nyc', routers: ['com-nyc'] }),
  marker('two/news', 'internet-host', -77, 39, { instance: 'two', slug: 'information-environment', name: 'news', router: 'are-ash' }),
];

// As the deployment shell does: the section and its item from the path
const Shell: React.FC = () => {
  const { '*': rest = '' } = useParams();
  const [section, item] = rest.split('/');
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <div data-testid="at">{location.pathname}{location.search}</div>
      <button onClick={() => navigate('/d/ex1/dns')}>to dns</button>
      <button onClick={() => navigate('/d/ex1/enclaves')}>to enclaves</button>
      <Workspace deployment={deployment('ex1')} section={section as Section} item={item} />
    </>
  );
};

const open = (at: string) => {
  fakeServer((url) => {
    const path = url.split('?')[0];
    if (/\/api\/v1\/instances\/(one|two)$/.test(path)) return { body: instance(path.split('/').pop() as string) };
    if (path.endsWith('/api/v1/instances')) return { body: [summary('one'), summary('two')] };
    if (path.endsWith('/api/v1/map')) return { body: { type: 'FeatureCollection', features: FEATURES } };
    if (path.endsWith('/api/v1/changes')) return { body: { preset: null, changes: [] } };
    if (path.endsWith('/api/v1/topology/router/lum-chi')) {
      return { body: { hostname: 'lum-chi', isp_name: 'Lumen', asn: 3356, location: { name: 'Chicago', latitude: 41.9, longitude: -87.6 }, loopback_ip: '10.0.0.1', roles: [], ospf_areas: [], neighbors: [] } };
    }
    if (/\/(routers|links|isps|dns-servers|servers|jobs|images)$/.test(path)) return { body: [] };
    return undefined;
  });
  render(<MemoryRouter future={ROUTER_FUTURE} initialEntries={[at]}><Routes><Route path="/d/:dep/*" element={<Shell />} /></Routes></MemoryRouter>);
};

beforeEach(() => {
  apiService.setDeployment('ex1');
  (global as unknown as { WebSocket: unknown }).WebSocket = SilentWebSocket;
  jest.spyOn(console, 'log').mockImplementation(() => undefined);
});
afterEach(() => {
  apiService.setDeployment(null);
  useTopologyStore.getState().reset();
  jest.restoreAllMocks();
});

const at = () => screen.getByTestId('at').textContent;
const selectedRow = () => document.querySelector('tr.selected td')?.textContent;

describe("an enclave's URL", () => {
  it('opens that instance', async () => {
    open('/d/ex1/enclaves/two');
    await waitFor(() => expect(selectedRow()).toBe('two'));
    expect(at()).toBe('/d/ex1/enclaves/two');
  });

  it('opens its Manage panel with ?view=manage', async () => {
    open('/d/ex1/enclaves/two?view=manage');
    expect(await screen.findByRole('heading', { name: 'Jobs' })).toBeInTheDocument();
  });

  it('follows the instance chosen in the list, and goes to the first when it names none', async () => {
    open('/d/ex1/enclaves');
    await waitFor(() => expect(at()).toBe('/d/ex1/enclaves/one'));
    fireEvent.click(screen.getByRole('cell', { name: 'two' }));
    await waitFor(() => expect(at()).toBe('/d/ex1/enclaves/two'));
    fireEvent.click(await screen.findByRole('button', { name: '⚙ Manage' }));
    await waitFor(() => expect(at()).toBe('/d/ex1/enclaves/two?view=manage'));
  });

  it('goes back to the last instance opened after another view', async () => {
    open('/d/ex1/enclaves/two');
    await waitFor(() => expect(selectedRow()).toBe('two'));
    fireEvent.click(screen.getByRole('button', { name: 'to dns' }));
    await waitFor(() => expect(at()).toBe('/d/ex1/dns'));
    fireEvent.click(screen.getByRole('button', { name: 'to enclaves' }));
    await waitFor(() => expect(at()).toBe('/d/ex1/enclaves/two'));
  });

  it("says so when there is no such enclave, and doesn't open another", async () => {
    open('/d/ex1/enclaves/gone');
    expect((await screen.findByText('gone')).parentElement).toHaveTextContent('No enclave gone.');
    expect(at()).toBe('/d/ex1/enclaves/gone');
  });
});

describe("the map's selection", () => {
  const pane = (title: string) => screen.queryByRole('heading', { level: 2, name: title });
  const highlighted = () => screen.getByTestId('highlighted').textContent;

  it("opens an enclave's pane from a site's or an internet host's marker, and highlights the instance", async () => {
    open('/d/ex1/map');
    fireEvent.click(await screen.findByRole('button', { name: 'site one/hq' }));
    expect(await screen.findByRole('heading', { level: 2, name: 'one' })).toBeInTheDocument();
    expect(highlighted()).toBe('one none');
    fireEvent.click(screen.getByRole('button', { name: 'internet host two/news' }));
    expect(await screen.findByRole('heading', { level: 2, name: 'two' })).toBeInTheDocument();
    expect(pane('one')).toBeNull();
    expect(highlighted()).toBe('two none');
  });

  it('is one of an enclave, a router or a link', async () => {
    open('/d/ex1/map');
    fireEvent.click(await screen.findByRole('button', { name: 'site one/hq' }));
    await screen.findByRole('heading', { level: 2, name: 'one' });
    fireEvent.click(screen.getByRole('button', { name: 'router lum-chi' }));
    expect(await screen.findByRole('heading', { level: 2, name: 'lum-chi' })).toBeInTheDocument();
    expect(pane('one')).toBeNull();
    expect(highlighted()).toBe('none lum-chi');
    fireEvent.click(screen.getByRole('button', { name: 'site one/hq' }));
    await screen.findByRole('heading', { level: 2, name: 'one' });
    expect(pane('lum-chi')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'link' }));
    await waitFor(() => expect(pane('one')).toBeNull());
    expect(highlighted()).toBe('none none');
  });

  it("drops a router's detail that arrives after an enclave was selected", async () => {
    open('/d/ex1/map');
    fireEvent.click(await screen.findByRole('button', { name: 'router lum-chi' }));
    fireEvent.click(screen.getByRole('button', { name: 'site one/hq' }));
    await screen.findByRole('heading', { level: 2, name: 'one' });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(pane('lum-chi')).toBeNull();
    expect(highlighted()).toBe('one none');
  });

  it('is cleared by a click on the empty map, and by Close', async () => {
    open('/d/ex1/map');
    fireEvent.click(await screen.findByRole('button', { name: 'site one/hq' }));
    await screen.findByRole('heading', { level: 2, name: 'one' });
    fireEvent.click(screen.getByRole('button', { name: 'empty map' }));
    expect(pane('one')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'site one/hq' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Close' }));
    expect(pane('one')).toBeNull();
    expect(highlighted()).toBe('none none');
  });

  it("leads from the pane to the instance's Manage panel", async () => {
    open('/d/ex1/map');
    fireEvent.click(await screen.findByRole('button', { name: 'site one/hq' }));
    fireEvent.click(await screen.findByRole('link', { name: '⚙ Manage' }));
    await waitFor(() => expect(at()).toBe('/d/ex1/enclaves/one?view=manage'));
    expect(await screen.findByRole('heading', { name: 'Jobs' })).toBeInTheDocument();
  });
});

describe("the map's enclave search", () => {
  const shown = () => screen.getByTestId('shown').textContent;
  const choose = async (term: string, instance: string) => {
    fireEvent.click(await screen.findByRole('button', { name: /2 Enclaves/ }));
    fireEvent.change(screen.getByPlaceholderText('Search enclaves...'), { target: { value: term } });
    fireEvent.click(screen.getByRole('button', { name: new RegExp(`^${instance}`) }));
  };

  it("fits the map to the chosen instance's markers and opens its pane", async () => {
    open('/d/ex1/map');
    await choose('bank', 'one');
    expect(shown()).toBe('[[42,-88],[40.5,-74]]');
    expect(await screen.findByRole('heading', { level: 2, name: 'one' })).toBeInTheDocument();
    expect(screen.getByTestId('highlighted').textContent).toBe('one none');
  });

  it('centers on an instance with one marker, as for a router', async () => {
    open('/d/ex1/map');
    await choose('news', 'two');
    expect(shown()).toBe('{"lat":39,"lng":-77}');
    expect(await screen.findByRole('heading', { level: 2, name: 'two' })).toBeInTheDocument();
  });
});

describe("a site's network on the map", () => {
  const expanded = () => screen.getByTestId('expanded').textContent;
  const inSite = (name: string) => within((screen.getByRole('heading', { level: 3, name: new RegExp(`^Site ${name}`) })));

  it("opens from the enclave pane, one per site, and the pane's button closes it", async () => {
    open('/d/ex1/map');
    fireEvent.click(await screen.findByRole('button', { name: 'site one/hq' }));
    await screen.findByRole('heading', { level: 3, name: /^Site hq/ });
    expect(expanded()).toBe('none');
    fireEvent.click(inSite('hq').getByRole('button', { name: 'Show network' }));
    expect(expanded()).toBe('one/hq');
    fireEvent.click(inSite('branch').getByRole('button', { name: 'Show network' }));
    expect(expanded()).toBe('one/hq one/branch');
    fireEvent.click(inSite('hq').getByRole('button', { name: 'Hide network' }));
    expect(expanded()).toBe('one/branch');
    expect(inSite('hq').getByRole('button', { name: 'Show network' })).toBeInTheDocument();
  });

  it('opens by a double click on the diamond, which the pane then shows as open, and closes by its own control', async () => {
    open('/d/ex1/map');
    fireEvent.click(await screen.findByRole('button', { name: 'double-click site one/branch' }));
    expect(expanded()).toBe('one/branch');
    await screen.findByRole('heading', { level: 3, name: /^Site branch/ });
    expect(inSite('branch').getByRole('button', { name: 'Hide network' })).toHaveAttribute('aria-pressed', 'true');
    expect(inSite('hq').getByRole('button', { name: 'Show network' })).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'collapse one/branch' }));
    expect(expanded()).toBe('none');
    expect(inSite('branch').getByRole('button', { name: 'Show network' })).toBeInTheDocument();
  });

  it('stays open when the selection is cleared, another is made, or another view is shown', async () => {
    open('/d/ex1/map');
    fireEvent.click(await screen.findByRole('button', { name: 'double-click site one/branch' }));
    fireEvent.click(screen.getByRole('button', { name: 'empty map' }));
    expect(screen.queryByRole('heading', { level: 2, name: 'one' })).toBeNull();
    expect(expanded()).toBe('one/branch');
    fireEvent.click(screen.getByRole('button', { name: 'router lum-chi' }));
    await screen.findByRole('heading', { level: 2, name: 'lum-chi' });
    expect(expanded()).toBe('one/branch');
    fireEvent.click(screen.getByRole('button', { name: 'to dns' }));
    await waitFor(() => expect(at()).toBe('/d/ex1/dns'));
    expect(expanded()).toBe('one/branch');
  });
});
