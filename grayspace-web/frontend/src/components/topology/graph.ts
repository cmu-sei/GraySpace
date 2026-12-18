/**
 * An enclave's network as a graph: core routers, edge routers, segments and hosts as nodes, and
 * what joins them (an uplink, a segment's gateway, a host's interface) as links with their
 * addresses. A generic graph rather than a site's edge → segments → hosts tree: hosts are to have
 * several interfaces and to gateway further segments, which only changes what the adapters emit.
 * The adapters read an instance's manifest and a validation's preview (planned, no statuses).
 */
import { AllocationPreview, Feature, InstanceView, ManifestSite, PlannedHost, PlannedSite } from '../../types/slices';

export type NodeKind = 'core-router' | 'edge' | 'segment' | 'host' | 'internet-host';

export interface TopologyNode {
  id: string;
  kind: NodeKind;
  label: string;
  sublabel?: string;
  /** A guest's Proxmox status (running, stopped, unknown); none for a planned guest, a core router or a segment */
  status?: string;
  /** The site it belongs to: an edge, a segment, a site's host */
  site?: string;
  /** A guest's hostname: an edge, a host */
  hostname?: string;
  /** What else to say of it (its site and mode, its ISP, its roles), for its description */
  detail?: string;
  /** Its addresses as phrases ("192.168.0.10", "public 209.151.130.3") */
  addresses?: string[];
}

export interface TopologyLink {
  from: string;
  to: string;
  /** The address of `to` on the link */
  label?: string;
  kind?: 'uplink' | 'gateway' | 'access';
}

export interface TopologyGraph {
  nodes: TopologyNode[];
  links: TopologyLink[];
}

export const KIND_NAME: Record<NodeKind, string> = {
  'core-router': 'Core router', edge: 'Edge router', segment: 'Segment', host: 'Host', 'internet-host': 'Internet host',
};

/** What a node is, with its addresses and status: its accessible name and its tooltip */
export const describe = (n: TopologyNode): string =>
  [`${KIND_NAME[n.kind]} ${n.label}`, n.detail, ...(n.addresses ?? []), n.status].filter(Boolean).join(', ');

/** The core where an internet host attaches, when its router isn't known */
export const CORE = 'core';

const toInt = (ip: string): number | null => {
  const parts = ip.split('.').map(Number);
  return parts.length === 4 && parts.every((p) => Number.isInteger(p) && p >= 0 && p <= 255) ? parts.reduce((n, p) => n * 256 + p, 0) : null;
};

/** Whether an IPv4 address is in a network (a.b.c.d/len) */
export const inCidr = (ip: string, cidr: string): boolean => {
  const [net, len] = cidr.split('/');
  const a = toInt(ip);
  const b = toInt(net ?? '');
  const bits = Number(len);
  if (a === null || b === null || !Number.isInteger(bits) || bits < 0 || bits > 32) return false;
  const size = 2 ** (32 - bits);
  return Math.floor(a / size) === Math.floor(b / size);
};

type Site = PlannedSite & Pick<Partial<ManifestSite>, 'edge_host'>;
type Host = PlannedHost & { status?: string };

