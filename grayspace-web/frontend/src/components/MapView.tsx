/**
 * Main map component with Leaflet
 *
 * Draws the map layer (GET /api/v1/map): router positions,
 * great-circle link curves, ISP and link colors all come from the server, so this map and the
 * GHOSTS map draw the same thing. Features are drawn on multiple "world copies" so trans-Pacific
 * links are visible and the map scrolls seamlessly. Live link states (/ws) update by feature id.
 * An expanded site's network (SiteNetwork) is a Leaflet popup at its diamond, which follows the
 * map through pans and zooms and closes only when the site is collapsed.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { MapContainer, TileLayer, Marker, Polyline, Popup, Tooltip, useMap, useMapEvents } from 'react-leaflet';
import L from 'leaflet';
import { LatLngBounds } from 'leaflet';
import { useTopologyStore } from '../stores/topologyStore';
import { getLinkColor } from '../utils/colors';
import { formatBGPType } from '../utils/formatters';
import { featuresOfKind, isDoubleClick, LatLng, MarkerClick, nearestCopy, pointLatLng, routersOf, siteOverlayBox, toLatLngs, unwrapLine, WORLD_OFFSETS, readyToFit } from '../utils/mapLayer';
import { SiteNetwork } from './topology/SiteNetwork';
import { Link } from '../types';
import { Feature, FeatureCollection } from '../types/slices';

interface MapViewProps {
  onRouterSelect: (hostname: string) => void;
  onLinkSelect?: (link: Link) => void;
  onMapClick?: () => void;
  centerOn?: { lat: number; lng: number } | null;
  /** Several places to show at once (an enclave's markers): the map fits to them */
  fitTo?: LatLng[] | null;
  selectedRouterHostname?: string | null;
  /** A site's or an internet host's marker was clicked: its instance */
  onEnclaveSelect?: (instance: string) => void;
  /** The selected instance: all its markers and attachment lines are highlighted */
  selectedEnclave?: string | null;
  onOpenConsole?: (hostname: string) => void;
  /** The sites (feature ids, instance/site) whose network is open at their diamond */
  expandedSites?: string[];
  /** A site's diamond was double-clicked, or its open network's collapse control used: open it, or close it */
  onToggleSite?: (site: string) => void;
  /** Whether the map is on screen. The workspace keeps it mounted but hidden on other tabs. */
  visible?: boolean;
  /** A layer to draw instead of the deployment's (a base version's preview): no live state, nothing attached */
  layer?: FeatureCollection;
}

const NONE = new Set<string>();
const NO_STATES = new Map();

// Fit the map to the routers once they are known and the map is on screen. A map that starts
// hidden (display: none) has no size, so Leaflet is told its size when it shows, and the first
// fit waits for it: fitting a 0x0 map zooms to the street and centers off the routers.
// centering: the map opened to show one place (a site from Enclaves, a router or an enclave from
// its dropdown), which the fit would undo.
const MapBoundsSetter: React.FC<{ routers: Feature[]; visible: boolean; centering: boolean }> = ({ routers, visible, centering }) => {
  const map = useMap();
  const fitted = useRef(false);

  useEffect(() => {
    if (!visible) return;
    map.invalidateSize();
    if (centering) {
      fitted.current = true;
      return;
    }
    if (readyToFit(visible, map.getSize(), routers.length, fitted.current)) {
      fitted.current = true;
      map.fitBounds(new LatLngBounds(routers.map((r) => pointLatLng(r))), { padding: [50, 50] });
    }
  }, [routers, map, visible, centering]);

  return null;
};

// Component to center map on a specific location, or fit it to several
const MapCenterer: React.FC<{ centerOn: { lat: number; lng: number } | null; fitTo: LatLng[] | null }> = ({ centerOn, fitTo }) => {
  const map = useMap();

  useEffect(() => {
    if (centerOn) {
      // The map may have only just been shown
      map.invalidateSize();
      map.setView([centerOn.lat, centerOn.lng], 8, { animate: true });
    }
  }, [centerOn, map]);

  useEffect(() => {
    if (fitTo?.length) {
      map.invalidateSize();
      // No closer than one place is shown at
      map.fitBounds(new LatLngBounds(fitTo), { padding: [80, 80], maxZoom: 8, animate: true });
    }
  }, [fitTo, map]);

  return null;
};

