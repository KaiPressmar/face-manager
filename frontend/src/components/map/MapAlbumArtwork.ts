import { albumTransports, type AlbumTransport } from "./journeyTransport";
import { streetAttribution, type StreetPath, type StreetTileData } from "./streetTiles";
import type { PrintRasterResult, PrintRasterTile } from "./MapPrintRaster";
import type { JourneyConnection, MapBounds, MapStyle } from "./WorldMap";
import countries from "./world-countries.json";
import satelliteSource from "./world-satellite.json";
import overviewWater from "./world-water-overview.json";

interface AlbumPosition {
  latitude: number;
  longitude: number;
}

interface AlbumPoint extends AlbumPosition {
  count?: number;
  placeName?: string;
}

export interface MapAlbumStop extends AlbumPosition {
  id: string;
  number: number;
  title: string;
  placeName?: string;
  customPlaceName?: boolean;
  subtitle?: string;
  arrivalMode?: AlbumTransport;
}

export { albumTransports, type AlbumTransport };
type AlbumConnection = JourneyConnection & { transport?: AlbumTransport };

export const albumAccents = {
  automatic: { name: "Automatisch", color: "" },
  rust: { name: "Terrakotta", color: "#94402e" },
  ocean: { name: "Ozeanblau", color: "#205b79" },
  pine: { name: "Tannengrün", color: "#305a39" },
  plum: { name: "Pflaume", color: "#713f69" },
} as const;
export type AlbumAccent = keyof typeof albumAccents;
export type AlbumFormat =
  | "a4"
  | "portrait"
  | "square"
  | "square-210"
  | "square-300"
  | "book-landscape"
  | "book-portrait"
  | "book-spread"
  | "custom";
export const albumDensities = [150, 240, 300, 400] as const;
export type AlbumDpi = (typeof albumDensities)[number];

export interface AlbumDimensions {
  width: number;
  height: number;
}

export interface AlbumCustomColors {
  paper?: string;
  accent?: string;
  land?: string;
  water?: string;
}

export interface AlbumFormatting {
  typeface?: "serif" | "sans";
  alignment?: "left" | "center";
  titleScale?: number;
  margins?: "narrow" | "normal" | "wide";
  listColumns?: 1 | 2;
}

export type AlbumMarkerStyle = "standard" | "dots" | "none";

export interface AlbumFraming {
  zoom: number;
  horizontal: number;
  vertical: number;
}

export const defaultAlbumFraming: AlbumFraming = { zoom: 100, horizontal: 0, vertical: 0 };

export interface MapAlbumArtworkInput {
  format: AlbumFormat;
  dimensions?: AlbumDimensions;
  dpi?: AlbumDpi;
  title: string;
  subtitle?: string;
  period?: string;
  style: MapStyle;
  palette?: AlbumPalette;
  accent?: AlbumAccent;
  colors?: AlbumCustomColors;
  formatting?: AlbumFormatting;
  wideFrame?: boolean;
  contextPercent?: number;
  markerScale?: number;
  framing?: AlbumFraming;
  fullBleed?: boolean;
  markerStyle?: AlbumMarkerStyle;
  showCountryNames?: boolean;
  showPlaceNames?: boolean;
  showRoute?: boolean;
  loadDetails?: (
    bounds: MapBounds,
    size: AlbumDimensions,
  ) => Promise<{ tiles: StreetTileData[]; partial: boolean }>;
  loadSatelliteDetails?: (bounds: MapBounds, size: AlbumDimensions) => Promise<PrintRasterResult>;
  loadReliefDetails?: MapAlbumArtworkInput["loadSatelliteDetails"];
  showStopsList?: boolean;
  bounds: MapBounds;
  points?: readonly AlbumPoint[];
  stops?: readonly MapAlbumStop[];
  connections?: readonly AlbumConnection[];
  fitJourney?: boolean;
  journeyPadding?: number;
}

export interface MapAlbumPage {
  svg: string;
  height: number;
  width: number;
  number: number;
  total: number;
  dpi: AlbumDpi;
  satelliteFallback?: boolean;
  landscapeFallback?: boolean;
  satelliteSoftAtPrintScale?: boolean;
  onlineSatellite?: PrintRasterResult["status"];
  printRelief?: MapAlbumPage["onlineSatellite"];
  printReliefLimited?: boolean;
  foldMarkers?: readonly { center: number; radius: number }[];
  satelliteResolutionLimited?: boolean;
  onlineDetail?: "ready" | "partial" | "unavailable" | "wide";
  visibleStopCount?: number;
  visiblePhotoCount?: number;
}

interface Pixel {
  x: number;
  y: number;
}

interface Frame extends Pixel {
  width: number;
  height: number;
}

const palettes = {
  sand: {
    paper: "#faf9f4",
    ink: "#142e31",
    muted: "#455f60",
    rule: "#afc3be",
    routeInk: "#00665f",
    mapInk: "#00665f",
    sea: "#c1e5e7",
    land: "#e4ecdc",
    reliefLand: "#e4ead9",
    lake: "#94cdd1",
    river: "#6aadb4",
    shore: "#7ca6a2",
    border: "#698d8c",
    labelHalo: "#fffff9",
  },
  coast: {
    paper: "#f0f5f6",
    ink: "#223b45",
    muted: "#405e69",
    rule: "#b1c4cb",
    routeInk: "#8d4939",
    mapInk: "#244f66",
    sea: "#d0e5ee",
    land: "#e3e9d9",
    reliefLand: "#d7e4cf",
    lake: "#a9c9d6",
    river: "#729fae",
    shore: "#96aea9",
    border: "#718d88",
    labelHalo: "#edf4ec",
  },
  ink: {
    paper: "#fcfcfa",
    ink: "#22282c",
    muted: "#4b5459",
    rule: "#bac0c2",
    routeInk: "#303941",
    mapInk: "#394a56",
    sea: "#e1e9ed",
    land: "#edede8",
    reliefLand: "#d9dcd7",
    lake: "#c5d3da",
    river: "#778d97",
    shore: "#98a4a7",
    border: "#7a8384",
    labelHalo: "#f8f8f5",
  },
} as const;
export type AlbumPalette = keyof typeof palettes;
type Palette = Record<keyof typeof palettes.sand | "labelInk", string>;
export function albumAccentColor(
  palette: keyof typeof palettes,
  accent: AlbumAccent,
  forJourney: boolean,
) {
  return albumAccents[accent].color || palettes[palette][forJourney ? "routeInk" : "mapInk"];
}

export function albumPaletteColors(
  palette: keyof typeof palettes,
  accent: AlbumAccent,
  forJourney: boolean,
  style: MapStyle,
) {
  const { paper, land, reliefLand, sea } = palettes[palette];
  return {
    paper,
    land: style === "landscape" ? reliefLand : land,
    water: sea,
    accent: albumAccentColor(palette, accent, forJourney),
  };
}

