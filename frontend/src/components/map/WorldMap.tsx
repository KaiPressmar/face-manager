import { findNearbyPlace, loadJourneyPlaces } from "./journeyPlaces";
import { Icon } from "../shared/Icon";
import React, {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { loadPrintRelief, type PrintRasterTile } from "./MapPrintRaster";
import type { MapPoint } from "../../utils/api";
import borders from "./world-borders.json";
import countries from "./world-countries.json";
import land from "./world-land.json";
import overviewWater from "./world-water-overview.json";
import satelliteSource from "./world-satellite.json";
import { streetAttribution, type StreetDetailLevel, type StreetDetailStatus } from "./streetTiles";
import type { MapRasterDetailStatus } from "./MapRasterDetail";
import rasterSources from "./raster-detail-sources.json";

export { satelliteSource };

export interface MapBounds {
  west: number;
  east: number;
  south: number;
  north: number;
}

export interface MapView {
  longitude: number;
  latitude: number;
  zoom: number;
}

export interface MapGrid {
  columns: number;
  rows: number;
}

export type MapStyle = "standard" | "landscape" | "satellite";

interface GeographicPosition {
  longitude: number;
  latitude: number;
}

export interface JourneyStop extends GeographicPosition {
  id: string;
  number: number;
}

export interface JourneyConnection {
  from: GeographicPosition;
  to: GeographicPosition;
}

export const countryLabels = countries;

interface MapSize {
  width: number;
  height: number;
}

const WIDTH = 1000;
const HEIGHT = 500;
const MIN_SELECTION_PIXELS = 8;
const MIN_PAN_PIXELS = 6;
const MARKER_HIT_RADIUS = 22;
const MARKER_CELL_PADDING = MARKER_HIT_RADIUS + 1;
const MIN_CELL_SIZE = MARKER_CELL_PADDING * 2;
const MAX_GRID_SIZE = 32;
const DETAIL_ZOOM = 2.25;
const ONLINE_RASTER_ZOOM = 8;
const ONLINE_STREET_ZOOM = 32;
const MAX_ZOOM = 131072;
const JOURNEY_STOP_RADIUS = 14;
const JOURNEY_GROUP_DISTANCE = 37;
const projectX = (longitude: number) => ((longitude + 180) / 360) * WIDTH;
const projectY = (latitude: number) => ((90 - latitude) / 180) * HEIGHT;
const unprojectX = (x: number) => (x / WIDTH) * 360 - 180;
const unprojectY = (y: number) => 90 - (y / HEIGHT) * 180;
const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value));
const scaleDistance = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });

export function mapScale(bounds: MapBounds, width: number) {
  const latitude = (bounds.north + bounds.south) / 2;
  const metersPerPixel =
    (40075017 * ((bounds.east - bounds.west) / 360) * Math.cos((latitude * Math.PI) / 180)) / width;
  const target = metersPerPixel * 82;
  const unit = 10 ** Math.floor(Math.log10(target));
  const meters = (target >= 5 * unit ? 5 : target >= 2 * unit ? 2 : 1) * unit;
  return { meters, pixels: meters / metersPerPixel };
}

export function streetDetailLevel(metersPerPixel: number): StreetDetailLevel {
  if (metersPerPixel <= 8) return "street";
  if (metersPerPixel <= 32) return "district";
  return "city";
}

export function boundsForView(view: MapView): MapBounds {
  const width = WIDTH / view.zoom;
  const height = HEIGHT / view.zoom;
  const x = clamp(projectX(view.longitude), width / 2, WIDTH - width / 2);
  const y = clamp(projectY(view.latitude), height / 2, HEIGHT - height / 2);
  return {
    west: unprojectX(x - width / 2),
    east: unprojectX(x + width / 2),
    north: unprojectY(y - height / 2),
    south: unprojectY(y + height / 2),
  };
}

export function normalizedView(view: MapView): MapView {
  const zoom = clamp(view.zoom, 1, MAX_ZOOM);
  const width = WIDTH / zoom;
  const height = HEIGHT / zoom;
  return {
    zoom,
    longitude: unprojectX(clamp(projectX(view.longitude), width / 2, WIDTH - width / 2)),
    latitude: unprojectY(clamp(projectY(view.latitude), height / 2, HEIGHT - height / 2)),
  };
}

interface Point {
  x: number;
  y: number;
}

interface LabelCandidate extends GeographicPosition {
  id: string;
  name: string;
  kind: "country" | "city" | "nearby";
  minZoom: number;
  priority: number;
}

interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

function viewportPoint(position: GeographicPosition, bounds: MapBounds, size: MapSize): Point {
  return {
    x: ((position.longitude - bounds.west) / (bounds.east - bounds.west)) * size.width,
    y: ((bounds.north - position.latitude) / (bounds.north - bounds.south)) * size.height,
  };
}

export function groupJourneyStops(stops: readonly JourneyStop[], bounds: MapBounds, size: MapSize) {
  const groups: { stops: JourneyStop[]; pixel: Point }[] = [];
  const cells = new Map<string, typeof groups>();
  for (const stop of stops) {
    if (
      stop.longitude < bounds.west ||
      stop.longitude > bounds.east ||
      stop.latitude < bounds.south ||
      stop.latitude > bounds.north
    )
      continue;
    const pixel = viewportPoint(stop, bounds, size);
    const column = Math.floor(pixel.x / JOURNEY_GROUP_DISTANCE);
    const row = Math.floor(pixel.y / JOURNEY_GROUP_DISTANCE);
    let match: (typeof groups)[number] | undefined;
    for (let y = row - 1; y <= row + 1 && !match; y++) {
      for (let x = column - 1; x <= column + 1 && !match; x++) {
        match = cells
          .get(`${x}:${y}`)
          ?.find(
            (group) =>
              Math.hypot(group.pixel.x - pixel.x, group.pixel.y - pixel.y) < JOURNEY_GROUP_DISTANCE,
          );
      }
    }
    if (match) {
      match.stops.push(stop);
    } else {
      const group = { stops: [stop], pixel };
      groups.push(group);
      const key = `${column}:${row}`;
      const cell = cells.get(key);
      if (cell) cell.push(group);
      else cells.set(key, [group]);
    }
  }
  return groups;
}

// Test the two box axes and the segment normal. A bounding box alone would
// unnecessarily hide names along diagonal routes. Include room for arrowheads.
function routeCrossesLabel(from: Point, to: Point, box: Box) {
  const padding = 5;
  if (
    Math.max(from.x, to.x) < box.left - padding ||
    Math.min(from.x, to.x) > box.right + padding ||
    Math.max(from.y, to.y) < box.top - padding ||
    Math.min(from.y, to.y) > box.bottom + padding
  )
    return false;
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const cx = (box.left + box.right) / 2;
  const cy = (box.top + box.bottom) / 2;
  const radius =
    Math.abs(dy) * ((box.right - box.left) / 2 + padding) +
    Math.abs(dx) * ((box.bottom - box.top) / 2 + padding);
  return Math.abs((cx - from.x) * dy - (cy - from.y) * dx) <= radius;
}

