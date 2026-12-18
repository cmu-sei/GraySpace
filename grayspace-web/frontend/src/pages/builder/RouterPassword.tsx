/**
 * The core's root password (PATCH /api/v1/deployments/{id} with router_password, write-only: the
 * deployment says only whether it is set). Terraform sets it when it creates the containers, so it
 * changes only while nothing is deployed. Without one, the site's TF_VAR_router_password applies.
 */
import React, { useState } from 'react';
import { control } from '../../api/control';
import { Tip } from '../../components/Tip';
import { isUnreachable, mayHaveDeployed } from '../../shell/deployments';
import { useDeployments } from '../../shell/DeploymentsProvider';
import { Deployment } from '../../types/control';

export const RouterPassword: React.FC<{ deployment: Deployment; readOnly: boolean; onSaved: () => void }> = ({ deployment, readOnly, onSaved }) => {
  const { refresh } = useDeployments();
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const isSet = deployment.secrets.includes('router_password');
  const deployed = mayHaveDeployed(deployment);
  const adopted = deployment.kind === 'external';
  const locked = readOnly || deployed || adopted;

  const problem = password.length > 0 && password.length < 5 ? 'At least 5 characters'
    : confirm.length > 0 && confirm !== password ? "The passwords don't match" : null;

  const save = async (value: string) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await control.updateDeployment(deployment.id, { router_password: value });
      setPassword('');
      setConfirm('');
      setMessage(value ? 'Saved' : 'Cleared');
      await refresh();
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ marginTop: 12 }}>
      <div className="gs-row">
        <label htmlFor="router-password">Router password</label>
        <Tip text="The root password of the core's routers, DNS servers, CAs and Prometheus, for their consoles and SSH. It is set when they are created, so it can change only while nothing is deployed." />
        <span className={`gs-pill ${isSet ? 'ok' : 'warn'}`}>{isSet ? 'set' : 'not set'}</span>
      </div>
      {adopted ? (
        <div className="gs-muted" style={{ fontSize: 11 }}>This deployment is an adopted tree: set TF_VAR_router_password in its environment file.</div>
      ) : (
        <>
          <div className="gs-row" style={{ gap: 8, marginTop: 6, flexWrap: 'wrap' }}>
            <input id="router-password" className="gs-input" type="password" autoComplete="new-password" style={{ width: 'auto' }}
              placeholder={isSet ? 'New password' : 'Password'} disabled={locked || busy} value={password} onChange={(e) => setPassword(e.target.value)} />
            <input aria-label="Confirm router password" className="gs-input" type="password" autoComplete="new-password" style={{ width: 'auto' }}
              placeholder="Confirm" disabled={locked || busy} value={confirm} onChange={(e) => setConfirm(e.target.value)} />
            <button className="gs-btn sm" disabled={locked || busy || !password || password !== confirm || Boolean(problem)} onClick={() => save(password)}>
              {busy ? 'Saving…' : isSet ? 'Change' : 'Set'}
            </button>
            {isSet && <button className="gs-btn ghost sm" disabled={locked || busy} onClick={() => save('')}>Clear</button>}
          </div>
          {problem && <div className="gs-muted" style={{ fontSize: 11 }}>{problem}</div>}
          {deployed && <div className="gs-muted" style={{ fontSize: 11 }}>{isUnreachable(deployment)
            ? "Can't reach the deployment's backend, so the password can't be changed until it responds."
            : 'The core is deployed: destroy it to change the password.'}</div>}
          {!isSet && !deployed && <div className="gs-muted" style={{ fontSize: 11 }}>Without one, the server's default (TF_VAR_router_password) applies, if it has one.</div>}
        </>
      )}
      {message && <div className="gs-muted" style={{ fontSize: 11 }}>{message}</div>}
      {error && <div className="gs-banner bad">{error}</div>}
    </div>
  );
};