export function normalizeAlbumColor(value?: string) {
  const hex = value?.trim().replace(/^#/, "").toLowerCase() ?? "";
  if (/^[0-9a-f]{6}$/.test(hex)) return `#${hex}`;
  if (/^[0-9a-f]{3}$/.test(hex)) return `#${[...hex].map((digit) => digit.repeat(2)).join("")}`;
  return undefined;
}

export type AlbumStopAnchors = Record<string, string[]>;
export interface AlbumStopOverride {
  latitude?: number;
  longitude?: number;
  hidden?: boolean;
}
export type AlbumStopOverrides = Record<string, AlbumStopOverride>;
export const MAX_ALBUM_STOP_OVERRIDES = 512;
type AlbumAnchorStop = { id: string; image_ids: number[]; inferred_image_ids?: number[] };
const albumStopId = /^\d{1,19}$/;
const albumLegId = /^\d{1,19}:\d{1,19}$/;
const anchorLimit = 8;

export function readAlbumStopOverrides(value: unknown): AlbumStopOverrides {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const overrides: AlbumStopOverrides = {};
  let count = 0;
  for (const [id, entry] of Object.entries(value)) {
    if (!albumStopId.test(id) || !entry || typeof entry !== "object" || Array.isArray(entry))
      continue;
    const { latitude, longitude, hidden } = entry as Record<string, unknown>;
    const override: AlbumStopOverride = {};
    if (
      typeof latitude === "number" &&
      Number.isFinite(latitude) &&
      Math.abs(latitude) <= 90 &&
      typeof longitude === "number" &&
      Number.isFinite(longitude) &&
      Math.abs(longitude) <= 180
    ) {
      override.latitude = latitude;
      override.longitude = longitude;
    }
    if (hidden === true) override.hidden = true;
    if (override.latitude === undefined && !override.hidden) continue;
    overrides[id] = override;
    if (++count === MAX_ALBUM_STOP_OVERRIDES) break;
  }
  return overrides;
}

export function readAlbumStopAnchors(value?: AlbumStopAnchors): AlbumStopAnchors {
  return Object.fromEntries(
    Object.entries(value ?? {}).flatMap(([stopId, ids]) => {
      if (!albumStopId.test(stopId) || !Array.isArray(ids)) return [];
      const anchors = [
        ...new Set(ids.filter((id) => typeof id === "string" && albumStopId.test(id))),
      ].slice(0, anchorLimit);
      return anchors.length ? [[stopId, anchors]] : [];
    }),
  );
}

function trustedAlbumStopMembers(stop: AlbumAnchorStop) {
  const inferred = new Set(stop.inferred_image_ids);
  const images = stop.image_ids
    .filter((id) => Number.isSafeInteger(id) && id > 0 && !inferred.has(id))
    .sort((left, right) => left - right)
    .map(String);
  return new Set(
    [stop.id, ...images].filter((id) => albumStopId.test(id) && !inferred.has(Number(id))),
  );
}

export function albumStopAnchors(stop: AlbumAnchorStop) {
  return [...trustedAlbumStopMembers(stop)].slice(0, anchorLimit);
}

export function resolveAlbumAnnotations(
  stops: ReadonlyArray<AlbumAnchorStop>,
  legIds: ReadonlySet<string>,
  names: Record<string, string>,
  transports: Partial<Record<string, AlbumTransport>>,
  anchors: AlbumStopAnchors,
  stopOverrides: AlbumStopOverrides = {},
) {
  const memberships = new Map<string, Set<string>>();
  for (const stop of stops) {
    for (const image of trustedAlbumStopMembers(stop)) {
      if (!memberships.has(image)) memberships.set(image, new Set());
      memberships.get(image)!.add(stop.id);
    }
  }
  const resolveStop = (id: string) => {
    const matches = new Set(
      (anchors[id] ?? [id]).flatMap((image) => [...(memberships.get(image) ?? [])]),
    );
    return matches.size === 1 ? matches.values().next().value : undefined;
  };
  const resolve = (ids: string[], destination: (key: string) => string | undefined) => {
    const claims = new Map<string, string[]>();
    for (const id of ids) {
      const target = destination(id);
      if (target === undefined) continue;
      const sources = claims.get(target) ?? [];
      sources.push(id);
      claims.set(target, sources);
    }
    const keys = Object.fromEntries(
      [...claims].flatMap(([target, sources]) =>
        sources.length === 1 ? [[target, sources[0]]] : [],
      ),
    );
    const mapped = new Set(Object.values(keys));
    return { keys, unresolved: ids.filter((id) => !mapped.has(id)) };
  };
  const places = resolve(
    Object.keys(names).filter((id) => names[id].trim()),
    resolveStop,
  );
  const overrides = resolve(Object.keys(stopOverrides), resolveStop);
  const legs = resolve(
    Object.keys(transports).filter((id) => albumLegId.test(id) && transports[id]),
    (id) => {
      const [from, to] = id.split(":").map(resolveStop);
      const key = `${from}:${to}`;
      return legIds.has(key) ? key : undefined;
    },
  );
  const conflictingAnchors = new Set(Object.keys(anchors).filter((id) => resolveStop(id) !== id));
  return { places, legs, overrides, conflictingAnchors };
}

function luminance(color: string) {
  return [0.2126, 0.7152, 0.0722].reduce((total, factor, index) => {
    const channel = parseInt(color.slice(1 + index * 2, 3 + index * 2), 16) / 255;
    return (
      total + factor * (channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4)
    );
  }, 0);
}

function contrast(first: string, second: string) {
  const a = luminance(first),
    b = luminance(second);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

function readableOn(background: string, preferred: string, minimum = 4.5) {
  if (contrast(background, preferred) >= minimum) return preferred;
  return contrast(background, "#000000") > contrast(background, "#ffffff") ? "#000000" : "#ffffff";
}

function tintForOutline(background: string, target: string, minimum: number) {
  if (contrast(background, target) >= minimum) return target;
  const edge = readableOn(background, target, minimum);
  return (
    "#" +
    [1, 3, 5]
      .map((position) => {
        const from = parseInt(background.slice(position, position + 2), 16);
        const to = parseInt(edge.slice(position, position + 2), 16);
        return Math.round(from + (to - from) * 0.28)
          .toString(16)
          .padStart(2, "0");
      })
      .join("")
  );
}

function artworkPalette(input: MapAlbumArtworkInput): Palette {
  const basePalette = input.palette ?? "sand";
  const base = palettes[basePalette];
  const paper = normalizeAlbumColor(input.colors?.paper);
  const accent = normalizeAlbumColor(input.colors?.accent);
  const land = normalizeAlbumColor(input.colors?.land);
  const water = normalizeAlbumColor(input.colors?.water);
  const labelInk = land ? readableOn(land, base.ink) : base.ink;
  return {
    ...base,
    ...(paper && {
      paper,
      ink: readableOn(paper, base.ink),
      muted: readableOn(paper, base.muted),
      rule: readableOn(paper, base.rule, 1.4),
    }),
    ...(land && {
      land,
      reliefLand: land,
      shore: tintForOutline(land, base.shore, 1.6),
      border: tintForOutline(land, base.border, 2),
    }),
    ...(water && { sea: water, lake: water }),
    labelInk,
    labelHalo: land ? readableOn(labelInk, base.labelHalo) : base.labelHalo,
    routeInk: accent ?? albumAccentColor(basePalette, input.accent ?? "automatic", true),
    mapInk: accent ?? albumAccentColor(basePalette, input.accent ?? "automatic", false),
  };
}
const serif = "Georgia, 'Times New Roman', serif";
const sans = "Arial, Helvetica, sans-serif";
const headline = "'Segoe UI', 'Helvetica Neue', Arial, sans-serif";
const zoomInset = 0.12;
const atlasWidth = 1000;
const atlasHeight = 500;
const layouts = {
  a4: {
    width: 3508,
    height: 2480,
    margin: 156,
    mapHeight: 1370,
    firstStops: 4,
    continuedStops: 16,
  },
  portrait: {
    width: 2480,
    height: 3508,
    margin: 145,
    mapHeight: 1500,
    firstStops: 14,
    continuedStops: 26,
  },
  square: {
    width: 3000,
    height: 3000,
    margin: 150,
    mapHeight: 1510,
    firstStops: 8,
    continuedStops: 20,
  },
} as const;
export const albumBookDimensions = {
  "book-landscape": [280, 210],
  "book-portrait": [210, 280],
  "book-spread": [560, 210],
} as const;
const squareBookSizes = { "square-210": 210, "square-300": 300 } as const;
type Layout = Record<keyof typeof layouts.a4, number>;

export function albumOutputSize(
  format: AlbumFormat,
  dpi: AlbumDpi,
  dimensions?: AlbumDimensions,
): AlbumDimensions | null {
  if (!albumDensities.includes(dpi)) return null;
  if (format === "square-210" || format === "square-300") {
    const side = Math.round((squareBookSizes[format] * dpi) / 25.4);
    return side * side <= 16_000_000 ? { width: side, height: side } : null;
  }
  if (format === "book-landscape" || format === "book-portrait" || format === "book-spread") {
    const [width, height] = albumBookDimensions[format];
    const size = {
      width: Math.round((width * dpi) / 25.4),
      height: Math.round((height * dpi) / 25.4),
    };
    return format === "book-spread" && size.width * size.height > 18_000_000 ? null : size;
  }
  if (format !== "custom") {
    const { width, height } = layouts[format];
    return { width: Math.round((width * dpi) / 300), height: Math.round((height * dpi) / 300) };
  }
  if (!dimensions) return null;
  const { width, height } = dimensions;
  if (
    ![width, height].every((side) => Number.isInteger(side) && side >= 1200 && side <= 4800) ||
    width * height > 16_000_000 ||
    width > height * 2 ||
    height > width * 2
  )
    return null;
  return dimensions;
}

function drawingLayout(
  format: AlbumFormat,
  dimensions: AlbumDimensions,
  marginStyle: AlbumFormatting["margins"],
): Layout {
  const ratio = dimensions.width / dimensions.height;
  const fitOutputRatio =
    format === "custom" ||
    format === "book-landscape" ||
    format === "book-portrait" ||
    format === "book-spread";
  const base =
    layouts[
      fitOutputRatio
        ? ratio > 1.2
          ? "a4"
          : ratio < 1 / 1.2
            ? "portrait"
            : "square"
        : format === "square-210" || format === "square-300"
          ? "square"
          : format
    ];
  const scale = Math.min(base.width, base.height) / Math.min(dimensions.width, dimensions.height);
  const margin = Math.round(
    base.margin * (marginStyle === "narrow" ? 0.67 : marginStyle === "wide" ? 1.45 : 1),
  );
  return fitOutputRatio
    ? {
        ...base,
        width: Math.round(dimensions.width * scale),
        height: Math.round(dimensions.height * scale),
        margin,
      }
    : { ...base, margin };
}

const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(max, n));
const turn = (longitude: number) => ((longitude % 360) + 360) % 360;
const atlasX = (longitude: number) => ((longitude + 180) / 360) * atlasWidth;
const atlasY = (latitude: number) => ((90 - latitude) / 180) * atlasHeight;
const nearLongitude = (longitude: number, center: number) =>
  longitude + 360 * Math.round((center - longitude) / 360);
const direction = (from: number, to: number) => {
  const difference = to - from;
  return Math.abs(difference) > 180 ? difference - Math.sign(difference) * 360 : difference;
};

function adjustAlbumBounds(
  bounds: MapBounds,
  { zoom, horizontal, vertical }: AlbumFraming,
): MapBounds {
  const east = bounds.east < bounds.west ? bounds.east + 360 : bounds.east;
  const sourceWidth = east - bounds.west;
  const sourceHeight = bounds.north - bounds.south;
  const width = Math.min(360, (sourceWidth * 100) / zoom);
  const height = Math.min(180, (sourceHeight * 100) / zoom);
  let longitude = (bounds.west + east) / 2 + (sourceWidth * horizontal) / 100;
  if (bounds.west >= -180 && east <= 180)
    longitude = clamp(longitude, -180 + width / 2, 180 - width / 2);
  const latitude = clamp(
    (bounds.south + bounds.north) / 2 + (sourceHeight * vertical) / 100,
    -90 + height / 2,
    90 - height / 2,
  );
  return {
    west: longitude - width / 2,
    east: longitude + width / 2,
    south: latitude - height / 2,
    north: latitude + height / 2,
  };
}

export function albumPhotoQueryBounds(bounds: MapBounds, framing: AlbumFraming): MapBounds {
  const { west, east, south, north } = adjustAlbumBounds(bounds, framing);
  if (west >= east || south >= north) return bounds;
  if (east - west >= 360) return { west: -180, east: 180, south, north };
  const easternEdge = turn(east + 180) - 180;
  return {
    west: turn(west + 180) - 180,
    east: easternEdge === -180 ? 180 : easternEdge,
    south,
    north,
  };
}

const number = (value: number) => Number(value.toFixed(2));
const xml = (value: string) =>
  value
    // eslint-disable-next-line no-control-regex -- Strip characters XML 1.0 does not allow.
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\uD800-\uDFFF\uFFFE\uFFFF]/gu, "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");