export function layoutMapLabels(
  candidates: readonly LabelCandidate[],
  zoom: number,
  bounds: MapBounds,
  size: MapSize,
  markers: readonly Point[],
  segments: readonly JourneyConnection[] = [],
) {
  const route = segments.map(({ from, to }) => ({
    from: viewportPoint(from, bounds, size),
    to: viewportPoint(to, bounds, size),
  }));
  const occupied: Box[] = markers.map(({ x, y }) => ({
    left: x - MARKER_HIT_RADIUS,
    right: x + MARKER_HIT_RADIUS,
    top: y - MARKER_HIT_RADIUS,
    bottom: y + MARKER_HIT_RADIUS,
  }));
  const labels = candidates
    .filter(
      (label) =>
        label.minZoom <= zoom &&
        label.longitude >= bounds.west &&
        label.longitude <= bounds.east &&
        label.latitude >= bounds.south &&
        label.latitude <= bounds.north,
    )
    .sort((left, right) => {
      if (left.kind !== right.kind) {
        const rank = { nearby: 0, country: 1, city: 2 };
        return rank[left.kind] - rank[right.kind];
      }
      return right.priority - left.priority;
    });

  const visible: Array<LabelCandidate & Point> = [];
  const fits = (box: Box) =>
    box.left >= 3 &&
    box.right <= size.width - 3 &&
    box.top >= 3 &&
    box.bottom <= size.height - 3 &&
    !occupied.some(
      (other) =>
        box.left < other.right &&
        box.right > other.left &&
        box.top < other.bottom &&
        box.bottom > other.top,
    ) &&
    !route.some(({ from, to }) => routeCrossesLabel(from, to, box));
  const localNames = new Set<string>();
  for (const label of labels) {
    const { x, y } = viewportPoint(label, bounds, size);
    // Place a nearby name next to its photo group, leaving the full hit area clear.
    if (localNames.has(label.name)) continue;
    if (label.kind === "nearby") {
      const half = label.name.length * 3.8 + 5;
      for (const [cx, cy] of [
        [x, y + 34],
        [x, y - 34],
        [x + 25 + half, y],
        [x - 25 - half, y],
      ]) {
        const box = { left: cx - half, right: cx + half, top: cy - 10, bottom: cy + 10 };
        if (!fits(box) || (box.bottom > size.height - 42 && box.left < 125)) continue;
        occupied.push(box);
        localNames.add(label.name);
        visible.push({ ...label, x: cx, y: cy });
        break;
      }
      continue;
    }
    const textWidth = label.name.length * (label.kind === "country" ? 7.4 : 6.5);
    const [left, right] =
      label.kind === "country"
        ? [x - textWidth / 2 - 4, x + textWidth / 2 + 4]
        : [x - 3, x + textWidth + 11];
    const box = { left, right, top: y - 9, bottom: y + 9 };
    if (!fits(box)) continue;
    occupied.push(box);
    visible.push({ ...label, x, y });
  }
  return visible;
}

export function journeyConnectionSegments({ from, to }: JourneyConnection): JourneyConnection[] {
  const difference = to.longitude - from.longitude;
  if (Math.abs(difference) <= 180) return [{ from, to }];
  const edge = difference < 0 ? 180 : -180;
  const destination = to.longitude + 2 * edge;
  if (destination === from.longitude)
    return [
      { from, to: { ...to, longitude: from.longitude } },
      { from: { ...from, longitude: to.longitude }, to },
    ];
  const fraction = (edge - from.longitude) / (destination - from.longitude);
  const latitude = from.latitude + fraction * (to.latitude - from.latitude);
  return [
    { from, to: { longitude: edge, latitude } },
    { from: { longitude: -edge, latitude }, to },
  ];
}

export function gridForSize({ width, height }: MapSize): MapGrid {
  return {
    columns: clamp(Math.floor(width / MIN_CELL_SIZE), 1, MAX_GRID_SIZE),
    rows: clamp(Math.floor(height / MIN_CELL_SIZE), 1, MAX_GRID_SIZE),
  };
}

export function markerPixelPosition(
  marker: Pick<MapPoint, "longitude" | "latitude" | "x" | "y">,
  bounds: MapBounds,
  size: MapSize,
  grid: MapGrid,
): Point {
  const cellWidth = size.width / grid.columns;
  const cellHeight = size.height / grid.rows;
  const withinCell = (value: number, origin: number, length: number) => {
    const padding = Math.min(MARKER_CELL_PADDING, length / 2);
    return clamp(value, origin + padding, origin + length - padding);
  };
  const { x, y } = viewportPoint(marker, bounds, size);
  // SQLite counts rows from the south, whereas the SVG starts at the top.
  const row = grid.rows - 1 - marker.y;
  return {
    x: withinCell(x, marker.x * cellWidth, cellWidth),
    y: withinCell(y, row * cellHeight, cellHeight),
  };
}

/** Convert two positions in the map canvas (fractions of its size) into geographic bounds. */
export function boundsForDrag(bounds: MapBounds, start: Point, end: Point): MapBounds {
  const longitude = (x: number) => bounds.west + clamp(x, 0, 1) * (bounds.east - bounds.west);
  const latitude = (y: number) => bounds.north - clamp(y, 0, 1) * (bounds.north - bounds.south);
  return {
    west: longitude(Math.min(start.x, end.x)),
    east: longitude(Math.max(start.x, end.x)),
    north: latitude(Math.min(start.y, end.y)),
    south: latitude(Math.max(start.y, end.y)),
  };
}

function projectBounds(bounds: MapBounds) {
  return {
    x: projectX(bounds.west),
    y: projectY(bounds.north),
    width: projectX(bounds.east) - projectX(bounds.west),
    height: projectY(bounds.south) - projectY(bounds.north),
  };
}

interface Gesture {
  pointerId: number;
  pointerType: string;
  captureTarget: Element;
  start: Point;
  current: Point;
  bounds: MapBounds;
  view: MapView;
  initialSelectionMode: boolean;
  selecting: boolean;
  dragging: boolean;
}

interface PinchContact {
  id: number;
  target: Element;
  position: Point;
}

interface PinchGesture {
  contacts: [PinchContact, PinchContact];
  midpoint: Point;
  distance: number;
  view: MapView;
  initialView: MapView;
  selecting: boolean;
}

function pointerPosition(event: React.PointerEvent<SVGSVGElement>) {
  const rect = event.currentTarget.getBoundingClientRect();
  return {
    position: {
      x: (event.clientX - rect.left) / rect.width,
      y: (event.clientY - rect.top) / rect.height,
    },
    rect,
  };
}

function pinchGeometry([first, second]: [PinchContact, PinchContact], rect: MapSize) {
  const a = first.position;
  const b = second.position;
  return {
    midpoint: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 },
    distance: Math.hypot((a.x - b.x) * rect.width, (a.y - b.y) * rect.height),
  };
}

function zoomBetweenPoints(view: MapView, factor: number, start: Point, end = start) {
  const zoom = clamp(view.zoom * factor, 1, MAX_ZOOM);
  return normalizedView({
    zoom,
    longitude: view.longitude + 360 * ((start.x - 0.5) / view.zoom - (end.x - 0.5) / zoom),
    latitude: view.latitude - 180 * ((start.y - 0.5) / view.zoom - (end.y - 0.5) / zoom),
  });
}

