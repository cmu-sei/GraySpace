/**
 * An enclave host as a card (address, image, management address, roles and DNS names) with its
 * Desktop, Console, Stop and Start, as the Enclaves page and the map's enclave pane show it.
 */
import React from 'react';
import { ManifestHost, ManifestSite } from '../types/slices';
import { STATUS_TONE } from './EdgeRow';

/** Hosts under their sites, in the spec's order; hosts on no site (internet hosts) last */
export const hostGroups = (sites: ManifestSite[], hosts: ManifestHost[]) => {
  const groups: { site: ManifestSite | null; hosts: ManifestHost[] }[] = sites.map((site) => ({ site, hosts: hosts.filter((h) => h.site === site.name) }));
  const elsewhere = hosts.filter((h) => !sites.some((s) => s.name === h.site));
  if (elsewhere.length) groups.push({ site: null, hosts: elsewhere });
  return groups;
};

export const HostCard: React.FC<{
  host: ManifestHost; multiSegment: boolean; canOperate: boolean; ready: boolean; busy: boolean; desktop: boolean;
  onDesktop: (hostname: string) => void; onConsole: (hostname: string) => void; onPower: (action: 'host.stop' | 'host.start') => void;
}> = ({ host: h, multiSegment, canOperate, ready, busy, desktop, onDesktop, onConsole, onPower }) => {
  const running = h.status === 'running';
  return (
    <div className={`dns-card gs-host-card ${STATUS_TONE[h.status] ?? ''}`}>
      <div className="dns-card-header">
        <span className="dns-card-hostname">{h.hostname}</span>
        <span className={`gs-pill ${STATUS_TONE[h.status] ?? ''}`}>{h.status}</span>
      </div>
      <div className="dns-card-body">
        <p><strong>IP:</strong> <span className="gs-mono">{h.ip}</span>{h.public_ip && <> · <span className="gs-mono">{h.public_ip}</span> public</>}</p>
        {multiSegment && h.segment && <p><strong>Segment:</strong> {h.segment}</p>}
        <p><strong>Image:</strong> {h.image}</p>
        {h.mgmt_ip && <p><strong>Management:</strong> <span className="gs-mono">{h.mgmt_ip}</span></p>}
        {(h.fqdns.length > 0 || h.roles.length > 0) && (
          <div className="dns-card-zones">
            {h.roles.map((r) => <span key={r} className="gs-tag">{r}</span>)}
            {h.fqdns.map((f) => <span key={f} className="zone-tag">{f}</span>)}
          </div>
        )}
      </div>
      {canOperate && (
        <div className="gs-host-card-actions">
          {h.mgmt_ip && running && desktop && <button className="gs-btn sm" onClick={() => onDesktop(h.hostname)}>Desktop</button>}
          {h.mgmt_ip && running && <button className="gs-btn ghost sm" onClick={() => onConsole(h.hostname)}>Console</button>}
          <span className="gs-spacer" />
          {ready && running && <button className="gs-btn ghost sm" disabled={busy} onClick={() => onPower('host.stop')}>Stop</button>}
          {ready && h.status === 'stopped' && <button className="gs-btn ghost sm" disabled={busy} onClick={() => onPower('host.start')}>Start</button>}
        </div>
      )}
    </div>
  );
};
