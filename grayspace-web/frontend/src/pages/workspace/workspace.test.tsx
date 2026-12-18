import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom';
import { ROUTER_FUTURE } from '../../shell/router';
import { Section } from '../../shell/sections';
import { apiService } from '../../services/api';
import { useTopologyStore } from '../../stores/topologyStore';
import { deployment, fakeServer, SilentWebSocket } from '../../testing';
import { Workspace } from './Workspace';

// Leaflet doesn't load in jest
jest.mock('../../components/MapView', () => ({ MapView: () => <div>map</div> }));

const ref = { slug: 'residential-customer', version: 'sha256:1' };
const summary = (id: string) => ({ id, slice: ref, enclave: ref, state: 'ready', created: '2026-11-16T00:00:00+00:00', updated: '2026-11-16T00:00:00+00:00', error: null, hosts: 0, sites: 0, last_job: null });
const instance = (id: string) => ({ ...summary(id), core: null, sites: [], hosts: [], dns: [], certificates: [], stages_done: [], jobs: [] });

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
    if (path.endsWith('/api/v1/map')) return { body: { type: 'FeatureCollection', features: [] } };
    if (path.endsWith('/api/v1/changes')) return { body: { preset: null, changes: [] } };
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