// A site's network in a panel anchored at its diamond. A popup rather than an element of our own:
// Leaflet moves it with the map (through zoom animations too) and keeps clicks, double-clicks and
// the wheel inside it from reaching the map. Nothing closes it but its collapse control (no
// autoClose, closeOnClick, Escape or close button), and it never pans the map after opening
// (autoPan would pull the map back whenever it updates); opening brings the diamond far enough
// into view once. Memoized, so the map's re-renders (a hovered link) don't make Leaflet lay it out again.
const SiteOverlay: React.FC<{ id: string; instance: string; site: string; lat: number; lng: number; onToggle: (site: string) => void }> = React.memo(({ id, instance, site, lat, lng, onToggle }) => {
  const map = useMap();
  const popup = useRef<L.Popup>(null);
  const box = useMemo(() => {
    const size = map.getSize();
    return siteOverlayBox(size.x, size.y);
  }, [map]);
  // On the world copy of the diamond that is in view, also after the map jumps to another copy
  const [copy, setCopy] = useState(() => nearestCopy(lng, map.getCenter().lng));
  useMapEvents({ moveend: () => setCopy(nearestCopy(lng, map.getCenter().lng)) });
  const position = useMemo<LatLng>(() => [lat, copy], [lat, copy]);
  useEffect(() => {
    map.panInside([lat, nearestCopy(lng, map.getCenter().lng)], { paddingTopLeft: [box.padSide, box.padTop], paddingBottomRight: [box.padSide, 30] });
  }, [map, lat, lng, box]);
  return (
    <Popup ref={popup} position={position} className="gs-site-popup" offset={[0, -4]} minWidth={box.width} maxWidth={box.width}
      autoClose={false} closeOnClick={false} closeOnEscapeKey={false} closeButton={false} autoPan={false}>
      {/* The one last touched is on top of the others. A click ends here: Leaflet keeps a popup's clicks from the
          map by looking up from what was clicked, and the collapse control is gone from the popup by then */}
      <div onMouseDown={() => popup.current?.bringToFront()} onClick={(e) => e.nativeEvent.stopPropagation()}>
        <SiteNetwork instanceId={instance} site={site} maxHeight={box.height} onCollapse={() => onToggle(id)} />
      </div>
    </Popup>
  );
});

// A double click on a site's diamond opens its network, or closes it. Its second click is taken
// here, before anything else sees it, wherever it lands: the first one's selection opens the pane,
// which moves the map under the pointer or covers the diamond. So is the browser's dblclick after
// it, which would zoom the map, and its mousedown is kept from selecting the text it lands on.
const SiteDoubleClick: React.FC<{ first: React.MutableRefObject<MarkerClick | null>; onToggle: (site: string) => void }> = ({ first, onToggle }) => {
  useEffect(() => {
    let taken = 0;
    const mousedown = (e: MouseEvent) => {
      if (isDoubleClick(first.current, Date.now(), e.clientX, e.clientY)) e.preventDefault();
    };
    const click = (e: MouseEvent) => {
      const began = first.current;
      if (!began || !isDoubleClick(began, Date.now(), e.clientX, e.clientY)) return;
      first.current = null;
      taken = Date.now();
      e.stopPropagation();
      onToggle(began.id);
    };
    const dblclick = (e: MouseEvent) => {
      if (Date.now() - taken < 500) e.stopPropagation();
    };
    document.addEventListener('mousedown', mousedown, true);
    document.addEventListener('click', click, true);
    document.addEventListener('dblclick', dblclick, true);
    return () => {
      document.removeEventListener('mousedown', mousedown, true);
      document.removeEventListener('click', click, true);
      document.removeEventListener('dblclick', dblclick, true);
    };
  }, [first, onToggle]);
  return null;
};

