import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { TERRAIN_EVENT } from '../../hooks/useTerrainEvents';
import { apiService } from '../../services/api';
import { fakeServer } from '../../testing';
import { InstanceView } from '../../types/slices';
import { MANIFEST } from './fixtures';
import { SiteNetwork } from './SiteNetwork';

beforeEach(() => apiService.setDeployment('ex1'));
afterEach(() => apiService.setDeployment(null));

const open = (site = 'branch', id = 'mb', current: { view: InstanceView } = { view: MANIFEST }) => {
  const onCollapse = jest.fn();
  const calls = fakeServer((url) => (url.endsWith('/api/v1/instances/mb') ? { body: current.view } : undefined));
  render(<SiteNetwork instanceId={id} site={site} onCollapse={onCollapse} maxHeight={300} />);
  return { calls, onCollapse };
};

describe("a site's network on the map", () => {
  it("draws the site's part of its instance: its core routers, edge, segment and hosts, not the other site's", async () => {
    open();
    const drawn = await screen.findByRole('group', { name: 'Network of mb/branch' });
    expect(within(drawn).getAllByRole('button').map((b) => b.getAttribute('aria-label')?.split(',')[0])).toEqual([
      'Core router com-nyc', 'Core router are-nyc', 'Edge router mb-branch-edge', 'Segment br-lan', 'Host mb-br-ws-01', 'Host mb-br-ws-02', 'Host mb-br-ws-03']);
    expect(screen.getByText('mb').parentElement).toHaveTextContent('mb / branch');
    expect(drawn.closest('.gs-site-network-body')).toHaveStyle({ maxHeight: '300px' });
  });

  it('says what a selected node is, and collapses by its control', async () => {
    const { onCollapse } = open();
    fireEvent.click(await screen.findByRole('button', { name: /^Edge router mb-branch-edge/ }));
    expect(screen.getByRole('status')).toHaveTextContent('Edge router mb-branch-edge, site branch, routed 73.12.9.0/24, uplink 73.12.4.2 to com-nyc, uplink 62.115.8.2 to are-nyc, 73.12.9.1 on br-lan, stopped');
    fireEvent.click(screen.getByRole('button', { name: /^Edge router mb-branch-edge/ }));
    expect(screen.queryByRole('status')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Collapse the network of mb/branch' }));
    expect(onCollapse).toHaveBeenCalledTimes(1);
  });

  it("follows the instance's events, not another's", async () => {
    const current = { view: MANIFEST };
    const { calls } = open('branch', 'mb', current);
    await screen.findByRole('button', { name: /^Host mb-br-ws-01, .*unknown$/ });
    const emit = (detail: object) => act(() => { window.dispatchEvent(new CustomEvent(TERRAIN_EVENT, { detail })); });
    emit({ type: 'instance.update', id: 'other', state: 'ready' });
    expect(calls).toHaveLength(1);
    current.view = { ...MANIFEST, hosts: MANIFEST.hosts.map((h) => (h.site === 'branch' ? { ...h, status: 'running' } : h)) };
    emit({ type: 'action.applied', instance: 'mb', action: 'host.start' });
    expect(await screen.findByRole('button', { name: /^Host mb-br-ws-01, .*running$/ })).toBeInTheDocument();
    emit({ type: 'instance.update', id: 'mb', state: 'ready' });
    await waitFor(() => expect(calls).toHaveLength(3));
  });

  it("says so when the site or the instance isn't there, and can still be collapsed", async () => {
    const { onCollapse } = open('gone');
    expect(await screen.findByText(/^No site gone/)).toHaveTextContent('No site gone in mb now.');
    fireEvent.click(screen.getByRole('button', { name: 'Collapse the network of mb/gone' }));
    expect(onCollapse).toHaveBeenCalled();
  });

  it('says so when the instance is gone', async () => {
    open('hq', 'old');
    expect(await screen.findByText('No enclave old.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Collapse the network of old/hq' })).toBeInTheDocument();
  });
});
