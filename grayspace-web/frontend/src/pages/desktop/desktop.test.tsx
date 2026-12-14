import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../../auth/AuthProvider';
import { AppRoutes } from '../../App';
import { ROUTER_FUTURE } from '../../shell/router';
import { apiService } from '../../services/api';
import { browser, clearToken, setToken } from '../../services/auth';
import { fakeServer, me } from '../../testing';

// The viewer needs noVNC and a websocket; these tests are about the page around it
jest.mock('../../components/DesktopViewer', () => ({
  DesktopViewer: ({ hostname }: { hostname: string }) => <div>desktop {hostname} at {jest.requireActual('../../services/api').websocketBase()}</div>,
}));
jest.mock('../workspace/Workspace', () => ({ Workspace: () => <div>workspace</div> }));

const PATH = '/d/ex1/desktop/res-desktop';
let went: string[];
beforeEach(() => {
  clearToken();
  went = [];
  jest.spyOn(browser, 'go').mockImplementation((url) => { went.push(url); });
});
afterEach(() => {
  jest.restoreAllMocks();
  apiService.setDeployment(null);
});

const DESKTOP = { deployment: 'ex1', name: 'Exercise 1', hostname: 'res-desktop', access: 'player', worker: { state: 'running', restarts: 0 } };

const open = (providers: string[], desktop: { status?: number; body: unknown } = { body: DESKTOP }) => {
  fakeServer((url) => {
    if (url.endsWith('/api/v1/auth/providers')) return { body: { providers } };
    if (url.endsWith('/api/v1/me')) return { body: me('user') };
    if (url.endsWith('/api/v1/deployments/ex1/desktops/res-desktop')) return desktop;
    if (url.endsWith('/api/v1/deployments')) return { body: [] };  // a trainee's list: the deployment isn't in it
    return { body: [] };
  });
  return render(<MemoryRouter future={ROUTER_FUTURE} initialEntries={[PATH]}><AuthProvider><AppRoutes /></AuthProvider></MemoryRouter>);
};

describe('a desktop on its own page', () => {
  it('goes straight to Keycloak when signed out, and back here after', async () => {
    open(['local', 'oidc']);
    await waitFor(() => expect(went).toEqual([`/api/v1/auth/oidc/login?return_to=${encodeURIComponent(PATH)}`]));
    expect(screen.queryByLabelText('Username')).not.toBeInTheDocument();
  });

  it('goes to the sign-in page when the server has no Keycloak sign-in', async () => {
    open(['local']);
    expect(await screen.findByLabelText('Username')).toBeInTheDocument();
    expect(went).toEqual([]);
  });

  it("is the deployment's desktop, without the header, for a Player team's member too", async () => {
    setToken('gss_t');
    const { container } = open(['oidc']);
    expect(await screen.findByText(/^desktop res-desktop at .*\/deployments\/ex1$/)).toBeInTheDocument();
    expect(container.querySelector('.gs-header')).toBeNull();
    expect(document.title).toBe('res-desktop · Exercise 1 · GraySpace');
  });

  it("says so when the desktop isn't theirs", async () => {
    setToken('gss_t');
    open(['oidc'], { status: 404, body: { detail: 'No desktop' } });
    expect(await screen.findByText("No desktop res-desktop in ex1, or it isn't yours to open.")).toBeInTheDocument();
  });

  it("waits for the deployment's backend", async () => {
    setToken('gss_t');
    open(['oidc'], { body: { ...DESKTOP, worker: { state: 'crashed', restarts: 3 } } });
    expect(await screen.findByText(/backend is crashed/)).toBeInTheDocument();
  });
});
