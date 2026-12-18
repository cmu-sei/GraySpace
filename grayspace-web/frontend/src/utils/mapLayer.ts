/**
 * Drawing the map layer (GET /api/v1/map) with Leaflet.
 *
 * The server does the drawing logic (positions, great-circle curves, meridian splits, colors), so
 * this only adapts GeoJSON to Leaflet: [lng, lat] becomes [lat, lng], and a line split at the 180°
 * meridian is joined back into one continuous line so it can be drawn on each world copy.
 */
import { Feature, FeatureCollection, FeatureKind, Geometry, Position } from '../types/slices';

// Render on 3 world copies for seamless wrapping
export const WORLD_OFFSETS = [-360, 0, 360];

export type LatLng = [number, number];

/** One continuous [lng, lat] line: the parts of a split MultiLineString shifted by ±360 to join. */
export const unwrapLine = (geometry: Geometry): Position[] => {
  if (geometry.type === 'Point') return [geometry.coordinates];
  if (geometry.type === 'LineString') return geometry.coordinates;
  const out: Position[] = [];
  let shift = 0;
  geometry.coordinates.forEach((part, i) => {
    if (i > 0 && part.length > 0) {
      const prevEnd = out[out.length - 1];
      // The previous part ended on the meridian (±180, shifted); this one starts on the other side.
      shift = prevEnd[0] - part[0][0];
    }
    part.forEach((p, j) => {
      if (i > 0 && j === 0) return; // the same meridian point as the previous part's last
      out.push([p[0] + shift, p[1]]);
    });
  });
  return out;
};

export const toLatLngs = (line: Position[], offset = 0): LatLng[] => line.map(([lng, lat]) => [lat, lng + offset]);

export const pointLatLng = (feature: Feature, offset = 0): LatLng => {
  const [lng, lat] = feature.geometry.type === 'Point' ? feature.geometry.coordinates : unwrapLine(feature.geometry)[0];
  return [lat, lng + offset];
};

export const featuresOfKind = (collection: FeatureCollection | null, kind: FeatureKind): Feature[] =>
  (collection?.features ?? []).filter((f) => f.properties.kind === kind);

/** An enclave instance on the map: its sites and internet hosts (all of them, or those at one router) */
export interface MapEnclave {
  instance: string;
  /** The enclave it was built from; not in a layer from before contract 1.43 */
  slug?: string;
  state: string;
  items: Feature[];
}

const byInstance = (features: Feature[]): MapEnclave[] => {
  const out: MapEnclave[] = [];
  features.forEach((f) => {
    const p = f.properties;
    if ((p.kind !== 'site' && p.kind !== 'internet-host') || !p.instance) return;
    let entry = out.find((e) => e.instance === p.instance);
    if (!entry) out.push(entry = { instance: p.instance, slug: p.slug, state: String(p.state ?? ''), items: [] });
    entry.items.push(f);
  });
  return out;
};

/** The routers a site or an internet host attaches to */
export const routersOf = (f: Feature): string[] => f.properties.routers ?? (f.properties.router ? [f.properties.router] : []);

/** The enclave instances on the map, in the layer's order */
export const mapEnclaves = (collection: FeatureCollection | null): MapEnclave[] => byInstance(collection?.features ?? []);

/** The enclave instances attached at a router: their sites with an uplink there and their internet hosts there */
export const enclavesAt = (collection: FeatureCollection | null, hostname: string): MapEnclave[] =>
  byInstance((collection?.features ?? []).filter((f) => routersOf(f).includes(hostname)));

/**
 * Where to fit the map for these features: each point on the world copy nearest the first, so an
 * instance on both sides of the 180° meridian fits across it, not around the world.
 */
export const pointsToFit = (features: Feature[]): LatLng[] => {
  const points = features.map((f) => pointLatLng(f));
  if (!points.length) return [];
  const first = points[0][1];
  return points.map(([lat, lng]) => [lat, lng + 360 * Math.round((first - lng) / 360)]);
};

/** A site's network open on the map: its feature's id (instance/site) added to the expanded ones, or taken out */
export const toggleExpanded = (expanded: string[], site: string): string[] =>
  (expanded.includes(site) ? expanded.filter((id) => id !== site) : [...expanded, site]);

/** A click on a site's marker: when and where on the screen */
export interface MarkerClick { id: string; at: number; x: number; y: number }

