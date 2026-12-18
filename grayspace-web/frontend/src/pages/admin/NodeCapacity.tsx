/**
 * A Proxmox node's headroom (GET /api/v1/nodes), on Platform: each node chip is colored by how full
 * it is (memory or storage, whichever is fuller) and opens its capacity, deployments and lock. A
 * connection's Resources lists what each deployment allocates on its nodes beside what they use.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { NodeInfo, ProxmoxConnection, Usage } from '../../types/control';
import { Bar } from '../builder/parts';

const GIB = 2 ** 30;
const MIB = 2 ** 20;

/** A size in GiB as people read it: "512 MiB", "48.5 GiB", "1.2 TiB". */
export const size = (gib: number): string =>
  (gib >= 1024 ? `${(gib / 1024).toFixed(1)} TiB` : gib >= 1 ? `${Number(gib.toFixed(1))} GiB` : `${Math.round(gib * 1024)} MiB`);

/** What a deployment allocates, in a line; "unknown" when its backend didn't say (never "nothing"). */
export const usageText = (u: Usage | null | undefined): string =>
  (u ? `${u.guests} guest${u.guests === 1 ? '' : 's'} · ${u.cores} core${u.cores === 1 ? '' : 's'} · ${size(u.memory_mib / 1024)} memory · ${size(u.disk_gib)} disk` : 'unknown');

const share = (part: number, whole: number | null | undefined): string => (whole ? ` · ${Math.round((part / whole) * 100)}%` : '');

/** The fuller of memory and storage, 0 to 1; null when the node didn't say. */
export const fullness = (n: NodeInfo | undefined): number | null => {
  const c = n?.capacity;
  if (!c) return null;
  const shares = [
    c.memory_total && c.memory_free != null ? 1 - c.memory_free / c.memory_total : null,
    c.storage_total && c.storage_free != null ? 1 - c.storage_free / c.storage_total : null,
  ].filter((x): x is number => x != null);
  return shares.length ? Math.max(...shares) : null;
};

export const tone = (share: number | null): string => (share == null ? '' : share > 0.9 ? 'bad' : share > 0.75 ? 'warn' : 'ok');

export const summary = (n: NodeInfo | undefined): string => {
  const c = n?.capacity;
  if (!c) return 'Capacity unknown';
  const part = (label: string, total?: number | null, free?: number | null) =>
    total && free != null ? `${label} ${Math.round((1 - free / total) * 100)}% used (${((total - free) / GIB).toFixed(0)} of ${(total / GIB).toFixed(0)} GiB)` : null;
  return [part('Memory', c.memory_total, c.memory_free), part('Storage', c.storage_total, c.storage_free)].filter(Boolean).join(' · ') || 'Capacity unknown';
};

/** The node of a connection in GET /nodes: by connection, or by host for nodes listed without one. */
export const nodeOf = (nodes: NodeInfo[], c: ProxmoxConnection, name: string): NodeInfo | undefined =>
  nodes.find((n) => n.node === name && (n.connection ? n.connection === c.id : n.host === c.host));

/** What the node uses now, as Proxmox reports it: CPU, memory, the guests' storage and the images'. */
const Used: React.FC<{ c: NodeInfo['capacity'] }> = ({ c }) => {
  if (!c) return <div className="gs-muted">The node didn't answer.</div>;
  const used = (total?: number | null, free?: number | null) => (total != null && free != null ? total - free : null);
  return (
    <>
      <Bar label={`CPU (${c.cpus ?? '?'} cores)`} used={c.cpu_usage} total={1} unit={() => ''} />
      <Bar label="Memory" used={used(c.memory_total, c.memory_free)} total={c.memory_total} />
      <Bar label={`Storage${c.storage ? ` (${c.storage})` : ''}`} used={used(c.storage_total, c.storage_free)} total={c.storage_total} />
      {c.filestore && <Bar label={`Images and templates (${c.filestore})`} used={used(c.filestore_total, c.filestore_free)} total={c.filestore_total} />}
    </>
  );
};

/** Who holds the cluster's lock, by the holder's own record: a deployment's job (linked), or a task run from the command line. */
export const LockState: React.FC<{ n: NodeInfo }> = ({ n }) => {
  if (!n.locked) return <>free</>;
  const lock = n.lock;
  if (!lock) return <span className="gs-pill info" title="The holder left no record: a task from an older GraySpace tree, or one whose process is gone">held</span>;
  const since = lock.since && !Number.isNaN(Date.parse(lock.since)) ? ` since ${new Date(lock.since).toLocaleTimeString()}` : '';
  return (
    <span className="gs-pill info" title={lock.pid ? `Process ${lock.pid}` : undefined}>
      held by {lock.deployment || 'an unnamed deployment'}'s{' '}
      {lock.job && lock.deployment ? <Link to={`/d/${lock.deployment}/jobs/${lock.job}`}>job {lock.job}</Link> : lock.command ? <span className="gs-mono">{lock.command}</span> : 'task'}
      {!lock.job && ' (command line)'}{since}
    </span>
  );
};

