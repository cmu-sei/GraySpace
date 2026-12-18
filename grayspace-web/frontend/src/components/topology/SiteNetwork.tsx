/**
 * One site's network, as the map shows it in the panel a site's diamond expands into: the site's
 * part of its instance's graph (its edge, segments and hosts, and the core routers it attaches
 * to), from the manifest, following the instance's events. Selecting a node says what it is under
 * the diagram; the host cards and their actions are the enclave pane's. No Leaflet in here.
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { TERRAIN_EVENT } from '../../hooks/useTerrainEvents';
import { APIError, apiService } from '../../services/api';
import { InstanceView } from '../../types/slices';
import { EnclaveTopology } from './EnclaveTopology';
import { describe, fromManifest, siteGraph } from './graph';

interface Props {
  instanceId: string;
  site: string;
  onCollapse: () => void;
  /** The diagram scrolls inside this height */
  maxHeight?: number;
}

export const SiteNetwork: React.FC<Props> = ({ instanceId, site, onCollapse, maxHeight }) => {
  const [view, setView] = useState<InstanceView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [node, setNode] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setView(await apiService.getInstance(instanceId));
      setError(null);
    } catch (err) {
      setView(null);
      setError(err instanceof APIError && err.status === 404 ? `No enclave ${instanceId}.` : err instanceof Error ? err.message : String(err));
    }
  }, [instanceId]);

  useEffect(() => { load(); }, [load]);

  // Its guests' statuses change with its jobs and actions
  useEffect(() => {
    const onEvent = (e: Event) => {
      const event = (e as CustomEvent).detail;
      if ((event?.type === 'instance.update' && event.id === instanceId) || (event?.type === 'action.applied' && event.instance === instanceId)) load();
    };
    window.addEventListener(TERRAIN_EVENT, onEvent);
    return () => window.removeEventListener(TERRAIN_EVENT, onEvent);
  }, [instanceId, load]);

  const graph = useMemo(() => (view ? siteGraph(fromManifest(view), site) : null), [view, site]);
  const chosen = graph?.nodes.find((n) => n.id === node);

  return (
    <div className="gs-site-network">
      <div className="gs-site-network-head">
        <span><span className="gs-mono">{instanceId}</span> / {site}</span>
        <button className="gs-plain" aria-label={`Collapse the network of ${instanceId}/${site}`} title="Collapse" onClick={onCollapse}>×</button>
      </div>
      {error && <div className="gs-banner bad">{error}</div>}
      {!view && !error && <div className="gs-muted">Loading…</div>}
      {graph && (graph.nodes.length === 0 ? <div className="gs-muted">No site {site} in {instanceId} now.</div> : (
        <div className="gs-site-network-body" style={{ maxHeight }}>
          <EnclaveTopology graph={graph} label={`Network of ${instanceId}/${site}`} selected={node} onSelect={(n) => setNode(n.id === node ? null : n.id)} />
        </div>
      ))}
      {chosen && <div className="gs-site-network-chosen" role="status">{describe(chosen)}</div>}
    </div>
  );
};
