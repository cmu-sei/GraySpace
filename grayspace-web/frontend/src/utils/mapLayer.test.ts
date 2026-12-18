import { applyFeatureUpdate, enclavesAt, fallbackLayer, featuresOfKind, mapEnclaves, pointLatLng, pointsToFit, readyToFit, toLatLngs, unwrapLine } from './mapLayer';
import { Feature, FeatureCollection, Geometry } from '../types/slices';

describe('unwrapLine', () => {
  it('passes LineStrings through', () => {
    const g: Geometry = { type: 'LineString', coordinates: [[0, 0], [10, 5]] };
    expect(unwrapLine(g)).toEqual([[0, 0], [10, 5]]);
  });

  it('joins a line split at the meridian, going east', () => {
    const g: Geometry = {
      type: 'MultiLineString',
      coordinates: [
        [[170, 10], [180, 11]],
        [[-180, 11], [-170, 10]],
      ],
    };
    expect(unwrapLine(g)).toEqual([[170, 10], [180, 11], [190, 10]]);
  });

  it('joins a line split at the meridian, going west', () => {
    const g: Geometry = {
      type: 'MultiLineString',
      coordinates: [
        [[-170, 10], [-180, 11]],
        [[180, 11], [170, 10]],
      ],
    };
    expect(unwrapLine(g)).toEqual([[-170, 10], [-180, 11], [-190, 10]]);
  });
});

describe('coordinates', () => {
  it('swaps to [lat, lng] and shifts world copies', () => {
    expect(toLatLngs([[10, 20]], 360)).toEqual([[20, 370]]);
    const point = { type: 'Feature' as const, id: 'r', geometry: { type: 'Point' as const, coordinates: [-87.6, 41.9] as [number, number] }, properties: { id: 'r', kind: 'router' as const } };
    expect(pointLatLng(point, -360)).toEqual([41.9, -447.6]);
  });
});

describe('features', () => {
  const fc: FeatureCollection = {
    type: 'FeatureCollection',
    features: [
      { type: 'Feature', id: 'a', geometry: { type: 'Point', coordinates: [0, 0] }, properties: { id: 'a', kind: 'router', status: 'running' } },
      { type: 'Feature', id: 'a:b', geometry: { type: 'LineString', coordinates: [[0, 0], [1, 1]] }, properties: { id: 'a:b', kind: 'link', state: 'up' } },
    ],
  };

  it('selects by kind', () => {
    expect(featuresOfKind(fc, 'link').map((f) => f.id)).toEqual(['a:b']);
    expect(featuresOfKind(null, 'link')).toEqual([]);
  });

  it('applies updates by id', () => {
    const next = applyFeatureUpdate(fc, 'a:b', { state: 'down', color: '#e74c3c' });
    expect(next?.features[1].properties.state).toBe('down');
    expect(next?.features[1].geometry).toBe(fc.features[1].geometry);
    expect(fc.features[1].properties.state).toBe('up');
    expect(applyFeatureUpdate(fc, 'nope', { state: 'down' })).toBe(fc);
  });
});

describe('fallbackLayer', () => {
  it('builds routers and straight links', () => {
    const routers = [
      { hostname: 'ntt-tok', isp_name: 'NTT', asn: 2914, location: { name: 'Tokyo', latitude: 35.7, longitude: 139.7 } },
      { hostname: 'ntt-sfr', isp_name: 'NTT', asn: 2914, location: { name: 'San Francisco', latitude: 37.8, longitude: -122.4 } },
    ];
    const links = [{ id: 'ntt-tok:ntt-sfr', source_hostname: 'ntt-tok', target_hostname: 'ntt-sfr', type: 'CONNECTION' }];
    const fc = fallbackLayer(routers, links, () => '#123456', () => '#5b7ea8');
    expect(featuresOfKind(fc, 'router')).toHaveLength(2);
    const link = featuresOfKind(fc, 'link')[0];
    expect(link.properties.type).toBe('INTERNAL_LINK');
    // Across the Pacific, not around the world
    expect(link.geometry).toEqual({ type: 'LineString', coordinates: [[139.7, 35.7], [237.6, 37.8]] });
  });
});

describe('readyToFit', () => {
  it('waits until the map is on screen and has a size', () => {
    // Opened on another tab: the map is mounted hidden, 0x0
    expect(readyToFit(false, { x: 0, y: 0 }, 82, false)).toBe(false);
    expect(readyToFit(true, { x: 0, y: 0 }, 82, false)).toBe(false);
    expect(readyToFit(true, { x: 1400, y: 818 }, 82, false)).toBe(true);
  });

  it('fits once, and only with routers', () => {
    expect(readyToFit(true, { x: 1400, y: 818 }, 82, true)).toBe(false);
    expect(readyToFit(true, { x: 1400, y: 818 }, 0, false)).toBe(false);
  });
});

describe('enclaves on the map', () => {
  const at = (id: string, kind: 'site' | 'internet-host' | 'attachment' | 'router', lng: number, lat: number, properties: object = {}): Feature => ({
    type: 'Feature', id, geometry: { type: 'Point', coordinates: [lng, lat] }, properties: { id, kind, ...properties },
  });
  const layer: FeatureCollection = {
    type: 'FeatureCollection',
    features: [
      at('lum-chi', 'router', -87.6, 41.9),
      at('mb/hq', 'site', -88, 42, { instance: 'mb', slug: 'meridian-bank', router: 'lum-chi', routers: ['lum-chi', 'are-chi'], state: 'ready' }),
      at('mb/hq:lum-chi', 'attachment', -88, 42, { instance: 'mb', router: 'lum-chi' }),
      at('ie/news', 'internet-host', -77, 39, { instance: 'ie', slug: 'information-environment', router: 'lum-chi', state: 'failed' }),
      at('mb/web', 'internet-host', -74, 40.7, { instance: 'mb', slug: 'meridian-bank', router: 'com-nyc', state: 'ready' }),
    ],
  };

  it('are their sites and internet hosts, by instance, with the enclave and state', () => {
    expect(mapEnclaves(layer).map((e) => [e.instance, e.slug, e.state, e.items.map((f) => f.id)])).toEqual([
      ['mb', 'meridian-bank', 'ready', ['mb/hq', 'mb/web']],
      ['ie', 'information-environment', 'failed', ['ie/news']],
    ]);
    expect(mapEnclaves(null)).toEqual([]);
  });

  it('at a router are those with a site uplink or an internet host there', () => {
    expect(enclavesAt(layer, 'lum-chi').map((e) => [e.instance, e.items.map((f) => f.id)])).toEqual([['mb', ['mb/hq']], ['ie', ['ie/news']]]);
    expect(enclavesAt(layer, 'are-chi').map((e) => e.instance)).toEqual(['mb']);
    expect(enclavesAt(layer, 'com-nyc').map((e) => e.items.map((f) => f.id))).toEqual([['mb/web']]);
  });

  it('fit as [lat, lng] points, across the 180° meridian rather than around the world', () => {
    expect(pointsToFit([layer.features[1], layer.features[4]])).toEqual([[42, -88], [40.7, -74]]);
    expect(pointsToFit([at('a', 'site', 170, 35), at('b', 'site', -170, 21)])).toEqual([[35, 170], [21, 190]]);
    expect(pointsToFit([at('b', 'site', -170, 21), at('a', 'site', 170, 35)])).toEqual([[21, -170], [35, -190]]);
    expect(pointsToFit([])).toEqual([]);
  });
});