/** Return the smallest longitude arc containing all stops and observed connections. */
export function fitAlbumJourney(
  stops: readonly AlbumPosition[],
  connections: readonly JourneyConnection[],
  minimumPadding = 1,
): MapBounds {
  const spans = stops.map(({ longitude }) => {
    const start = turn(longitude + 180);
    return { start, end: start };
  });
  for (const { from, to } of connections) {
    const start = turn(from.longitude + 180);
    const end = start + direction(from.longitude, to.longitude);
    const low = Math.min(start, end),
      high = Math.max(start, end);
    if (low < 0) spans.push({ start: low + 360, end: 360 }, { start: 0, end: high });
    else if (high > 360) spans.push({ start: low, end: 360 }, { start: 0, end: high - 360 });
    else spans.push({ start: low, end: high });
  }
  if (spans.length === 0) return { west: -180, east: 180, south: -90, north: 90 };

  const merged: typeof spans = [];
  for (const span of spans.sort((a, b) => a.start - b.start)) {
    const previous = merged[merged.length - 1];
    if (previous && previous.end >= span.start) previous.end = Math.max(previous.end, span.end);
    else merged.push(span);
  }
  let gap = -1;
  let west = 0;
  merged.forEach((span, index) => {
    const next = index === merged.length - 1 ? merged[0].start + 360 : merged[index + 1].start;
    if (next - span.end > gap) {
      west = turn(next) - 180;
      gap = next - span.end;
    }
  });
  let south = 90;
  let north = -90;
  const measure = ({ latitude }: AlbumPosition) => {
    south = Math.min(south, latitude);
    north = Math.max(north, latitude);
  };
  stops.forEach(measure);
  connections.forEach(({ from, to }) => {
    measure(from);
    measure(to);
  });
  const longitudeSpan = 360 - gap;
  const latitudeSpan = north - south;
  const padding = Number.isFinite(minimumPadding) ? Math.max(0.0001, minimumPadding) : 1;
  const longitudePadding = Math.max(padding, longitudeSpan * zoomInset);
  const latitudePadding = Math.max(padding, latitudeSpan * zoomInset);
  return longitudeSpan + longitudePadding * 2 >= 360
    ? {
        west: -180,
        east: 180,
        south: Math.max(-90, south - latitudePadding),
        north: Math.min(90, north + latitudePadding),
      }
    : {
        west: west - longitudePadding,
        east: west + longitudeSpan + longitudePadding,
        south: Math.max(-90, south - latitudePadding),
        north: Math.min(90, north + latitudePadding),
      };
}

function fitFrame(bounds: MapBounds, frame: Frame): MapBounds {
  const originalWidth = Math.max(bounds.east - bounds.west, 0.01);
  const originalHeight = Math.max(bounds.north - bounds.south, 0.01);
  const aspect = frame.width / frame.height;
  const width = Math.min(360, Math.max(originalWidth, originalHeight * aspect));
  const height = Math.min(180, Math.max(originalHeight, originalWidth / aspect));
  const longitude = (bounds.east + bounds.west) / 2;
  const latitude = clamp((bounds.north + bounds.south) / 2, -90 + height / 2, 90 - height / 2);
  if (width === 360)
    return { west: -180, east: 180, south: latitude - height / 2, north: latitude + height / 2 };
  let west = longitude - width / 2;
  // Keep ordinary map views at their original edge. Journey windows can wrap.
  if (bounds.west >= -180 && bounds.east <= 180) west = clamp(west, -180, 180 - width);
  return { west, east: west + width, south: latitude - height / 2, north: latitude + height / 2 };
}

function mapPixel(bounds: MapBounds, frame: Frame, longitude: number, latitude: number): Pixel {
  return {
    x: frame.x + ((longitude - bounds.west) / (bounds.east - bounds.west)) * frame.width,
    y: frame.y + ((bounds.north - latitude) / (bounds.north - bounds.south)) * frame.height,
  };
}

function inside(point: Pixel, frame: Frame, margin = 0) {
  return (
    point.x >= frame.x + margin &&
    point.x <= frame.x + frame.width - margin &&
    point.y >= frame.y + margin &&
    point.y <= frame.y + frame.height - margin
  );
}

