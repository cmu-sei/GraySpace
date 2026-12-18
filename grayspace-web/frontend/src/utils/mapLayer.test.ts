import { applyFeatureUpdate, enclavesAt, fallbackLayer, featuresOfKind, isDoubleClick, mapEnclaves, nearestCopy, pointLatLng, pointsToFit, readyToFit, siteOverlayBox, toggleExpanded, toLatLngs, unwrapLine } from './mapLayer';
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

describe("a site's network on the map", () => {
  it('is opened and closed by its id, leaving the others open', () => {
    expect(toggleExpanded([], 'mb/hq')).toEqual(['mb/hq']);
    expect(toggleExpanded(['mb/hq'], 'mb/branch')).toEqual(['mb/hq', 'mb/branch']);
    expect(toggleExpanded(['mb/hq', 'mb/branch'], 'mb/hq')).toEqual(['mb/branch']);
  });

  it('is anchored on the world copy of its diamond nearest the center of the map', () => {
    expect(nearestCopy(-87.6, 0)).toBe(-87.6);
    expect(nearestCopy(139.7, -170)).toBeCloseTo(-220.3);  // Tokyo, seen from across the date line
    expect(nearestCopy(-87.6, 300)).toBeCloseTo(272.4);
    expect(nearestCopy(10, 190)).toBe(370);
  });

  it('opens on a double click that begins on the diamond: a second click soon after, at the same place on the screen', () => {
    const first = { id: 'mb/hq', at: 1000, x: 400, y: 300 };
    expect(isDoubleClick(first, 1200, 401, 299)).toBe(true);
    expect(isDoubleClick(first, 1600, 400, 300)).toBe(false);  // two clicks
    expect(isDoubleClick(first, 1200, 420, 300)).toBe(false);  // a click somewhere else
    expect(isDoubleClick(first, 900, 400, 300)).toBe(false);
    expect(isDoubleClick(null, 1200, 400, 300)).toBe(false);
  });

  it('fits its panel to the map, and brings its diamond only as far into view as the map has room for', () => {
    expect(siteOverlayBox(1400, 800)).toEqual({ width: 680, height: 440, padTop: 550, padSide: 410 });
    const small = siteOverlayBox(500, 400);
    expect(small).toEqual({ width: 440, height: 220, padTop: 330, padSide: 230 });
    expect(2 * small.padSide).toBeLessThan(500);
    expect(small.padTop + 30).toBeLessThan(400);
    const tiny = siteOverlayBox(200, 150);
    expect(tiny.width).toBe(280);
    expect(tiny.padTop).toBeLessThanOrEqual(110);
    expect(tiny.padSide).toBeLessThanOrEqual(80);
  });
});
