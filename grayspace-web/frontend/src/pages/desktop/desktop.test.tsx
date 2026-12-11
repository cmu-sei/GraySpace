import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../../auth/AuthProvider';
import { AppRoutes } from '../../App';
import { ROUTER_FUTURE } from '../../shell/router';
import { apiService } from '../../services/api';
import { browser, clearToken, setToken } from '../../services/auth';
import { deployment, fakeServer, me } from '../../testing';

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

const open = (providers: string[], deployments = [deployment('ex1')]) => {
  fakeServer((url) => {
    if (url.endsWith('/api/v1/auth/providers')) return { body: { providers } };
    if (url.endsWith('/api/v1/me')) return { body: me('user') };
    if (url.endsWith('/api/v1/deployments')) return { body: deployments };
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

  it("is the deployment's desktop, without the header", async () => {
    setToken('gss_t');
    const { container } = open(['oidc']);
    expect(await screen.findByText(/^desktop res-desktop at .*\/deployments\/ex1$/)).toBeInTheDocument();
    expect(container.querySelector('.gs-header')).toBeNull();
    expect(document.title).toBe('res-desktop · ex1 · GraySpace');
  });

  it("says so when the deployment isn't there or isn't yours", async () => {
    setToken('gss_t');
    open(['oidc'], []);
    expect(await screen.findByText(/isn't yours to see/)).toBeInTheDocument();
  });
});