function textWidth(value: string, size: number) {
  return (
    Array.from(value).reduce(
      (width, char) =>
        width + (/[ilI.,' :]/u.test(char) ? 0.3 : /[MW@&m]/u.test(char) ? 0.82 : 0.61),
      0,
    ) * size
  );
}

function text(x: number, y: number, value: string, attrs: string) {
  return `<text x="${number(x)}" y="${number(y)}" ${attrs}>${xml(value)}</text>`;
}

function titleLines(title: string, width: number, scale: number) {
  const words = title.trim().split(/\s+/);
  const preferred = Math.round(145 * scale);
  const longTitle = textWidth(title, preferred) > width;
  if (!longTitle) return { lines: [title], size: preferred };
  const characters = Array.from(title);
  const midpoint = Math.ceil(characters.length / 2);
  const balanced = words
    .slice(1)
    .map((_, index) => [words.slice(0, index + 1).join(" "), words.slice(index + 1).join(" ")])
    .reduce<string[] | null>((best, lines) => {
      const widest = (parts: string[]) => Math.max(...parts.map((line) => textWidth(line, 1)));
      return !best || widest(lines) < widest(best) ? lines : best;
    }, null) ?? [characters.slice(0, midpoint).join(""), characters.slice(midpoint).join("")];
  const size = Math.floor(
    Math.min(
      117 * scale,
      ...balanced.map((line) => (width * 0.98) / Math.max(1, textWidth(line, 1))),
    ),
  );
  return { lines: balanced, size };
}

/** A north mark in the page margin leaves the map and its labels unobstructed. */
function northMark(x: number, y: number, ink: string, accent: string) {
  const ticks = Array.from({ length: 24 }, (_, i) =>
    i === 0
      ? ""
      : `<path transform="rotate(${15 * i})" d="M0 -83V${i % 6 ? -75 : -65}" stroke="${ink}" stroke-width="${i % 6 ? 2 : 4}"/>`,
  );
  return `<g data-album-north="true" transform="translate(${x} ${y})">
    ${ticks.join("")}
    ${text(0, -64, "N", `text-anchor="middle" fill="${ink}" font-size="32" font-weight="700" font-family="${sans}"`)}
    <path d="M0 -53L28 29 0 16 -28 29Z" fill="${accent}"/>
    <path d="M0 -53V16L-28 29Z" fill="${ink}" opacity=".58"/>
    <path d="M-16 30L0 57 16 30 0 23Z" fill="${ink}" opacity=".4"/>
  </g>`;
}

function header(
  input: MapAlbumArtworkInput,
  layout: Layout,
  { paper, ink, muted, routeInk, mapInk }: Palette,
) {
  const { height, width, margin } = layout;
  const title = input.title.trim();
  const subtitle = input.subtitle?.trim();
  const period = input.period?.trim();
  const background = `<rect width="${width}" height="${height}" fill="${paper}"/>`;
  if (!title && !subtitle && !period) return { mapTop: margin, svg: background };
  const formatting = input.formatting;
  const accent = readableOn(paper, input.stops?.length ? routeInk : mapInk);
  const typeface = formatting?.typeface === "serif" ? serif : headline;
  const centered = formatting?.alignment === "center";
  const x = centered ? width / 2 : margin;
  const textAnchor = centered ? 'text-anchor="middle"' : "";
  const spread = input.format === "book-spread" && !centered;
  const compass = !centered && title ? 245 : 0;
  const textSpace = (spread ? width / 2 : width - compass) - 2 * margin;
  const { lines, size } = title
    ? titleLines(title, textSpace, clamp(formatting?.titleScale ?? 100, 75, 130) / 100)
    : { lines: [], size: 0 };
  const dateAtRight = Boolean(period && title && spread);
  const dateWidth = textSpace - (dateAtRight ? compass : 0);
  const dateSize = Math.min(51, dateWidth / Math.max(1, textWidth(period ?? "", 1)));
  const titleTop = period && !dateAtRight ? 179 : 119;
  const titleBaseline = titleTop + size * (1 + (lines.length - 1) * 1.02);
  const subtitleSize = Math.min(51, textSpace / Math.max(1, textWidth(subtitle ?? "", 1)));
  const subtitleBaseline = titleBaseline + (title ? size * 0.2 : 0) + subtitleSize + 21;
  const mapTop = Math.round(
    (subtitle ? subtitleBaseline : titleBaseline) + 62 + (subtitle ? 0 : size * 0.15),
  );
  return {
    mapTop,
    svg: `${background}
      ${
        period
          ? text(
              dateAtRight ? width - margin - compass : x,
              dateAtRight ? titleBaseline : 147,
              period,
              `data-album-period="true" fill="${accent}" font-family="${sans}" font-size="${number(dateSize)}" font-weight="700" ${dateAtRight ? 'text-anchor="end"' : textAnchor}`,
            )
          : ""
      }
      ${lines
        .map((line, index) =>
          text(
            x,
            titleTop + size * (1 + index * 1.02),
            line,
            `data-album-title="true" letter-spacing="-0.035em" fill="${ink}" font-family="${typeface}" font-size="${size}" font-weight="700" ${textAnchor}`,
          ),
        )
        .join("")}
      ${subtitle ? text(x, subtitleBaseline, subtitle, `fill="${muted}" font-family="${sans}" font-size="${number(subtitleSize)}" ${textAnchor}`) : ""}
      ${compass ? northMark(width - margin - 85, Math.round(mapTop / 2), ink, accent) : ""}`,
  };
}

/** Horizontal distances on the plate are local to the central parallel. */
function scaleBar(
  bounds: MapBounds,
  frame: Frame,
  right: number,
  baseline: number,
  palette: Palette,
) {
  const latitude = (bounds.north + bounds.south) / 2;
  const metersPerUnit =
    (((40075017 * (bounds.east - bounds.west)) / 360) * Math.cos((latitude * Math.PI) / 180)) /
    frame.width;
  const target = metersPerUnit * 300;
  const unit = 10 ** Math.floor(Math.log10(target));
  const meters = (target >= 5 * unit ? 5 : target >= 2 * unit ? 2 : 1) * unit;
  if (!Number.isFinite(meters) || meters <= 0) return "";
  const label = meters >= 1000 ? `${(meters / 1000).toLocaleString("de-DE")} km` : `${meters} m`;
  const width = number(meters / metersPerUnit);
  return `<g data-album-scale="true" transform="translate(${number(right - width)} ${baseline - 9})">
    ${text(-22, 9, label, `text-anchor="end" fill="${palette.ink}" font-family="${sans}" font-size="34" font-weight="600"`)}
    <path d="M0 -17V0H${width}V-17M${width / 2} 0V-12" fill="none" stroke="${palette.ink}" stroke-width="5"/>
  </g>`;
}

function stationList(
  stops: readonly MapAlbumStop[],
  layout: Layout,
  top: number,
  bottom: number,
  continued: boolean,
  { ink, muted, rule, routeInk, paper }: Palette,
  markerNumbers: ReadonlyMap<string, number>,
  formatting?: AlbumFormatting,
) {
  if (!stops.length) return "";
  const { margin, width } = layout;
  const heading = continued ? "Weitere Stationen" : "Stationen";
  const columns = formatting?.listColumns ?? 2;
  const typeface = formatting?.typeface === "serif" ? serif : sans;
  const numberInk = readableOn(paper, routeInk);
  const columnWidth = (width - margin * 2 - (columns - 1) * 68) / columns;
  const rowHeight = Math.min(161, (bottom - top - 87) / Math.ceil(stops.length / columns));
  return (
    text(
      margin,
      top + 47,
      heading,
      `fill="${ink}" font-family="${typeface}" font-size="58" font-weight="700"`,
    ) +
    stops
      .map((stop, index) => {
        const col = index % columns;
        const x = margin + col * (columnWidth + 68);
        const y = top + 81 + Math.floor(index / columns) * rowHeight;
        const label = stop.title.trim() || `Stopp ${stop.number}`;
        const titleSize = Math.min(51, (columnWidth - 120) / Math.max(1, textWidth(label, 1)));
        const arrival = stop.arrivalMode
          ? `Anreise: ${albumTransports[stop.arrivalMode].label}`
          : "";
        const markerNumber = markerNumbers.get(stop.id);
        const subtitle = [stop.subtitle, arrival, markerNumber ? `Kartenpunkt ${markerNumber}` : ""]
          .filter(Boolean)
          .join(" · ");
        const subSize = Math.min(37, (columnWidth - 120) / Math.max(1, textWidth(subtitle, 1)));
        return `<g data-album-stop="${xml(stop.id)}">
        <line x1="${number(x)}" x2="${number(x + columnWidth)}" y1="${number(y)}" y2="${number(y)}" stroke="${rule}" stroke-width="2"/>
        <circle cx="${number(x + 35)}" cy="${number(y + 54)}" r="33" fill="${numberInk}"/>
        ${text(x + 35, y + 66, String(stop.number), `fill="${paper}" text-anchor="middle" font-family="${sans}" font-size="${Math.min(36, 82 / String(stop.number).length)}" font-weight="700"`)}
        ${text(x + 96, y + 49, label, `fill="${ink}" font-family="${sans}" font-size="${number(titleSize)}" font-weight="600"`)}
        ${subtitle ? text(x + 96, y + 94, subtitle, `fill="${muted}" font-family="${sans}" font-size="${number(subSize)}"`) : ""}
      </g>`;
      })
      .join("")
  );
}

function frameShape(frame: Frame, attrs: string, rounded = true) {
  return `<rect x="${frame.x}" y="${frame.y}" width="${frame.width}" height="${frame.height}"${rounded ? ' rx="18"' : ""} ${attrs}/>`;
}

function albumPageSvg(size: AlbumDimensions, layout: Layout, title: string, content: string) {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${size.width}" height="${size.height}" viewBox="0 0 ${layout.width} ${layout.height}" preserveAspectRatio="none">
    <title>${xml(title.trim() || "Meine Fotokarte")}</title>${content}</svg>`;
}

interface Detail {
  land: typeof import("./world-detail-land.json");
  borders: typeof import("./world-detail-borders.json");
  lakes: typeof import("./world-detail-lakes.json");
  rivers: typeof import("./world-detail-rivers.json");
}

function baseMap(
  detail: Detail,
  frame: Frame,
  bounds: MapBounds,
  style: MapStyle,
  raster: string,
  palette: Palette,
  satelliteTiles: PrintRasterTile[],
  reliefTiles: PrintRasterTile[] = [],
) {
  const scale = 360 / (bounds.east - bounds.west);
  const landscape = style === "landscape";
  const satellite = style === "satellite";
  const reliefOpacity = number(0.57 * Math.min(1, Math.sqrt(6 / scale)));
  const waters = [...overviewWater.rivers, ...detail.rivers]
    .filter(({ minZoom }) => minZoom <= scale * 1.7)
    .map(
      ({ path }) =>
        `<path d="${path}" fill="none" stroke="${palette.river}" stroke-opacity=".68" stroke-width="2" vector-effect="non-scaling-stroke"/>`,
    )
    .join("");
  const lakes = [...overviewWater.lakes, ...detail.lakes]
    .filter(({ minZoom }) => minZoom <= scale * 1.7)
    .map(({ path }) => `<path d="${path}" fill="${palette.lake}" fill-rule="evenodd"/>`)
    .join("");
  const base = satellite
    ? `<image data-album-satellite="true" href="${raster}" width="${atlasWidth}" height="${atlasHeight}" preserveAspectRatio="none"/>`
    : `<use href="#album-land" fill="${landscape ? palette.reliefLand : palette.land}" stroke="${palette.shore}" stroke-width="2.4"/>
      ${raster ? `<image href="${raster}" width="${atlasWidth}" height="${atlasHeight}" preserveAspectRatio="none" clip-path="url(#album-land-clip)" opacity="${reliefOpacity}" style="mix-blend-mode:multiply"/>` : ""}`;
  const border = satellite || satelliteTiles.length ? "#f2e8c8" : palette.border;
  const borders = `<g id="album-atlas-borders">
    <path d="${detail.borders.international}" fill="none" stroke="${border}" stroke-opacity=".75" stroke-width="2" vector-effect="non-scaling-stroke"/>
    <path d="${detail.borders.other}" fill="none" stroke="${border}" stroke-opacity=".58" stroke-width="1.7" stroke-dasharray="6 6" vector-effect="non-scaling-stroke"/>
  </g>`;
  const minTile = Math.floor((bounds.west + 180) / 360);
  const maxTile = Math.ceil((bounds.east + 180) / 360) - 1;
  const atlasCopies = Array.from(
    { length: maxTile - minTile + 1 },
    (_, i) => (minTile + i) * atlasWidth,
  );
  return `${frameShape(frame, `fill="${palette.sea}"`)}
    <svg x="${frame.x}" y="${frame.y}" width="${frame.width}" height="${frame.height}"
      viewBox="${atlasX(bounds.west)} ${atlasY(bounds.north)} ${atlasX(bounds.east) - atlasX(bounds.west)} ${atlasY(bounds.south) - atlasY(bounds.north)}" preserveAspectRatio="none">
      <defs>
        ${!satellite ? `<path id="album-land" d="${detail.land}" fill-rule="evenodd" clip-rule="evenodd" vector-effect="non-scaling-stroke"/>` : ""}
        ${landscape || reliefTiles.length ? `<clipPath id="album-land-clip"><use href="#album-land"/></clipPath>` : ""}
        <g id="album-atlas">${base}</g>
        ${borders}
      </defs>
      ${atlasCopies
        .map(
          (x) => `<use href="#album-atlas" x="${x}"/>
        ${
          reliefTiles.length
            ? `<g transform="translate(${x} 0)" clip-path="url(#album-land-clip)" data-album-print-relief="true">
          ${reliefTiles
            .filter((tile) => tile.x >= x && tile.x < x + atlasWidth)
            .map(
              ({ x: tileX, y, side, dataUrl }) =>
                `<rect x="${tileX - x}" y="${y}" width="${side}" height="${side}" fill="${palette.reliefLand}"/>
            <image x="${tileX - x}" y="${y}" width="${side}" height="${side}" href="${xml(dataUrl)}" preserveAspectRatio="none"
              opacity=".56" style="mix-blend-mode:multiply"/>`,
            )
            .join("")}
        </g>`
            : ""
        }
        ${!satellite ? `<g transform="translate(${x} 0)">${waters}${lakes}</g>` : ""}`,
        )
        .join("")}
      ${printSatelliteArtwork(satelliteTiles)}
      ${atlasCopies.map((x) => `<use href="#album-atlas-borders" x="${x}"/>`).join("")}
    </svg>`;
}

function printSatelliteArtwork(tiles: PrintRasterTile[]) {
  if (!tiles.length) return "";
  return `<g data-album-online-satellite="true">
    ${tiles
      .map(
        ({ x, y, side, dataUrl }) =>
          `<image x="${x}" y="${y}" width="${side}" height="${side}" href="${xml(dataUrl)}" preserveAspectRatio="none"/>`,
      )
      .join("")}
    </g>`;
}

function clipLine(start: Pixel, end: Pixel, frame: Frame): [Pixel, Pixel] | null {
  const dx = end.x - start.x,
    dy = end.y - start.y;
  let from = 0,
    to = 1;
  for (const [delta, min, max] of [
    [dx, frame.x - start.x, frame.x + frame.width - start.x],
    [dy, frame.y - start.y, frame.y + frame.height - start.y],
  ]) {
    if (delta === 0) {
      if (min > 0 || max < 0) return null;
      continue;
    }
    from = Math.max(from, Math.min(min / delta, max / delta));
    to = Math.min(to, Math.max(min / delta, max / delta));
    if (from >= to) return null;
  }
  const at = (position: number) => ({ x: start.x + dx * position, y: start.y + dy * position });
  return [at(from), at(to)];
}

function transportIcon(mode: AlbumTransport, x: number, y: number, color: string, size: number) {
  return `<path d="${albumTransports[mode].path}" transform="translate(${number(x - size / 2)} ${number(y - size / 2)}) scale(${size / 24})"
    fill="none" stroke="${color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>`;
}

/** A map without a stop list explains each mode once, even on a long itinerary. */
function transportKey(
  modes: ReadonlyMap<AlbumTransport, number>,
  { margin, width }: Layout,
  y: number,
  { paper, routeInk, ink, muted }: Palette,
) {
  if (!modes.size) return "";
  const color = readableOn(paper, routeInk);
  const entries = [...modes].map(([mode, count]) => {
    const label = albumTransports[mode].label;
    const description = count === 1 ? "1 Etappe" : `${count} Etappen`;
    return {
      mode,
      label,
      description,
      width: 164 + Math.max(textWidth(label, 48), textWidth(description, 38)),
    };
  });
  const totalWidth = entries.reduce((sum, entry) => sum + entry.width, 0);
  const scale = Math.min(1, (width - 2 * margin) / totalWidth);
  let x = 0;
  const items = entries.map((entry) => {
    const position = x;
    x += entry.width;
    return `<g data-album-mode="${entry.mode}" transform="translate(${number(position)} 0)">
      <rect x="0" y="-41" width="82" height="82" rx="21" fill="${color}" fill-opacity=".09"/>
      ${transportIcon(entry.mode, 41, 0, color, 62)}
      ${text(104, -2, entry.label, `font-family="${sans}" fill="${ink}" font-weight="700" font-size="48"`)}
      ${text(104, 43, entry.description, `font-family="${sans}" fill="${muted}" font-size="38"`)}
    </g>`;
  });
  return `<g transform="translate(${margin} ${y}) scale(${scale})">${items.join("")}</g>`;
}

function journeyLines(
  connections: readonly AlbumConnection[],
  bounds: MapBounds,
  frame: Frame,
  { routeInk, paper }: Palette,
  clipFrame: Frame,
  markers: { positions: readonly (Pixel & { radius: number })[]; labelBoxes: readonly Frame[] },
) {
  const center = (bounds.west + bounds.east) / 2;
  const badges: string[] = [];
  const arrows: string[] = [];
  const used = [...markers.positions];
  const underlay = readableOn(routeInk, paper, 3);
  const badgeInk = readableOn(paper, routeInk);
  const drawn = new Set<string>();
  // Reserve the stops and their text first. Keep icons clear of other legs' arrows.
  const available = (point: Pixel, radius: number) =>
    inside(point, frame, radius + 5) &&
    used.every(
      (other) => Math.hypot(point.x - other.x, point.y - other.y) > radius + other.radius + 9,
    ) &&
    markers.labelBoxes.every(
      (box) =>
        point.x + radius < box.x ||
        point.x - radius > box.x + box.width ||
        point.y + radius < box.y ||
        point.y - radius > box.y + box.height,
    );
  const lines = connections.flatMap(({ from, to, transport }) => {
    const base = nearLongitude(from.longitude, center);
    const finish = base + direction(from.longitude, to.longitude);
    const segments = [-360, 0, 360]
      .flatMap((shift) => {
        const start = mapPixel(bounds, frame, base + shift, from.latitude);
        const end = mapPixel(bounds, frame, finish + shift, to.latitude);
        const clipped = clipLine(start, end, clipFrame);
        if (!clipped) return [];
        const [a, b] = clipped;
        const dx = b.x - a.x,
          dy = b.y - a.y;
        const length = Math.hypot(dx, dy);
        const angle = number((Math.atan2(dy, dx) * 180) / Math.PI);
        const key = [a.x, a.y, b.x, b.y].map((coordinate) => Math.round(coordinate / 12)).join(":");
        const duplicate = drawn.has(key);
        drawn.add(key);
        const line = `<line x1="${number(a.x)}" y1="${number(a.y)}" x2="${number(b.x)}" y2="${number(b.y)}"`;
        // Fit whole dashes to each leg so both ends meet the stops cleanly.
        const step = length / Math.max(1, Math.round(length / 76));
        return [
          {
            length,
            angle,
            pointAt: (fraction: number) => ({
              x: number(a.x + dx * fraction),
              y: number(a.y + dy * fraction),
            }),
            svg: duplicate
              ? ""
              : `${line} stroke="${underlay}" stroke-width="25" stroke-opacity=".92" stroke-linecap="round"/>
          ${line} data-album-connection="true" stroke="${routeInk}" stroke-width="14" stroke-linecap="round"
          ${length > 135 ? `stroke-dasharray="${number(step * 0.64)} ${number(step * 0.36)}" stroke-dashoffset="${number(step * 0.32)}"` : ""}/>`,
          },
        ];
      })
      .sort((a, b) => b.length - a.length);
    if (transport) {
      const position = segments
        .flatMap(({ pointAt }) => [0.39, 0.5, 0.66, 0.28, 0.78].map(pointAt))
        .find((point) => available(point, 56));
      if (position) {
        used.push({ ...position, radius: 56 });
        badges.push(`<g data-album-transport="${transport}" transform="translate(${position.x} ${position.y})">
          <rect x="-51" y="-51" width="102" height="102" rx="29" fill="${paper}" stroke="${paper}" stroke-width="14"/>
          <rect x="-51" y="-51" width="102" height="102" rx="29" fill="none" stroke="${badgeInk}" stroke-width="5"/>
          ${transportIcon(transport, 0, 0, badgeInk, 76)}</g>`);
      }
    }
    for (const { length, svg, angle, pointAt } of segments) {
      if (!svg || length < 248) continue;
      const position = [0.68, 0.56, 0.28, 0.8].map(pointAt).find((point) => available(point, 36));
      if (!position) continue;
      used.push({ ...position, radius: 36 });
      arrows.push(`<path d="M-27 -25L34 0 -27 25 -16 0Z" fill="${routeInk}" stroke="${underlay}" stroke-width="5"
        stroke-linejoin="round" transform="translate(${position.x} ${position.y}) rotate(${angle})"/>`);
    }
    return segments.map(({ svg }) => svg);
  });
  return lines.join("") + arrows.join("") + badges.join("");
}

const markerOffsets: Pixel[] = [
  { x: 0, y: 0 },
  ...[1, 1.7, 2.4, 3.2, 4.1].flatMap((radius) =>
    Array.from({ length: 8 }, (_, index) => ({
      x: radius * Math.cos((index * Math.PI) / 4),
      y: radius * Math.sin((index * Math.PI) / 4),
    })),
  ),
];

function albumMarkers(
  input: MapAlbumArtworkInput,
  stops: readonly MapAlbumStop[],
  bounds: MapBounds,
  frame: Frame,
  { mapInk, paper, routeInk, labelInk, labelHalo }: Palette,
) {
  const mapOnly = stops.length > 0 && (input.fullBleed || input.showStopsList === false);
  const markerStyle = stops.length && !mapOnly ? "standard" : (input.markerStyle ?? "standard");
  const markerNumbers = new Map<string, number>();
  if (markerStyle === "none")
    return { svg: "", markerNumbers, positions: [], labelBoxes: [], hasGroupedStops: false };
  const points: (AlbumPoint & { label: string; stop?: MapAlbumStop })[] = stops.length
    ? stops.map((stop) => ({ ...stop, label: String(stop.number), stop }))
    : (input.points ?? []).map((point, index) => ({
        ...point,
        label: String(point.count ?? index + 1),
      }));
  const radius = number(
    ((markerStyle === "dots" ? 22 : mapOnly ? 34 : points.length > 100 ? 30 : 41) *
      clamp(input.markerScale ?? 100, 70, 140)) /
      100,
  );
  const placed: Pixel[] = [];
  const center = (bounds.west + bounds.east) / 2;
  const color = stops.length ? routeInk : mapInk;
  const markerInk = readableOn(color, paper);
  const ring = contrast(paper, color) >= 3 ? "" : `stroke="${markerInk}" stroke-width="14"`;
  const groups: { origin: Pixel; members: typeof points }[] = [];
  for (const point of points) {
    const origin = mapPixel(bounds, frame, nearLongitude(point.longitude, center), point.latitude);
    if (!inside(origin, frame)) continue;
    const close =
      point.stop &&
      groups.find(
        ({ origin: other }) =>
          Math.hypot(origin.x - other.x, origin.y - other.y) < Math.max(38, radius * 1.5),
      );
    if (close) close.members.push(point);
    else groups.push({ origin, members: [point] });
  }

  // Preserve the actual endpoints when a crop removes part of a journey.
  const markEnds =
    mapOnly &&
    markerStyle === "standard" &&
    input.showRoute !== false &&
    Boolean(input.connections?.length) &&
    groups.length > 1;
  const labels: { x: number; y: number; title: string; visits: number }[] = [];
  const svg = groups
    .map(({ members, origin }) => {
      const first = members[0];
      const visits = members.length;
      if (!mapOnly && first.stop) {
        const number = first.stop.number;
        for (const { stop } of members.slice(1)) if (stop) markerNumbers.set(stop.id, number);
      }
      const labeled = mapOnly
        ? visits > 1
          ? String(visits)
          : ""
        : visits > 1
          ? `${first.label}+`
          : first.label;
      const label = markerStyle === "dots" ? "" : labeled;
      const candidate = markerOffsets
        .map((offset) => ({
          x: origin.x + offset.x * radius * 2.22,
          y: origin.y + offset.y * radius * 2.22,
        }))
        .find(
          (position) =>
            inside(position, frame, radius + 10) &&
            placed.every(
              (other) => Math.hypot(position.x - other.x, position.y - other.y) >= radius * 2.18,
            ),
        ) ?? {
        x: clamp(origin.x, frame.x + radius + 10, frame.x + frame.width - radius - 10),
        y: clamp(origin.y, frame.y + radius + 10, frame.y + frame.height - radius - 10),
      };
      placed.push(candidate);
      const { x, y } = candidate;
      const renamed = members.find(({ stop }) => stop?.customPlaceName);
      const placeName = renamed?.placeName ?? first.placeName;
      if (
        (!stops.length || mapOnly) &&
        input.showPlaceNames !== false &&
        placeName &&
        (renamed || members.every((point) => point.placeName === placeName))
      ) {
        labels.push({ x, y, title: placeName, visits });
      }
      const fontSize = Math.min(radius * 1.18, (radius * 2.55) / label.length);
      const grouped =
        visits > 1
          ? ` data-album-visits="${members.map(({ stop }) => stop?.number).join(",")}"`
          : "";
      const finish = markEnds && !label && first.stop === input.stops?.[input.stops.length - 1];
      const start = markEnds && !label && first.stop === input.stops?.[0];
      const symbol = finish
        ? `<path data-album-finish="true" transform="translate(${number(x)} ${number(y)}) scale(${number(radius / 34)})" fill="${markerInk}" d="M-14 -19H-9V19H-14Z M-9 -19H18L10 -9 18 2H-9Z"/>`
        : !label && markerStyle !== "dots"
          ? `<circle cx="${number(x)}" cy="${number(y)}" r="${number(radius * (start ? 0.53 : 0.31))}" fill="${markerInk}"/>`
          : "";
      return `<g data-album-marker="${xml(first.label)}"${grouped}>
      ${x !== origin.x || y !== origin.y ? `<line x1="${number(origin.x)}" y1="${number(origin.y)}" x2="${number(x)}" y2="${number(y)}" stroke="${color}" stroke-width="4"/>` : ""}
      ${ring ? `<circle cx="${number(x)}" cy="${number(y)}" r="${radius}" fill="none" ${ring}/>` : ""}
      <circle cx="${number(x)}" cy="${number(y)}" r="${radius}" fill="${color}" stroke="${paper}" stroke-width="7"/>
      ${symbol}
      ${label ? text(x, y + fontSize * 0.34, label, `fill="${markerInk}" text-anchor="middle" font-family="${sans}" font-weight="700" font-size="${number(fontSize)}"`) : ""}
    </g>`;
    })
    .join("");
  // Try the side facing away from the route and book fold before allowing an overlap.
  const routes =
    input.showRoute === false || !labels.length
      ? []
      : (input.connections ?? []).map(({ from, to }) => {
          const start = nearLongitude(from.longitude, center);
          return [
            mapPixel(bounds, frame, start, from.latitude),
            mapPixel(bounds, frame, start + direction(from.longitude, to.longitude), to.latitude),
          ] as const;
        });
  const labelSize = labels.length <= 12 ? 56 : 44;
  const labelBoxes: Frame[] = [];
  const placeLabels = labels
    .sort((a, b) => b.visits - a.visits)
    .map(({ x, y, title }) => {
      const width = textWidth(title, labelSize) + 16;
      const height = labelSize + 8;
      const offsets = [
        { x: x + radius + 12, y: y - height / 2 },
        { x: x - radius - width - 12, y: y - height / 2 },
        { x: x - width / 2, y: y + radius + 12 },
        { x: x - width / 2, y: y - radius - height - 12 },
        // Leave room for labels above a sloping line, including beside a spread's fold.
        { x: x - radius, y: y - radius - height - 22 },
        { x: x + radius - width, y: y - radius - height - 22 },
        { x: x - radius, y: y + radius + 22 },
        { x: x + radius - width, y: y + radius + 22 },
        { x: x - width - radius, y: y - radius - height },
        { x: x + radius, y: y - radius - height },
        { x: x - width - radius, y: y + radius },
        { x: x + radius, y: y + radius },
      ];
      const candidates = offsets.filter(
        (point) =>
          inside(point, frame, 6) &&
          inside({ x: point.x + width, y: point.y + height }, frame, 6) &&
          placed.every(
            (marker) =>
              marker.x + radius < point.x ||
              marker.x - radius > point.x + width ||
              marker.y + radius < point.y ||
              marker.y - radius > point.y + height,
          ) &&
          labelBoxes.every(
            (box) =>
              box.x + box.width < point.x ||
              box.x > point.x + width ||
              box.y + box.height < point.y ||
              box.y > point.y + height,
          ),
      );
      const fold = frame.x + frame.width / 2;
      const safe = candidates.filter(
        (point) =>
          input.format !== "book-spread" || point.x + width < fold - 80 || point.x > fold + 80,
      );
      const preferred = safe.length ? safe : candidates;
      const position =
        preferred.find(
          (point) =>
            !routes.some(([start, end]) =>
              clipLine(start, end, {
                x: point.x - 15,
                y: point.y - 15,
                width: width + 30,
                height: height + 30,
              }),
            ),
        ) ?? preferred[0];
      if (!position) return "";
      labelBoxes.push({ ...position, width, height });
      return text(
        position.x + width / 2,
        position.y + height / 2 + labelSize * 0.34,
        title,
        `data-album-place-label="true" text-anchor="middle" fill="${labelInk}"
      paint-order="stroke" stroke="${labelHalo}" stroke-width="13" stroke-linejoin="round" font-family="${sans}"
      font-size="${labelSize}" font-weight="700"`,
      );
    })
    .join("");
  return {
    svg: svg + placeLabels,
    markerNumbers,
    labelBoxes,
    positions: placed.map((position) => ({ ...position, radius })),
    hasGroupedStops: groups.some(({ members }) => members.length > 1),
  };
}

function countryNames(
  bounds: MapBounds,
  frame: Frame,
  markers: readonly (Pixel & { radius: number })[],
  { labelInk, labelHalo }: Palette,
) {
  const center = (bounds.west + bounds.east) / 2;
  const zoom = 360 / (bounds.east - bounds.west);
  const used = markers.map(({ x, y, radius }) => ({
    left: x - radius - 12,
    right: x + radius + 12,
    top: y - radius - 12,
    bottom: y + radius + 12,
  }));
  return [...countries]
    .sort((left, right) => right.priority - left.priority)
    .map((country) => {
      if (country.minZoom > zoom * 1.35) return "";
      const { x, y } = mapPixel(
        bounds,
        frame,
        nearLongitude(country.longitude, center),
        country.latitude,
      );
      const halfWidth = textWidth(country.label, 35) / 2 + 11;
      const box = { left: x - halfWidth, right: x + halfWidth, top: y - 22, bottom: y + 22 };
      if (
        !inside({ x: box.left, y: box.top }, frame, 11) ||
        !inside({ x: box.right, y: box.bottom }, frame, 11)
      )
        return "";
      if (
        used.some(
          (area) =>
            box.left < area.right &&
            box.right > area.left &&
            box.top < area.bottom &&
            box.bottom > area.top,
        )
      )
        return "";
      used.push(box);
      return text(
        x,
        y + 11,
        country.label,
        `fill="${labelInk}" paint-order="stroke" stroke="${labelHalo}" stroke-width="6"
      stroke-linejoin="round" text-anchor="middle" font-family="${sans}" font-weight="600" font-size="35"`,
      );
    })
    .join("");
}

const embeddedRasters = new Map<"landscape" | "satellite", Promise<string>>();

async function embedMapRaster(style: "landscape" | "satellite") {
  const asset = style === "satellite" ? satelliteSource.path : "map/world-relief.webp";
  const response = await fetch(new URL(asset, document.baseURI));
  if (!response.ok) throw new Error("Die Kartenebene konnte nicht geladen werden.");
  const data = await response.blob();
  const url = URL.createObjectURL(data);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
  } finally {
    URL.revokeObjectURL(url);
  }
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error("Die Kartenebene konnte nicht gelesen werden."));
    reader.readAsDataURL(new Blob([data], { type: "image/webp" }));
  });
}

