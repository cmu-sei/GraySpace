/**
 * The router panel's Enclaves tab: the enclave instances attached at the router, from the map layer
 * (their sites with an uplink here and their internet hosts here), each a link to its page. The
 * core's DNS servers and CAs here are on their own pages and in the map's badge.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { useTopologyStore } from '../stores/topologyStore';
import { Feature } from '../types/slices';
import { enclavesAt } from '../utils/mapLayer';
import { InstanceState } from './InstanceState';

interface AttachedTabProps {
  hostname: string;
  deploymentId: string;
}

/** A site's address is its first uplink's: at another of its routers the layer has none to show */
const address = (f: Feature, hostname: string): string | undefined =>
  f.properties.kind === 'site' ? (f.properties.router === hostname ? f.properties.wan_ip : undefined) : f.properties.ip;

const what = (f: Feature): string =>
  f.properties.kind === 'site' ? (f.properties.routed ? 'Routed site' : 'NAT site') : 'Internet host';

export const AttachedTab: React.FC<AttachedTabProps> = ({ hostname, deploymentId }) => {
  const enclaves = enclavesAt(useTopologyStore((s) => s.mapLayer), hostname);

  if (enclaves.length === 0) {
    return (
      <div className="attached-tab">
        <div className="view-empty">No enclaves attached here.</div>
      </div>
    );
  }

  return (
    <div className="attached-tab">
      <div className="attached-tab-list">
        {enclaves.map((e) => (
          <div key={e.instance} className="attached-tab-card">
            <div className="attached-tab-card-header">
              <Link className="interface-name" to={`/d/${deploymentId}/enclaves/${e.instance}`} title={`Open enclave ${e.instance}`}>{e.instance}</Link>
              <InstanceState state={e.state} />
            </div>
            <div className="attached-tab-card-body">
              {e.items.map((f) => {
                const ip = address(f, hostname);
                return (
                  <p key={f.id}>
                    <strong>{what(f)}:</strong> {f.properties.kind === 'site' ? f.properties.name : f.properties.hostname ?? f.properties.name}
                    {ip && <> · <span className="gs-mono">{ip}</span></>}
                  </p>
                );
              })}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
