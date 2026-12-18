/**
 * The map's pane for an enclave instance (a site's or an internet host's marker selects it): the
 * enclave and its version, state, each site's edge router and hosts, DNS names and certificates,
 * from the manifest (GET /instances/{id}). Manage opens the instance's page on its Manage panel,
 * and a site's Show network opens its network at its diamond on the map.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { TERRAIN_EVENT } from '../hooks/useTerrainEvents';
import { APIError, apiService } from '../services/api';
import { InstanceView } from '../types/slices';
import { EdgeRow } from './EdgeRow';
import { HostCard, hostGroups } from './HostCard';
import { InstanceState } from './InstanceState';

interface EnclaveDetailPanelProps {
  instanceId: string;
  /** The open deployment, for the link to the instance's page */
  deploymentId: string;
  /** May open consoles and desktops, and stop and start hosts (operate access) */
  canOperate?: boolean;
  onClose: () => void;
  onOpenConsole: (hostname: string) => void;
  onOpenDesktop: (hostname: string) => void;
  /** The sites (instance/site, as the map's features) whose network is open on the map */
  expandedSites?: string[];
  /** Opens or closes a site's network on the map; without it the pane doesn't offer to */
  onToggleSite?: (site: string) => void;
}

export const EnclaveDetailPanel: React.FC<EnclaveDetailPanelProps> = ({ instanceId, deploymentId, canOperate = false, onClose, onOpenConsole, onOpenDesktop, expandedSites = [], onToggleSite }) => {
  const [view, setView] = useState<InstanceView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Images with a desktop in the browser (the `desktop` feature)
  const [desktopImages, setDesktopImages] = useState<Set<string>>(new Set());

  const load = useCallback(async () => {
    try {
      setView(await apiService.getInstance(instanceId));
      setError(null);
    } catch (err) {
      setView(null);
      setError(err instanceof APIError && err.status === 404 ? `No enclave ${instanceId}.` : err instanceof Error ? err.message : String(err));
    }
  }, [instanceId]);

  useEffect(() => {
    setView(null);
    setError(null);
    load();
  }, [load]);

  useEffect(() => {
    apiService.getImages()
      .then((images) => setDesktopImages(new Set(images.filter((i) => i.features.includes('desktop')).map((i) => i.name))))
      .catch(() => undefined);
  }, []);

  // Its state and its hosts' change with its jobs and actions, whoever runs them
  useEffect(() => {
    const onEvent = (e: Event) => {
      const event = (e as CustomEvent).detail;
      if ((event?.type === 'instance.update' && event.id === instanceId) || (event?.type === 'action.applied' && event.instance === instanceId)) load();
    };
    window.addEventListener(TERRAIN_EVENT, onEvent);
    return () => window.removeEventListener(TERRAIN_EVENT, onEvent);
  }, [instanceId, load]);

  const power = async (action: 'host.stop' | 'host.start', hostname: string) => {
    setBusy(true);
    try {
      await apiService.instanceAction(instanceId, { action, target: hostname });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const enclave = view ? view.enclave ?? view.slice : null;
  const ready = view?.state === 'ready';

  return (
    <div className="side-panel gs-enclave-panel">
      <div className="panel-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
          <h2>{instanceId}</h2>
          {view && <InstanceState state={view.state} />}
          <Link className="gs-btn sm" to={`/d/${deploymentId}/enclaves/${instanceId}?view=manage`} title="Its actions, DNS records, certificates, jobs and Destroy, on the Enclaves page">⚙ Manage</Link>
        </div>
        <button className="close-button" onClick={onClose} aria-label="Close">×</button>
      </div>
      <div className="panel-content">
        {error && <div className="gs-banner bad">{error}</div>}
        {!view && !error && <div className="view-loading"><div className="spinner"></div><span>Loading...</span></div>}
        {view && enclave && (
          <>
            <div className="info-section">
              <div className="info-grid">
                <span className="info-label">Enclave:</span>
                <span className="info-value">{enclave.slug}</span>
                <span className="info-label">Version:</span>
                <span className="info-value gs-mono" title={enclave.version}>{enclave.version.replace('sha256:', '').slice(0, 12)}</span>
                {view.core && <><span className="info-label">Core:</span><span className="info-value">{view.core.name ?? 'local CSVs'} · {view.core.scope}</span></>}
              </div>
              {view.error && <div className="gs-banner bad" style={{ marginTop: 8, marginBottom: 0 }}>{view.error}</div>}
            </div>

            {hostGroups(view.sites, view.hosts).map(({ site, hosts }) => (
              <div className="info-section" key={site?.name ?? '(internet)'}>
                <h3 className="gs-site-heading">
                  {site ? `Site ${site.name}` : 'Internet hosts'}
                  {site && onToggleSite && (
                    <button className="gs-btn ghost sm" aria-pressed={expandedSites.includes(`${instanceId}/${site.name}`)} title="Its edge router, segments and hosts as a diagram, at the site on the map"
                      onClick={() => onToggleSite(`${instanceId}/${site.name}`)}>{expandedSites.includes(`${instanceId}/${site.name}`) ? 'Hide network' : 'Show network'}</button>
                  )}
                </h3>
                {site && <EdgeRow site={site} onConsole={canOperate ? onOpenConsole : undefined} />}
                <div className="gs-panel-hosts">
                  {hosts.map((h) => (
                    <HostCard key={h.hostname} host={h} multiSegment={(site?.segments.length ?? 0) > 1}
                      canOperate={canOperate} ready={ready} busy={busy} desktop={desktopImages.has(h.image)}
                      onDesktop={onOpenDesktop} onConsole={onOpenConsole} onPower={(action) => power(action, h.hostname)} />
                  ))}
                </div>
                {site && hosts.length === 0 && <div className="gs-muted">No hosts.</div>}
              </div>
            ))}
            {view.sites.length === 0 && view.hosts.length === 0 && <div className="info-section gs-muted">{ready ? 'No hosts.' : 'Its sites and hosts appear here once it is built.'}</div>}

            {view.dns.length > 0 && (
              <div className="info-section">
                <h3>DNS names</h3>
                <table className="gs-table">
                  <tbody>{view.dns.map((r) => <tr key={`${r.name}-${r.type}-${r.data}`}><td className="gs-mono">{r.name}</td><td>{r.type}</td><td className="gs-mono">{r.data}</td></tr>)}</tbody>
                </table>
              </div>
            )}

            {view.certificates.length > 0 && (
              <div className="info-section">
                <h3>Certificates</h3>
                <table className="gs-table">
                  <tbody>{view.certificates.map((c) => <tr key={c.host}><td className="gs-mono">{c.host}</td><td className="gs-mono">{c.names.join(', ')}</td><td>{c.ca}</td></tr>)}</tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
};