function readMapRaster(style: "landscape" | "satellite") {
  const cached = embeddedRasters.get(style);
  if (cached) return cached;
  const embedded = embedMapRaster(style).catch((error) => {
    embeddedRasters.delete(style);
    throw error;
  });
  embeddedRasters.set(style, embedded);
  return embedded;
}

const streetCredit = [
  streetAttribution[0].label,
  streetAttribution[0].url.replace("https://www.", ""),
  ...streetAttribution.slice(1).map(({ label }) => label),
].join(" · ");
const onlineSatelliteCredits = [
  "EOxCloudless · EOX IT Services GmbH · cloudless.eox.at",
  "Modifizierte Copernicus-Sentinel-Daten 2016/2017 · Ausschnitt bearbeitet",
  "CC BY 4.0 · creativecommons.org/licenses/by/4.0",
];

function wrapCredits(lines: string[], width: number, fontSize: number) {
  return lines.flatMap((line) => {
    const wrapped: string[] = [];
    let current = "";
    for (const word of line.split(" ")) {
      const next = current ? `${current} ${word}` : word;
      if (current && textWidth(next, fontSize) > width) {
        wrapped.push(current);
        current = word;
      } else {
        current = next;
      }
    }
    if (current) wrapped.push(current);
    return wrapped;
  });
}
const printStreetLayers: [StreetPath, string, number][] = [
  ["green", "#a3b58b", 0],
  ["water", "#a9c5d0", 0],
  ["building", "#bcb1a3", 0],
  ["waterway", "#82aab9", 2],
  ["rail", "#746968", 2],
  ["trail", "#b0a99b", 2],
  ["street", "#f7f3e7", 4],
  ["mainRoad", "#d5a467", 8],
];

