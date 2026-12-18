import { Feature } from '../../types/slices';
import { MANIFEST, PREVIEW } from './fixtures';
import { describe as say, fromManifest, fromPreview, inCidr, internetRouters, siteGraph, TopologyGraph } from './graph';

const node = (g: TopologyGraph, id: string) => g.nodes.find((n) => n.id === id);
const linksTo = (g: TopologyGraph, id: string) => g.links.filter((l) => l.to === id).map((l) => `${l.from} ${l.label}`);
const ids = (g: TopologyGraph, kind: string) => g.nodes.filter((n) => n.kind === kind).map((n) => n.id);

describe("an instance's graph", () => {
  const g = fromManifest(MANIFEST, { 'mb-news': 'are-ash' });

  it('has every core router, edge, segment and host once', () => {
    expect(ids(g, 'core-router')).toEqual(['router:lum-chi', 'router:com-nyc', 'router:are-nyc', 'router:are-ash']);
    expect(ids(g, 'edge')).toEqual(['edge:mb-hq-edge', 'edge:mb-branch-edge']);
    expect(ids(g, 'segment')).toEqual(['segment:hq/hq-lan', 'segment:hq/hq-dmz', 'segment:branch/br-lan']);
    expect(ids(g, 'host')).toHaveLength(1 + 12 + 3);
    expect(ids(g, 'internet-host')).toEqual(['host:mb-news', 'host:mb-corp']);
    expect(new Set(g.nodes.map((n) => n.id)).size).toBe(g.nodes.length);
  });

  it('links an edge to each core router by its uplink address, and to each segment by its gateway', () => {
    expect(linksTo(g, 'edge:mb-hq-edge')).toEqual(['router:lum-chi 209.151.130.2']);
    expect(linksTo(g, 'edge:mb-branch-edge')).toEqual(['router:com-nyc 73.12.4.2', 'router:are-nyc 62.115.8.2']);
    expect(linksTo(g, 'segment:hq/hq-dmz')).toEqual(['edge:mb-hq-edge 192.168.20.1']);
    expect(g.links.filter((l) => l.kind === 'uplink')).toHaveLength(3);
  });

  it('says NAT or routed on the edge, with its status and addresses', () => {
    expect(node(g, 'edge:mb-hq-edge')).toMatchObject({ label: 'mb-hq-edge', sublabel: 'hq · NAT', status: 'running', site: 'hq', hostname: 'mb-hq-edge' });
    expect(node(g, 'edge:mb-branch-edge')).toMatchObject({ sublabel: 'branch · routed', status: 'stopped' });
    expect(say(node(g, 'edge:mb-branch-edge')!)).toBe(
      'Edge router mb-branch-edge, site branch, routed 73.12.9.0/24, uplink 73.12.4.2 to com-nyc, uplink 62.115.8.2 to are-nyc, 73.12.9.1 on br-lan, stopped');
    expect(say(node(g, 'router:lum-chi')!)).toBe('Core router lum-chi, Lumen, Chicago');
    expect(say(node(g, 'segment:hq/hq-lan')!)).toBe('Segment hq-lan, of site hq, 192.168.0.0/24, gateway 192.168.0.1');
  });

  it('puts each host of a counted group on its segment, with its address and status', () => {
    const group = g.nodes.filter((n) => n.label.startsWith('mb-ws-'));
    expect(group.map((n) => n.label)).toEqual(Array.from({ length: 12 }, (_, i) => `mb-ws-${String(i + 1).padStart(2, '0')}`));
    expect(linksTo(g, 'host:mb-ws-12')).toEqual(['segment:hq/hq-lan 192.168.0.21']);
    expect(node(g, 'host:mb-ws-12')).toMatchObject({ kind: 'host', sublabel: '192.168.0.21', status: 'running', site: 'hq', hostname: 'mb-ws-12' });
    expect(say(node(g, 'host:mb-web01')!)).toBe('Host mb-web01, on hq-dmz, roles web, 192.168.20.10, public 209.151.130.3, running');
    expect(node(g, 'host:mb-br-ws-01')).toMatchObject({ status: 'unknown', site: 'branch' });
  });

  it('attaches an internet host at the router the map layer names, else the one whose customer network has its address', () => {
    expect(linksTo(g, 'host:mb-news')).toEqual(['router:are-ash 62.115.40.5']);
    expect(linksTo(g, 'host:mb-corp')).toEqual(['router:lum-chi 209.151.130.7']);
    expect(node(g, 'host:mb-corp')).toMatchObject({ kind: 'internet-host', status: 'stopped' });
    expect(node(g, 'host:mb-corp')?.site).toBeUndefined();
  });

  it('hangs an internet host whose router is unknown off the core', () => {
    const unknown = fromManifest(MANIFEST);
    expect(linksTo(unknown, 'host:mb-news')).toEqual(['router:core 62.115.40.5']);
    expect(node(unknown, 'router:core')).toMatchObject({ kind: 'core-router', label: 'core' });
    expect(node(unknown, 'router:are-ash')).toBeUndefined();
  });

  it('links a host whose segment is missing to its edge', () => {
    const odd = fromManifest({ sites: MANIFEST.sites, hosts: [{ ...MANIFEST.hosts[0], segment: 'gone' }] });
    expect(linksTo(odd, 'host:mb-web01')).toEqual(['edge:mb-hq-edge 192.168.20.10']);
  });

  it('is empty before the instance is built', () => {
    expect(fromManifest({ sites: [], hosts: [] })).toEqual({ nodes: [], links: [] });
  });
});