// One icon per look, so a marker keeps its element while nothing about it changes: a new icon
// makes Leaflet replace the element, and one replaced under the pointer never gets its mouseout.
// Hover is CSS (.router-div-icon:hover, .enclave-div-icon:hover) for the same reason.
const enclaveIcons = new Map<string, L.DivIcon>();
const enclaveIcon = (shape: 'site' | 'internet-host', color: string, routed: boolean, selected: boolean): L.DivIcon => {
  const key = `${shape}|${color}|${routed}|${selected}`;
  let icon = enclaveIcons.get(key);
  if (!icon) {
    icon = L.divIcon({
      className: `enclave-div-icon enclave-${shape}${selected ? ' selected' : ''}`,
      html: `<div class="enclave-icon-${shape}${routed ? ' routed' : ''}" style="background-color: ${color};"></div>`,
      iconSize: [22, 22],
      iconAnchor: [11, 11],
      tooltipAnchor: [0, -10],
    });
    enclaveIcons.set(key, icon);
  }
  return icon;
};

const routerIcons = new Map<string, L.DivIcon>();
const routerIcon = (color: string, selected: boolean, notRunning: boolean, attached: number): L.DivIcon => {
  const key = `${color}|${selected}|${notRunning}|${attached}`;
  let icon = routerIcons.get(key);
  if (!icon) {
    const className = ['router-div-icon', selected && 'selected', notRunning && 'not-running'].filter(Boolean).join(' ');
    icon = L.divIcon({
      className,
      html: `
        <div class="router-icon-inner">
          <div class="router-icon-dot" style="
            width: ${selected ? 28 : 24}px;
            height: ${selected ? 28 : 24}px;
            background-color: ${color};
            border: ${selected ? 4 : 2}px solid ${selected ? '#000000' : 'white'};
            opacity: ${selected ? 1 : 0.9};
          "></div>
          ${attached > 0 ? `<span class="router-attached-badge">${attached}</span>` : ''}
        </div>
      `,
      iconSize: [40, 40],
      iconAnchor: [20, 20],
      popupAnchor: [0, -14],
      tooltipAnchor: [0, -14],
    });
    routerIcons.set(key, icon);
  }
  return icon;
};

// Component to handle clicks on empty map space
const MapClickHandler: React.FC<{
  onMapClick?: () => void;
  clickedFeatureRef: React.MutableRefObject<boolean>;
  selectedMarkerRef: React.MutableRefObject<L.Marker | null>;
  selectedMarkerHostnameRef: React.MutableRefObject<string | null>;
}> = ({ onMapClick, clickedFeatureRef, selectedMarkerRef, selectedMarkerHostnameRef }) => {
  useMapEvents({
    click: () => {
      if (clickedFeatureRef.current) {
        clickedFeatureRef.current = false;
        return;
      }
      // Close any pinned popup immediately so it doesn't require a second click
      if (selectedMarkerRef.current) {
        selectedMarkerRef.current.closePopup();
        selectedMarkerRef.current.setZIndexOffset(0);
        selectedMarkerRef.current = null;
        selectedMarkerHostnameRef.current = null;
      }
      onMapClick?.();
    },
  });
  return null;
};

