/**
 * The deployment's enclave instances. An instance opens on its sites and their hosts (cards with
 * Desktop, Console, Stop), as a list or as its network (a diagram whose selected node shows the
 * host's card or the edge's row); Manage has its reset, DNS records, certificates, jobs and
 * Destroy. Which enclaves are built is the builder's (Configuration); here they are used.
 * The open instance is the URL's (/d/:dep/enclaves/:id), with ?view=network or ?view=manage.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { canIn } from '../../auth/AuthProvider';
import { EdgeRow } from '../../components/EdgeRow';
import { HostCard, hostGroups } from '../../components/HostCard';
import { ACTIVE, InstanceState } from '../../components/InstanceState';
import { Tip } from '../../components/Tip';
import { EnclaveTopology } from '../../components/topology/EnclaveTopology';
import { describe, fromManifest, internetRouters } from '../../components/topology/graph';
import { TERRAIN_EVENT } from '../../hooks/useTerrainEvents';
import { APIError, apiService } from '../../services/api';
import { Deployment } from '../../types/control';
import { ActionRequest, InstanceSummary, InstanceView, JobRecord } from '../../types/slices';
import { ago, kindLabel } from '../jobs/format';
import { JobDetail, StatePill } from '../jobs/JobDetail';

const enclaveOf = (i: { enclave?: { slug: string; version: string }; slice: { slug: string; version: string } }) => i.enclave ?? i.slice;

// The hosts as a list or as the network, or Manage
type Panel = 'hosts' | 'network' | 'manage';
const PANELS: Panel[] = ['hosts', 'network', 'manage'];

interface Props {
  deployment: Deployment;
  /** The instance in the URL; none opens lastId when it is still listed, else the first */
  selectedId: string | null;
  lastId?: string | null;
  onSelect: (id: string | null) => void;
  onShowOnMap: (lat: number, lng: number) => void;
  onOpenConsole: (hostname: string) => void;
  onOpenDesktop: (hostname: string) => void;
}

