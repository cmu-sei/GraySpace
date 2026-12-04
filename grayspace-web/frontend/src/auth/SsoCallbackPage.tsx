/**
 * Keycloak sign-in's last step. /api/v1/auth/oidc/callback sends the browser here with a one-time
 * code (and where to go next) in the URL fragment, which never reaches a server log. The code is
 * traded for a session (POST /api/v1/auth/oidc/session) and the fragment wiped from the address bar.
 */
import React, { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from './AuthProvider';

/** value when it's a path in this app, else /: never another site (//evil, /\evil). */
export const localPath = (value: string | null): string =>
  value && value.startsWith('/') && !value.startsWith('//') && !value.startsWith('/\\') && !/[\r\n\t]/.test(value) ? value : '/';

export const SsoCallbackPage: React.FC = () => {
  const { completeSso } = useAuth();
  const navigate = useNavigate();
  const started = useRef(false);

  useEffect(() => {
    // Once, even under StrictMode's double effects: a code works only once
    if (started.current) return;
    started.current = true;
    const fragment = new URLSearchParams(window.location.hash.replace(/^#/, ''));
    window.history.replaceState(null, '', window.location.pathname);
    const code = fragment.get('code');
    if (!code) {
      navigate('/signin?sso_error=state', { replace: true });
      return;
    }
    completeSso(code)
      .then(() => navigate(localPath(fragment.get('return_to')), { replace: true }))
      .catch(() => navigate('/signin?sso_error=state', { replace: true }));
  }, [completeSso, navigate]);

  return <div className="gs-empty">Signing in…</div>;
};
