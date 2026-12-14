import React, { useEffect, useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { control } from '../api/control';
import { browser } from '../services/auth';
import { useAuth } from './AuthProvider';

/**
 * Signed in, with a password of their own; otherwise to sign-in (and back here after). With sso, a
 * page opened from elsewhere (a desktop from Player) goes straight to Keycloak when the server signs
 * in there, without the sign-in page: Keycloak's own session usually signs them in without a prompt.
 */
export const RequireAuth: React.FC<{ children: React.ReactNode; sso?: boolean }> = ({ children, sso = false }) => {
  const { me, loading } = useAuth();
  const location = useLocation();
  const from = location.pathname + location.search;
  // null until the server says; false when it has no Keycloak sign-in
  const [toKeycloak, setToKeycloak] = useState<boolean | null>(sso ? null : false);
  const signedOut = !loading && !me;

  useEffect(() => {
    if (!sso || !signedOut) return;
    let cancelled = false;
    control.providers()
      .then((p) => !cancelled && setToKeycloak(p.providers.includes('oidc')))
      .catch(() => !cancelled && setToKeycloak(false));
    return () => { cancelled = true; };
  }, [sso, signedOut]);

  useEffect(() => {
    if (signedOut && toKeycloak) browser.go(control.oidcLoginUrl(from));
  }, [signedOut, toKeycloak, from]);

  if (loading || (signedOut && toKeycloak !== false)) return <div className="gs-login"><span className="gs-muted">{toKeycloak ? 'Signing in…' : 'Loading…'}</span></div>;
  if (!me) return <Navigate to="/signin" replace state={{ from }} />;
  if (me.must_change_password) return <Navigate to="/signin/change-password" replace state={{ from: location.pathname }} />;
  return <>{children}</>;
};
