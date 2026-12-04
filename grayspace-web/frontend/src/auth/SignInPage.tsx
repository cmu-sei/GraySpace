/**
 * Sign in with a local account (POST /api/v1/auth/login), or at Keycloak ("Sign in with SSO") when
 * the server has oidc among its providers (GET /api/v1/auth/providers). With only oidc there is no
 * form. Keycloak sign-in returns to /signin/sso (SsoCallbackPage), or here with ?sso_error=.
 * Signing out of Keycloak returns here with ?signed_out=1; the page never goes to Keycloak by
 * itself, or signing out would sign straight back in.
 */
import React, { useEffect, useState } from 'react';
import { Navigate, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { control } from '../api/control';
import { APIError } from '../services/api';
import { browser } from '../services/auth';
import { useAuth } from './AuthProvider';

/** What went wrong signing in at Keycloak (/api/v1/auth/oidc/callback's sso_error). */
export const SSO_ERRORS: Record<string, string> = {
  denied: 'Signing in at Keycloak was cancelled.',
  state: 'That sign-in expired or started in another browser. Try again.',
  exchange: "Keycloak didn't accept the sign-in. Try again.",
  token: "Keycloak's answer didn't check out. Try again, or ask an admin.",
  username: "Your Keycloak username can't be a GraySpace username. Ask an admin.",
  local_account: 'A local GraySpace account already has your username. Ask an admin.',
  subject: 'Another Keycloak user already has your GraySpace username. Ask an admin.',
  disabled: 'Your GraySpace account is disabled. Ask an admin.',
  unavailable: "Keycloak can't be reached. Try again later.",
};

export const SignInPage: React.FC = () => {
  const { me, signIn } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from || '/';
  const [search] = useSearchParams();
  const ssoError = search.get('sso_error');
  const signedOut = search.get('signed_out') === '1';
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [providers, setProviders] = useState<string[] | null>(null);

  useEffect(() => {
    control.providers().then((p) => setProviders(p.providers)).catch(() => setProviders(['local']));
  }, []);
  const local = providers?.includes('local') ?? false;
  const sso = providers?.includes('oidc') ?? false;

  if (me && !me.must_change_password) return <Navigate to={from} replace />;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await signIn(username.trim(), password);
      navigate(response.must_change_password ? '/signin/change-password' : from, { replace: true, state: { from } });
    } catch (err) {
      if (err instanceof APIError && err.status === 429) setError(err.message);
      else if (err instanceof APIError && (err.status === 401 || err.status === 403)) setError(err.message);
      else setError(`Couldn't sign in: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="gs-login">
      <form className="gs-login-panel" onSubmit={submit}>
        <div className="gs-logo"><i />GraySpace</div>
        <div className="gs-muted" style={{ marginBottom: 14 }}>Internet backbone simulation</div>
        {signedOut && <div className="gs-banner info" role="status">You&apos;ve signed out.</div>}
        {ssoError && <div className="gs-banner bad" role="alert">{SSO_ERRORS[ssoError] || "Couldn't sign in at Keycloak. Try again."}</div>}
        {sso && (
          <button type="button" className="gs-btn" autoFocus={!local} onClick={() => browser.go(control.oidcLoginUrl(from))}>
            Sign in with SSO
          </button>
        )}
        {sso && local && <div className="gs-or">or a local account</div>}
        {local && (
          <>
            <div className="gs-field">
              <label htmlFor="username">Username</label>
              <input id="username" autoFocus autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
            </div>
            <div className="gs-field">
              <label htmlFor="password">Password</label>
              <input id="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </div>
            {error && <div className="gs-banner bad" role="alert">{error}</div>}
            <button className="gs-btn" type="submit" disabled={busy || !username || !password}>{busy ? 'Signing in…' : 'Sign in'}</button>
            <div className="gs-muted" style={{ fontSize: 11, marginTop: 10 }}>Forgot your password? Ask an admin to reset it.</div>
          </>
        )}
        {sso && !local && <div className="gs-muted" style={{ fontSize: 11, marginTop: 10 }}>You sign in with your Keycloak account.</div>}
      </form>
    </div>
  );
};