const build = (sites: Site[], hosts: Host[], routers: Record<string, string>): TopologyGraph => {
  const nodes: TopologyNode[] = [];
  const links: TopologyLink[] = [];
  const seen = new Set<string>();
  const add = (n: TopologyNode) => {
    if (!seen.has(n.id)) {
      seen.add(n.id);
      nodes.push(n);
    }
    return n.id;
  };
  const router = (hostname: string, isp?: string, location?: string | null) => add({
    id: `router:${hostname}`, kind: 'core-router', label: hostname,
    sublabel: [isp, location].filter(Boolean).join(' · ') || undefined, detail: [isp, location].filter(Boolean).join(', ') || undefined,
  });

  // Every site's core routers first: they are where the layout starts from
  sites.forEach((s) => s.wans.forEach((w) => router(w.router, w.isp, w.location)));
  sites.forEach((s) => {
    const edge = add({
      id: `edge:${s.edge}`, kind: 'edge', label: s.edge, sublabel: `${s.name} · ${s.routed ? 'routed' : 'NAT'}`, status: s.edge_host?.status, site: s.name, hostname: s.edge,
      detail: `site ${s.name}, ${s.routed ? `routed${s.public_prefix ? ` ${s.public_prefix}` : ''}` : 'NAT'}`,
      addresses: [...s.wans.map((w) => `uplink ${w.ip} to ${w.router}`), ...s.segments.map((g) => `${g.gateway} on ${g.name}`)],
    });
    s.wans.forEach((w) => links.push({ from: `router:${w.router}`, to: edge, label: w.ip, kind: 'uplink' }));
    s.segments.forEach((g) => {
      const segment = add({ id: `segment:${s.name}/${g.name}`, kind: 'segment', label: g.name, sublabel: g.cidr, site: s.name, detail: `of site ${s.name}`, addresses: [g.cidr, `gateway ${g.gateway}`] });
      links.push({ from: edge, to: segment, label: g.gateway, kind: 'gateway' });
    });
  });

  hosts.forEach((h) => {
    const site = sites.find((s) => s.name === h.site);
    const addresses = [h.ip, ...(h.public_ip && h.public_ip !== h.ip ? [`public ${h.public_ip}`] : [])];
    const roles = h.roles.length ? `roles ${h.roles.join(' ')}` : undefined;
    if (site) {
      const segment = site.segments.find((g) => g.name === h.segment);
      const id = add({
        id: `host:${h.hostname}`, kind: 'host', label: h.hostname, sublabel: h.ip, status: h.status, site: site.name, hostname: h.hostname,
        detail: [`on ${segment ? segment.name : site.name}`, roles].filter(Boolean).join(', '), addresses,
      });
      links.push({ from: segment ? `segment:${site.name}/${segment.name}` : `edge:${site.edge}`, to: id, label: h.ip, kind: 'access' });
      return;
    }
    // On a core router's customer network: the router the caller knows, else the one whose network has the address
    const wan = sites.flatMap((s) => s.wans).find((w) => (routers[h.hostname] ? w.router === routers[h.hostname] : inCidr(h.ip, w.customer_net)));
    const at = routers[h.hostname] ?? wan?.router;
    const from = at ? router(at, wan?.isp, wan?.location) : add({ id: `router:${CORE}`, kind: 'core-router', label: CORE, sublabel: 'a core router' });
    const id = add({ id: `host:${h.hostname}`, kind: 'internet-host', label: h.hostname, sublabel: h.ip, status: h.status, hostname: h.hostname, detail: [at && `at ${at}`, roles].filter(Boolean).join(', ') || undefined, addresses });
    links.push({ from, to: id, label: h.ip, kind: 'access' });
  });
  return { nodes, links };
};

/**
 * An instance's network. The manifest doesn't say which core router an internet host is at:
 * `routers` (hostname to router, from the map layer) does, else the router whose customer network
 * has its address when a site attaches there too, else it hangs off a node for the core.
 */
export const fromManifest = (view: Pick<InstanceView, 'sites' | 'hosts'>, routers: Record<string, string> = {}): TopologyGraph =>
  build(view.sites, view.hosts, routers);

/** The network an instance of a validated spec would get: the same graph, without statuses */
export const fromPreview = (preview: AllocationPreview): TopologyGraph => build(preview.sites, preview.hosts, {});

/** Where the map layer puts an instance's internet hosts: hostname to core router */
export const internetRouters = (features: Feature[]): Record<string, string> => Object.fromEntries(
  features.filter((f) => f.properties.kind === 'internet-host' && f.properties.hostname && f.properties.router)
    .map((f) => [f.properties.hostname as string, f.properties.router as string]),
);

/** One site's part of a graph: its edge, segments and hosts, and the core routers they link to */
export const siteGraph = (graph: TopologyGraph, site: string): TopologyGraph => {
  const own = new Set(graph.nodes.filter((n) => n.site === site).map((n) => n.id));
  const kind = new Map(graph.nodes.map((n) => [n.id, n.kind]));
  const keep = new Set(own);
  graph.links.forEach((l) => {
    if (own.has(l.to) && kind.get(l.from) === 'core-router') keep.add(l.from);
    if (own.has(l.from) && kind.get(l.to) === 'core-router') keep.add(l.to);
  });
  return { nodes: graph.nodes.filter((n) => keep.has(n.id)), links: graph.links.filter((l) => keep.has(l.from) && keep.has(l.to)) };
};