export const NodeCard: React.FC<{ n: NodeInfo }> = ({ n }) => (
  <>
    <Used c={n.capacity} />
    <div className="gs-row" style={{ flexWrap: 'wrap', gap: 5, marginTop: 8 }}>
      <span className="gs-muted">Deployments</span>{n.deployments.length ? n.deployments.map((d) => <span key={d} className="gs-tag">{d}</span>) : <span className="gs-muted">none</span>}
    </div>
    <div className="gs-muted" style={{ marginTop: 6 }}>Lock: <LockState n={n} /></div>
  </>
);

/**
 * A node's resources: what it uses now (the bars, from Proxmox) beside what each deployment on it allocates (what its
 * guests were given, used or not), with the share of the node's CPUs, memory and block storage that is.
 */
export const NodeResources: React.FC<{ name: string; n: NodeInfo | undefined }> = ({ name, n }) => {
  if (!n) return <div className="gs-muted" style={{ margin: '6px 0' }}><span className="gs-mono">{name}</span>: not listed by the nodes' report yet.</div>;
  const c = n.capacity;
  const known = n.deployments.map((d) => n.usage?.[d]).filter((u): u is Usage => Boolean(u));
  const unknown = n.deployments.length - known.length;
  const sum = (key: keyof Usage) => known.reduce((total, u) => total + u[key], 0);
  const cells = (u: Usage) => (
    <>
      <td>{u.guests}</td>
      <td>{u.cores}{share(u.cores, c?.cpus)}</td>
      <td>{size(u.memory_mib / 1024)}{share(u.memory_mib * MIB, c?.memory_total)}</td>
      <td>{size(u.disk_gib)}{share(u.disk_gib * GIB, c?.storage_total)}</td>
    </>
  );
  return (
    <div className="gs-box" style={{ background: 'transparent' }} aria-label={`Resources of ${name}`} role="group">
      <div className="gs-row"><b className="gs-mono">{name}</b><span className="gs-spacer" /><span className="gs-muted">Lock: <LockState n={n} /></span></div>
      <div className="gs-grid2" style={{ alignItems: 'start' }}>
        <div>
          <div className="gs-muted" style={{ fontSize: 11, marginTop: 6 }}>In use now, from Proxmox</div>
          <Used c={c} />
        </div>
        <div>
          <div className="gs-muted" style={{ fontSize: 11, marginTop: 6 }}>Allocated to deployments: what their guests were given, and its share of the node</div>
          {n.deployments.length === 0 ? <div className="gs-muted" style={{ marginTop: 6 }}>No deployments on this node.</div> : (
            <table className="gs-table">
              <thead><tr><th>Deployment</th><th>Guests</th><th>Cores</th><th>Memory</th><th>Disk</th></tr></thead>
              <tbody>
                {n.deployments.map((d) => {
                  const u = n.usage?.[d];
                  return (
                    <tr key={d}>
                      <td><Link className="gs-mono" to={`/d/${d}`}>{d}</Link></td>
                      {u ? cells(u) : <td colSpan={4} className="gs-muted">unknown: its backend isn't answering</td>}
                    </tr>
                  );
                })}
                {n.deployments.length > 1 && known.length > 0 && (
                  <tr style={{ fontWeight: 600 }}>
                    <td>Allocated{unknown ? <span className="gs-muted" style={{ fontWeight: 400 }}> (without {unknown} unknown)</span> : null}</td>
                    {cells({ guests: sum('guests'), cores: sum('cores'), memory_mib: sum('memory_mib'), disk_gib: sum('disk_gib') })}
                  </tr>
                )}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
};

export const NodeModal: React.FC<{ name: string; connection: string; n: NodeInfo | undefined; onClose: () => void }> = ({ name, connection, n, onClose }) => (
  <div className="gs-modal-bg" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
    <div className="gs-modal" role="dialog" aria-label={`Node ${name}`}>
      <h3><span className="gs-mono">{name}</span> <span className="gs-muted" style={{ fontWeight: 400 }}>{connection}</span></h3>
      {n ? <NodeCard n={n} /> : <div className="gs-muted">Not listed by the nodes' report yet.</div>}
      <div className="gs-actions"><button className="gs-btn ghost" onClick={onClose}>Close</button></div>
    </div>
  </div>
);
