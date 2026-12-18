/**
 * A host's login user (the spec's login, contract 1.46), under its row in the hosts table: an
 * account for the people who use the host, which the web console opens as and a desktop host's
 * session runs as. Its name, an optional password and sudo are set here; its SSH keys in YAML.
 * Without a password the account takes the deployment's router password, so nothing secret is in
 * the enclave; one typed here is stored in the enclave as written.
 */
import React, { useState } from 'react';
import { Capabilities, Host, Login } from '../../types/build';

type Image = Capabilities['images'][number];

/** What the server takes as a login user's name. */
export const LOGIN_USER = /^[a-z_][a-z0-9_-]{0,31}$/;

/** Whether a host can have a login user: Linux hosts, not Windows or OCI images (or it has one already, to show and remove). */
export const canHaveLogin = (host: Host, image: Image | undefined): boolean =>
  Boolean(host.login) || !(image?.type === 'oci' || image?.os_family === 'windows');

/** The host with this login, or without one when nothing of it is left. */
const withLogin = (host: Host, login: Login): Host => {
  const { login: _old, ...rest } = host;
  const next: Login = { user: login.user };
  if (login.password) next.password = login.password;
  if (login.ssh_keys?.length) next.ssh_keys = login.ssh_keys;
  if (login.sudo) next.sudo = true;
  return next.user || Object.keys(next).length > 1 ? { ...rest, login: next } : (rest as Host);
};

export const HostLogin: React.FC<{ host: Host; disabled: boolean; onChange: (h: Host) => void }> = ({ host, disabled, onChange }) => {
  const [shown, setShown] = useState(false);
  const login: Login = host.login || { user: '' };
  const set = (change: Partial<Login>) => onChange(withLogin(host, { ...login, ...change }));
  const named = LOGIN_USER.test(login.user);
  const copies = host.count && host.count > 1 ? ` on all ${host.count} copies` : '';
  const keys = login.ssh_keys?.length || 0;
  return (
    <div style={{ padding: '4px 0 6px 16px' }}>
      <div className="gs-row" style={{ gap: 12, flexWrap: 'wrap', alignItems: 'center' }}>
        <label className="gs-row" style={{ gap: 4 }}>
          <span>Login user</span>
          <input aria-label={`${host.name} login user`} className="gs-mono" style={{ width: 140 }} disabled={disabled} autoComplete="off"
            placeholder="none" value={login.user} aria-invalid={Boolean(host.login) && !named}
            onChange={(e) => set({ user: e.target.value })} />
        </label>
        <div className="gs-row" style={{ gap: 4 }}>
          <label className="gs-row" style={{ gap: 4 }}>
            <span>Password</span>
            <input aria-label={`${host.name} login password`} className="gs-mono" style={{ width: 170 }} disabled={disabled || !host.login}
              type={shown ? 'text' : 'password'} autoComplete="new-password" placeholder="the router password" value={login.password || ''}
              onChange={(e) => set({ password: e.target.value || undefined })} />
          </label>
          <button className="gs-btn ghost sm" type="button" aria-label={`${shown ? 'Hide' : 'Show'} ${host.name} login password`}
            onClick={() => setShown(!shown)}>{shown ? 'Hide' : 'Show'}</button>
        </div>
        <label className="gs-row" style={{ gap: 4 }}>
          <input type="checkbox" aria-label={`${host.name} login sudo`} disabled={disabled || !host.login} checked={Boolean(login.sudo)}
            onChange={(e) => set({ sudo: e.target.checked })} />
          <span>sudo</span>
        </label>
        {keys > 0 && <span className="gs-muted">{keys} SSH {keys === 1 ? 'key' : 'keys'} (YAML)</span>}
        {!disabled && host.login && (
          <button className="gs-x" aria-label={`Remove the login user of ${host.name}`} title="Remove the login user"
            onClick={() => { const { login: _gone, ...rest } = host; onChange(rest as Host); }}>×</button>
        )}
      </div>
      {host.login && !named && (
        <div className="gs-finding bad" style={{ marginTop: 4 }}>A name of lowercase letters, digits, - and _, starting with a letter (at most 32 characters)</div>
      )}
      <div className="gs-muted" style={{ fontSize: 11, marginTop: 4 }}>
        An account for the host's users{copies}, which the web console opens as and a desktop runs as; root stays GraySpace's. Without a password it takes
        the deployment's router password. A password typed here is stored in the enclave as written, for everyone who can read it.
        SSH keys are added in YAML (login.ssh_keys).
      </div>
    </div>
  );
};