export const MapView: React.FC<MapViewProps> = ({ onRouterSelect, onLinkSelect, onMapClick, centerOn, fitTo, selectedRouterHostname, onEnclaveSelect, selectedEnclave, onOpenConsole, expandedSites, onToggleSite, visible = true, layer }) => {
  const store = useTopologyStore();
  const mapLayer = layer ?? store.mapLayer;
  const linkStates = layer ? NO_STATES : store.linkStates;
  const hiddenISPs = layer ? NONE : store.hiddenISPs;
  const getRouterAttachedItems = layer ? () => [] : store.getRouterAttachedItems;
  const getRouterByHostname = layer ? () => undefined : store.getRouterByHostname;
  const getLinkById = layer ? () => undefined : store.getLinkById;
  const [hoveredLink, setHoveredLink] = useState<string | null>(null);
  const selectedMarkerRef = useRef<L.Marker | null>(null);
  const selectedMarkerHostnameRef = useRef<string | null>(null);
  const clickedFeatureRef = useRef(false);
  const lastSiteClick = useRef<MarkerClick | null>(null);

  const routerFeatures = featuresOfKind(mapLayer, 'router');
  const linkFeatures = featuresOfKind(mapLayer, 'link');
  const ispOf = new Map(routerFeatures.map((r) => [r.id, r.properties.isp ?? '']));

  // Close pinned popup when panel closes or selection changes
  useEffect(() => {
    if (!selectedRouterHostname && selectedMarkerRef.current) {
      selectedMarkerRef.current.closePopup();
      selectedMarkerRef.current = null;
      selectedMarkerHostnameRef.current = null;
    } else if (
      selectedMarkerHostnameRef.current &&
      selectedMarkerHostnameRef.current !== selectedRouterHostname
    ) {
      if (selectedMarkerRef.current) {
        selectedMarkerRef.current.closePopup();
        selectedMarkerRef.current = null;
        selectedMarkerHostnameRef.current = null;
      }
    }
  }, [selectedRouterHostname]);

  // The live state from /ws wins over the state the layer was fetched with.
  const linkState = (feature: Feature): string => linkStates.get(feature.id)?.state || feature.properties.state || 'unknown';
  const linkColor = (feature: Feature): string =>
    linkStates.has(feature.id) ? getLinkColor(linkState(feature), feature.properties.type) : feature.properties.color || getLinkColor(linkState(feature), feature.properties.type);

  // The topology link for the traffic panel, or one built from the feature when there is none.
  const linkOf = (feature: Feature): Link =>
    getLinkById(feature.id) ?? {
      id: feature.id,
      source_hostname: feature.properties.source ?? '',
      target_hostname: feature.properties.target ?? '',
      type: (feature.properties.type ?? 'INTERNAL_LINK') as Link['type'],
      subnet: '',
      source_ip: '',
      target_ip: '',
    };

  const enclaveVisible = (feature: Feature) => !routersOf(feature).every((r) => hiddenISPs.has(ispOf.get(r) ?? ''));

  return (
    <MapContainer
      center={[20, 0]}
      zoom={2}
      style={{ height: '100%', width: '100%' }}
      minZoom={2}
      maxZoom={18}
      worldCopyJump={true}
    >
      <TileLayer
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
      />

      <MapBoundsSetter routers={routerFeatures} visible={visible} centering={Boolean(centerOn || fitTo)} />
      <MapCenterer centerOn={centerOn || null} fitTo={fitTo || null} />
      <MapClickHandler
        onMapClick={onMapClick}
        clickedFeatureRef={clickedFeatureRef}
        selectedMarkerRef={selectedMarkerRef}
        selectedMarkerHostnameRef={selectedMarkerHostnameRef}
      />

      {/* Draw links on all world copies */}
      {linkFeatures.flatMap((feature) => {
        const { source, target, type } = feature.properties;
        // Hide link if either endpoint's ISP is hidden
        if (hiddenISPs.has(ispOf.get(source ?? '') ?? '') || hiddenISPs.has(ispOf.get(target ?? '') ?? '')) {
          return [];
        }

        const link = linkOf(feature);
        const state = linkState(feature);
        const color = linkColor(feature);
        const isHovered = hoveredLink === feature.id;
        const line = unwrapLine(feature.geometry);

        return WORLD_OFFSETS.flatMap((offset) => {
          const positions = toLatLngs(line, offset);
          return [
            // Invisible wide polyline for easier clicking
            <Polyline
              key={`${feature.id}-${offset}-hitarea`}
              positions={positions}
              color="transparent"
              weight={20}
              opacity={0}
              eventHandlers={{
                click: () => { clickedFeatureRef.current = true; onLinkSelect?.(link); },
                mouseover: () => setHoveredLink(feature.id),
                mouseout: () => setHoveredLink(null),
              }}
            >
              <Tooltip sticky>
                <div style={{ minWidth: '160px' }}>
                  <strong>{source} ↔ {target}</strong>
                  <br />
                  Type: {formatBGPType(type ?? 'INTERNAL_LINK')}
                  {link.subnet && (<><br />Subnet: {link.subnet}</>)}
                </div>
              </Tooltip>
            </Polyline>,
            // Dark outline (only visible on hover)
            ...(isHovered ? [
              <Polyline
                key={`${feature.id}-${offset}-outline`}
                positions={positions}
                color="#2c3e50"
                weight={7}
                opacity={1}
                interactive={false}
              />
            ] : []),
            // Visible polyline
            <Polyline
              key={`${feature.id}-${offset}`}
              positions={positions}
              color={isHovered ? '#ffffff' : color}
              weight={isHovered ? 4 : 3}
              opacity={isHovered ? 1 : 0.7}
              interactive={false}
            >
              <Popup>
                <div style={{ minWidth: '200px' }}>
                  <strong>{source} ↔ {target}</strong>
                  <br />
                  Type: {formatBGPType(type ?? 'INTERNAL_LINK')}
                  {link.subnet && (<><br />Subnet: {link.subnet}</>)}
                  <br />
                  State: <span style={{ color }}>{state.toUpperCase()}</span>
                  {link.ospf_area && (
                    <>
                      <br />
                      OSPF Area: {link.ospf_area}
                    </>
                  )}
                </div>
              </Popup>
            </Polyline>
          ];
        });
      })}

      {/* Enclave attachments: dashed lines from sites and internet hosts to their routers */}
      {featuresOfKind(mapLayer, 'attachment').filter(enclaveVisible).flatMap((feature) => {
        const line = unwrapLine(feature.geometry);
        const selected = Boolean(selectedEnclave) && feature.properties.instance === selectedEnclave;
        return WORLD_OFFSETS.map((offset) => (
          <Polyline
            key={`${feature.id}-${offset}`}
            positions={toLatLngs(line, offset)}
            color="#ff00aa"
            weight={selected ? 4 : 2}
            opacity={selected ? 1 : 0.8}
            dashArray="4 4"
            interactive={false}
          />
        ));
      })}

      {/* Enclave sites and internet hosts */}
      {[...featuresOfKind(mapLayer, 'site'), ...featuresOfKind(mapLayer, 'internet-host')].filter(enclaveVisible).flatMap((feature) => {
        const p = feature.properties;
        const isSite = p.kind === 'site';
        const selected = Boolean(selectedEnclave) && p.instance === selectedEnclave;
        const icon = enclaveIcon(isSite ? 'site' : 'internet-host', p.color || '#ff00aa', Boolean(p.routed), selected);
        return WORLD_OFFSETS.map((offset) => (
          <Marker
            key={`${feature.id}-${offset}`}
            position={pointLatLng(feature, offset)}
            icon={icon}
            zIndexOffset={selected ? 1000 : 0}
            eventHandlers={{
              // Selects its instance (the enclave pane has the rest); the map's own click would clear the selection.
              // A site's click may be the first of a double click (SiteDoubleClick)
              click: (e) => {
                if (!p.instance || !onEnclaveSelect) return;
                clickedFeatureRef.current = true;
                onEnclaveSelect(p.instance);
                lastSiteClick.current = isSite ? { id: feature.id, at: Date.now(), x: e.originalEvent.clientX, y: e.originalEvent.clientY } : null;
              },
            }}
          >
            <Tooltip direction="top" opacity={1}>
              <strong>{p.instance}/{p.name}</strong>
              <br />
              {isSite ? (p.routed ? 'Routed site' : 'NAT site') : 'Internet host'} · {String(p.state ?? '')}
            </Tooltip>
          </Marker>
        ));
      })}

      {/* The networks of the expanded sites still on the map */}
      {onToggleSite && <SiteDoubleClick first={lastSiteClick} onToggle={onToggleSite} />}
      {onToggleSite && featuresOfKind(mapLayer, 'site').filter((f) => expandedSites?.includes(f.id) && f.properties.instance && f.properties.name && enclaveVisible(f)).map((f) => {
        const [lat, lng] = pointLatLng(f);
        return <SiteOverlay key={f.id} id={f.id} instance={f.properties.instance as string} site={f.properties.name as string} lat={lat} lng={lng} onToggle={onToggleSite} />;
      })}

      {/* Draw router markers on all world copies */}
      {routerFeatures.flatMap((feature) => {
        const hostname = feature.id;
        const p = feature.properties;
        // Hide router if its ISP is hidden
        if (hiddenISPs.has(p.isp ?? '')) {
          return [];
        }

        const router = getRouterByHostname(hostname);
        const color = p.color || '#95a5a6';
        const isSelected = selectedRouterHostname === hostname;
        const attachedItems = getRouterAttachedItems(hostname);
        const hasAttached = attachedItems.length > 0;
        const icon = routerIcon(color, isSelected, Boolean(p.status && p.status !== 'running' && p.status !== 'unknown'), attachedItems.length);

        const summary = (
          <div style={{ minWidth: '200px' }}>
            <strong style={{ fontSize: '1.1em' }}>{hostname}</strong>
            <br />
            ISP: {p.isp} (AS{p.asn})
            <br />
            Location: {p.location}
            {p.status && p.status !== 'running' && (<><br />Status: {p.status}</>)}
            {router && (
              <>
                <br />
                Loopback: {router.loopback_ip}
                {router.roles.length > 0 && (
                  <>
                    <br />
                    Roles: {router.roles.join(', ')}
                  </>
                )}
              </>
            )}
            {hasAttached && (
              <>
                <br />
                <strong style={{ fontSize: '0.9em', marginTop: '4px', display: 'inline-block' }}>Connected:</strong>
                {attachedItems.slice(0, 3).map((item) => (
                  <div key={item.hostname} style={{ fontSize: '0.85em', color: 'var(--gs-muted)', paddingLeft: '4px' }}>
                    {item.hostname} ({item.ip_address})
                  </div>
                ))}
                {attachedItems.length > 3 && (
                  <div style={{ fontSize: '0.85em', color: 'var(--gs-muted)', paddingLeft: '4px' }}>
                    + {attachedItems.length - 3} more
                  </div>
                )}
              </>
            )}
          </div>
        );

        return WORLD_OFFSETS.map((offset) => (
          <Marker
            key={`${hostname}-${offset}`}
            position={pointLatLng(feature, offset)}
            icon={icon}
            eventHandlers={{
              click: (e) => {
                clickedFeatureRef.current = true;
                // Reset previous selected marker's z-index
                if (selectedMarkerRef.current && selectedMarkerHostnameRef.current !== hostname) {
                  selectedMarkerRef.current.setZIndexOffset(0);
                  selectedMarkerRef.current.closePopup();
                }
                // Store new marker ref and bring to front
                selectedMarkerRef.current = e.target as L.Marker;
                selectedMarkerHostnameRef.current = hostname;
                (e.target as L.Marker).setZIndexOffset(1000);
                e.target.openPopup();
                onRouterSelect(hostname);
              },
              mouseover: (e) => {
                // Bring marker to front so co-located nodes don't overlap
                (e.target as L.Marker).setZIndexOffset(1000);
                // A router selected from the dropdown pins its summary when the pointer finds it
                if (isSelected && !selectedMarkerRef.current) {
                  selectedMarkerRef.current = e.target as L.Marker;
                  selectedMarkerHostnameRef.current = hostname;
                  e.target.openPopup();
                }
              },
              mouseout: (e) => {
                if (!isSelected) (e.target as L.Marker).setZIndexOffset(0);
              },
            }}
          >
            {/* Hovering shows the summary as a tooltip, which closes itself; a click pins it as a popup */}
            {!isSelected && <Tooltip direction="top" opacity={1}>{summary}</Tooltip>}
            <Popup closeButton={false} autoClose={false} closeOnClick={false}>{summary}</Popup>
          </Marker>
        ));
      })}
    </MapContainer>
  );
};
