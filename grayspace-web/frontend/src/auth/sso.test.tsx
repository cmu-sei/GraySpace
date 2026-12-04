import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { AuthProvider, useAuth } from './AuthProvider';
import { SignInPage } from './SignInPage';
import { localPath, SsoCallbackPage } from './SsoCallbackPage';
import { AccountPage } from '../pages/account/AccountPage';
import { Header } from '../shell/Header';
import { DeploymentsProvider } from '../shell/DeploymentsProvider';
import { ROUTER_FUTURE } from '../shell/router';
import { browser, clearToken, getToken, setToken } from '../services/auth';
import { fakeServer, me } from '../testing';

const keycloakUser = (role: 'admin' | 'builder' | 'user' = 'builder') => {
  const found = me(role, 'kate', { providers: ['oidc'] });
  return { ...found, user: { ...found.user!, source: 'oidc' as const } };
};

let went: string[];
beforeEach(() => {
  clearToken();
  went = [];
  jest.spyOn(browser, 'go').mockImplementation((url) => { went.push(url); });
  window.history.replaceState(null, '', '/');
});
afterEach(() => jest.restoreAllMocks());

const Where: React.FC = () => {
  const location = useLocation();
  return <div data-testid="where">{location.pathname}{location.search}</div>;
};

const signInAt = (path: string, providers: string[]) => {
  fakeServer((url) => (url.endsWith('/api/v1/auth/providers') ? { body: { providers } } : undefined));
  render(
    <MemoryRouter future={ROUTER_FUTURE} initialEntries={[path]}>
      <AuthProvider><Routes><Route path="/signin" element={<SignInPage />} /></Routes></AuthProvider>
    </MemoryRouter>,
  );
};

describe('the sign-in page', () => {
  it('offers only Keycloak when local accounts are off', async () => {
    signInAt('/signin', ['oidc']);
    fireEvent.click(await screen.findByRole('button', { name: 'Sign in with SSO' }));
    expect(went).toEqual(['/api/v1/auth/oidc/login?return_to=%2F']);
    expect(screen.queryByLabelText('Username')).not.toBeInTheDocument();
    expect(screen.queryByText('or a local account')).not.toBeInTheDocument();
  });

  it('offers both when both are on, and the form alone otherwise', async () => {
    signInAt('/signin', ['local', 'oidc']);
    expect(await screen.findByRole('button', { name: 'Sign in with SSO' })).toBeInTheDocument();
    expect(screen.getByLabelText('Username')).toBeInTheDocument();
    expect(screen.getByText('or a local account')).toBeInTheDocument();
  });

  it('says why Keycloak sign-in failed, and that you signed out, without going back by itself', async () => {
    signInAt('/signin?sso_error=disabled', ['oidc']);
    expect(await screen.findByRole('alert')).toHaveTextContent('Your GraySpace account is disabled');
    signInAt('/signin?signed_out=1', ['oidc']);
    expect(await screen.findByText("You've signed out.")).toBeInTheDocument();
    expect(went).toEqual([]);
  });
});

