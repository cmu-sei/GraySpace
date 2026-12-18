/**
 * An enclave's network drawn from its graph (graph.ts) as laid out by layout.ts: one shape per
 * kind of node, links with their addresses, a guest's status as a mark, the selected node
 * highlighted. With onSelect its nodes are buttons (Tab, then Enter or Space). It is drawn at its
 * own size when it fits (in as many columns of hosts as do), shrinks with a narrower container
 * down to MIN_SCALE, and scrolls sideways below that instead of becoming unreadable.
 */
import React, { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { STATUS_TONE } from '../EdgeRow';
import { describe, KIND_NAME, NodeKind, TopologyGraph, TopologyNode } from './graph';
import { layoutTopology, STATUS_W, textX } from './layout';

const MIN_SCALE = 0.8;
const KINDS: NodeKind[] = ['core-router', 'edge', 'segment', 'host', 'internet-host'];

/** A kind's outline: told apart without colour */
const Shape: React.FC<{ kind: NodeKind; w: number; h: number }> = ({ kind, w, h }) => {
  if (kind === 'core-router') return <rect className="gs-topo-shape" width={w} height={h} rx={h / 2} />;
  const point = Math.min(9, w / 4);
  if (kind === 'edge') return <polygon className="gs-topo-shape" points={`${point},0 ${w - point},0 ${w},${h / 2} ${w - point},${h} ${point},${h} 0,${h / 2}`} />;
  if (kind === 'segment') return <><rect className="gs-topo-shape" width={w} height={h} /><line className="gs-topo-rail" x1={0} y1={h - 2} x2={w} y2={h - 2} /></>;
  if (kind === 'internet-host') return <><rect className="gs-topo-shape" width={w} height={h} rx={5} /><rect className="gs-topo-inner" x={3} y={3} width={w - 6} height={h - 6} rx={3} /></>;
  return <rect className="gs-topo-shape" width={w} height={h} rx={5} />;
};

const tone = (status?: string) => (status ? STATUS_TONE[status] ?? 'unknown' : '');

interface Props {
  graph: TopologyGraph;
  /** The selected node's id */
  selected?: string | null;
  /** Makes the nodes buttons */
  onSelect?: (node: TopologyNode) => void;
  /** What it is the network of, for its accessible name */
  label?: string;
  /** Hosts per row; without it, as many as fit the container */
  columns?: number;
}

export const EnclaveTopology: React.FC<Props> = ({ graph, selected, onSelect, label = 'Network', columns }) => {
  const box = useRef<HTMLDivElement>(null);
  // The container's width, once it is known (never in jest: the layout's default columns)
  const [available, setAvailable] = useState(0);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return undefined;
    setAvailable(el.clientWidth);
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(() => setAvailable(el.clientWidth));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const layout = useMemo(() => layoutTopology(graph, columns ? { columns } : available ? { maxWidth: available } : {}), [graph, columns, available]);
  const kinds = KINDS.filter((k) => graph.nodes.some((n) => n.kind === k));
  const statuses = Array.from(new Set(graph.nodes.map((n) => n.status).filter((s): s is string => Boolean(s))));

  return (
    <div className="gs-topo" ref={box}>
      <svg role="group" aria-label={label} viewBox={`0 0 ${layout.width} ${layout.height}`} width={layout.width} height={layout.height}
        style={{ minWidth: Math.round(layout.width * MIN_SCALE) }}>
        <g aria-hidden="true">
          {layout.links.map(({ link, points, label: address }) => (
            <React.Fragment key={`${link.from}>${link.to}>${link.label ?? ''}`}>
              <polyline className={`gs-topo-link ${link.kind ?? ''}`} points={points.map((p) => p.join(',')).join(' ')} />
              {address && <text className="gs-topo-addr" x={address.x} y={address.y} textAnchor={address.anchor}>{address.text}</text>}
            </React.Fragment>
          ))}
        </g>
        {layout.nodes.map(({ node, x, y, w, h, label: text, sublabel }) => {
          const on = selected === node.id;
          const select = onSelect && (() => onSelect(node));
          return (
            <g key={node.id} className={`gs-topo-node ${node.kind} ${tone(node.status)}${on ? ' selected' : ''}`} transform={`translate(${x} ${y})`}
              role={select ? 'button' : 'img'} tabIndex={select ? 0 : undefined} aria-label={describe(node)} aria-pressed={select ? on : undefined}
              onClick={select}
              onKeyDown={select && ((e) => {
                if (e.key !== 'Enter' && e.key !== ' ') return;
                e.preventDefault();
                select();
              })}>
              <title>{describe(node)}</title>
              <rect className="gs-topo-focus" x={-3} y={-3} width={w + 6} height={h + 6} rx={8} />
              <Shape kind={node.kind} w={w} h={h} />
              {node.status && <circle className="gs-topo-status" cx={textX(node) - STATUS_W + 4.5} cy={h / 2} r={4} />}
              <text className="gs-topo-label" x={textX(node)} y={sublabel === undefined ? h / 2 + 3.5 : 14.5}>{text}</text>
              {sublabel !== undefined && <text className="gs-topo-sub" x={textX(node)} y={26.5}>{sublabel}</text>}
            </g>
          );
        })}
      </svg>
      <div className="gs-topo-legend" aria-hidden="true">
        {kinds.map((k) => <span key={k}><svg className={`gs-topo-node ${k}`} width={28} height={14} viewBox="-1 -1 28 16"><Shape kind={k} w={26} h={14} /></svg>{KIND_NAME[k]}</span>)}
        {statuses.map((status) => (
          <span key={status}><svg className={`gs-topo-node ${tone(status)}`} width={10} height={10}><circle className="gs-topo-status" cx={5} cy={5} r={4} /></svg>{status}</span>
        ))}
      </div>
    </div>
  );
};