/**
 * Whether a click at this time and place on the screen is the second of a double click that began
 * on a marker. Counted here, not left to the browser's dblclick on the marker: the first click
 * selects the enclave, the pane opens and the map moves under the pointer, so the second lands
 * beside the marker.
 */
export const isDoubleClick = (first: MarkerClick | null, at: number, x: number, y: number): boolean =>
  Boolean(first && at >= first.at && at - first.at <= 500 && Math.abs(x - first.x) <= 5 && Math.abs(y - first.y) <= 5);

/** A longitude on the world copy nearest the map's center: the copy of a marker that is in view */
export const nearestCopy = (lng: number, center: number): number => lng + 360 * Math.round((center - lng) / 360);

/**
 * How big a site's network panel is on a map of this size, and the padding that brings its anchor
 * far enough into view for the panel above it: no more than the map leaves room for.
 */
export const siteOverlayBox = (mapWidth: number, mapHeight: number): { width: number; height: number; padTop: number; padSide: number } => {
  const width = Math.max(280, Math.min(680, mapWidth - 60));
  const height = Math.max(160, Math.min(440, mapHeight - 180));
  // Above the anchor: the panel, its heading and the popup's frame and tip. Beside it: half the panel, clear of the zoom control
  return { width, height, padTop: Math.max(0, Math.min(height + 110, mapHeight - 40)), padSide: Math.max(0, Math.min(width / 2 + 70, mapWidth / 2 - 20)) };
};

/** Apply a feature.update (or /ws link_state_update) to the collection without refetching geometry. */
export const applyFeatureUpdate = (
  collection: FeatureCollection | null,
  id: string,
  properties: Record<string, unknown>,
): FeatureCollection | null => {
  if (!collection) return collection;
  let changed = false;
  const features = collection.features.map((f) => {
    if (f.id !== id) return f;
    changed = true;
    return { ...f, properties: { ...f.properties, ...properties } };
  });
  return changed ? { ...collection, features } : collection;
};

/**
 * A plain layer built from the topology routes, for when the API refuses the map layer (no token
 * yet, or none configured): straight links, no curves, colors in first-seen ISP order.
 */
export const fallbackLayer = (
  routers: { hostname: string; isp_name: string; asn: number; location: { name: string; latitude: number; longitude: number } }[],
  links: { id: string; source_hostname: string; target_hostname: string; type: string }[],
  ispColor: (isp: string) => string,
  linkColor: (state: string, type: string) => string,
): FeatureCollection => {
  const at = new Map(routers.map((r) => [r.hostname, [r.location.longitude, r.location.latitude] as Position]));
  const features: Feature[] = routers.map((r) => ({
    type: 'Feature',
    id: r.hostname,
    geometry: { type: 'Point', coordinates: [r.location.longitude, r.location.latitude] },
    properties: { id: r.hostname, kind: 'router', isp: r.isp_name, asn: r.asn, location: r.location.name, color: ispColor(r.isp_name), status: 'unknown' },
  }));
  links.forEach((l) => {
    const a = at.get(l.source_hostname);
    const b = at.get(l.target_hostname);
    if (!a || !b) return;
    // Take the short way across the Pacific: keep the line continuous past ±180.
    const end: Position = Math.abs(b[0] - a[0]) > 180 ? [b[0] + (b[0] < a[0] ? 360 : -360), b[1]] : b;
    const type = l.type === 'CONNECTION' ? 'INTERNAL_LINK' : l.type;
    features.push({
      type: 'Feature',
      id: l.id,
      geometry: { type: 'LineString', coordinates: [a, end] },
      properties: { id: l.id, kind: 'link', type: type as Feature['properties']['type'], state: 'unknown', color: linkColor('unknown', type), source: l.source_hostname, target: l.target_hostname },
    });
  });
  return { type: 'FeatureCollection', features };
};

/**
 * Whether the map can fit itself to the routers now: it is on screen, has a size, and has
 * routers, and hasn't fitted already. A hidden map (display: none) is 0x0, and fitting it zooms
 * to the street and centers off the routers.
 */
export const readyToFit = (visible: boolean, size: { x: number; y: number }, routers: number, fitted: boolean): boolean =>
  visible && !fitted && routers > 0 && size.x > 0 && size.y > 0;
