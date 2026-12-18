import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { EnclaveTopology } from './EnclaveTopology';
import { MANIFEST, PREVIEW } from './fixtures';
import { fromManifest, fromPreview, TopologyNode } from './graph';

const graph = fromManifest(MANIFEST, { 'mb-news': 'are-ash' });

describe('the network diagram', () => {
  it('draws every node as a button named for what it is, its addresses and its status', () => {
    render(<EnclaveTopology graph={graph} label="Network of mb" onSelect={() => undefined} />);
    const diagram = screen.getByRole('group', { name: 'Network of mb' });
    expect(within(diagram).getAllByRole('button')).toHaveLength(graph.nodes.length);
    expect(within(diagram).getByRole('button', { name: 'Core router lum-chi, Lumen, Chicago' })).toBeInTheDocument();
    expect(within(diagram).getByRole('button', { name: /^Edge router mb-hq-edge, site hq, NAT, uplink 209.151.130.2 to lum-chi, .*running$/ })).toBeInTheDocument();
    expect(within(diagram).getByRole('button', { name: 'Host mb-web01, on hq-dmz, roles web, 192.168.20.10, public 209.151.130.3, running' })).toHaveTextContent('mb-web01192.168.20.10');
    expect(within(diagram).getByRole('button', { name: /^Internet host mb-corp, at lum-chi, .*stopped$/ })).toHaveClass('internet-host', 'warn');
    expect(within(diagram).getByRole('button', { name: /^Segment hq-lan/ })).toHaveTextContent('hq-lan192.168.0.0/24');
  });

  it('gives each kind its own shape, and says which in the legend', () => {
    const { container } = render(<EnclaveTopology graph={graph} />);
    const shape = (kind: string) => container.querySelector(`svg[role="group"] .gs-topo-node.${kind} .gs-topo-shape`) as Element;
    expect(shape('core-router').getAttribute('rx')).toBe('17');
    expect(shape('edge').tagName).toBe('polygon');
    expect(shape('segment').parentElement?.querySelector('.gs-topo-rail')).not.toBeNull();
    expect(shape('host').getAttribute('rx')).toBe('5');
    expect(shape('internet-host').parentElement?.querySelector('.gs-topo-inner')).not.toBeNull();
    expect(container.querySelector('.gs-topo-legend')).toHaveTextContent('Core routerEdge routerSegmentHostInternet hostrunningstoppedunknown');
  });

  it('writes the addresses of the uplinks and the gateways on their links', () => {
    const { container } = render(<EnclaveTopology graph={graph} />);
    const addresses = Array.from(container.querySelectorAll('.gs-topo-addr')).map((t) => t.textContent);
    expect(addresses).toEqual(expect.arrayContaining(['209.151.130.2', '73.12.4.2', '62.115.8.2', '192.168.0.1', '192.168.20.1', '73.12.9.1']));
    expect(addresses).not.toContain('192.168.0.10');
    expect(container.querySelectorAll('.gs-topo-link')).toHaveLength(graph.links.length);
    expect(container.querySelectorAll('.gs-topo-link.uplink')).toHaveLength(3);
  });

  it('selects a node by a click, Enter or Space', () => {
    const onSelect = jest.fn<void, [TopologyNode]>();
    render(<EnclaveTopology graph={graph} onSelect={onSelect} />);
    const host = screen.getByRole('button', { name: /^Host mb-ws-03/ });
    fireEvent.click(host);
    expect(onSelect).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'host:mb-ws-03', hostname: 'mb-ws-03' }));
    const edge = screen.getByRole('button', { name: /^Edge router mb-branch-edge/ });
    expect(edge).toHaveAttribute('tabindex', '0');
    edge.focus();
    expect(edge).toHaveFocus();
    fireEvent.keyDown(edge, { key: 'Enter' });
    expect(onSelect).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'edge:mb-branch-edge', site: 'branch' }));
    fireEvent.keyDown(screen.getByRole('button', { name: /^Segment br-lan/ }), { key: ' ' });
    expect(onSelect).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'segment:branch/br-lan' }));
    fireEvent.keyDown(edge, { key: 'a' });
    expect(onSelect).toHaveBeenCalledTimes(3);
  });

  it('marks the selected node', () => {
    const { rerender } = render(<EnclaveTopology graph={graph} selected="host:mb-ws-03" onSelect={() => undefined} />);
    expect(screen.getByRole('button', { name: /^Host mb-ws-03/, pressed: true })).toHaveClass('selected');
    expect(screen.getAllByRole('button', { pressed: true })).toHaveLength(1);
    rerender(<EnclaveTopology graph={graph} selected={null} onSelect={() => undefined} />);
    expect(screen.queryByRole('button', { pressed: true })).toBeNull();
  });

  it('is a picture, not buttons, without a selection to make: a preview, with no statuses', () => {
    const { container } = render(<EnclaveTopology graph={fromPreview(PREVIEW)} />);
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.getByRole('img', { name: 'Host mb-web01, on hq-dmz, roles web, 192.168.20.10, public 209.151.130.3' })).not.toHaveAttribute('tabindex');
    expect(container.querySelector('.gs-topo-status')).toBeNull();
    expect(container.querySelector('.gs-topo-legend')).toHaveTextContent(/Internet host$/);
  });

  it('scales with its container down to a floor, and scrolls below it', () => {
    const { container } = render(<EnclaveTopology graph={graph} columns={4} />);
    const svg = container.querySelector('svg[role="group"]') as SVGElement;
    const [, , width, height] = (svg.getAttribute('viewBox') as string).split(' ').map(Number);
    expect(svg).toHaveAttribute('width', String(width));
    expect(svg).toHaveAttribute('height', String(height));
    expect(svg.style.minWidth).toBe(`${Math.round(width * 0.8)}px`);
  });
});
