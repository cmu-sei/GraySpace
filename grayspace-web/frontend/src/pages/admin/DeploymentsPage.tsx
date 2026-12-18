/**
 * Admin > Deployments: every deployment this GraySpace runs (GET /api/v1/deployments gives an admin all of them),
 * what each allocates, who holds each cluster's lock (GET /api/v1/nodes), and what only admins do to a deployment: hand it to another
 * owner, destroy what it has deployed, remove it (by force when its backend doesn't answer) and force-cancel its
 * job. Each asks first, and is in the audit log.
 */
import React, { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { control } from '../../api/control';
import { busy, changesPending, deploymentState, isUnreachable, mayHaveDeployed, STATE_LABELS } from '../../shell/deployments';
import { useDeployments } from '../../shell/DeploymentsProvider';
import { Deployment, DirectoryEntry, NodeInfo } from '../../types/control';
import { ago, briefLabel } from '../jobs/format';
import { LockState, usageText } from './NodeCapacity';

type SortKey = 'deployment' | 'owner' | 'where' | 'state' | 'updated';
type Asking = { kind: 'owner' | 'destroy' | 'remove' | 'cancel'; d: Deployment };

const where = (d: Deployment): string => [d.placement?.connection ?? d.proxmox.host_addr, d.proxmox.node ?? d.placement?.node].filter(Boolean).join(' · ');
const answering = (d: Deployment): boolean => d.worker.state === 'running' && !isUnreachable(d);
const updated = (d: Deployment): string => d.summary?.updated || d.created;

const SORT: Record<SortKey, (d: Deployment) => string> = {
  deployment: (d) => d.id,
  owner: (d) => d.owner || '',
  where,
  state: (d) => STATE_LABELS[deploymentState(d)][1],
  updated,
};

const errorText = (err: unknown): string => (err instanceof Error ? err.message : String(err));

/** A modal that runs one action: its error stays in the modal, and it closes when the action is done. */
const Ask: React.FC<{
  title: string; action: string; tone?: 'bad'; typed?: string; ready?: boolean;
  run: () => Promise<string>; onClose: () => void; onDone: (message: string) => void; children: React.ReactNode;
}> = ({ title, action, tone, typed, ready = true, run, onClose, onDone, children }) => {
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const go = async () => {
    setWorking(true);
    setError(null);
    try {
      onDone(await run());
    } catch (err) {
      setError(errorText(err));
      setWorking(false);
    }
  };
  return (
    <div className="gs-modal-bg" onMouseDown={(e) => e.target === e.currentTarget && !working && onClose()}>
      <div className="gs-modal" role="dialog" aria-label={title}>
        <h3>{title}</h3>
        {children}
        {typed && (
          <div className="gs-field">
            <label htmlFor="ask-typed">Type <b className="gs-mono">{typed}</b> to confirm</label>
            <input id="ask-typed" className="gs-mono" value={text} onChange={(e) => setText(e.target.value)} autoFocus />
          </div>
        )}
        {error && <div className="gs-banner bad">{error}</div>}
        <div className="gs-actions">
          <button className="gs-btn ghost" disabled={working} onClick={onClose}>Cancel</button>
          <button className={`gs-btn ${tone ?? ''}`} disabled={working || !ready || (typed !== undefined && text !== typed)} onClick={go}>{working ? 'Working…' : action}</button>
        </div>
      </div>
    </div>
  );
};

const OwnerModal: React.FC<{ d: Deployment; onClose: () => void; onDone: (m: string) => void }> = ({ d, onClose, onDone }) => {
  const [directory, setDirectory] = useState<DirectoryEntry[]>([]);
  const [owner, setOwner] = useState('');
  useEffect(() => {
    control.directory().then(setDirectory).catch(() => setDirectory([]));
  }, []);
  // An owner builds, and only builders and admins do
  const candidates = directory.filter((u) => u.role !== 'user' && u.username !== d.owner);
  return (
    <Ask title={`Change the owner of ${d.id}`} action="Change the owner" ready={Boolean(owner)} onClose={onClose} onDone={onDone}
      run={async () => { await control.updateDeployment(d.id, { owner }); return `${owner} owns ${d.id} now`; }}>
      <p>
        The owner builds and deploys it, manages its members and may remove it.
        {d.owner ? <> <b>{d.owner}</b> stays as a member with build access (use access, for a user).</> : ' It has no owner now.'}
      </p>
      <div className="gs-field">
        <label htmlFor="new-owner">New owner</label>
        <select id="new-owner" value={owner} onChange={(e) => setOwner(e.target.value)}>
          <option value="">Choose a builder or admin…</option>
          {candidates.map((u) => <option key={u.username} value={u.username}>{u.name !== u.username ? `${u.name} (${u.username})` : u.username} · {u.role}</option>)}
        </select>
      </div>
    </Ask>
  );
};

const RemoveModal: React.FC<{ d: Deployment; onClose: () => void; onDone: (m: string) => void }> = ({ d, onClose, onDone }) => {
  // Its backend says what is deployed; when it doesn't answer, only the state files can
  const [force, setForce] = useState(!answering(d));
  return (
    <Ask title={`Remove ${d.id}?`} action={force ? 'Remove by force' : 'Remove'} tone="bad" typed={d.id} onClose={onClose} onDone={onDone}
      run={async () => { await control.deleteDeployment(d.id, force); return `Removed ${d.id}`; }}>
      <p>
        Its draft, enclave library, jobs and {d.kind === 'external' ? 'record go (an adopted tree itself stays where it is)' : 'work tree go'}.
        It is removed only when nothing of it is deployed: destroy its resources first.
      </p>
      {!answering(d) && <div className="gs-banner warn">Its backend isn't answering, so it can't say what is deployed.</div>}
      <label className="gs-row" style={{ alignItems: 'flex-start', margin: '8px 0' }}>
        <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />
        <span>
          By force: go by its Terraform state files instead of its backend. Refused unless every one of them (the core's, each
          enclave instance's, the images' and the Player view's) can be read and holds no resources, so no guest is left behind.
        </span>
      </label>
    </Ask>
  );
};

export const DeploymentsPage: React.FC = () => {
  const { deployments, loaded, refresh } = useDeployments();
  const [nodes, setNodes] = useState<NodeInfo[]>([]);
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState<{ key: SortKey; down: boolean }>({ key: 'deployment', down: false });
  const [asking, setAsking] = useState<Asking | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    const load = () => control.nodes().then(setNodes).catch(() => undefined);
    load();
    const timer = setInterval(load, 15000);
    return () => clearInterval(timer);
  }, []);

  const listed = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const found = needle
      ? deployments.filter((d) => [d.id, d.name, d.owner, where(d), STATE_LABELS[deploymentState(d)][1], ...d.members.map((m) => m.user)]
        .some((v) => v?.toLowerCase().includes(needle)))
      : deployments;
    const by = SORT[sort.key];
    return [...found].sort((a, b) => (by(a).localeCompare(by(b)) || a.id.localeCompare(b.id)) * (sort.down ? -1 : 1));
  }, [deployments, search, sort]);

  // One lock per cluster, whichever of its nodes reports it
  const clusters = nodes.filter((n, i) => n.host && nodes.findIndex((m) => m.host === n.host) === i);
  const done = (text: string) => {
    setAsking(null);
    setMessage(text);
    refresh();
    control.nodes().then(setNodes).catch(() => undefined);
  };
  const close = () => setAsking(null);
  const head = (key: SortKey, label: string) => (
    <th aria-sort={sort.key === key ? (sort.down ? 'descending' : 'ascending') : undefined}>
      <button onClick={() => setSort({ key, down: sort.key === key ? !sort.down : key === 'updated' })}>
        {label}{sort.key === key ? (sort.down ? ' ▾' : ' ▴') : ''}
      </button>
    </th>
  );

  return (
    <div>
      {message && <div className="gs-banner info">{message}</div>}
      <div className="gs-box">
        <h3>Cluster locks</h3>
        <div className="gs-muted" style={{ marginBottom: 6 }}>One job at a time changes a Proxmox cluster; the others wait for its lock.</div>
        {clusters.length === 0 && <div className="gs-muted">No clusters reported yet.</div>}
        {clusters.map((n) => (
          <div key={n.host} className="gs-row" style={{ padding: '2px 0' }}>
            <span>{n.connection_name || n.connection || 'No connection'}</span> <span className="gs-mono gs-muted">{n.host}</span> <LockState n={n} />
          </div>
        ))}
      </div>
      <div className="gs-box">
        <h3>Deployments <span className="gs-muted" style={{ fontWeight: 400 }}>{listed.length} of {deployments.length}</span><span className="gs-spacer" />
          <input className="gs-input" style={{ width: 260 }} placeholder="Search ID, name, owner, member, node, state" aria-label="Search deployments"
            value={search} onChange={(e) => setSearch(e.target.value)} />
        </h3>
        <table className="gs-table">
          <thead>
            <tr>{head('deployment', 'Deployment')}{head('owner', 'Owner')}<th>Members</th>{head('where', 'Connection · node')}{head('state', 'State')}
              <th>Enclaves</th><th title="What its guests were given on its node, whether they use it or not">Allocated</th><th>Job</th>{head('updated', 'Updated')}<th /></tr>
          </thead>
          <tbody>
            {listed.map((d) => {
              const state = deploymentState(d);
              const [tone, label] = STATE_LABELS[state];
              const job = d.summary?.active_job;
              return (
                <tr key={d.id}>
                  <td><Link to={`/d/${d.id}`}>{d.name}</Link>{' '}<span className="gs-mono gs-muted">{d.id}</span>{d.default && <> <span className="gs-pill">default</span></>}</td>
                  <td>{d.owner || <span className="gs-muted">nobody</span>}</td>
                  <td title={d.members.map((m) => `${m.user} (${m.access})`).join(', ') || undefined}>
                    <Link to={`/d/${d.id}/settings`} aria-label={`${d.id} members`}>{d.members.length}</Link>
                  </td>
                  <td>{where(d) || <span className="gs-muted">unknown</span>}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    <span className={`gs-pill ${tone}`}>{busy(state) ? '⟳ ' : ''}{label}</span>
                    {changesPending(d) && <> <span className="gs-pill warn">Changes pending</span></>}
                  </td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    {d.summary ? <>{d.summary.instances_live} live{d.summary.instances_failed ? <> · <span className="gs-pill bad">{d.summary.instances_failed} failed</span></> : null}</>
                      : <span className="gs-muted">unknown</span>}
                  </td>
                  <td className={d.summary?.usage ? undefined : 'gs-muted'} style={{ fontSize: 11 }}>{usageText(d.summary?.usage)}</td>
                  <td>
                    {job ? (
                      <>
                        <Link to={`/d/${d.id}/jobs/${job.id}`}>{briefLabel(job)}</Link>{' '}
                        <button className="gs-btn ghost sm" aria-label={`Force-cancel ${d.id}'s job`} onClick={() => setAsking({ kind: 'cancel', d })}>Force-cancel</button>
                      </>
                    ) : <span className="gs-muted">none</span>}
                  </td>
                  <td className="gs-muted" style={{ whiteSpace: 'nowrap' }}>{ago(updated(d))}</td>
                  <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                    <button className="gs-btn ghost sm" aria-label={`Change ${d.id}'s owner`} onClick={() => setAsking({ kind: 'owner', d })}>Owner</button>{' '}
                    <button className="gs-btn ghost sm" aria-label={`Destroy ${d.id}'s resources`} disabled={!answering(d) || !mayHaveDeployed(d) || busy(state)}
                      title={!answering(d) ? "Its backend isn't answering" : busy(state) ? 'A job is running' : !mayHaveDeployed(d) ? 'Nothing is deployed' : undefined}
                      onClick={() => setAsking({ kind: 'destroy', d })}>Destroy</button>{' '}
                    <button className="gs-btn ghost sm" aria-label={`Remove ${d.id}`} onClick={() => setAsking({ kind: 'remove', d })}>Remove</button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {!loaded && <div className="gs-empty">Loading the deployments…</div>}
        {loaded && listed.length === 0 && <div className="gs-empty">{deployments.length ? 'No deployments match.' : 'No deployments yet.'}</div>}
      </div>

      {asking?.kind === 'owner' && <OwnerModal d={asking.d} onClose={close} onDone={done} />}
      {asking?.kind === 'remove' && <RemoveModal d={asking.d} onClose={close} onDone={done} />}
      {asking?.kind === 'destroy' && (
        <Ask title={`Destroy what ${asking.d.id} has deployed?`} action="Destroy" tone="bad" typed={asking.d.id} onClose={close} onDone={done}
          run={async () => { const jobs = await control.destroyResources(asking.d.id); return `Destroying ${asking.d.id}: ${jobs.length} job${jobs.length === 1 ? '' : 's'} queued`; }}>
          <p>
            This destroys every enclave instance of {asking.d.owner ? <>{asking.d.owner}'s</> : 'the'} deployment <b>{asking.d.name}</b>, then its
            core: every guest it has on Proxmox. The deployment, its draft and its enclave library stay.
          </p>
        </Ask>
      )}
      {asking?.kind === 'cancel' && asking.d.summary?.active_job && (
        <Ask title={`Force-cancel ${asking.d.id}'s job?`} action="Force-cancel" tone="bad" onClose={close} onDone={done}
          run={async () => {
            const result = await control.forceCancelJob(asking.d.id, asking.d.summary!.active_job!.id);
            return `${asking.d.id}'s job is ${result.job?.state ?? 'stopped'}${result.restarted ? '; its backend was restarted' : ''}`;
          }}>
          <p>
            <b>{briefLabel(asking.d.summary.active_job)}</b> is asked to cancel, as Cancel does on its page. If it is still running a few seconds
            later, the deployment's backend is restarted: that interrupts the job's Terraform or Ansible, kills what doesn't stop, frees the
            cluster's lock, and stops every other job running in this deployment.
          </p>
          <p className="gs-muted">Guests the job was making may be left half made: retry the job, or destroy them, afterwards.</p>
        </Ask>
      )}
    </div>
  );
};
