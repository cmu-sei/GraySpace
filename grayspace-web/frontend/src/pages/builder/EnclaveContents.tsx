/**
 * What an enclave's instance is made of, under its row in Review: each site's edge router, the
 * hosts with their roles and addresses, DNS domains and records, certificates. The sites, hosts
 * and addresses are the validation's preview (planned: the create job allocates again); DNS and
 * certificates are the spec's. Long lists show their first rows, with a toggle to the rest, and
 * the network's diagram is drawn only once it is asked for (Review lists every enclave).
 */
import React, { useMemo, useState } from 'react';
import { EdgeRow } from '../../components/EdgeRow';
import { Tip } from '../../components/Tip';
import { EnclaveTopology } from '../../components/topology/EnclaveTopology';
import { fromPreview } from '../../components/topology/graph';
import { EnclaveSpec } from '../../types/build';
import { AllocationPreview } from '../../types/slices';

const LIMIT = 5;

/** A list's first rows, and the toggle to all of them when there are more */
const useFirst = <T,>(items: T[], what: string): [T[], React.ReactNode] => {
  const [all, setAll] = useState(false);
  if (items.length <= LIMIT) return [items, null];
  return [
    all ? items : items.slice(0, LIMIT),
    <button className="gs-plain gs-more" onClick={() => setAll(!all)}>{all ? `Show the first ${LIMIT}` : `Show all ${items.length} ${what}`}</button>,
  ];
};

/** The planned network as a diagram: nothing to select, the guests don't exist yet */
const PlannedNetwork: React.FC<{ preview: AllocationPreview; label: string }> = ({ preview, label }) => {
  const graph = useMemo(() => fromPreview(preview), [preview]);
  return <EnclaveTopology graph={graph} label={label} />;
};

export const EnclaveContents: React.FC<{ spec: EnclaveSpec; preview: AllocationPreview }> = ({ spec, preview }) => {
  const [network, setNetwork] = useState(false);
  const [hosts, moreHosts] = useFirst(preview.hosts, 'hosts');
  const [records, moreRecords] = useFirst(spec.dns?.records ?? [], 'records');
  const [certificates, moreCertificates] = useFirst(spec.tls ?? [], 'certificates');
  const domains = spec.dns?.domains ?? [];
  const planned = new Map(preview.hosts.map((h) => [h.name, h]));
  // A record that names a host resolves to its reachable address: the public one when it has one
  const target = (host: string) => {
    const h = planned.get(host);
    return h ? `${h.public_ip ?? h.ip} (${h.hostname})` : host;
  };
  return (
    <div className="gs-contents">
      {preview.sites.length > 0 && (
        <button className="gs-plain gs-more gs-contents-network" aria-expanded={network} onClick={() => setNetwork(!network)}>{network ? 'Hide the network' : 'Show the network'}</button>
      )}
      {network && <PlannedNetwork preview={preview} label={`Planned network of ${spec.slug}`} />}
      {preview.sites.map((site) => (
        <div key={site.name}>
          <h4>Site {site.name}</h4>
          <EdgeRow site={site} />
        </div>
      ))}
      <h4>
        Hosts ({preview.hosts.length})
        <Tip text="Addresses as planned now. They are assigned when the instance is created, and differ from these only if something else takes them first." />
      </h4>
      {preview.hosts.length === 0 ? <div className="gs-muted">None.</div> : (
        <table className="gs-table">
          <thead><tr><th>Host</th><th>On</th><th>Planned address</th><th>Image</th><th>Roles</th></tr></thead>
          <tbody>{hosts.map((h) => (
            <tr key={h.hostname}>
              <td className="gs-mono">{h.hostname}</td>
              <td>{h.site ? `${h.site} · ${h.segment}` : 'internet'}</td>
              <td className="gs-mono">{h.ip}{h.public_ip && h.public_ip !== h.ip && <span className="gs-muted"> · {h.public_ip} public</span>}</td>
              <td>{h.image}</td>
              <td>{h.roles.map((r) => <span key={r} className="gs-tag">{r}</span>)}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
      {moreHosts}
      {(domains.length > 0 || records.length > 0) && (
        <>
          <h4>DNS</h4>
          {domains.map((d) => <div key={d.domain}><span className="gs-mono">{d.domain}</span> <span className="gs-muted">on {d.hosting_server}</span></div>)}
          {records.length > 0 && (
            <table className="gs-table">
              <thead><tr><th>Record</th><th>Type</th><th>Data</th></tr></thead>
              <tbody>{records.map((r) => (
                <tr key={`${r.name}-${r.type ?? 'A'}-${r.host ?? r.data}`}>
                  <td className="gs-mono">{r.name}</td><td>{r.type ?? 'A'}</td><td className="gs-mono">{r.host ? target(r.host) : r.data}</td>
                </tr>
              ))}</tbody>
            </table>
          )}
          {moreRecords}
        </>
      )}
      {certificates.length > 0 && (
        <>
          <h4>Certificates</h4>
          <table className="gs-table">
            <thead><tr><th>Host</th><th>Names</th><th>CA</th></tr></thead>
            <tbody>{certificates.map((c) => (
              <tr key={c.host}><td className="gs-mono">{planned.get(c.host)?.hostname ?? c.host}</td><td className="gs-mono">{c.names.join(', ')}</td><td>{c.ca}</td></tr>
            ))}</tbody>
          </table>
          {moreCertificates}
        </>
      )}
    </div>
  );
};
