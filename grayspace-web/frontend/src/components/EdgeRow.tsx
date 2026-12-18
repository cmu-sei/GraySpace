/**
 * A site's edge router, at the top of the site's box: its uplinks (address and the core router each
 * attaches to), its address on each segment, NAT or routed. With the manifest's `edge_host` also
 * its status, management address and a console; a planned site (the builder's preview) has none.
 */
import React from 'react';
import { ManifestSite } from '../types/slices';

/** A guest's Proxmox status as a tone (pills, card borders) */
export const STATUS_TONE: Record<string, string> = { running: 'ok', stopped: 'warn' };

export type EdgeSite = Pick<ManifestSite, 'edge' | 'routed' | 'public_prefix' | 'wans' | 'segments'> & Pick<Partial<ManifestSite>, 'edge_host'>;

/** The edge's address on a segment: the gateway with the segment's prefix length */
const onSegment = (gateway: string, cidr: string) => `${gateway}/${cidr.split('/')[1] ?? ''}`.replace(/\/$/, '');

export const EdgeRow: React.FC<{ site: EdgeSite; onConsole?: (hostname: string) => void }> = ({ site, onConsole }) => {
  const host = site.edge_host;
  return (
    <div className="gs-edge">
      <div className="gs-row">
        <span className="gs-muted">Edge router</span>
        <span className="gs-mono gs-edge-name">{site.edge}</span>
        {host && <span className={`gs-pill ${STATUS_TONE[host.status] ?? ''}`}>{host.status}</span>}
        <span className="gs-pill" title={site.routed ? 'Its hosts have public addresses, and the edge peers with its core routers over BGP' : 'The edge masquerades the site behind its uplink address'}>
          {site.routed ? <>Routed{site.public_prefix && <> <span className="gs-mono">{site.public_prefix}</span></>}</> : 'NAT'}
        </span>
        <span className="gs-spacer" />
        {onConsole && host?.mgmt_ip && host.status === 'running' && <button className="gs-btn ghost sm" onClick={() => onConsole(site.edge)}>Console</button>}
      </div>
      <dl>
        <dt>{site.wans.length === 1 ? 'Uplink' : 'Uplinks'}</dt>
        <dd>{site.wans.map((w) => (
          <div key={`${w.router}-${w.ip}`}>
            <span className="gs-mono">{w.ip}</span> → <span className="gs-mono">{w.router}</span> <span className="gs-muted">({w.isp}{w.location ? `, ${w.location}` : ''})</span>
          </div>
        ))}</dd>
        <dt>{site.segments.length === 1 ? 'Segment' : 'Segments'}</dt>
        <dd>{site.segments.map((g) => <div key={g.name}>{g.name} <span className="gs-mono">{onSegment(g.gateway, g.cidr)}</span></div>)}</dd>
        {host?.mgmt_ip && <><dt>Management</dt><dd className="gs-mono">{host.mgmt_ip}</dd></>}
      </dl>
    </div>
  );
};