export const EnclavesPage: React.FC<Props> = ({ deployment, selectedId, lastId, onSelect, onShowOnMap, onOpenConsole, onOpenDesktop }) => {
  const [instances, setInstances] = useState<InstanceSummary[]>([]);
  const [showDestroyed, setShowDestroyed] = useState(false);
  const [view, setView] = useState<InstanceView | null>(null);
  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  // Images with a desktop in the browser (the `desktop` feature, e.g. grayspace-desktop)
  const [desktopImages, setDesktopImages] = useState<Set<string>>(new Set());
  // The URL names an instance there isn't
  const [missing, setMissing] = useState(false);
  // Hosts (sites and their hosts, listed or drawn) or Manage (actions, records, jobs, Destroy), from ?view=; without it, it follows the state
  const [params, setParams] = useSearchParams();
  const asked = params.get('view') as Panel | null;
  const panel: Panel | null = asked && PANELS.includes(asked) ? asked : null;
  const setPanel = useCallback((view: Panel) => setParams({ view }, { replace: true }), [setParams]);
  // Hosts goes back to whichever of the list and the network was last shown
  const hostsAs = useRef<Panel>('hosts');
  if (panel === 'hosts' || panel === 'network') hostsAs.current = panel;
  // The network's selected node, and where the map layer puts the instance's internet hosts (the manifest doesn't say)
  const [node, setNode] = useState<string | null>(null);
  const [routers, setRouters] = useState<Record<string, string>>({});
  const canBuild = canIn(deployment, 'build');
  const canOperate = canIn(deployment, 'operate');

  const loadList = useCallback(async () => {
    try {
      setInstances(await apiService.getInstances(showDestroyed));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [showDestroyed]);

  const loadSelected = useCallback(async () => {
    if (!selectedId) return;
    try {
      const [v, j] = await Promise.all([apiService.getInstance(selectedId), apiService.getJobs(selectedId)]);
      setView(v);
      setJobs(j);
      setJobId((current) => current ?? j[0]?.id ?? null);
    } catch (err) {
      if (err instanceof APIError && err.status === 404) setMissing(true);
      else setError(err instanceof Error ? err.message : String(err));
    }
  }, [selectedId]);

  useEffect(() => {
    loadList();
  }, [loadList]);

  useEffect(() => {
    apiService.getImages()
      .then((images) => setDesktopImages(new Set(images.filter((i) => i.features.includes('desktop')).map((i) => i.name))))
      .catch(() => undefined);
  }, []);

  // Open the last instance, or the first, when the URL names none
  useEffect(() => {
    if (!selectedId && instances.length) onSelect((instances.find((i) => i.id === lastId) ?? instances[0]).id);
  }, [selectedId, lastId, instances, onSelect]);

  useEffect(() => {
    setView(null);
    setJobs([]);
    setJobId(null);
    setError(null);
    setMessage(null);
    setMissing(false);
    setNode(null);
    setRouters({});
    loadSelected();
  }, [selectedId, loadSelected]);

  // Refresh on instance and job events, and every 10 s while something is in progress
  useEffect(() => {
    const onEvent = (e: Event) => {
      const type = (e as CustomEvent).detail?.type;
      if (type === 'instance.update' || type === 'job.update') {
        loadList();
        loadSelected();
      }
    };
    window.addEventListener(TERRAIN_EVENT, onEvent);
    const active = instances.some((i) => ACTIVE.includes(i.state));
    const timer = active ? setInterval(() => { loadList(); loadSelected(); }, 10000) : undefined;
    return () => {
      window.removeEventListener(TERRAIN_EVENT, onEvent);
      if (timer) clearInterval(timer);
    };
  }, [instances, loadList, loadSelected]);

  const act = async (request: ActionRequest, label: string) => {
    if (!view) return;
    setBusy(label);
    setError(null);
    setMessage(null);
    try {
      setMessage((await apiService.instanceAction(view.id, request)).message);
      await loadSelected();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const destroy = async () => {
    if (!view || !window.confirm(`Destroy instance ${view.id}? Its hosts, DNS records and certificates are removed.`)) return;
    try {
      setJobId((await apiService.destroyInstance(view.id)).job.id);
      setPanel('manage');
      await Promise.all([loadSelected(), loadList()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const showSite = (site: string) => view && apiService.getMap(view.id).then((fc) => {
    const f = fc.features.find((x) => x.id === `${view.id}/${site}`);
    if (f && f.geometry.type === 'Point') onShowOnMap(f.geometry.coordinates[1], f.geometry.coordinates[0]);
  }).catch(() => undefined);

  const ready = view?.state === 'ready';
  // A built instance opens on its hosts; one being built, failed or destroyed on its jobs
  const tab: Panel = panel ?? (view && !view.hosts.length && view.state !== 'ready' ? 'manage' : 'hosts');
  const groups = view ? hostGroups(view.sites, view.hosts) : [];
  const graph = useMemo(() => (view ? fromManifest(view, routers) : { nodes: [], links: [] }), [view, routers]);
  const internet = tab === 'network' && Boolean(view?.hosts.some((h) => !h.site));
  useEffect(() => {
    if (!internet || !selectedId) return undefined;
    let current = true;
    apiService.getMap(selectedId).then((layer) => current && setRouters(internetRouters(layer.features))).catch(() => undefined);
    return () => { current = false; };
  }, [internet, selectedId]);
  const chosen = graph.nodes.find((n) => n.id === node);
  const chosenHost = chosen?.hostname ? view?.hosts.find((h) => h.hostname === chosen.hostname) : undefined;
  const chosenSite = chosen?.kind === 'edge' ? view?.sites.find((s) => s.name === chosen.site) : undefined;

  return (
    <div className="gs-page gs-dark">
      <div className="gs-row" style={{ marginBottom: 10 }}>
        <div>
          <h2 className="gs-title">Enclaves</h2>
        </div>
        <span className="gs-spacer" />
        <label className="gs-row gs-muted"><input type="checkbox" checked={showDestroyed} onChange={(e) => setShowDestroyed(e.target.checked)} /> show destroyed</label>
      </div>
      {error && <div className="gs-banner bad">{error}</div>}
      <div className="gs-split" style={{ gridTemplateColumns: 'minmax(320px, 0.8fr) minmax(0, 2fr)' }}>
        <div className="gs-box" style={{ padding: 0 }}>
          {instances.length === 0 ? (
            <div className="gs-empty">No enclaves deployed.{canBuild && <> <Link to={`/d/${deployment.id}/build/enclaves`}>Add enclaves</Link></>}</div>
          ) : (
            <table className="gs-table gs-clickable">
              <thead><tr><th>Instance</th><th>Enclave</th><th>State</th><th>Hosts</th></tr></thead>
              <tbody>
                {instances.map((i) => (
                  <tr key={i.id} className={selectedId === i.id ? 'selected' : ''} onClick={() => onSelect(i.id)}>
                    <td className="gs-mono">{i.id}</td>
                    <td>{enclaveOf(i).slug}<div className="gs-muted" style={{ fontSize: 10.5 }}>{i.sites} site{i.sites === 1 ? '' : 's'}</div></td>
                    <td><InstanceState state={i.state} />{i.error && <div className="gs-muted" style={{ fontSize: 10.5, color: 'var(--gs-bad)' }}>{i.error.slice(0, 80)}</div>}</td>
                    <td>{i.hosts}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        <div>
          {missing && <div className="gs-box"><div className="gs-muted">No enclave <span className="gs-mono">{selectedId}</span>.</div></div>}
          {view && (
            <>
              <div className="gs-box">
                <h3 style={{ margin: 0 }}>
                  <span className="gs-mono">{view.id}</span> <InstanceState state={view.state} />
                  <span className="gs-muted" style={{ fontWeight: 400 }}>
                    {enclaveOf(view).slug}{view.core && <> · {view.core.name ?? 'local CSVs'}</>} · {ago(view.created)}
                  </span>
                  <Tip text={`Version ${enclaveOf(view).version.replace('sha256:', '').slice(0, 12)}${view.core ? `, ${view.core.scope} core` : ''}. Created ${new Date(view.created).toLocaleString()}.`} />
                  <span className="gs-spacer" />
                  {tab !== 'manage' && (
                    <div className="gs-seg" role="group" aria-label="Hosts as">
                      <button className={tab === 'hosts' ? 'on' : ''} aria-pressed={tab === 'hosts'} onClick={() => setPanel('hosts')}>List</button>
                      <button className={tab === 'network' ? 'on' : ''} aria-pressed={tab === 'network'} onClick={() => setPanel('network')}>Network</button>
                    </div>
                  )}
                  <div className="gs-seg" role="group" aria-label="Instance view">
                    <button className={tab !== 'manage' ? 'on' : ''} aria-pressed={tab !== 'manage'} onClick={() => setPanel(hostsAs.current)}>Hosts</button>
                    <button className={tab === 'manage' ? 'on' : ''} aria-pressed={tab === 'manage'} onClick={() => setPanel('manage')}>⚙ Manage</button>
                  </div>
                </h3>
                {view.error && <div className="gs-banner bad" style={{ marginTop: 8, marginBottom: 0 }}>{view.error}</div>}
                {message && <div className="gs-banner info" style={{ marginTop: 8, marginBottom: 0 }}>{message}</div>}
              </div>

              {tab === 'hosts' ? (
                <>
                  {groups.map(({ site, hosts }) => (
                    <div className="gs-box" key={site?.name ?? '(internet)'}>
                      <h3>
                        {site ? site.name : 'Internet'}
                        {site && <span className="gs-muted gs-mono" style={{ fontWeight: 400, fontSize: 11 }}>
                          {site.segments.map((g) => `${g.name} ${g.cidr}`).join(', ')}
                        </span>}
                        <span className="gs-spacer" />
                        {site && <button className="gs-btn ghost sm" onClick={() => showSite(site.name)}>Map</button>}
                      </h3>
                      {site && <EdgeRow site={site} onConsole={canOperate ? onOpenConsole : undefined} />}
                      {hosts.length === 0 ? <div className="gs-muted">No hosts.</div> : (
                        <div className="dns-cards-grid">
                          {hosts.map((h) => <HostCard key={h.hostname} host={h} multiSegment={(site?.segments.length ?? 0) > 1}
                            canOperate={canOperate} ready={ready} busy={Boolean(busy)} desktop={desktopImages.has(h.image)}
                            onDesktop={onOpenDesktop} onConsole={onOpenConsole}
                            onPower={(action) => act({ action, target: h.hostname }, h.hostname)} />)}
                        </div>
                      )}
                    </div>
                  ))}
                  {groups.length === 0 && <div className="gs-box"><div className="gs-muted">{ready ? 'No hosts.' : 'Hosts appear here once the instance is built.'}</div></div>}
                </>
              ) : tab === 'network' ? (
                <div className="gs-box">
                  {graph.nodes.length === 0 ? <div className="gs-muted">{ready ? 'No hosts.' : 'Its network appears here once the instance is built.'}</div> : (
                    <>
                      <EnclaveTopology graph={graph} label={`Network of ${view.id}`} selected={node} onSelect={(n) => setNode(n.id === node ? null : n.id)} />
                      {/* Stays in sight under a diagram taller than the page */}
                      {chosen ? (
                        <div className="gs-topo-detail" aria-label={`Selected: ${chosen.label}`} role="region">
                          {chosenHost ? (
                            <HostCard host={chosenHost} multiSegment canOperate={canOperate} ready={ready} busy={Boolean(busy)} desktop={desktopImages.has(chosenHost.image)}
                              onDesktop={onOpenDesktop} onConsole={onOpenConsole} onPower={(action) => act({ action, target: chosenHost.hostname }, chosenHost.hostname)} />
                          ) : chosenSite ? (
                            <EdgeRow site={chosenSite} onConsole={canOperate ? onOpenConsole : undefined} />
                          ) : <div>{describe(chosen)}</div>}
                          <button className="gs-btn ghost sm" aria-label="Clear the selection" onClick={() => setNode(null)}>×</button>
                        </div>
                      ) : <div className="gs-muted gs-topo-hint">Select a host for its card and actions, or an edge router for its addresses.</div>}
                    </>
                  )}
                </div>
              ) : (
                <>
                  {(ready || canBuild) && (
                    <div className="gs-box">
                      <h3>Actions</h3>
                      <div className="gs-row">
                        {canOperate && ready && (
                          <button className="gs-btn ghost sm" disabled={Boolean(busy)} title="Clear added link conditions and DNS records, bring links up, start stopped hosts"
                            onClick={() => act({ action: 'reset' }, 'reset')}>{busy === 'reset' ? 'Resetting…' : 'Reset actions'}</button>
                        )}
                        <span className="gs-spacer" />
                        {canBuild && view.state !== 'destroyed' && view.state !== 'destroying' && (
                          <button className="gs-btn bad sm" title="Remove its hosts, DNS records and certificates" onClick={destroy}>Destroy</button>
                        )}
                      </div>
                    </div>
                  )}

                  {(view.dns.length > 0 || view.certificates.length > 0) && (
                    <div className="gs-grid2" style={{ alignItems: 'start' }}>
                      <div className="gs-box">
                        <h3>DNS records</h3>
                        {view.dns.length === 0 ? <div className="gs-muted">None.</div> : (
                          <table className="gs-table">
                            <thead><tr><th>Name</th><th>Type</th><th>Data</th></tr></thead>
                            <tbody>{view.dns.map((r) => <tr key={`${r.name}-${r.type}-${r.data}`}><td className="gs-mono">{r.name}</td><td>{r.type}</td><td className="gs-mono">{r.data}</td></tr>)}</tbody>
                          </table>
                        )}
                      </div>
                      <div className="gs-box">
                        <h3>Certificates</h3>
                        {view.certificates.length === 0 ? <div className="gs-muted">None.</div> : (
                          <table className="gs-table">
                            <thead><tr><th>Host</th><th>Names</th><th>CA</th></tr></thead>
                            <tbody>{view.certificates.map((c) => <tr key={c.host}><td className="gs-mono">{c.host}</td><td className="gs-mono" style={{ fontSize: 11 }}>{c.names.join(', ')}</td><td>{c.ca}</td></tr>)}</tbody>
                          </table>
                        )}
                      </div>
                    </div>
                  )}

                  <div className="gs-box">
                    <h3>Jobs</h3>
                    <table className="gs-table gs-clickable">
                      <tbody>{jobs.map((j) => (
                        <tr key={j.id} className={jobId === j.id ? 'selected' : ''} onClick={() => setJobId(j.id)}>
                          <td>{kindLabel(j.kind)}{j.retry_of && <span className="gs-muted"> (retry)</span>}</td>
                          <td><StatePill state={j.state} /></td>
                          <td className="gs-muted">{j.stage ?? ''}{j.attempt ? ` (${j.attempt})` : ''}</td>
                          <td className="gs-muted">{ago(j.created)}</td>
                          <td style={{ textAlign: 'right' }}><Link className="gs-btn ghost sm" to={`/d/${deployment.id}/jobs/${j.id}`} onClick={(e) => e.stopPropagation()}>Open in Jobs</Link></td>
                        </tr>
                      ))}</tbody>
                    </table>
                  </div>
                  {jobId && <JobDetail key={jobId} deploymentId={deployment.id} jobId={jobId} canBuild={canBuild} onRetried={(id) => { setJobId(id); loadSelected(); }} />}
                </>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