describe('the Keycloak callback page', () => {
  const land = (hash: string, answer: () => { status?: number; body: unknown }) => {
    const calls = fakeServer((url) => {
      if (url.endsWith('/api/v1/auth/oidc/session')) return answer();
      if (url.endsWith('/api/v1/me')) return { body: keycloakUser() };
      return undefined;
    });
    window.history.replaceState(null, '', `/signin/sso${hash}`);
    render(
      <MemoryRouter future={ROUTER_FUTURE} initialEntries={['/signin/sso']}>
        <AuthProvider>
          <Routes>
            <Route path="/signin/sso" element={<SsoCallbackPage />} />
            <Route path="*" element={<Where />} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );
    return calls;
  };

  it('trades the code for a session, wipes it from the address and goes on', async () => {
    const calls = land('#code=abc&return_to=%2Fd%2Fdev', () => ({ body: { token: 'gss_k', session: {}, must_change_password: false } }));
    expect(window.location.hash).toBe('');
    expect(await screen.findByTestId('where')).toHaveTextContent('/d/dev');
    expect(getToken()).toBe('gss_k');
    const posted = calls.filter((c) => c.url.endsWith('/api/v1/auth/oidc/session'));
    expect(posted).toHaveLength(1);
    expect(JSON.parse(String(posted[0].init?.body))).toEqual({ code: 'abc' });
  });

  it('never goes to another site', async () => {
    land('#code=abc&return_to=%2F%2Fevil.test', () => ({ body: { token: 'gss_k', session: {}, must_change_password: false } }));
    expect(await screen.findByTestId('where')).toHaveTextContent(/^\/$/);
    for (const bad of ['//evil', '/\\evil', 'https://evil', null, '']) expect(localPath(bad)).toBe('/');
    expect(localPath('/d/dev/map?x=1')).toBe('/d/dev/map?x=1');
  });

  it('sends a refused code back to sign in', async () => {
    land('#code=old', () => ({ status: 400, body: { detail: 'used' } }));
    expect(await screen.findByTestId('where')).toHaveTextContent('/signin?sso_error=state');
    expect(getToken()).toBeNull();
  });
});

describe('signing out', () => {
  const SignOut: React.FC = () => {
    const { me: who, signOut } = useAuth();
    return who ? <button onClick={signOut}>out</button> : <div>signed out</div>;
  };
  const render_ = (who: ReturnType<typeof me>, logout: { end_session_url: string | null }) => {
    setToken('gss_t');
    const calls = fakeServer((url) => {
      if (url.endsWith('/api/v1/me')) return { body: who };
      if (url.endsWith('/api/v1/auth/oidc/logout')) return { body: logout };
      if (url.endsWith('/api/v1/auth/logout')) return { status: 204, body: null };
      return undefined;
    });
    render(<MemoryRouter future={ROUTER_FUTURE}><AuthProvider><SignOut /></AuthProvider></MemoryRouter>);
    return calls;
  };

  it("takes a Keycloak user through Keycloak's sign-out", async () => {
    const calls = render_(keycloakUser(), { end_session_url: 'https://kc.test/logout?x=1' });
    fireEvent.click(await screen.findByRole('button', { name: 'out' }));
    expect(await screen.findByText('signed out')).toBeInTheDocument();
    expect(went).toEqual(['https://kc.test/logout?x=1']);
    expect(calls.some((c) => c.url.endsWith('/api/v1/auth/oidc/logout'))).toBe(true);
    expect(getToken()).toBeNull();
  });

  it('signs a local user out here only', async () => {
    const calls = render_(me('builder'), { end_session_url: null });
    fireEvent.click(await screen.findByRole('button', { name: 'out' }));
    expect(await screen.findByText('signed out')).toBeInTheDocument();
    expect(went).toEqual([]);
    expect(calls.some((c) => c.url.endsWith('/api/v1/auth/logout'))).toBe(true);
  });
});

describe('the account page', () => {
  it("has no password form for a Keycloak user", async () => {
    setToken('gss_t');
    fakeServer((url) => (url.endsWith('/api/v1/me') ? { body: keycloakUser() } : { body: [] }));
    render(<MemoryRouter future={ROUTER_FUTURE}><AuthProvider><AccountPage /></AuthProvider></MemoryRouter>);
    await waitFor(() => expect(screen.getByText(/your password is managed there/)).toBeInTheDocument());
    expect(screen.queryByLabelText(/current password/i)).not.toBeInTheDocument();
  });
});

describe('the profile menu', () => {
  it('says a Keycloak user signs in with Keycloak', async () => {
    setToken('gss_t');
    fakeServer((url) => (url.endsWith('/api/v1/me') ? { body: keycloakUser('admin') } : { body: [] }));
    render(
      <MemoryRouter future={ROUTER_FUTURE}>
        <AuthProvider><DeploymentsProvider><Routes><Route path="*" element={<Header />} /></Routes></DeploymentsProvider></AuthProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'K' }));
    expect(screen.getByText('Keycloak account')).toBeInTheDocument();
    expect(screen.queryByText('local account')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sessions' })).toBeInTheDocument();
  });
});