function releaseCapture(target: Element, id: number) {
  if (target.hasPointerCapture(id)) target.releasePointerCapture(id);
}

function viewAfterPan(gesture: Gesture, position: Point) {
  return normalizedView({
    ...gesture.view,
    longitude: gesture.view.longitude - (position.x - gesture.start.x) * (360 / gesture.view.zoom),
    latitude: gesture.view.latitude + (position.y - gesture.start.y) * (180 / gesture.view.zoom),
  });
}

interface Props {
  view: MapView;
  onViewChange: (view: MapView) => void;
  points: MapPoint[];
  grid: MapGrid | null;
  onGridChange: (grid: MapGrid) => void;
  selection: MapBounds | null;
  onSelectionChange: (bounds: MapBounds | null) => void;
  previewUrl?: (id: number) => string;
  onMarkerClick: (marker: MapPoint) => void;
  selectionMode: boolean;
  onCancelSelection: () => void;
  compactControls?: boolean;
  workspaceControls?: (zoom: React.ReactNode, pan: React.ReactNode) => React.ReactNode;
  onlineDetails?: boolean;
  onEnableOnlineDetails?: () => void;
  style?: MapStyle;
  showCountryNames?: boolean;
  journeyStops?: readonly JourneyStop[];
  journeyConnections?: readonly JourneyConnection[];
  activeJourneyStop?: string;
  onJourneyStopClick?: (id: string) => void;
  onJourneyGroupClick?: (ids: string[]) => void;
}

function projectLine(positions: number[][]) {
  return positions
    .map(
      ([longitude, latitude], index) =>
        `${index ? "L" : "M"}${projectX(longitude).toFixed(2)},${projectY(latitude).toFixed(2)}`,
    )
    .join(" ");
}

const landPaths = land.map((ring) => projectLine(ring) + "Z").join(" ");
const countryBorders = borders.international.map(projectLine).join(" ");
const otherBorders = borders.other.map(projectLine).join(" ");
const coordinates = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 4 });
const countryCandidates: LabelCandidate[] = countryLabels.map((label) => ({
  ...label,
  name: label.label,
  id: label.code,
  kind: "country",
}));
const noJourneyStops: readonly JourneyStop[] = [];
const noJourneyConnections: readonly JourneyConnection[] = [];
const MapRasterDetail = React.lazy(() => import("./MapRasterDetail"));
const MapStreetDetail = React.lazy(() => import("./MapStreetDetail"));
const loadDetailLand = () => import("./world-detail-land.json");
const loadDetailBorders = () => import("./world-detail-borders.json");
const loadDetailLakes = () => import("./world-detail-lakes.json");
const loadDetailRivers = () => import("./world-detail-rivers.json");
const loadDetailCities = () => import("./world-detail-cities.json");

const loadLocalNames = async () => ({ default: await loadJourneyPlaces() });

function useDetailedLayer<T>(enabled: boolean, load: () => Promise<{ default: T }>) {
  const [layer, setLayer] = useState<T | null>(null);
  useEffect(() => {
    if (!enabled || layer !== null) return;
    let cancelled = false;
    void load()
      .then(({ default: data }) => {
        if (!cancelled) setLayer(data);
      })
      .catch(() => {
        // Keep the bundled overview visible if a detail layer cannot load.
      });
    return () => {
      cancelled = true;
    };
  }, [enabled, layer, load]);
  return layer;
}

// Keep the count marker usable while a thumbnail loads or if the original is offline.
function MarkerPhoto({ src, label }: { src: string; label: string }) {
  const [loaded, setLoaded] = useState(false);
  const badgeWidth = Math.max(18, label.length * 7 + 8);
  return (
    <g
      className="gps-map__preview"
      aria-hidden="true"
      opacity={loaded ? 1 : 0}
      pointerEvents="none"
    >
      <rect x="-19" y="-19" width="38" height="38" rx="9" className="gps-map__frame" />
      <image
        href={src}
        x="-17"
        y="-17"
        width="34"
        height="34"
        preserveAspectRatio="xMidYMid slice"
        onLoad={() => setLoaded(true)}
      />
      <rect
        x={21 - badgeWidth}
        y="4"
        width={badgeWidth}
        height="17"
        rx="8.5"
        className="gps-map__badge"
      />
      <text
        x={21 - badgeWidth / 2}
        y="13"
        textAnchor="middle"
        dominantBaseline="central"
        fontSize="11"
      >
        {label}
      </text>
    </g>
  );
}