function printStreetArtwork(
  tiles: StreetTileData[],
  bounds: MapBounds,
  frame: Frame,
  palette: Palette,
  markers: readonly (Pixel & { radius: number })[],
) {
  const scaleX = (frame.width * 360) / (1000 * (bounds.east - bounds.west));
  const scaleY = (frame.height * 180) / (500 * (bounds.north - bounds.south));
  const tilesInFrame = tiles
    .filter(({ paths }) => Object.keys(paths).length)
    .map(({ rectangle, paths }, index) => {
      const longitude = ((rectangle.x + rectangle.width / 2) * 360) / 1000 - 180;
      const wrapped = nearLongitude(longitude, (bounds.west + bounds.east) / 2) - longitude;
      const origin = mapPixel(bounds, frame, -180 + wrapped, 90);
      const clip = `album-street-${index}`;
      return `<g transform="translate(${origin.x} ${origin.y}) scale(${scaleX} ${scaleY})">
      <defs><clipPath id="${clip}"><rect x="${rectangle.x}" y="${rectangle.y}" width="${rectangle.width}" height="${rectangle.height}"/></clipPath></defs>
      <g clip-path="url(#${clip})">${printStreetLayers
        .map(([kind, color, width]) => {
          const path = paths[kind];
          if (!path) return "";
          const attributes = `data-album-street-kind="${kind}" d="${path}"`;
          // Atlas units must scale into drawing units before the SVG scales to output DPI.
          return width
            ? `<path ${attributes} fill="none" stroke="${color}" stroke-width="${width / scaleX}" stroke-linecap="round"/>`
            : `<path ${attributes} fill="${color}" fill-opacity=".72" fill-rule="evenodd"/>`;
        })
        .join("")}</g></g>`;
    })
    .join("");
  const boxes = markers.map(({ x, y, radius }) => ({
    left: x - radius - 36,
    right: x + radius + 36,
    top: y - radius - 12,
    bottom: y + radius + 12,
  }));
  const names = new Set<string>();
  const labels: string[] = [];
  const center = (bounds.west + bounds.east) / 2;
  for (const label of tiles
    .flatMap((tile) => tile.labels)
    .sort((a, b) => b.priority - a.priority)) {
    if (names.has(label.name) || (label.priority < 1 && bounds.east - bounds.west > 0.16)) continue;
    const pos = mapPixel(
      bounds,
      frame,
      nearLongitude((label.x * 360) / 1000 - 180, center),
      90 - (label.y * 180) / 500,
    );
    const font = label.priority > 1 ? 36 : 28;
    const half = textWidth(label.name, font) / 2 + 8;
    const box = { left: pos.x - half, right: pos.x + half, top: pos.y - font, bottom: pos.y + 8 };
    if (
      box.left < frame.x ||
      box.top < frame.y ||
      box.right > frame.x + frame.width ||
      box.bottom > frame.y + frame.height ||
      boxes.some(
        (other) =>
          box.left < other.right &&
          box.right > other.left &&
          box.top < other.bottom &&
          box.bottom > other.top,
      )
    )
      continue;
    boxes.push(box);
    names.add(label.name);
    labels.push(
      text(
        pos.x,
        pos.y,
        label.name,
        `fill="${palette.ink}" stroke="${palette.paper}" stroke-width="5"
      stroke-linejoin="round" paint-order="stroke" font-family="${sans}" font-size="${font}" text-anchor="middle"`,
      ),
    );
    if (labels.length >= 24) break;
  }
  return tilesInFrame || labels.length
    ? `<g data-album-online-detail="true">${tilesInFrame}${labels.join("")}</g>`
    : "";
}

