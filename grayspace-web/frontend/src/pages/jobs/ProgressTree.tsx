/**
 * What a job has made of each guest so far (GET /jobs/{id}/progress): the core with its ISPs, their routers and
 * services, and each enclave with its hosts, coloured pending, in progress, complete or error. An ISP or a site is one
 * row with a count until it is opened, or until one of its guests fails: a full core has 134 routers. Choosing a
 * guest shows its lines of the log.
 */
import React, { useState } from 'react';
import { ProgressNode } from '../../types/slices';

const WORDS: Record<ProgressNode['state'], string> = {
  pending: 'waiting', creating: 'being created', created: 'created', configuring: 'being configured', done: 'done', error: 'failed',
};
const MARK: Record<ProgressNode['state'], string> = { pending: '○', creating: '◔', created: '◑', configuring: '◕', done: '✓', error: '✕' };
/** The state's class. A failed guest is `failed`: App.css has a page-high `.error`. */
const tone = (state: ProgressNode['state']) => (state === 'error' ? 'failed' : state);

const isGuest = (node: ProgressNode): boolean => node.children.length === 0 && node.total === 1;

/** A guest's state in words, as its hint: "being configured, 12 tasks so far", "failed: got lock request timeout". */
export const guestHint = (node: ProgressNode): string =>
  `${node.label}: ${WORDS[node.state]}${node.state === 'error' && node.error ? `: ${node.error}` : ''}`
  + `${node.state === 'configuring' && node.tasks ? `, ${node.tasks} task${node.tasks === 1 ? '' : 's'} so far` : ''}`;

/** Open unless told otherwise: the deployment, the core and an enclave; an ISP or a site only once a guest of it fails. */
const opensByDefault = (node: ProgressNode): boolean => node.kind !== 'group' || node.state === 'error';

const Branch: React.FC<{
  node: ProgressNode; depth: number; active: boolean; selected: string | null; open: Record<string, boolean>;
  onToggle: (id: string, to: boolean) => void; onSelect: (node: ProgressNode) => void;
}> = ({ node, depth, active, selected, open, onToggle, onSelect }) => {
  if (isGuest(node)) {
    return (
      <button type="button" className={`gs-guest ${tone(node.state)}${active ? '' : ' stopped'}${selected === node.id ? ' on' : ''}`} title={guestHint(node)}
        aria-label={guestHint(node)} aria-pressed={selected === node.id} onClick={() => onSelect(node)}>
        <span aria-hidden="true">{MARK[node.state]}</span>{node.label}
      </button>
    );
  }
  const isOpen = open[node.id] ?? opensByDefault(node);
  const guests = node.children.filter(isGuest);
  const groups = node.children.filter((c) => !isGuest(c));
  return (
    <div className="gs-branch" style={{ marginLeft: depth ? 14 : 0 }}>
      <button type="button" className={`gs-branch-head ${tone(node.state)}${active ? '' : ' stopped'}`} aria-expanded={isOpen} disabled={node.children.length === 0}
        onClick={() => onToggle(node.id, !isOpen)}>
        <span aria-hidden="true">{node.children.length === 0 ? '·' : isOpen ? '▾' : '▸'}</span>
        <span className="gs-branch-mark" aria-hidden="true">{MARK[node.state]}</span>
        <span>{node.label}</span>
        <span className="gs-muted">{node.total ? `${node.done}/${node.total}` : WORDS[node.state]}</span>
        {node.total > 0 && <span className="gs-bar" style={{ width: 70, flex: 'none' }}><i style={{ width: `${Math.round((node.done / node.total) * 100)}%`, background: node.state === 'error' ? 'var(--gs-bad)' : undefined }} /></span>}
      </button>
      {isOpen && groups.map((child) => (
        <Branch key={child.id} node={child} depth={depth + 1} active={active} selected={selected} open={open} onToggle={onToggle} onSelect={onSelect} />
      ))}
      {isOpen && guests.length > 0 && (
        <div className="gs-guests" style={{ marginLeft: 14 }}>
          {guests.map((child) => (
            <Branch key={child.id} node={child} depth={depth + 1} active={active} selected={selected} open={open} onToggle={onToggle} onSelect={onSelect} />
          ))}
        </div>
      )}
    </div>
  );
};

export const ProgressTree: React.FC<{ tree: ProgressNode; active: boolean; selected: string | null; onSelect: (node: ProgressNode) => void }> = ({
  tree, active, selected, onSelect,
}) => {
  // What the reader opened or closed; the rest follows the tree (an ISP opens when one of its guests fails)
  const [open, setOpen] = useState<Record<string, boolean>>({});
  // A rollout's root says nothing its branches don't: show them at the top level
  const tops = tree.kind === 'deployment' ? tree.children : [tree];
  return (
    <div className="gs-progress">
      <div className="gs-progress-legend gs-muted" aria-hidden="true">
        {(['pending', 'creating', 'configuring', 'done', 'error'] as const).map((s) => <span key={s} className={`gs-guest ${tone(s)} stopped`}>{MARK[s]} {WORDS[s]}</span>)}
      </div>
      {tops.map((node) => (
        <Branch key={node.id} node={node} depth={0} active={active} selected={selected} open={open}
          onToggle={(id, to) => setOpen((o) => ({ ...o, [id]: to }))} onSelect={onSelect} />
      ))}
    </div>
  );
};

/** The lines of a log that name a guest: its hostname as a whole word (hostnames have hyphens, and one can begin another). */
export const linesAbout = (log: string, hostname: string): string => {
  const escaped = hostname.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const names = new RegExp(`(^|[^\\w-])${escaped}([^\\w-]|$)`);
  return log.split('\n').filter((line) => names.test(line)).join('\n');
};