describe("a preview's graph", () => {
  it('is the instance it would make, without statuses', () => {
    const planned = fromPreview(PREVIEW);
    const built = fromManifest(MANIFEST);
    expect(planned.links).toEqual(built.links);
    expect(planned.nodes).toEqual(built.nodes.map(({ status, ...n }) => n));
    expect(planned.nodes.some((n) => 'status' in n && n.status !== undefined)).toBe(false);
    expect(say(node(planned, 'host:mb-web01')!)).toBe('Host mb-web01, on hq-dmz, roles web, 192.168.20.10, public 209.151.130.3');
  });
});

describe("one site's part", () => {
  const g = fromManifest(MANIFEST, { 'mb-news': 'are-ash' });

  it('is its edge, segments and hosts with the core routers it attaches to', () => {
    const branch = siteGraph(g, 'branch');
    expect(branch.nodes.map((n) => n.id)).toEqual(['router:com-nyc', 'router:are-nyc', 'edge:mb-branch-edge', 'segment:branch/br-lan', 'host:mb-br-ws-01', 'host:mb-br-ws-02', 'host:mb-br-ws-03']);
    expect(branch.links).toHaveLength(2 + 1 + 3);
  });

  it("leaves out the internet hosts at its routers, and the other sites'", () => {
    const hq = siteGraph(g, 'hq');
    expect(ids(hq, 'core-router')).toEqual(['router:lum-chi']);
    expect(ids(hq, 'internet-host')).toEqual([]);
    expect(hq.nodes.every((n) => n.kind === 'core-router' || n.site === 'hq')).toBe(true);
    expect(hq.links.every((l) => hq.nodes.some((n) => n.id === l.from) && hq.nodes.some((n) => n.id === l.to))).toBe(true);
    expect(siteGraph(g, 'nowhere')).toEqual({ nodes: [], links: [] });
  });
});

describe('helpers', () => {
  it('tell whether an address is in a network', () => {
    expect(inCidr('209.151.130.7', '209.151.130.0/24')).toBe(true);
    expect(inCidr('209.151.131.7', '209.151.130.0/24')).toBe(false);
    expect(inCidr('73.12.9.200', '73.12.9.0/25')).toBe(false);
    expect(inCidr('10.1.2.3', '0.0.0.0/0')).toBe(true);
    expect(inCidr('not an address', '10.0.0.0/8')).toBe(false);
    expect(inCidr('10.0.0.1', 'nonsense')).toBe(false);
  });

  it("read the internet hosts' routers from the map layer", () => {
    const feature = (kind: string, properties: object) => ({ type: 'Feature', id: 'x', geometry: { type: 'Point', coordinates: [0, 0] }, properties: { id: 'x', kind, ...properties } }) as Feature;
    expect(internetRouters([
      feature('internet-host', { hostname: 'mb-news', router: 'are-ash' }), feature('site', { name: 'hq', router: 'lum-chi' }), feature('internet-host', { name: 'old' }),
    ])).toEqual({ 'mb-news': 'are-ash' });
  });
});
