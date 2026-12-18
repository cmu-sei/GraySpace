import { counted, MANIFEST } from './fixtures';
import { fromManifest, TopologyGraph, TopologyNode } from './graph';
import { layoutTopology, NODE_H, PlacedNode, TopologyLayout } from './layout';

const at = (l: TopologyLayout, id: string) => l.nodes.find((p) => p.node.id === id) as PlacedNode;
const link = (l: TopologyLayout, from: string, to: string) => l.links.find((p) => p.link.from === from && p.link.to === to)!;
const overlaps = (l: TopologyLayout) => l.nodes.flatMap((a, i) => l.nodes.slice(i + 1).filter((b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h).map((b) => `${a.node.id} ${b.node.id}`));
const inside = (l: TopologyLayout) => l.nodes.every((p) => p.x >= 0 && p.y >= 0 && p.x + p.w <= l.width && p.y + p.h <= l.height);
const n = (id: string, kind: TopologyNode['kind'] = 'host', extra: Partial<TopologyNode> = {}): TopologyNode => ({ id, kind, label: id, ...extra });

const graph = fromManifest(MANIFEST, { 'mb-news': 'are-ash' });
const big = fromManifest({ sites: MANIFEST.sites, hosts: counted('ws', 40) });

describe('the layout', () => {
  it('puts each node in the layer of its distance from the core routers, left to right', () => {
    const l = layoutTopology(graph);
    expect(Object.fromEntries(['router:lum-chi', 'router:are-nyc', 'edge:mb-hq-edge', 'host:mb-news', 'segment:hq/hq-dmz', 'host:mb-web01', 'host:mb-br-ws-03'].map((id) => [id, at(l, id).layer])))
      .toEqual({ 'router:lum-chi': 0, 'router:are-nyc': 0, 'edge:mb-hq-edge': 1, 'host:mb-news': 1, 'segment:hq/hq-dmz': 2, 'host:mb-web01': 3, 'host:mb-br-ws-03': 3 });
    // A layer starts at one x, right of the layer before
    const starts = [0, 1, 2, 3].map((layer) => Math.min(...l.nodes.filter((p) => p.layer === layer).map((p) => p.x)));
    expect(starts).toEqual([...starts].sort((a, b) => a - b));
    expect(new Set(starts).size).toBe(4);
    expect(at(l, 'edge:mb-hq-edge').x).toBe(at(l, 'edge:mb-branch-edge').x);
    expect(at(l, 'segment:hq/hq-lan').x).toBe(at(l, 'segment:branch/br-lan').x);
    expect(l.nodes).toHaveLength(graph.nodes.length);
    expect(overlaps(l)).toEqual([]);
    expect(inside(l)).toBe(true);
  });

  it('keeps a node on the row of its first parent, and its later children under it', () => {
    const l = layoutTopology(graph);
    expect(at(l, 'edge:mb-hq-edge').y).toBe(at(l, 'router:lum-chi').y);
    expect(at(l, 'segment:hq/hq-lan').y).toBe(at(l, 'edge:mb-hq-edge').y);
    expect(at(l, 'segment:hq/hq-dmz').y).toBeGreaterThan(at(l, 'host:mb-ws-12').y);
    expect(at(l, 'edge:mb-branch-edge').y).toBeGreaterThan(at(l, 'host:mb-web01').y);
    expect(link(l, 'router:lum-chi', 'edge:mb-hq-edge').points).toHaveLength(2);  // straight along the row
    expect(link(l, 'edge:mb-hq-edge', 'segment:hq/hq-dmz').points).toHaveLength(4);  // an elbow down the edge's trunk
  });

  it("wraps a segment's hosts into rows of the asked columns", () => {
    const l = layoutTopology(big, { columns: 4 });
    const hosts = l.nodes.filter((p) => p.node.kind === 'host');
    expect(new Set(hosts.map((p) => p.x)).size).toBe(4);
    expect(new Set(hosts.map((p) => p.y)).size).toBe(10);
    expect(at(l, 'host:mb-ws-01').y).toBe(at(l, 'segment:hq/hq-lan').y);
    expect(at(l, 'host:mb-ws-05')).toMatchObject({ x: at(l, 'host:mb-ws-01').x, y: at(l, 'host:mb-ws-01').y + at(l, 'host:mb-ws-01').h + 8 });
    expect(overlaps(l)).toEqual([]);
    expect(inside(l)).toBe(true);
    // Its width doesn't depend on how many hosts there are, its height does
    expect(l.width).toBe(layoutTopology(fromManifest({ sites: MANIFEST.sites, hosts: counted('ws', 8) }), { columns: 4 }).width);
    expect(l.height).toBeGreaterThan(10 * NODE_H);
  });

  it('uses as many columns as fit the width, and no fewer than two', () => {
    const wide = layoutTopology(big, { maxWidth: 2000 });
    expect(wide.columns).toBe(8);
    const natural = layoutTopology(big, { columns: 5 }).width;
    const fitted = layoutTopology(big, { maxWidth: natural });
    expect(fitted.columns).toBe(5);
    expect(fitted.width).toBe(natural);
    expect(layoutTopology(big, { maxWidth: natural - 1 }).columns).toBe(4);
    expect(layoutTopology(big, { maxWidth: 200 }).columns).toBe(2);
    expect(layoutTopology(big).columns).toBe(4);
  });

  it("puts a dual-homed edge with its first core router and the second router under it, each uplink's address on its own row", () => {
    const l = layoutTopology(graph);
    const [first, second, edge] = ['router:com-nyc', 'router:are-nyc', 'edge:mb-branch-edge'].map((id) => at(l, id));
    expect(edge.y).toBe(first.y);
    expect(second).toMatchObject({ x: first.x, y: first.y + first.h + 8 });
    const [a, b] = [link(l, 'router:com-nyc', 'edge:mb-branch-edge'), link(l, 'router:are-nyc', 'edge:mb-branch-edge')];
    expect(a.label).toMatchObject({ text: '73.12.4.2', anchor: 'end' });
    expect(b.label).toMatchObject({ text: '62.115.8.2', anchor: 'start' });
    expect(a.label!.y).toBeLessThan(b.label!.y);
    // The second uplink runs along its router's row and turns up into the edge
    expect(b.points[0]).toEqual([second.x + second.w, second.y + second.h / 2]);
    expect(b.points[b.points.length - 1]).toEqual([edge.x, edge.y + edge.h / 2]);
    // Room for both addresses between the layers
    expect(a.label!.x - 9 * 5.8).toBeGreaterThan(first.x + first.w);
    expect(b.label!.x + 10 * 5.8).toBeLessThan(edge.x);
  });

  it('draws an address into a node at the start of its layer, and none the node shows itself', () => {
    const l = layoutTopology(graph);
    expect(link(l, 'router:lum-chi', 'edge:mb-hq-edge').label).toMatchObject({ text: '209.151.130.2', anchor: 'end' });
    expect(link(l, 'edge:mb-hq-edge', 'segment:hq/hq-dmz').label?.text).toBe('192.168.20.1');
    expect(link(l, 'segment:hq/hq-lan', 'host:mb-ws-01').label).toBeUndefined();
    expect(link(l, 'router:are-ash', 'host:mb-news').label).toBeUndefined();
  });

  it('places a host on two segments once, with its first, and draws both links to it', () => {
    const g: TopologyGraph = {
      nodes: [n('r', 'core-router'), n('e', 'edge'), n('s1', 'segment'), n('s2', 'segment'), n('a'), n('db'), n('b')],
      links: [{ from: 'r', to: 'e' }, { from: 'e', to: 's1' }, { from: 'e', to: 's2' }, { from: 's1', to: 'a' }, { from: 's1', to: 'db' }, { from: 's2', to: 'db', label: '10.0.2.5' }, { from: 's2', to: 'b' }],
    };
    const l = layoutTopology(g);
    expect(l.nodes.filter((p) => p.node.id === 'db')).toHaveLength(1);
    expect(at(l, 'db')).toMatchObject({ layer: 3, y: at(l, 's1').y });
    expect(at(l, 's2').y).toBeGreaterThan(at(l, 's1').y);
    const db = at(l, 'db');
    const second = link(l, 's2', 'db').points;
    expect(link(l, 's1', 'db').points.slice(-1)[0]).toEqual([db.x, db.y + db.h / 2]);
    expect(second.slice(-1)[0]).toEqual([db.x + db.w / 2, db.y + db.h / 2]);
    expect(overlaps(l)).toEqual([]);
  });

  it('gives a host that gateways a segment a block of its own, layers deeper', () => {
    const g: TopologyGraph = {
      nodes: [n('r', 'core-router'), n('e', 'edge'), n('transit', 'segment'), n('ws'), n('fw'), n('inner', 'segment'), n('app'), n('db')],
      links: [{ from: 'r', to: 'e' }, { from: 'e', to: 'transit' }, { from: 'transit', to: 'ws' }, { from: 'transit', to: 'fw' }, { from: 'fw', to: 'inner', label: '10.0.9.1' }, { from: 'inner', to: 'app' }, { from: 'inner', to: 'db' }],
    };
    const l = layoutTopology(g);
    expect(['fw', 'inner', 'app'].map((id) => at(l, id).layer)).toEqual([3, 4, 5]);
    expect(at(l, 'fw').y).toBeGreaterThan(at(l, 'ws').y);
    expect(at(l, 'inner').y).toBe(at(l, 'fw').y);
    expect(link(l, 'fw', 'inner').label?.text).toBe('10.0.9.1');
    expect(overlaps(l)).toEqual([]);
  });

  it("doesn't hang on a cycle, a link to itself or a link to nothing", () => {
    const g: TopologyGraph = {
      nodes: [n('a'), n('b'), n('c'), n('alone'), n('a')],
      links: [{ from: 'a', to: 'b' }, { from: 'b', to: 'c' }, { from: 'c', to: 'a' }, { from: 'a', to: 'a' }, { from: 'c', to: 'gone' }],
    };
    const l = layoutTopology(g);
    expect(l.nodes.map((p) => `${p.node.id} ${p.layer}`).sort()).toEqual(['a 0', 'alone 0', 'b 1', 'c 1']);
    expect(l.links).toHaveLength(3);
    expect(overlaps(l)).toEqual([]);
    expect(inside(l)).toBe(true);
    // Through core routers too: every router is a start, and the ring between them is drawn straight
    const ring = layoutTopology({ nodes: [n('r1', 'core-router'), n('r2', 'core-router'), n('h')], links: [{ from: 'r1', to: 'r2' }, { from: 'r2', to: 'r1' }, { from: 'h', to: 'r2' }, { from: 'r2', to: 'h' }] });
    expect(ring.nodes.map((p) => p.layer)).toEqual([0, 0, 1]);
    expect(overlaps(ring)).toEqual([]);
  });

  it('is the same for the same graph, and empty for none', () => {
    expect(layoutTopology(graph)).toEqual(layoutTopology(JSON.parse(JSON.stringify(graph))));
    expect(layoutTopology({ nodes: [], links: [] })).toMatchObject({ nodes: [], links: [] });
  });

  it('cuts a text longer than the widest node allows', () => {
    const l = layoutTopology({ nodes: [n('r', 'core-router'), n('x', 'host', { label: 'a-very-long-hostname-that-goes-on-and-on', sublabel: '10.0.0.1' })], links: [{ from: 'r', to: 'x' }] });
    expect(at(l, 'x').label).toMatch(/^a-very-long-hostname.*…$/);
    expect(at(l, 'x').label.length * 6.4).toBeLessThan(at(l, 'x').w);
    expect(at(l, 'x').sublabel).toBe('10.0.0.1');
  });
});
