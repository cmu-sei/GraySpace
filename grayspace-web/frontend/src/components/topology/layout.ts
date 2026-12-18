/**
 * Where an enclave's graph is drawn: layers by distance from the core routers, left to right, so
 * the width is fixed by the depth and the height grows with the hosts (a page scrolls down).
 *
 * Each node is placed in the row where its first parent's block starts, with its own children to
 * its right. Children that lead nowhere further (a segment's hosts) wrap into rows of `columns`;
 * the others get a block of rows each. A node with several parents (a dual-homed edge, a host on
 * two segments) sits with the first, and its other links are drawn to where it is; a parent that
 * has nothing else (a site's second core router) is put under the first. Links between the layers
 * are elbows: along the parent's row to a trunk, down it, and along the child's row, behind the
 * nodes on it, so a wrapped segment reads as a bus. Text is monospace, so widths follow from
 * character counts and the result is the same everywhere. Pure, and every loop is over a finite
 * list or a visited set: a cycle or a link to nothing doesn't hang it.
 */
import { NodeKind, TopologyGraph, TopologyLink, TopologyNode } from './graph';

export const NODE_H = 34;
const ROW = NODE_H + 8;
/** Between a parent's blocks of children (a site's segments, a router's sites) */
const BLOCK_GAP = 10;
const CELL_GAP = 6;
const PAD = 10;
/** From a node's side to the trunk its links turn on */
const TRUNK = 12;
const MIN_GAP = 2 * TRUNK + 6;
const MIN_W = 84;
const MAX_W = 176;
/** A character's advance: the label at 10.5px, the sublabel and link labels at 9.5px, in a monospace font */
const CH = 6.4;
const CH_SMALL = 5.8;
const DEFAULT_COLUMNS = 4;
const MIN_COLUMNS = 2;
const MAX_COLUMNS = 8;

/** Where a node's text starts and stops inside its shape: the pill's and the hexagon's ends are narrower */
const INSET: Record<NodeKind, number> = { 'core-router': 13, edge: 14, segment: 9, host: 9, 'internet-host': 11 };
/** Room for the status mark, before the text */
export const STATUS_W = 13;
export const textX = (n: TopologyNode): number => INSET[n.kind] + (n.status ? STATUS_W : 0);

export interface PlacedNode {
  node: TopologyNode;
  /** Its distance from the core routers */
  layer: number;
  x: number;
  y: number;
  w: number;
  h: number;
  /** Its texts, cut to its width */
  label: string;
  sublabel?: string;
}

export interface PlacedLink {
  link: TopologyLink;
  points: [number, number][];
  /** Its address, where there is room: on the run into a node at the start of its layer, or out of a stacked parent */
  label?: { text: string; x: number; y: number; anchor: 'start' | 'end' };
}

export interface TopologyLayout {
  width: number;
  height: number;
  /** How many leaves a row holds */
  columns: number;
  nodes: PlacedNode[];
  links: PlacedLink[];
}

export interface LayoutOptions {
  /** Leaves per row; else as many (2 to 8) as fit maxWidth, else 4 */
  columns?: number;
  maxWidth?: number;
}

const cut = (text: string, chars: number): string => (text.length <= chars ? text : `${text.slice(0, Math.max(1, chars - 1))}…`);

