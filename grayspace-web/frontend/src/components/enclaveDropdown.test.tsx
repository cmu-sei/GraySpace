import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { useTopologyStore } from '../stores/topologyStore';
import { Router } from '../types';
import { Feature } from '../types/slices';
import { EnclaveDropdown } from './EnclaveDropdown';

const point = (id: string, kind: 'site' | 'internet-host' | 'attachment', properties: object): Feature => ({
  type: 'Feature', id, geometry: { type: 'Point', coordinates: [-87.6, 41.9] }, properties: { id, kind, ...properties },
});
const router = (hostname: string, isp_name: string) => ({ hostname, isp_name, location: { name: 'x', latitude: 0, longitude: 0 } }) as unknown as Router;

const LAYER = {
  type: 'FeatureCollection' as const,
  features: [
    point('mb/hq', 'site', { instance: 'mb', slug: 'meridian-bank', name: 'hq', router: 'lum-chi', routers: ['lum-chi'], state: 'ready' }),
    point('mb/hq:lum-chi', 'attachment', { instance: 'mb', router: 'lum-chi', from: 'mb/hq' }),
    point('mb/branch', 'site', { instance: 'mb', slug: 'meridian-bank', name: 'branch', router: 'com-nyc', routers: ['com-nyc'], state: 'ready' }),
    point('rc/campus', 'site', { instance: 'rc', slug: 'routed-campus', name: 'campus', router: 'lum-chi', routers: ['lum-chi', 'are-chi'], state: 'ready' }),
    point('ie/news', 'internet-host', { instance: 'ie', slug: 'information-environment', name: 'news', hostname: 'ie-news', router: 'are-ash', state: 'failed' }),
  ],
};

beforeEach(() => act(() => {
  useTopologyStore.getState().setMapLayer(LAYER);
  useTopologyStore.getState().setRouters([router('lum-chi', 'Lumen'), router('com-nyc', 'Comcast'), router('are-chi', 'Arelion'), router('are-ash', 'Arelion')]);
}));
afterEach(() => act(() => useTopologyStore.getState().reset()));

const open = () => {
  const onSelect = jest.fn();
  render(<EnclaveDropdown onEnclaveSelect={onSelect} />);
  fireEvent.click(screen.getByRole('button', { name: /3 Enclaves/ }));
  return onSelect;
};
const listed = () => Array.from(document.querySelectorAll('.dropdown-item-label')).map((e) => e.textContent);
const search = (term: string) => fireEvent.change(screen.getByPlaceholderText('Search enclaves...'), { target: { value: term } });

describe("the map's enclave search", () => {
  it('lists the instances on the map with their enclave', () => {
    open();
    expect(listed()).toEqual(['mb', 'rc', 'ie']);
    expect(screen.getByText('meridian-bank')).toBeInTheDocument();
  });

  it('finds an instance by its ID, its enclave or a site', () => {
    open();
    search('RC');
    expect(listed()).toEqual(['rc']);
    search('bank');
    expect(listed()).toEqual(['mb']);
    search('branch');
    expect(listed()).toEqual(['mb']);
    search('news');
    expect(listed()).toEqual(['ie']);
    search('m');
    expect(listed()).toEqual(['mb', 'rc', 'ie']);  // mb, routed-caMpus, inforMation-environment
    search('nothing');
    expect(listed()).toEqual([]);
    expect(screen.getByText('No enclaves found')).toBeInTheDocument();
  });

  it("chooses an instance with all of its markers, and closes", () => {
    const onSelect = open();
    search('meridian');
    fireEvent.click(screen.getByRole('button', { name: /^mb/ }));
    expect(onSelect).toHaveBeenCalledTimes(1);
    const [instance, features] = onSelect.mock.calls[0];
    expect(instance).toBe('mb');
    expect(features.map((f: Feature) => f.id)).toEqual(['mb/hq', 'mb/branch']);
    expect(screen.queryByPlaceholderText('Search enclaves...')).toBeNull();
  });

  it("leaves out what isn't drawn: markers whose routers' ISPs are all hidden", () => {
    act(() => { useTopologyStore.getState().toggleISPVisibility('Arelion'); });
    const onSelect = jest.fn();
    render(<EnclaveDropdown onEnclaveSelect={onSelect} />);
    fireEvent.click(screen.getByRole('button', { name: /2 Enclaves/ }));
    expect(listed()).toEqual(['mb', 'rc']);  // rc is still at lum-chi
    act(() => { useTopologyStore.getState().toggleISPVisibility('Comcast'); });
    fireEvent.click(screen.getByRole('button', { name: /^mb/ }));
    expect(onSelect.mock.calls[0][1].map((f: Feature) => f.id)).toEqual(['mb/hq']);
  });
});