export async function buildMapAlbumArtwork(input: MapAlbumArtworkInput): Promise<MapAlbumPage[]> {
  const dpi = input.dpi ?? 300;
  const size = albumOutputSize(input.format, dpi, input.dimensions);
  if (!size) throw new Error("Die Bildgröße wird nicht unterstützt.");
  const layout = drawingLayout(input.format, size, input.formatting?.margins);
  const palette = artworkPalette(input);
  const { width, height, margin, mapHeight } = layout;
  const allStops = input.stops ?? [];
  const transportOnly = input.showStopsList === false;
  const connections = input.connections ?? [];
  const defaultSubject =
    input.fitJourney && (allStops.length || connections.length)
      ? fitAlbumJourney(allStops, connections, input.journeyPadding)
      : input.bounds;
  const framing = input.framing ?? defaultAlbumFraming;
  const adjusted = framing.zoom !== 100 || framing.horizontal !== 0 || framing.vertical !== 0;
  const rawSubject = adjusted ? adjustAlbumBounds(defaultSubject, framing) : defaultSubject;
  const wraps = rawSubject.west > rawSubject.east;
  const subject = wraps ? { ...rawSubject, east: rawSubject.east + 360 } : rawSubject;
  const subjectCenter = (subject.west + subject.east) / 2;
  const cropJourney = (adjusted || input.fitJourney === false) && allStops.length > 0;
  const withinSubject = ({ latitude, longitude }: AlbumPosition) => {
    const x = nearLongitude(longitude, subjectCenter);
    const tolerance = 1e-9;
    return (
      x >= subject.west - tolerance &&
      x <= subject.east + tolerance &&
      latitude >= subject.south - tolerance &&
      latitude <= subject.north + tolerance
    );
  };
  const stops = cropJourney ? allStops.filter(withinSubject) : allStops;
  const points = adjusted ? input.points?.filter(withinSubject) : input.points;
  const [{ default: land }, { default: borders }, { default: lakes }, { default: rivers }, raster] =
    await Promise.all([
      import("./world-detail-land.json"),
      import("./world-detail-borders.json"),
      import("./world-detail-lakes.json"),
      import("./world-detail-rivers.json"),
      input.style === "standard" ? Promise.resolve("") : readMapRaster(input.style).catch(() => ""),
    ]);
  const detail: Detail = { land, borders, lakes, rivers };
  const style = raster ? input.style : "standard";
  const frameWidth = width - 2 * margin;
  const satelliteLoader = input.style === "satellite" ? input.loadSatelliteDetails : undefined;
  const creditWidthForLayout = input.fullBleed ? width - 126 : frameWidth;
  const creditSize = input.fullBleed ? 33 : 31;
  const extraCredits = wrapCredits(
    [
      ...(style === "satellite" ? [`Satellitenbild von ${satelliteSource.name}`] : []),
      ...(input.loadDetails ? [streetCredit] : []),
      ...(satelliteLoader ? onlineSatelliteCredits : []),
    ],
    creditWidthForLayout,
    creditSize,
  );
  const footerExtra = Math.max(0, extraCredits.length - 1) * 38;
  const head = header(input, layout, palette);
  const columns = input.formatting?.listColumns ?? 2;
  const availableRows = Math.max(
    1,
    Math.floor((height - 305 - footerExtra - head.mapTop - mapHeight) / 112),
  );
  const firstStops = Math.min(availableRows, Math.ceil(layout.firstStops / 2)) * columns;
  const continuedStops =
    Math.min(Math.ceil(layout.continuedStops / 2), Math.floor((height - 299 - head.mapTop) / 112)) *
    columns;
  const listedStops = input.fullBleed || transportOnly ? [] : stops;
  const modes = new Map<AlbumTransport, number>();
  if (transportOnly && !input.fullBleed) {
    for (const { arrivalMode } of stops) {
      if (arrivalMode) modes.set(arrivalMode, (modes.get(arrivalMode) ?? 0) + 1);
    }
  }
  const availableHeight = height - head.mapTop - 245 - footerExtra - (modes.size ? 86 : 0);
  const coverRows = Math.ceil(Math.min(listedStops.length, firstStops) / columns);
  const frameHeight = coverRows
    ? Math.max(mapHeight, Math.min(frameWidth * 1.05, availableHeight - 72 - coverRows * 142))
    : Math.min(availableHeight, frameWidth * (allStops.length ? 1.15 : 0.95));
  const frameArea = input.fullBleed
    ? { x: 0, y: 0, width, height }
    : {
        x: margin,
        y: number(head.mapTop + (listedStops.length ? 0 : (availableHeight - frameHeight) * 0.38)),
        width: frameWidth,
        height: number(frameHeight),
      };
  const padding = clamp(input.contextPercent ?? (input.wideFrame ? 52 : 0), 0, 100) / 200;
  const longitudePadding = (subject.east - subject.west) * padding;
  const latitudePadding = (subject.north - subject.south) * padding;
  const bounds = fitFrame(
    {
      west:
        input.fitJourney || wraps || subject.west < -180
          ? subject.west - longitudePadding
          : Math.max(-180, subject.west - longitudePadding),
      east:
        input.fitJourney || wraps || subject.east > 180
          ? subject.east + longitudePadding
          : Math.min(180, subject.east + longitudePadding),
      south: Math.max(-90, subject.south - latitudePadding),
      north: Math.min(90, subject.north + latitudePadding),
    },
    frameArea,
  );
  const scale = Math.min(
    frameArea.width / (bounds.east - bounds.west),
    frameArea.height / (bounds.north - bounds.south),
  );
  const fittedWidth = (bounds.east - bounds.west) * scale;
  const fittedHeight = (bounds.north - bounds.south) * scale;
  const frame = {
    x: number(frameArea.x + (frameArea.width - fittedWidth) / 2),
    y: number(frameArea.y + (frameArea.height - fittedHeight) / 2),
    width: number(fittedWidth),
    height: number(fittedHeight),
  };
  const printSize = {
    width: (frame.width * size.width) / width,
    height: (frame.height * size.height) / height,
  };
  const canLoadStreet =
    input.loadDetails && bounds.east - bounds.west <= 2 && bounds.north - bounds.south <= 2;
  const [loadedStreet, loadedSatellite, loadedRelief] = await Promise.all([
    canLoadStreet ? input.loadDetails?.(bounds, printSize) : undefined,
    satelliteLoader?.(bounds, printSize),
    input.style === "landscape" ? input.loadReliefDetails?.(bounds, printSize) : undefined,
  ]);
  const satelliteTiles = loadedSatellite?.tiles ?? [];
  const hasOnlineSatellite = satelliteTiles.length > 0;
  const mapPalette =
    style === "satellite" || hasOnlineSatellite
      ? { ...palette, labelInk: "#f4f0de", labelHalo: "#17211b" }
      : palette;
  const markers = albumMarkers({ ...input, points }, stops, bounds, frame, mapPalette);
  const cropStart = mapPixel(bounds, frame, subject.west, subject.north);
  const cropEnd = mapPixel(bounds, frame, subject.east, subject.south);
  const clipFrame = cropJourney
    ? { ...cropStart, width: cropEnd.x - cropStart.x, height: cropEnd.y - cropStart.y }
    : frame;
  const streetArtwork = loadedStreet
    ? printStreetArtwork(loadedStreet.tiles, bounds, frame, palette, markers.positions)
    : "";
  const onlineDetail = input.loadDetails
    ? !loadedStreet
      ? "wide"
      : !loadedStreet.tiles.length
        ? "unavailable"
        : loadedStreet.partial
          ? "partial"
          : "ready"
    : undefined;
  const credits = wrapCredits(
    [
      ...(style === "satellite" ? [`Satellitenbild von ${satelliteSource.name}`] : []),
      ...(streetArtwork ? [streetCredit] : []),
      ...(hasOnlineSatellite ? onlineSatelliteCredits : []),
    ],
    creditWidthForLayout,
    creditSize,
  );
  const mapStatus = {
    onlineDetail,
    landscapeFallback: input.style === "landscape" && !raster && loadedRelief?.status !== "ready",
    satelliteFallback:
      input.style === "satellite" && !raster && loadedSatellite?.status !== "ready",
    onlineSatellite: loadedSatellite?.status,
    printRelief:
      input.style === "landscape" && input.loadReliefDetails
        ? (loadedRelief?.status ?? "unavailable")
        : undefined,
    printReliefLimited: Boolean(loadedRelief?.tiles.length && loadedRelief.limited),
    satelliteResolutionLimited: hasOnlineSatellite && Boolean(loadedSatellite?.limited),
    satelliteSoftAtPrintScale:
      style === "satellite" &&
      loadedSatellite?.status !== "ready" &&
      Math.max(
        printSize.width / (bounds.east - bounds.west),
        printSize.height / (bounds.north - bounds.south),
      ) > 30,
  } satisfies Partial<MapAlbumPage>;
  // One continuous wash across a spread, underneath all lettering and route symbols.
  // Leave photographic tiles and explicitly selected swatches untouched.
  const wash =
    style !== "satellite" && !hasOnlineSatellite && !input.colors?.land && !input.colors?.water
      ? `<defs><linearGradient id="album-light" x1="0%" y1="0%" x2="65%" y2="100%">
          <stop stop-color="${palette.paper}" stop-opacity=".24"/>
          <stop offset=".48" stop-color="${palette.paper}" stop-opacity="0"/>
          <stop offset="1" stop-color="${palette.shore}" stop-opacity=".16"/>
        </linearGradient></defs>
        ${frameShape(frame, 'fill="url(#album-light)"', false)}`
      : "";
  const plate = `<defs><clipPath id="album-map-clip">${frameShape(frame, "", !input.fullBleed)}</clipPath></defs>
    <g clip-path="url(#album-map-clip)">
      ${baseMap(detail, frame, bounds, style, raster, mapPalette, satelliteTiles, loadedRelief?.tiles)}${wash}${streetArtwork}
      ${input.showCountryNames ? countryNames(bounds, frame, markers.positions, mapPalette) : ""}
      ${input.showRoute === false ? "" : journeyLines(connections, bounds, frame, palette, clipFrame, markers)}${markers.svg}
    </g>
    ${input.fullBleed ? "" : frameShape(frame, `fill="none" stroke="${palette.rule}" stroke-width="3"`)}`;

  const foldMarkers =
    input.format === "book-spread"
      ? markers.positions.map(({ x, radius }) => ({ center: x / width, radius: radius / width }))
      : undefined;
  const sizeStatus = allStops.length
    ? { visibleStopCount: stops.length }
    : { visiblePhotoCount: points?.reduce((count, point) => count + (point.count ?? 1), 0) ?? 0 };
  if (input.fullBleed) {
    const creditLines = ["Kartendaten von Natural Earth", ...credits];
    const creditWidth = Math.max(...creditLines.map((line) => textWidth(line, creditSize))) + 42;
    const creditHeight = 58 + credits.length * 38;
    const corners = [
      { x: width - creditWidth - 42, y: height - creditHeight - 42 },
      { x: 42, y: height - creditHeight - 42 },
      { x: width - creditWidth - 42, y: 42 },
      { x: 42, y: 42 },
    ];
    const { x: creditX, y: creditY } =
      corners.find(({ x, y }) =>
        markers.positions.every(
          (marker) =>
            marker.x + marker.radius < x ||
            marker.x - marker.radius > x + creditWidth ||
            marker.y + marker.radius < y ||
            marker.y - marker.radius > y + creditHeight,
        ),
      ) ?? corners[0];
    const creditStyle = `fill="${palette.ink}" font-family="${sans}" font-size="33"`;
    const svg = albumPageSvg(
      size,
      layout,
      input.title,
      `
      <rect data-album-bleed="true" width="${width}" height="${height}" fill="${mapPalette.sea}"/>
      ${plate}
      <g><rect x="${number(creditX)}" y="${creditY}" width="${number(creditWidth)}" height="${creditHeight}" rx="8" fill="${palette.paper}" fill-opacity=".94"/>
        ${creditLines.map((line, index) => text(creditX + 21, creditY + 39 + index * 38, line, creditStyle)).join("")}</g>`,
    );
    return [{ svg, ...size, dpi, number: 1, total: 1, ...sizeStatus, ...mapStatus, foldMarkers }];
  }

  const groups = [listedStops.slice(0, firstStops)];
  for (let start = firstStops; start < listedStops.length; start += continuedStops)
    groups.push(listedStops.slice(start, start + continuedStops));

  return groups.map((group, index) => {
    const continuation = index > 0;
    const listTop = continuation ? head.mapTop + 35 : frameArea.y + frameArea.height + 41;
    const grouped = markers.markerNumbers.size > 0;
    const markerLegend = allStops.length
      ? grouped
        ? "+ Mehrere Stopps am selben Ort"
        : transportOnly && input.markerStyle !== "dots" && markers.hasGroupedStops
          ? "Anzahl der Stopps je Ort"
          : ""
      : points?.length && input.markerStyle !== "dots" && input.markerStyle !== "none"
        ? "Anzahl der Fotos je Ort"
        : "";
    const showLineKey = !continuation && connections.length > 0 && input.showRoute !== false;
    const legend = continuation
      ? ""
      : [showLineKey && "Luftlinie", markerLegend].filter(Boolean).join(" · ");
    const pageNumber = groups.length > 1 ? `${index + 1} / ${groups.length}` : "";
    const footerLines = continuation ? [] : credits;
    const footerBaseline = height - Math.max(92, 47 + footerLines.length * 38);
    const footerRule = Math.min(height - 147, footerBaseline - 18);
    const footerText = `fill="${palette.muted}" font-family="${sans}" font-size="31"`;
    const legendX = margin + 570;
    const legendTextX = legendX + (showLineKey ? 134 : 0);
    const legendFont = Math.min(
      34,
      (width - margin - legendTextX - 530) / Math.max(1, textWidth(legend, 1)),
    );
    const keyColor = readableOn(palette.paper, palette.routeInk, 3);
    const footer = `<line x1="${margin}" x2="${width - margin}" y1="${footerRule}" y2="${footerRule}" stroke="${palette.rule}" stroke-width="2"/>
      ${text(margin, footerBaseline, continuation ? "Fotokarte · Stationen" : "Kartendaten von Natural Earth", footerText)}
      ${showLineKey ? `<g transform="translate(${legendX} ${footerBaseline - 11})"><path d="M0 0H89" stroke="${keyColor}" stroke-dasharray="21 15" stroke-width="9" stroke-linecap="round"/><path d="M80 -15L115 0 80 15 89 0Z" fill="${keyColor}"/></g>` : ""}
      ${legend ? text(legendTextX, footerBaseline, legend, `fill="${palette.ink}" font-family="${sans}" font-size="${number(legendFont)}" font-weight="600"`) : ""}
      ${!pageNumber ? scaleBar(bounds, frame, width - margin, footerBaseline, palette) : ""}
      ${footerLines.map((line, lineIndex) => text(margin, height - 47 - (footerLines.length - lineIndex - 1) * 38, line, footerText)).join("")}
      ${pageNumber ? text(width - margin, footerBaseline, pageNumber, `fill="${palette.ink}" font-family="${sans}" font-size="31" text-anchor="end"`) : ""}`;
    const svg = albumPageSvg(
      size,
      layout,
      input.title,
      `
      ${head.svg}${index === 0 ? plate : ""}${transportKey(modes, layout, footerRule - 88, palette)}${stationList(
        group,
        layout,
        listTop,
        footerRule - 30,
        continuation,
        palette,
        markers.markerNumbers,
        input.formatting,
      )}${footer}`,
    );
    return {
      svg,
      ...size,
      dpi,
      number: index + 1,
      total: groups.length,
      ...(!continuation && mapStatus),
      ...sizeStatus,
      foldMarkers: continuation ? undefined : foldMarkers,
    };
  });
}