const place = (graph: TopologyGraph, columns: number): TopologyLayout => {
  const byId = new Map<string, TopologyNode>();
  graph.nodes.forEach((n) => { if (!byId.has(n.id)) byId.set(n.id, n); });
  const nodes = Array.from(byId.values());
  const links = graph.links.filter((l) => l.from !== l.to && byId.has(l.from) && byId.has(l.to));
  const neighbours = new Map<string, string[]>(nodes.map((n) => [n.id, []]));
  links.forEach((l) => {
    neighbours.get(l.from)!.push(l.to);
    neighbours.get(l.to)!.push(l.from);
  });

  // Layers: breadth first from the core routers, then from whatever they don't reach
  const layer = new Map<string, number>();
  const parent = new Map<string, string>();
  const children = new Map<string, string[]>(nodes.map((n) => [n.id, []]));
  const roots: string[] = [];
  const walk = (starts: string[]) => {
    const queue = [...starts];
    starts.forEach((id) => {
      layer.set(id, 0);
      roots.push(id);
    });
    for (let i = 0; i < queue.length; i++) {
      const id = queue[i];
      neighbours.get(id)!.forEach((next) => {
        if (layer.has(next)) return;
        layer.set(next, layer.get(id)! + 1);
        parent.set(next, id);
        children.get(id)!.push(next);
        queue.push(next);
      });
    }
  };
  walk(nodes.filter((n) => n.kind === 'core-router').map((n) => n.id));
  nodes.forEach((n) => { if (!layer.has(n.id)) walk([n.id]); });

  // A childless node whose only business is a second link into a sibling's child goes under that sibling
  const stacked = new Map<string, string[]>(nodes.map((n) => [n.id, []]));
  const stackedInto = new Map<string, string>();
  nodes.forEach((s) => {
    if (children.get(s.id)!.length) return;
    const into = neighbours.get(s.id)!.find((n) => layer.get(n) === layer.get(s.id)! + 1 && parent.get(parent.get(n)!) === parent.get(s.id));
    if (!into) return;
    const siblings = parent.has(s.id) ? children.get(parent.get(s.id)!)! : roots;
    siblings.splice(siblings.indexOf(s.id), 1);
    stacked.get(parent.get(into)!)!.push(s.id);
    stackedInto.set(s.id, into);
  });

  // Rows: a node at the top of its block, leaves side by side, blocks one under the other
  const top = new Map<string, number>();
  const column = new Map<string, number>();
  const leaf = (id: string) => !children.get(id)!.length && !stacked.get(id)!.length;
  const rows = (ids: string[], from: number): number => {
    let y = from;
    for (let i = 0; i < ids.length;) {
      if (i > 0) y += BLOCK_GAP;
      if (leaf(ids[i])) {
        let n = 0;
        for (; i < ids.length && leaf(ids[i]); i++, n++) {
          top.set(ids[i], y + Math.floor(n / columns) * ROW);
          column.set(ids[i], n % columns);
        }
        y += Math.ceil(n / columns) * ROW;
      } else {
        const id = ids[i++];
        const column0 = [id, ...stacked.get(id)!];
        for (let n = 0; n < column0.length; n++) {
          top.set(column0[n], y + n * ROW);
          column.set(column0[n], 0);
        }
        y = Math.max(rows(children.get(id)!, y), y + column0.length * ROW);
      }
    }
    return y;
  };
  const bottom = rows(roots, PAD);

  // Columns: a layer is as wide as its longest text, and the gap after it holds the addresses drawn there
  const depth = Math.max(-1, ...Array.from(layer.values())) + 1;
  const width = Array<number>(depth).fill(MIN_W);
  const gap = Array<number>(depth).fill(MIN_GAP);
  nodes.forEach((n) => {
    const text = Math.max(n.label.length * CH, (n.sublabel?.length ?? 0) * CH_SMALL);
    const l = layer.get(n.id)!;
    width[l] = Math.min(MAX_W, Math.max(width[l], Math.ceil(textX(n) + text + INSET[n.kind])));
  });
  // A link is the tree's when it joins a node and its parent, whichever way it points
  const ends = (l: TopologyLink): [string, string] | null =>
    (parent.get(l.to) === l.from ? [l.from, l.to] : parent.get(l.from) === l.to ? [l.to, l.from] : null);
  const labelled = new Set<string>();
  const labelOf = (l: TopologyLink): { at: string; side: 'in' | 'out' } | null => {
    if (!l.label) return null;
    const tree = ends(l);
    const stack = [l.from, l.to].find((id) => stackedInto.get(id) === (id === l.from ? l.to : l.from));
    // Into a node at the start of its layer, unless the node shows that address itself; out of a stacked parent
    if (tree) return column.get(tree[1]) === 0 && byId.get(tree[1])!.sublabel !== l.label ? { at: tree[1], side: 'in' } : null;
    return stack ? { at: stack, side: 'out' } : null;
  };
  const labels = new Map<TopologyLink, { at: string; side: 'in' | 'out' }>();
  links.forEach((l) => {
    const found = labelOf(l);
    if (!found || labelled.has(`${found.side}:${found.at}`)) return;
    labelled.add(`${found.side}:${found.at}`);
    labels.set(l, found);
    const before = layer.get(found.at)! - (found.side === 'in' ? 1 : 0);
    gap[before] = Math.max(gap[before], Math.ceil((found.side === 'in' ? TRUNK : 2 * TRUNK) + 14 + l.label!.length * CH_SMALL));
  });
  const left = Array<number>(depth).fill(PAD);
  for (let l = 1; l < depth; l++) left[l] = left[l - 1] + width[l - 1] + gap[l - 1];

  const placed = new Map<string, PlacedNode>();
  nodes.forEach((n) => {
    const l = layer.get(n.id)!;
    const room = width[l] - textX(n) - INSET[n.kind];
    placed.set(n.id, {
      node: n, layer: l, x: left[l] + column.get(n.id)! * (width[l] + CELL_GAP), y: top.get(n.id)!, w: width[l], h: NODE_H,
      label: cut(n.label, Math.floor(room / CH)), sublabel: n.sublabel === undefined ? undefined : cut(n.sublabel, Math.floor(room / CH_SMALL)),
    });
  });

  const mid = (p: PlacedNode) => p.y + p.h / 2;
  const elbow = (a: PlacedNode, b: PlacedNode, turn: number): [number, number][] =>
    (mid(a) === mid(b) ? [[a.x + a.w, mid(a)], [b.x, mid(b)]] : [[a.x + a.w, mid(a)], [turn, mid(a)], [turn, mid(b)], [b.x, mid(b)]]);
  const placedLinks: PlacedLink[] = links.map((link) => {
    const tree = ends(link);
    const stack = [link.from, link.to].find((id) => stackedInto.get(id) === (id === link.from ? link.to : link.from));
    const a = placed.get(tree ? tree[0] : stack ?? link.from)!;
    const b = placed.get(tree ? tree[1] : stack ? stackedInto.get(stack)! : link.to)!;
    // The tree's turn at the parent's trunk, a stacked parent's just before the child, anything else straight across
    const points: [number, number][] = tree ? elbow(a, b, a.x + a.w + TRUNK) : stack ? elbow(a, b, b.x - TRUNK)
      : [[a.x + a.w / 2, mid(a)], [b.x + b.w / 2, mid(b)]];
    const where = labels.get(link);
    const at = where && placed.get(where.at)!;
    const label = !at || !where ? undefined : where.side === 'in'
      ? { text: cut(link.label!, 28), x: at.x - 6, y: mid(at) - 4, anchor: 'end' as const }
      : { text: cut(link.label!, 28), x: at.x + at.w + TRUNK + 6, y: mid(at) - 4, anchor: 'start' as const };
    return { link, points, label };
  });

  const all = Array.from(placed.values());
  return {
    width: Math.ceil(Math.max(0, ...all.map((p) => p.x + p.w)) + PAD),
    height: Math.ceil(Math.max(PAD + NODE_H, bottom - (ROW - NODE_H)) + PAD),
    columns, nodes: all, links: placedLinks,
  };
};

/** The graph placed, in as many columns of leaves as asked for or as fit */
export const layoutTopology = (graph: TopologyGraph, options: LayoutOptions = {}): TopologyLayout => {
  if (options.columns) return place(graph, Math.max(1, Math.floor(options.columns)));
  if (!options.maxWidth) return place(graph, DEFAULT_COLUMNS);
  let result = place(graph, MAX_COLUMNS);
  for (let c = MAX_COLUMNS - 1; c >= MIN_COLUMNS && result.width > options.maxWidth; c--) result = place(graph, c);
  return result;
};