const WorldMap: React.FC<Props> = ({
  view,
  onViewChange,
  points,
  grid,
  onGridChange,
  selection,
  onSelectionChange,
  onMarkerClick,
  previewUrl,
  selectionMode,
  onCancelSelection,
  compactControls = false,
  workspaceControls,
  onlineDetails = false,
  onEnableOnlineDetails,
  style = "standard",
  showCountryNames = false,
  journeyStops = noJourneyStops,
  journeyConnections = noJourneyConnections,
  activeJourneyStop,
  onJourneyStopClick,
  onJourneyGroupClick,
}) => {
  const landClipId = `gps-map-land-${useId()}`;
  const landscape = style === "landscape";
  const satellite = style === "satellite";
  const [satelliteState, setSatelliteState] = useState<"loading" | "ready" | "failed">("loading");
  const satelliteVisible = satellite && satelliteState === "ready";
  const [rasterDetailStatus, setRasterDetailStatus] = useState<MapRasterDetailStatus>("offline");
  const [streetDetailStatus, setStreetDetailStatus] = useState<StreetDetailStatus>("loading");
  const [detailRetry, setDetailRetry] = useState(0);
  useEffect(() => {
    if (!satellite) setSatelliteState("loading");
  }, [satellite]);
  useEffect(() => {
    if (onlineDetails) return;
    setRasterDetailStatus("offline");
    setStreetDetailStatus("loading");
  }, [onlineDetails]);
  const detailed = view.zoom >= DETAIL_ZOOM;
  const requiresDetailedLand = landscape || (detailed && !satelliteVisible);
  const detailLand = useDetailedLayer(requiresDetailedLand, loadDetailLand);
  const detailBorders = useDetailedLayer(detailed, loadDetailBorders);
  const detailLakes = useDetailedLayer(!satelliteVisible && view.zoom >= 3, loadDetailLakes);
  const detailRivers = useDetailedLayer(!satelliteVisible && view.zoom >= 4, loadDetailRivers);
  const detailCities = useDetailedLayer(view.zoom >= 4, loadDetailCities);
  const cityCandidates = useMemo<LabelCandidate[]>(
    () =>
      detailCities?.map((label) => ({
        ...label,
        id: `city-${label.id}`,
        kind: "city",
      })) ?? [],
    [detailCities],
  );
  const svgRef = useRef<SVGSVGElement>(null);
  const wheelView = useRef(view);
  useLayoutEffect(() => {
    wheelView.current = view;
  }, [view]);
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const onWheel = (event: WheelEvent) => {
      if (
        !event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        !event.cancelable ||
        event.deltaY === 0
      )
        return;
      const rect = svg.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      event.preventDefault();
      const position = {
        x: (event.clientX - rect.left) / rect.width,
        y: (event.clientY - rect.top) / rect.height,
      };
      const factor = Math.exp(
        clamp(-event.deltaY * (event.deltaMode === 0 ? 0.004 : 0.05), -0.75, 0.75),
      );
      const next = zoomBetweenPoints(wheelView.current, factor, position);
      wheelView.current = next;
      onViewChange(next);
    };
    svg.addEventListener("wheel", onWheel, { passive: false });
    return () => svg.removeEventListener("wheel", onWheel);
  }, [onViewChange]);
  const focusedMarkerRef = useRef<Element | null>(null);
  const [tabbedMarker, setTabbedMarker] = useState<string>();
  const [viewportSize, setViewportSize] = useState({ width: WIDTH, height: HEIGHT });
  useLayoutEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const measure = (width: number, height: number) => {
      // Hidden tabs report zero; retain the last useful size until shown again.
      if (width <= 0 || height <= 0) return;
      setViewportSize((current) =>
        current.width === width && current.height === height ? current : { width, height },
      );
      onGridChange(gridForSize({ width, height }));
    };
    const size = svg.getBoundingClientRect();
    measure(size.width, size.height);
    const observer = new ResizeObserver(([entry]) =>
      measure(entry.contentRect.width, entry.contentRect.height),
    );
    observer.observe(svg);
    return () => observer.disconnect();
  }, [onGridChange]);
  const gestureRef = useRef<Gesture | null>(null);
  const pinchRef = useRef<PinchGesture | null>(null);
  const suppressMarkerClick = useRef(false);
  const [dragBounds, setDragBounds] = useState<MapBounds | null>(null);
  const [previewView, setPreviewView] = useState<MapView | null>(null);
  const pendingPreview = useRef<{ frame: number; view: MapView } | null>(null);
  const discardPreview = useCallback(() => {
    if (pendingPreview.current) cancelAnimationFrame(pendingPreview.current.frame);
    pendingPreview.current = null;
  }, []);
  const clearPreview = useCallback(() => {
    discardPreview();
    setPreviewView(null);
  }, [discardPreview]);
  useLayoutEffect(() => discardPreview, [discardPreview]);

  const previewOnNextFrame = (next: MapView) => {
    if (pendingPreview.current) {
      pendingPreview.current.view = next;
      return;
    }
    const frame = requestAnimationFrame(() => {
      const preview = pendingPreview.current;
      pendingPreview.current = null;
      if (preview) setPreviewView(preview.view);
    });
    pendingPreview.current = { frame, view: next };
  };
  const bounds = useMemo(() => boundsForView(view), [view]);
  const displayBounds = previewView ? boundsForView(previewView) : bounds;
  const markerViewBox = projectBounds(bounds);
  const vb = previewView ? projectBounds(displayBounds) : markerViewBox;
  // Marker geometry is in CSS pixels, independent of zoom and screen size.
  const scaleX = vb.width / viewportSize.width;
  const scaleY = vb.height / viewportSize.height;
  const markers = grid
    ? points.map((marker) => {
        const position = markerPixelPosition(marker, bounds, viewportSize, grid);
        return {
          marker,
          x: markerViewBox.x + (position.x / viewportSize.width) * markerViewBox.width,
          y: markerViewBox.y + (position.y / viewportSize.height) * markerViewBox.height,
        };
      })
    : [];
  const zoom = view.zoom;
  const showRasterDetail = onlineDetails && (landscape || satellite) && zoom >= ONLINE_RASTER_ZOOM;
  const showStreetDetail = onlineDetails && zoom >= ONLINE_STREET_ZOOM;
  const detailScale = zoom >= (landscape || satellite ? ONLINE_RASTER_ZOOM : ONLINE_STREET_ZOOM);
  const rasterCredit = style === "standard" ? undefined : rasterSources[style];
  const rasterReady =
    showRasterDetail && (rasterDetailStatus === "ready" || rasterDetailStatus === "partial");
  const detailLoading =
    (showStreetDetail && streetDetailStatus === "loading") ||
    (showRasterDetail && rasterDetailStatus === "loading");
  const detailUnavailable =
    (showStreetDetail &&
      (streetDetailStatus === "unavailable" || streetDetailStatus === "partial")) ||
    (showRasterDetail &&
      (rasterDetailStatus === "unavailable" || rasterDetailStatus === "partial"));
  const overviewPixels = (satellite ? 5400 : 4096) / (zoom * viewportSize.width);
  // Reuse the local atlas after a zoom settles. During gestures the overview stays available.
  const [terrain, setTerrain] = useState<{ bounds: MapBounds; tiles: PrintRasterTile[] }>();
  const regional = style === "standard" && !rasterReady && zoom >= 5 && zoom < 96;
  useEffect(() => {
    if (!regional) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      const result = await loadPrintRelief(bounds, viewportSize, controller.signal);
      if (!controller.signal.aborted)
        setTerrain(result.status === "ready" ? { bounds, tiles: result.tiles } : undefined);
    }, 220);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [regional, bounds, viewportSize]);
  const reliefOpacity = clamp(overviewPixels * 1.5, 0, 0.68);
  const satelliteOpacity = clamp(overviewPixels * 2, 0.28, 1);
  const scale = mapScale(displayBounds, viewportSize.width);
  const scaleLabel =
    scale.meters >= 1000
      ? `${scaleDistance.format(scale.meters / 1000)} km`
      : scale.meters < 1
        ? `${scaleDistance.format(scale.meters * 100)} cm`
        : `${scaleDistance.format(scale.meters)} m`;
  const coastPath = requiresDetailedLand && detailLand ? detailLand : landPaths;
  const rivers = [...overviewWater.rivers, ...(detailRivers ?? [])];
  const lakes = [...overviewWater.lakes, ...(detailLakes ?? [])];
  const stopGroups = useMemo(
    () => groupJourneyStops(journeyStops, bounds, viewportSize),
    [journeyStops, bounds, viewportSize],
  );
  const stopPositions = stopGroups.map(({ stops }) => ({
    stops,
    x: projectX(stops[0].longitude),
    y: projectY(stops[0].latitude),
  }));
  const locationMarkerKey = (marker: MapPoint) =>
    `location:${grid?.columns}:${grid?.rows}:${marker.x}:${marker.y}`;
  const markerKeys = markers.map(({ marker }) => locationMarkerKey(marker));
  for (const { stops } of stopPositions) {
    if (onJourneyStopClick || (stops.length > 1 && onJourneyGroupClick))
      markerKeys.push(`stop:${stops[0].id}`);
  }
  const tabStop = tabbedMarker && markerKeys.includes(tabbedMarker) ? tabbedMarker : markerKeys[0];
  const journeySegments = useMemo(
    () => journeyConnections.flatMap(journeyConnectionSegments),
    [journeyConnections],
  );
  const markerPositions = [...markers, ...stopPositions].map(({ x, y }) => ({
    x: (x - vb.x) / scaleX,
    y: (y - vb.y) / scaleY,
  }));
  const showNearby = zoom >= 5 && markerPositions.length > 0 && markerPositions.length <= 32;
  const localPlaces = useDetailedLayer(showNearby, loadLocalNames);
  const nearby: LabelCandidate[] = [];
  if (showNearby && localPlaces) {
    const locations = [
      ...markers.map(({ marker }) => marker),
      ...stopPositions.map(({ stops }) => stops[0]),
    ];
    locations.forEach((location, index) => {
      const place = findNearbyPlace(localPlaces, location.latitude, location.longitude);
      if (!place) return;
      const { x, y } = markerPositions[index];
      nearby.push({
        id: `nearby-${index}`,
        kind: "nearby",
        minZoom: 5,
        priority: 1,
        name: place.name,
        longitude: unprojectX(vb.x + x * scaleX),
        latitude: unprojectY(vb.y + y * scaleY),
      });
    });
  }
  const streetLevel = streetDetailLevel(scale.meters / scale.pixels);
  const labels =
    showCountryNames || zoom >= 4
      ? layoutMapLabels(
          [...nearby, ...(showCountryNames ? countryCandidates : []), ...cityCandidates],
          zoom,
          displayBounds,
          viewportSize,
          markerPositions,
          journeySegments,
        )
      : [];

  useLayoutEffect(() => {
    const marker = focusedMarkerRef.current;
    if (!marker || marker.isConnected) return;
    focusedMarkerRef.current = null;
    const svg = svgRef.current;
    if (
      svg?.getClientRects().length &&
      document.activeElement === document.body &&
      document.hasFocus()
    ) {
      svg.focus({ preventScroll: true });
    }
  }, [journeyStops, points, view, viewportSize]);

  useLayoutEffect(() => {
    const gesture = gestureRef.current;
    if (
      gesture &&
      (gesture.initialSelectionMode !== selectionMode ||
        gesture.view !== view ||
        !gesture.captureTarget.isConnected)
    ) {
      gestureRef.current = null;
      releaseCapture(gesture.captureTarget, gesture.pointerId);
      setDragBounds(null);
      clearPreview();
    }
    const pinch = pinchRef.current;
    if (
      pinch &&
      (pinch.selecting !== selectionMode ||
        pinch.initialView !== view ||
        pinch.contacts.some(({ target }) => !target.isConnected))
    ) {
      pinchRef.current = null;
      pinch.contacts.forEach(({ target, id }) => releaseCapture(target, id));
      clearPreview();
    }
  }, [selectionMode, view, points, journeyStops, clearPreview]);

  const handlePointerDown = (event: React.PointerEvent<SVGSVGElement>) => {
    if (event.button !== 0 || pinchRef.current) return;
    const { position, rect } = pointerPosition(event);
    const gesture = gestureRef.current;
    if (gesture) {
      if (gesture.pointerType !== "touch" || event.pointerType !== "touch") return;
      const contacts: PinchGesture["contacts"] = [
        { id: gesture.pointerId, target: gesture.captureTarget, position: gesture.current },
        { id: event.pointerId, target: event.currentTarget, position },
      ];
      pinchRef.current = {
        contacts,
        ...pinchGeometry(contacts, rect),
        initialView: view,
        selecting: selectionMode,
        view: gesture.dragging ? viewAfterPan(gesture, gesture.current) : view,
      };
      gestureRef.current = null;
      suppressMarkerClick.current = true;
      event.currentTarget.setPointerCapture(event.pointerId);
      setDragBounds(null);
      return;
    }
    const target = event.target as Element;
    // Latch Shift at pointer-down, so releasing it before the mouse is safe.
    const selecting = selectionMode || (event.pointerType === "mouse" && event.shiftKey);
    if (selecting || !target.closest(".gps-map__marker")) {
      event.currentTarget.focus({ preventScroll: true });
      if (selecting && event.pointerType === "mouse") event.preventDefault();
    }
    // Keep marker taps on the element the pointer originally hit.
    const captureTarget =
      !selecting && target.closest(".gps-map__marker") ? target : event.currentTarget;
    suppressMarkerClick.current = selecting;
    gestureRef.current = {
      pointerId: event.pointerId,
      pointerType: event.pointerType,
      captureTarget,
      start: position,
      current: position,
      bounds,
      view,
      initialSelectionMode: selectionMode,
      selecting,
      dragging: false,
    };
    captureTarget.setPointerCapture(event.pointerId);
    if (selecting) setDragBounds(boundsForDrag(bounds, position, position));
  };

  const pinchView = (
    pinch: PinchGesture,
    contact: PinchContact,
    event: React.PointerEvent<SVGSVGElement>,
  ) => {
    const { position, rect } = pointerPosition(event);
    contact.position = position;
    const { midpoint, distance } = pinchGeometry(pinch.contacts, rect);
    return zoomBetweenPoints(
      pinch.view,
      distance / Math.max(1, pinch.distance),
      pinch.midpoint,
      midpoint,
    );
  };

  const handlePointerMove = (event: React.PointerEvent<SVGSVGElement>) => {
    const pinch = pinchRef.current;
    if (pinch) {
      const contact = pinch.contacts.find(({ id }) => id === event.pointerId);
      if (contact) previewOnNextFrame(pinchView(pinch, contact, event));
      return;
    }
    const gesture = gestureRef.current;
    if (gesture?.pointerId !== event.pointerId) return;
    const { position, rect } = pointerPosition(event);
    gesture.current = position;
    if (gesture.selecting) {
      setDragBounds(boundsForDrag(gesture.bounds, gesture.start, position));
      return;
    }
    const distance = Math.hypot(
      (position.x - gesture.start.x) * rect.width,
      (position.y - gesture.start.y) * rect.height,
    );
    if (!gesture.dragging && distance < MIN_PAN_PIXELS) return;
    gesture.dragging = true;
    suppressMarkerClick.current = true;
    previewOnNextFrame(viewAfterPan(gesture, position));
  };

  const finishGesture = (pointerId: number) => {
    const gesture = gestureRef.current;
    if (gesture?.pointerId !== pointerId) return;
    gestureRef.current = null;
    releaseCapture(gesture.captureTarget, pointerId);
    setDragBounds(null);
    clearPreview();
    return gesture;
  };

  const finishPinch = (event: React.PointerEvent<SVGSVGElement>, commit: boolean) => {
    const pinch = pinchRef.current;
    const contact = pinch?.contacts.find(({ id }) => id === event.pointerId);
    if (!pinch || !contact) return false;
    pinchRef.current = null;
    pinch.contacts.forEach(({ target, id }) => releaseCapture(target, id));
    clearPreview();
    if (commit) onViewChange(pinchView(pinch, contact, event));
    return true;
  };

  const handlePointerUp = (event: React.PointerEvent<SVGSVGElement>) => {
    if (finishPinch(event, true)) return;
    const gesture = finishGesture(event.pointerId);
    if (!gesture || gesture.initialSelectionMode !== selectionMode) return;
    const { position, rect } = pointerPosition(event);
    if (!gesture.selecting) {
      if (gesture.dragging) onViewChange(viewAfterPan(gesture, position));
      return;
    }
    const width = Math.abs(clamp(position.x, 0, 1) - gesture.start.x) * rect.width;
    const height = Math.abs(clamp(position.y, 0, 1) - gesture.start.y) * rect.height;
    if (width < MIN_SELECTION_PIXELS || height < MIN_SELECTION_PIXELS) return;
    onSelectionChange(boundsForDrag(gesture.bounds, gesture.start, position));
  };

  const cancelGesture = (event: React.PointerEvent<SVGSVGElement>) => {
    if (!finishPinch(event, false)) finishGesture(event.pointerId);
  };

  const pan = (dx: number, dy: number) =>
    onViewChange(
      normalizedView({
        ...view,
        longitude: view.longitude + dx * (360 / view.zoom),
        latitude: view.latitude + dy * (180 / view.zoom),
      }),
    );

  const selectionRects = !selection
    ? []
    : selection.west > selection.east
      ? [projectBounds({ ...selection, east: 180 }), projectBounds({ ...selection, west: -180 })]
      : [projectBounds(selection)];
  const activeRect = dragBounds && projectBounds(dragBounds);
  const markerInteractions = (activate: () => void) => ({
    onPointerUp: (event: React.PointerEvent<SVGGElement>) => {
      const gesture = gestureRef.current;
      if (
        event.pointerType !== "touch" ||
        selectionMode ||
        gesture?.pointerId !== event.pointerId ||
        gesture.dragging ||
        !event.currentTarget.contains(gesture.captureTarget)
      )
        return;
      // A browser can skip its synthetic click after a touch pan.
      suppressMarkerClick.current = true;
      activate();
    },
    onClick: (event: React.MouseEvent<SVGGElement>) => {
      if (!selectionMode && (event.detail === 0 || !suppressMarkerClick.current)) activate();
    },
    onKeyDown: (event: React.KeyboardEvent<SVGGElement>) => {
      if (selectionMode) return;
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        if (!event.repeat) activate();
        return;
      }
      if (!["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp", "Home", "End"].includes(event.key))
        return;
      const markerButtons = [
        ...(svgRef.current?.querySelectorAll<SVGGElement>("[data-map-marker]") ?? []),
      ];
      const currentIndex = markerButtons.indexOf(event.currentTarget);
      let targetIndex = 0;
      if (event.key === "End") targetIndex = markerButtons.length - 1;
      else if (event.key === "ArrowLeft" || event.key === "ArrowUp")
        targetIndex = Math.max(0, currentIndex - 1);
      else if (event.key !== "Home")
        targetIndex = Math.min(markerButtons.length - 1, currentIndex + 1);
      event.preventDefault();
      markerButtons[targetIndex]?.focus({ preventScroll: true });
    },
  });
  const panControls = (
    <>
      <button
        type="button"
        aria-label="Nach Norden verschieben"
        title="Nach Norden"
        onClick={() => pan(0, 0.2)}
      >
        ↑
      </button>
      <button
        type="button"
        aria-label="Nach Westen verschieben"
        title="Nach Westen"
        onClick={() => pan(-0.2, 0)}
      >
        ←
      </button>
      <button
        type="button"
        aria-label="Nach Osten verschieben"
        title="Nach Osten"
        onClick={() => pan(0.2, 0)}
      >
        →
      </button>
      <button
        type="button"
        aria-label="Nach Süden verschieben"
        title="Nach Süden"
        onClick={() => pan(0, -0.2)}
      >
        ↓
      </button>
    </>
  );
  const zoomControls = (
    <>
      <button
        type="button"
        aria-label="Vergrößern"
        title="Vergrößern"
        disabled={view.zoom >= MAX_ZOOM}
        onClick={() => onViewChange(normalizedView({ ...view, zoom: view.zoom * 1.5 }))}
      >
        <Icon name="plus" size={18} />
      </button>
      <button
        type="button"
        aria-label="Verkleinern"
        title="Verkleinern"
        disabled={view.zoom <= 1}
        onClick={() => onViewChange(normalizedView({ ...view, zoom: view.zoom / 1.5 }))}
      >
        <Icon name="minus" size={18} />
      </button>
      <button
        type="button"
        aria-label="Weltkarte anzeigen"
        title="Weltkarte anzeigen"
        onClick={() => onViewChange({ longitude: 0, latitude: 0, zoom: 1 })}
      >
        <Icon name="globe" size={18} />
      </button>
    </>
  );
  const mapControls = workspaceControls ? (
    workspaceControls(zoomControls, panControls)
  ) : (
    <div className="gps-map__controls" role="group" aria-label="Kartensteuerung">
      {zoomControls}
      {compactControls ? (
        <details className="gps-map__pan-controls">
          <summary>Verschieben</summary>
          <div role="group" aria-label="Karte verschieben">
            {panControls}
          </div>
        </details>
      ) : (
        panControls
      )}
    </div>
  );

  return (
    <div className="gps-map__viewport">
      {!compactControls && !workspaceControls && mapControls}
      <div className="gps-map__canvas">
        <svg
          ref={svgRef}
          data-map-zoom
          className={`gps-map__svg${selectionMode || activeRect ? " gps-map__svg--select" : ""}${landscape ? " gps-map__svg--landscape" : ""}${satellite && (satelliteVisible || rasterReady) ? " gps-map__svg--satellite" : ""}`}
          viewBox={`${vb.x} ${vb.y} ${vb.width} ${vb.height}`}
          preserveAspectRatio="none"
          role="group"
          aria-label="Weltkarte mit Fotostandorten"
          tabIndex={0}
          aria-describedby="gps-map-keyboard-hint"
          aria-keyshortcuts="Shift+Enter Escape"
          onFocus={(event) => {
            const marker = (event.target as Element).closest("[data-map-marker]");
            focusedMarkerRef.current = marker;
            const key = marker?.getAttribute("data-map-marker");
            if (key) setTabbedMarker(key);
          }}
          onBlur={(event) => {
            if (event.relatedTarget) focusedMarkerRef.current = null;
          }}
          onKeyDown={(event) => {
            const gesture = gestureRef.current;
            const pinch = pinchRef.current;
            if (event.key === "Escape" && (selectionMode || gesture || pinch)) {
              event.preventDefault();
              suppressMarkerClick.current = true;
              if (gesture) finishGesture(gesture.pointerId);
              if (pinch) {
                pinchRef.current = null;
                pinch.contacts.forEach(({ target, id }) => releaseCapture(target, id));
                clearPreview();
              }
              if (selectionMode) onCancelSelection();
              return;
            }
            if (event.target !== event.currentTarget || gesture || pinch) return;
            if (
              (selectionMode || event.shiftKey) &&
              event.key === "Enter" &&
              !event.ctrlKey &&
              !event.metaKey &&
              !event.altKey
            ) {
              event.preventDefault();
              if (!event.repeat) onSelectionChange(bounds);
              return;
            }
            const directions: Record<string, [number, number]> = {
              ArrowUp: [0, 0.2],
              ArrowDown: [0, -0.2],
              ArrowLeft: [-0.2, 0],
              ArrowRight: [0.2, 0],
            };
            const direction = directions[event.key];
            if (direction) {
              event.preventDefault();
              pan(...direction);
            }
            if (!event.ctrlKey && !event.metaKey && (event.key === "+" || event.key === "-")) {
              event.preventDefault();
              onViewChange(
                normalizedView({ ...view, zoom: view.zoom * (event.key === "+" ? 1.5 : 1 / 1.5) }),
              );
            }
          }}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={cancelGesture}
          onDoubleClick={(event) => {
            if (
              event.shiftKey ||
              selectionMode ||
              (event.target as Element).closest(".gps-map__marker")
            )
              return;
            const rect = event.currentTarget.getBoundingClientRect();
            onViewChange(
              zoomBetweenPoints(view, 2, {
                x: (event.clientX - rect.left) / rect.width,
                y: (event.clientY - rect.top) / rect.height,
              }),
            );
          }}
          onLostPointerCapture={(event) => {
            if (
              event.target === gestureRef.current?.captureTarget ||
              pinchRef.current?.contacts.some(
                ({ target, id }) => target === event.target && id === event.pointerId,
              )
            )
              cancelGesture(event);
          }}
        >
          <desc id="gps-map-keyboard-hint">
            {selectionMode
              ? "Mit den Pfeiltasten verschieben, mit Plus und Minus zoomen. Enter übernimmt den sichtbaren Bereich, Escape beendet die Auswahl."
              : "Mit den Pfeiltasten verschieben. Mit Plus und Minus oder Strg und Mausrad zoomen. Mit Umschalt und Enter den Ausschnitt fixieren. Mit gedrückter Umschalttaste einen Bereich ziehen. Escape bricht die Bewegung ab. Mit Tab zu den Markierungen wechseln, dort mit den Pfeiltasten auswählen und mit Enter öffnen."}
          </desc>
          <rect width={WIDTH} height={HEIGHT} className="gps-map__sea" />
          {[0, 1, 2, 3, 4, 5].map((line) => (
            <line
              key={`lat-${line}`}
              x1={0}
              x2={WIDTH}
              y1={line * 100}
              y2={line * 100}
              className="gps-map__graticule"
            />
          ))}
          {[0, 1, 2, 3, 4, 5, 6].map((line) => (
            <line
              key={`lon-${line}`}
              y1={0}
              y2={HEIGHT}
              x1={line * (WIDTH / 6)}
              x2={line * (WIDTH / 6)}
              className="gps-map__graticule"
            />
          ))}
          <path d={coastPath} className="gps-map__land" fillRule="evenodd" />
          {!satellite && (
            <g aria-hidden="true" className={landscape ? "gps-map__relief" : "gps-map__terrain"}>
              <defs>
                <clipPath id={landClipId}>
                  <path d={coastPath} clipRule="evenodd" />
                </clipPath>
              </defs>
              {regional && terrain?.bounds === bounds ? (
                <g clipPath={`url(#${landClipId})`}>
                  {terrain.tiles.map(({ x, y, side, dataUrl }) => (
                    <image
                      key={`${x}:${y}`}
                      x={x}
                      y={y}
                      width={side}
                      height={side}
                      href={dataUrl}
                      preserveAspectRatio="none"
                      style={{ opacity: Math.min(0.44, overviewPixels * 2.3) }}
                    />
                  ))}
                </g>
              ) : (
                <image
                  href="./map/world-relief.webp"
                  width={WIDTH}
                  height={HEIGHT}
                  preserveAspectRatio="none"
                  clipPath={`url(#${landClipId})`}
                  style={{
                    opacity: landscape ? reliefOpacity : Math.min(0.36, overviewPixels * 0.58),
                  }}
                />
              )}
            </g>
          )}
          {satellite && satelliteState !== "failed" && (
            <image
              aria-hidden="true"
              className="gps-map__satellite"
              href={`./${satelliteSource.path}`}
              width={WIDTH}
              height={HEIGHT}
              preserveAspectRatio="none"
              visibility={satelliteVisible ? "inherit" : "hidden"}
              opacity={satelliteOpacity}
              onLoad={() => setSatelliteState("ready")}
              onError={() => setSatelliteState("failed")}
            />
          )}
          {!satelliteVisible && (
            <g aria-hidden="true" className="gps-map__water">
              {rivers
                .filter((layer) => layer.minZoom <= zoom)
                .map((layer) => (
                  <path key={layer.minZoom} d={layer.path} className="gps-map__river" />
                ))}
              {lakes
                .filter((layer) => layer.minZoom <= zoom)
                .map((layer) => (
                  <path
                    key={layer.minZoom}
                    d={layer.path}
                    className="gps-map__lake"
                    fillRule="evenodd"
                  />
                ))}
            </g>
          )}
          <g aria-hidden="true" className="gps-map__borders">
            <path
              d={detailed && detailBorders ? detailBorders.international : countryBorders}
              className="gps-map__border"
            />
            <path
              d={detailed && detailBorders ? detailBorders.other : otherBorders}
              className="gps-map__border gps-map__border--other"
            />
          </g>
          {(showRasterDetail || showStreetDetail) && (
            <React.Suspense fallback={null}>
              {showRasterDetail && (
                <MapRasterDetail
                  style={style}
                  bounds={bounds}
                  size={viewportSize}
                  retry={detailRetry}
                  onStatusChange={setRasterDetailStatus}
                />
              )}
              {showStreetDetail && (
                <MapStreetDetail
                  bounds={bounds}
                  displayBounds={displayBounds}
                  size={viewportSize}
                  style={style}
                  level={streetLevel}
                  overviewLabels={labels}
                  markerPositions={markerPositions}
                  lightBasemap={landscape && rasterReady}
                  retry={detailRetry}
                  onStatus={setStreetDetailStatus}
                />
              )}
            </React.Suspense>
          )}
          <g aria-hidden="true" className="gps-map__labels">
            {labels.map(({ id, name, kind, x, y }) => (
              <g
                key={id}
                className={`gps-map__place-label gps-map__place-label--${kind}`}
                transform={`translate(${vb.x + x * scaleX} ${vb.y + y * scaleY}) scale(${scaleX} ${scaleY})`}
              >
                {kind === "city" && <circle r={2} />}
                <text
                  x={kind === "city" ? 6 : 0}
                  textAnchor={kind === "city" ? "start" : "middle"}
                  dominantBaseline="central"
                >
                  {name}
                </text>
              </g>
            ))}
          </g>
          {journeySegments.length > 0 && (
            <g aria-hidden="true" className="gps-map__journey-route">
              {journeySegments.map(({ from, to }, index) => {
                const x1 = projectX(from.longitude),
                  x2 = projectX(to.longitude);
                const y1 = projectY(from.latitude),
                  y2 = projectY(to.latitude);
                const dx = (x2 - x1) / scaleX,
                  dy = (y2 - y1) / scaleY;
                const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
                return (
                  <g key={index}>
                    <line
                      x1={x1}
                      y1={y1}
                      x2={x2}
                      y2={y2}
                      className="gps-map__journey-line-outline"
                    />
                    <line x1={x1} y1={y1} x2={x2} y2={y2} className="gps-map__journey-line" />
                    {Math.hypot(dx, dy) >= 42 && (
                      <path
                        d="M-4,-4 L3,0 L-4,4"
                        className="gps-map__journey-direction"
                        transform={`translate(${x1 + (x2 - x1) * 0.62} ${y1 + (y2 - y1) * 0.62}) scale(${scaleX} ${scaleY}) rotate(${angle})`}
                      />
                    )}
                  </g>
                );
              })}
            </g>
          )}
          {selectionRects.map((rectangle) => (
            <rect key={rectangle.x} {...rectangle} className="gps-map__selection" />
          ))}
          {activeRect && (
            <rect {...activeRect} className="gps-map__selection gps-map__selection--drag" />
          )}
          {grid &&
            markers.map(({ marker, x, y }) => {
              const countLabel = marker.count.toLocaleString("de-DE");
              // Large counts widen the circle (up to 22) and shrink the digits so they stay inside.
              const radius = Math.min(
                22,
                Math.max(
                  clamp(11 + Math.log10(marker.count + 1) * 3, 12, 18),
                  countLabel.length * 3.2 + 4,
                ),
              );
              const countFontSize = Math.min(11, (radius * 2 - 6) / (countLabel.length * 0.6));
              const photoCount = `${countLabel} Foto${marker.count === 1 ? "" : "s"}`;
              const markerKey = locationMarkerKey(marker);
              // Bound image requests on dense maps. Zooming into a group reveals its previews.
              const src =
                markers.length <= 32 && marker.preview_id && countLabel.length <= 5
                  ? previewUrl?.(marker.preview_id)
                  : undefined;
              return (
                <g
                  key={markerKey}
                  data-map-marker={markerKey}
                  className="gps-map__marker"
                  transform={`translate(${x} ${y}) scale(${scaleX} ${scaleY})`}
                  role="button"
                  tabIndex={!selectionMode && markerKey === tabStop ? 0 : -1}
                  aria-hidden={selectionMode || undefined}
                  aria-pressed={
                    !!selection &&
                    marker.west === selection.west &&
                    marker.east === selection.east &&
                    marker.south === selection.south &&
                    marker.north === selection.north
                  }
                  aria-label={`${photoCount} anzeigen, Breitengrad ${coordinates.format(marker.latitude)}, Längengrad ${coordinates.format(marker.longitude)}`}
                  {...markerInteractions(() => onMarkerClick(marker))}
                >
                  <title>{photoCount} an diesem Ort anzeigen</title>
                  <circle
                    r={MARKER_HIT_RADIUS}
                    className="gps-map__marker-hit"
                    fill="transparent"
                  />
                  <circle r={radius + 2} className="gps-map__marker-halo" />
                  <circle r={radius} className="gps-map__marker-core" />
                  <text textAnchor="middle" dominantBaseline="central" fontSize={countFontSize}>
                    {countLabel}
                  </text>
                  {src && <MarkerPhoto key={src} src={src} label={countLabel} />}
                </g>
              );
            })}
          {stopPositions.map(({ stops, x, y }) => {
            const first = stops[0];
            const markerKey = `stop:${first.id}`;
            const grouped = stops.length > 1;
            const label = grouped
              ? `${stops.length} Stopps an dieser Stelle`
              : `Reisestopp ${first.number}`;
            const activate =
              grouped && onJourneyGroupClick
                ? () => onJourneyGroupClick(stops.map((stop) => stop.id))
                : onJourneyStopClick && (() => onJourneyStopClick(first.id));
            return (
              <g
                key={markerKey}
                data-map-marker={activate ? markerKey : undefined}
                className="gps-map__marker gps-map__journey-stop"
                transform={`translate(${x} ${y}) scale(${scaleX} ${scaleY})`}
                role={activate ? "button" : undefined}
                tabIndex={!selectionMode && activate && markerKey === tabStop ? 0 : -1}
                aria-hidden={selectionMode || !activate || undefined}
                aria-pressed={
                  activate ? stops.some((stop) => stop.id === activeJourneyStop) : undefined
                }
                aria-label={label}
                {...(activate && markerInteractions(activate))}
              >
                <title>{label}</title>
                <circle r={MARKER_HIT_RADIUS} className="gps-map__marker-hit" fill="transparent" />
                <circle r={JOURNEY_STOP_RADIUS + 3} className="gps-map__journey-stop-halo" />
                <circle r={JOURNEY_STOP_RADIUS} className="gps-map__journey-stop-core" />
                <text textAnchor="middle" dominantBaseline="central" fontSize={11}>
                  {grouped ? `×${stops.length}` : first.number}
                </text>
              </g>
            );
          })}
        </svg>
        <div className="gps-map__scale" role="img" aria-label={`Maßstab ${scaleLabel}`}>
          <span>{scaleLabel}</span>
          <span aria-hidden="true" style={{ width: scale.pixels }} />
        </div>
      </div>
      {(compactControls || workspaceControls) && mapControls}
      {detailScale && (
        <div className="gps-map__details-info">
          {!onlineDetails && (
            <>
              <span>
                Offline-Übersicht · Straßen und feinere Kartenbilder sind online verfügbar.
              </span>
              {onEnableOnlineDetails && (
                <button
                  type="button"
                  onClick={() => {
                    onEnableOnlineDetails();
                    svgRef.current?.focus({ preventScroll: true });
                  }}
                  aria-describedby={`${landClipId}-online-note`}
                >
                  Online-Kartendetails einblenden
                </button>
              )}
              {onEnableOnlineDetails && (
                <span id={`${landClipId}-online-note`}>
                  Lädt den sichtbaren Bereich bei Kartenanbietern.
                </span>
              )}
            </>
          )}
          {detailLoading && <span role="status">Kartendetails werden geladen …</span>}
          {detailUnavailable && (
            <>
              <span role="status">
                Kartendetails sind gerade nur teilweise oder offline verfügbar.
              </span>
              <button
                type="button"
                onClick={() => {
                  setStreetDetailStatus("loading");
                  setRasterDetailStatus("loading");
                  setDetailRetry((value) => value + 1);
                  svgRef.current?.focus({ preventScroll: true });
                }}
              >
                Kartendetails erneut laden
              </button>
            </>
          )}
          {showRasterDetail && rasterCredit && (
            <a href={rasterCredit.creditUrl} target="_blank" rel="noreferrer">
              {rasterCredit.credit}
            </a>
          )}
          {showStreetDetail && (
            <span>
              {streetAttribution.map(({ label, url }, index) => (
                <React.Fragment key={url}>
                  {index > 0 && " · "}
                  <a href={url} target="_blank" rel="noreferrer">
                    {label}
                  </a>
                </React.Fragment>
              ))}
            </span>
          )}
        </div>
      )}
      {satellite && satelliteState === "failed" && !rasterReady && (
        <p role="status" className="gps-map__raster-status">
          Satellitenbild nicht verfügbar. Die Standardkarte wird angezeigt.
        </p>
      )}
    </div>
  );
};

export default WorldMap;