function densityChunk(dpi: AlbumDpi) {
  const chunk = new Uint8Array(21);
  const view = new DataView(chunk.buffer);
  view.setUint32(0, 9);
  chunk.set([112, 72, 89, 115], 4); // pHYs
  const printerPixelsPerMeter = Math.round(dpi / 0.0254);
  view.setUint32(8, printerPixelsPerMeter);
  view.setUint32(12, printerPixelsPerMeter);
  chunk[16] = 1;
  let crc = 0xffffffff;
  for (const byte of chunk.subarray(4, 17)) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  view.setUint32(17, crc ^ 0xffffffff);
  return chunk;
}

/** Set the PNG pixel density so print applications use the intended dimensions. */
export async function setMapAlbumPngDensity(png: Blob, dpi: AlbumDpi = 300): Promise<Blob> {
  const data = await png.arrayBuffer();
  const view = new DataView(data);
  const chunks: BlobPart[] = [png.slice(0, 8)];
  for (let offset = 8; offset + 12 <= data.byteLength;) {
    const length = view.getUint32(offset);
    const type = view.getUint32(offset + 4);
    const end = offset + 12 + length;
    if (end > data.byteLength) throw new Error("Die PNG-Datei ist unvollständig.");
    if (type !== 0x70485973) chunks.push(png.slice(offset, end)); // pHYs
    if (type === 0x49484452) chunks.push(densityChunk(dpi)); // IHDR
    offset = end;
  }
  return new Blob(chunks, { type: "image/png" });
}

export async function mapAlbumPageToPng(page: MapAlbumPage): Promise<Blob> {
  const url = URL.createObjectURL(new Blob([page.svg], { type: "image/svg+xml;charset=utf-8" }));
  const canvas = document.createElement("canvas");
  canvas.width = page.width;
  canvas.height = page.height;
  let png: Blob;
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Das Bild konnte nicht gerendert werden.");
    context.drawImage(image, 0, 0);
    png = await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((blob) => {
        if (blob) resolve(blob);
        else reject(new Error("Die PNG-Datei konnte nicht erstellt werden."));
      }, "image/png"),
    );
  } finally {
    URL.revokeObjectURL(url);
    canvas.width = 0;
    canvas.height = 0;
  }
  return setMapAlbumPngDensity(png, page.dpi);
}
