import { downloadFile, pngBase64, type NativeSaveResult } from "../../utils/fileExport";
import { Icon } from "../shared/Icon";
import SearchField from "../shared/SearchField";
import { ModeSwitch } from "../shared/ModeSwitch";
import ActionPopover from "../shared/ActionPopover";
import { loadStreetTiles, visiblePrintStreetTiles, type StreetTileData } from "./streetTiles";
import { loadPrintRaster, loadPrintRelief } from "./MapPrintRaster";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { createPortal } from "react-dom";
import { useModalFocus } from "../../hooks/useModalFocus";
import { beginOperationActivity } from "../import/operationActivity";
import { mapViewportWidth, subscribeToMapViewport } from "./mapViewport";
import { API_BASE, fetchMapPoints, fetchSelectedMapPoints, type MapPoint } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import type { Journey, JourneyDetail } from "./mapData";
import {
  describeJourneyPlaces,
  findNearbyPlace,
  loadJourneyPlaces,
  type JourneyPlace,
} from "./journeyPlaces";
import { journeyStopLabel } from "./MapJourney";
import {
  fetchMapDraftSource,
  readMapBounds,
  readMapDraftSource,
  type MapDraftSource,
} from "./mapDraftSource";
import { journeyTransportSuggestion } from "./journeyTransport";
import { JourneyTransportIcon } from "./JourneyTransportIcon";
import {
  albumAccents,
  albumBookDimensions,
  albumDensities,
  albumOutputSize,
  albumPaletteColors,
  albumPhotoQueryBounds,
  albumStopAnchors,
  albumTransports,
  buildMapAlbumArtwork,
  defaultAlbumFraming,
  mapAlbumPageToPng,
  normalizeAlbumColor,
  readAlbumStopAnchors,
  readAlbumStopOverrides,
  resolveAlbumAnnotations,
  MAX_ALBUM_STOP_OVERRIDES,
  type AlbumAccent,
  type AlbumCustomColors,
  type AlbumDpi,
  type AlbumStopAnchors,
  type AlbumStopOverride,
  type AlbumStopOverrides,
  type AlbumDimensions,
  type AlbumFormat,
  type AlbumFormatting,
  type AlbumFraming,
  type AlbumMarkerStyle,
  type AlbumPalette,
  type AlbumTransport,
  type MapAlbumPage,
} from "./MapAlbumArtwork";
import type { MapBounds, MapStyle } from "./WorldMap";
import {
  archiveMapAlbumPages,
  MAX_ALBUM_ARCHIVE_BYTES,
  MAX_ALBUM_ARCHIVE_PAGES,
  MAX_ALBUM_PAGE_BYTES,
} from "./mapAlbumArchive";
import satelliteSource from "./world-satellite.json";
import "./MapAlbumDialog.css";

export interface MapAlbumOpening {
  bounds: MapBounds;
  viewport: MapBounds;
  hasSelection: boolean;
  /** Only favorites, carried over from the map filter. */
  favoritesOnly?: true;
  style: MapStyle;
  showCountryNames: boolean;
  fromDate: string;
  toDate: string;
  scopeTitle?: string;
  locationPhotoIds?: number[];
  journey?: Journey;
  journeyDetail?: JourneyDetail;
  albumId?: string;
  draft?: unknown;
  source?: MapDraftSource;
  replaySource?: boolean;
}

type AlbumLayout = "map" | "list" | "bleed";

export interface AlbumDraft {
  version: 1;
  title: string;
  subtitle: string;
  format: AlbumFormat;
  foldGuide?: boolean;
  foldWidth?: number;
  dimensions: AlbumDimensions;
  dpi: AlbumDpi;
  palette: AlbumPalette;
  accent: AlbumAccent;
  colors: AlbumCustomColors;
  formatting: AlbumFormatting;
  contextPercent: number;
  markerScale: number;
  useViewport: boolean;
  viewportSnapshot?: MapBounds;
  source?: MapDraftSource;
  transports: Partial<Record<string, AlbumTransport>>;
  style: MapStyle;
  showNames: boolean;
  showPeriod: boolean;
  showStopsList: boolean;
  fullBleed: boolean;
  framing: AlbumFraming;
  markerStyle: AlbumMarkerStyle;
  showPlaceNames: boolean;
  showRoute: boolean;
  placeNames: Record<string, string>;
  stopAnchors?: AlbumStopAnchors;
  stopOverrides?: AlbumStopOverrides;
}

type AlbumData = { points?: MapPoint[]; places?: JourneyPlace[] };
type NativeAlbumSave = {
  save_album_png?: (name: string, data: string) => Promise<NativeSaveResult>;
  save_album_zip?: (name: string, pages: string[]) => Promise<NativeSaveResult>;
};
const dateFormatter = new Intl.DateTimeFormat("de-DE", { dateStyle: "long", timeZone: "UTC" });
const nominalPrintSizes: Record<string, readonly [number, number]> = {
  a4: [297, 210],
  portrait: [210, 297],
  square: [254, 254],
  "square-210": [210, 210],
  "square-300": [300, 300],
};
const millimeters = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 2 });
const MM_PER_INCH = 25.4;
const formatOptions = [
  ["book-landscape", "Fotobuch quer (28 × 21 cm)"],
  ["book-portrait", "Fotobuch hoch (21 × 28 cm)"],
  ["book-spread", "Doppelseite (56 × 21 cm)"],
  ["a4", "A4 quer (29,7 × 21 cm)"],
  ["portrait", "A4 hoch (21 × 29,7 cm)"],
  ["square-210", "Quadratisch (21 × 21 cm)"],
  ["square-300", "Quadratisch (30 × 30 cm)"],
  ["custom", "Eigene Größe"],
] as const;
const searchKey = (value: string) =>
  value
    .toLocaleLowerCase("de")
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "");
const colorFields = [
  ["paper", "Papierfarbe"],
  ["accent", "Akzentfarbe"],
  ["land", "Landfarbe"],
  ["water", "Wasserfarbe"],
] as const;
const recommendedDesign = {
  format: "book-landscape",
  layout: "map",
  palette: "sand",
  style: "landscape",
  dpi: 300,
  showCountryNames: false,
} as const;
const defaultCustomDimensions = { width: 3000, height: 3000 };
const foldWidthSettings = { min: 4, max: 30, step: 2, defaultValue: 12 };
const normalizedColors = (colors?: AlbumCustomColors): AlbumCustomColors =>
  Object.fromEntries(
    colorFields.flatMap(([field]) => {
      const value = colors?.[field];
      const normalized = typeof value === "string" ? normalizeAlbumColor(value) : undefined;
      return normalized ? [[field, normalized]] : [];
    }),
  );
const day = (value: string) => dateFormatter.format(new Date(value.slice(0, 10) + "T12:00:00Z"));
const legKey = (leg: { from_stop_id: string; to_stop_id: string }) =>
  `${leg.from_stop_id}:${leg.to_stop_id}`;
const isChoice = <Choice extends string>(
  choices: readonly Choice[],
  value: unknown,
): value is Choice => choices.some((choice) => choice === value);
const frameValue = (value: unknown, minimum: number, maximum: number, fallback: number) =>
  typeof value === "number" && Number.isFinite(value)
    ? Math.min(maximum, Math.max(minimum, Math.round(value)))
    : fallback;

function readAlbumDraft(value: unknown) {
  if (!value || typeof value !== "object" || !("version" in value) || value.version !== 1)
    return undefined;
  const draft = value as Partial<AlbumDraft>;
  const colors = normalizedColors(draft.colors);
  const transports = Object.fromEntries(
    Object.entries(draft.transports ?? {}).filter(
      ([key, value]) =>
        /^\d{1,19}:\d{1,19}$/.test(key) &&
        typeof value === "string" &&
        Object.prototype.hasOwnProperty.call(albumTransports, value),
    ),
  );
  const placeNames = Object.fromEntries(
    Object.entries(draft.placeNames ?? {}).flatMap(([id, name]) =>
      /^[0-9]{1,19}$/.test(id) && typeof name === "string" && name.trim()
        ? [[id, name.trim().slice(0, 60)]]
        : [],
    ),
  );
  const titleScale = draft.formatting?.titleScale;
  const formatting: AlbumFormatting = {
    typeface: draft.formatting?.typeface === "serif" ? "serif" : "sans",
    alignment: draft.formatting?.alignment === "center" ? "center" : "left",
    titleScale: frameValue(titleScale, 75, 130, 100),
    margins: isChoice(["narrow", "wide"], draft.formatting?.margins)
      ? draft.formatting.margins
      : "normal",
    listColumns: draft.formatting?.listColumns === 1 ? 1 : 2,
  };
  const dpi = draft.dpi && albumDensities.includes(draft.dpi) ? draft.dpi : 300;
  return {
    ...draft,
    colors,
    transports,
    formatting,
    dpi,
    placeNames,
    stopAnchors: readAlbumStopAnchors(draft.stopAnchors),
    stopOverrides: readAlbumStopOverrides(draft.stopOverrides),
    title: typeof draft.title === "string" ? draft.title.slice(0, 72) : undefined,
    subtitle: typeof draft.subtitle === "string" ? draft.subtitle.slice(0, 100) : undefined,
    format:
      draft.format === "square" ||
      isChoice(
        formatOptions.map(([value]) => value),
        draft.format,
      )
        ? draft.format
        : ("a4" as const),
    foldGuide: draft.foldGuide !== false,
    foldWidth: frameValue(
      draft.foldWidth,
      foldWidthSettings.min,
      foldWidthSettings.max,
      foldWidthSettings.defaultValue,
    ),
    dimensions: albumOutputSize("custom", dpi, draft.dimensions) ?? defaultCustomDimensions,
    style: isChoice(["standard", "landscape", "satellite"], draft.style) ? draft.style : undefined,
    palette: isChoice(["coast", "ink"], draft.palette) ? draft.palette : ("sand" as const),
    accent: isChoice(Object.keys(albumAccents) as AlbumAccent[], draft.accent)
      ? draft.accent
      : ("automatic" as const),
    contextPercent: frameValue(draft.contextPercent, 0, 100, 0),
    markerScale: frameValue(draft.markerScale, 70, 140, 100),
    useViewport: draft.useViewport === true,
    viewportSnapshot: readMapBounds(draft.viewportSnapshot),
    source: readMapDraftSource(draft.source),
    showNames: typeof draft.showNames === "boolean" ? draft.showNames : undefined,
    showPeriod: draft.showPeriod !== false,
    showStopsList: draft.showStopsList !== false,
    fullBleed: draft.fullBleed === true,
    framing: {
      zoom: frameValue(draft.framing?.zoom, 50, 400, 100),
      horizontal: frameValue(draft.framing?.horizontal, -200, 200, 0),
      vertical: frameValue(draft.framing?.vertical, -200, 200, 0),
    },
    markerStyle: isChoice(["dots", "none"], draft.markerStyle)
      ? draft.markerStyle
      : ("standard" as const),
    showPlaceNames: typeof draft.showPlaceNames === "boolean" ? draft.showPlaceNames : undefined,
    showRoute: draft.showRoute !== false,
  };
}

function albumPeriod(opening: MapAlbumOpening) {
  const { fromDate, toDate, journey } = opening;
  if (journey?.stops.length) {
    const observations = journey.stops
      .flatMap((stop) => [stop.start.slice(0, 10), stop.end.slice(0, 10)])
      .sort();
    const start = day(observations[0]);
    const end = day(observations[observations.length - 1]);
    return start === end ? start : `${start} – ${end}`;
  }
  if (fromDate && toDate)
    return fromDate === toDate ? day(fromDate) : `${day(fromDate)} – ${day(toDate)}`;
  if (fromDate) return `Ab ${day(fromDate)}`;
  if (toDate) return `Bis ${day(toDate)}`;
  return undefined;
}

export default function MapAlbumDialog({
  opening: initialOpening,
  onClose,
  onSaveDraft,
}: {
  opening: MapAlbumOpening;
  onClose: () => void;
  onSaveDraft?: (draft: AlbumDraft) => Promise<void>;
}) {
  const dialog = useRef<HTMLElement>(null);
  const previewArea = useRef<HTMLElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const proof = useRef<HTMLDivElement>(null);
  const proofToggle = useRef<HTMLButtonElement>(null);
  const [originalSize, setOriginalSize] = useState(false);
  const viewportWidth = useSyncExternalStore(subscribeToMapViewport, mapViewportWidth);
  const compactLayout = viewportWidth <= 960;
  const paneScroll = useRef({ preview: 0, design: 0 });
  const [pane, setPane] = useState<"preview" | "design">("preview");
  const paneId = useId();
  useLayoutEffect(() => {
    if (body.current && compactLayout) body.current.scrollTop = paneScroll.current[pane];
  }, [compactLayout, pane]);
  const routeHeading = useRef<HTMLHeadingElement>(null);
  const recoverySummary = useRef<HTMLElement>(null);
  const draft = useMemo(() => readAlbumDraft(initialOpening.draft), [initialOpening.draft]);
  const restoredSource =
    draft?.source ?? (initialOpening.replaySource ? initialOpening.source : undefined);
  const sourceNeedsFetch = Boolean(restoredSource?.journey || restoredSource?.trip);
  const [retry, setRetry] = useState(0);
  const [onlineExportDetails, setOnlineExportDetails] = useState(false);
  const [localPrintRelief, setLocalPrintRelief] = useState(true);
  const [onlineSatelliteDetails, setOnlineSatelliteDetails] = useState(false);
  const [detailRetry, setDetailRetry] = useState(0);
  const printTiles = useRef(new Map<string, StreetTileData>());
  const [restored, setRestored] = useState<{
    source: MapDraftSource;
    retry: number;
    result?: Exclude<Awaited<ReturnType<typeof fetchMapDraftSource>>, { indexing: true }>;
    indexing?: boolean;
    error?: string;
  }>();
  const sourceResult =
    restored?.source === restoredSource && restored?.retry === retry ? restored : undefined;
  const sourceReady = !sourceNeedsFetch || Boolean(sourceResult?.result);
  const opening = useMemo(
    () =>
      restoredSource
        ? {
            ...initialOpening,
            bounds: restoredSource.bounds,
            viewport: restoredSource.viewport,
            hasSelection: restoredSource.hasSelection,
            favoritesOnly: restoredSource.favoritesOnly,
            fromDate: restoredSource.fromDate || "",
            toDate: restoredSource.toDate || "",
            journeyDetail: restoredSource.journey?.detail,
            journey: sourceResult?.result?.journey,
            locationPhotoIds: sourceResult?.result?.imageIds,
          }
        : initialOpening,
    [initialOpening, restoredSource, sourceResult],
  );
  const hasJourney = Boolean(restoredSource ? restoredSource.journey : opening.journey);
  const defaultTitle =
    opening.scopeTitle?.trim().slice(0, 72) || (hasJourney ? "Meine Reise" : "Meine Fotokarte");
  const [title, setTitle] = useState(draft?.title ?? defaultTitle);
  const [subtitle, setSubtitle] = useState(draft?.subtitle ?? "");
  const [foldGuide, setFoldGuide] = useState(draft?.foldGuide ?? true);
  const [foldWidth, setFoldWidth] = useState(draft?.foldWidth ?? foldWidthSettings.defaultValue);
  const [format, setFormat] = useState<AlbumFormat>(draft?.format ?? recommendedDesign.format);
  const [width, setWidth] = useState(String(draft?.dimensions.width ?? 3000));
  const [height, setHeight] = useState(String(draft?.dimensions.height ?? 3000));
  const [sizeUnit, setSizeUnit] = useState<"px" | "mm">("px");
  const [dpi, setDpi] = useState<AlbumDpi>(draft?.dpi ?? recommendedDesign.dpi);
  const [lastCustomDimensions, setLastCustomDimensions] = useState(
    draft?.dimensions ?? defaultCustomDimensions,
  );
  const [palette, setPalette] = useState<AlbumPalette>(draft?.palette ?? recommendedDesign.palette);
  const [accent, setAccent] = useState<AlbumAccent>(draft?.accent ?? "automatic");
  const [colors, setColors] = useState<AlbumCustomColors>(draft?.colors ?? {});
  const [formatting, setFormatting] = useState<AlbumFormatting>(draft?.formatting ?? {});
  const [contextPercent, setContextPercent] = useState(draft?.contextPercent ?? 0);
  const [framing, setFraming] = useState(draft?.framing ?? defaultAlbumFraming);
  const [markerScale, setMarkerScale] = useState(draft?.markerScale ?? 100);
  const canChangeArea = opening.hasSelection || hasJourney;
  const [useViewport, setUseViewport] = useState(Boolean(canChangeArea && draft?.useViewport));
  const [viewportSnapshot, setViewportSnapshot] = useState(
    draft?.viewportSnapshot ?? opening.viewport,
  );
  const [transports, setTransports] = useState<Partial<Record<string, AlbumTransport>>>(
    draft?.transports ?? {},
  );
  const [style, setStyle] = useState<MapStyle>(
    draft?.style ?? (draft ? opening.style : recommendedDesign.style),
  );
  const [showNames, setShowNames] = useState(
    draft?.showNames ?? (draft ? opening.showCountryNames : recommendedDesign.showCountryNames),
  );
  const [showPeriod, setShowPeriod] = useState(draft?.showPeriod ?? true);
  const [layout, setLayout] = useState<AlbumLayout>(
    draft?.fullBleed
      ? "bleed"
      : draft?.showStopsList && hasJourney
        ? "list"
        : recommendedDesign.layout,
  );
  const [markerStyle, setMarkerStyle] = useState<AlbumMarkerStyle>(
    draft?.markerStyle ?? "standard",
  );
  const [showPlaceNames, setShowPlaceNames] = useState(draft?.showPlaceNames ?? hasJourney);
  const [showRoute, setShowRoute] = useState(draft?.showRoute ?? true);
  const [placeNames, setPlaceNames] = useState(draft?.placeNames ?? {});
  const [stopAnchors, setStopAnchors] = useState<AlbumStopAnchors>(draft?.stopAnchors ?? {});
  const [stopOverrides, setStopOverrides] = useState<AlbumStopOverrides>(
    draft?.stopOverrides ?? {},
  );
  const [nameStopId, setNameStopId] = useState("");
  const [stopSearch, setStopSearch] = useState("");
  const showStopsList = layout === "list";
  const fullBleed = layout === "bleed";
  const [data, setData] = useState<AlbumData | null>(null);
  const [dataError, setDataError] = useState("");
  const [rendered, setRendered] = useState<{
    key: string;
    opening: MapAlbumOpening;
    data: AlbumData;
    pages: MapAlbumPage[];
  } | null>(null);
  const [renderError, setRenderError] = useState<{ key: string; text: string }>();
  const [pageIndex, setPageIndex] = useState(0);
  const [preview, setPreview] = useState<{ page: MapAlbumPage; url: string }>();
  const [saving, setSaving] = useState<"page" | "archive">();
  const [exportStage, setExportStage] = useState<"rendering" | "packing" | "native">("rendering");
  const exportInFlight = useRef(false);
  const [archivePage, setArchivePage] = useState(0);
  const [savingDraft, setSavingDraft] = useState(false);
  const busy = Boolean(saving || savingDraft);
  const [exportError, setExportError] = useState<{ key: string; text: string }>();
  const [lastExport, setLastExport] = useState<{ key: string; text: string }>();
  const [draftError, setDraftError] = useState<{ key: string; text: string }>();
  const [draftPersisted, setDraftPersisted] = useState(Boolean(draft));
  const [resetKey, setResetKey] = useState<string>();
  const [leaveDesign, setLeaveDesign] = useState<"close" | "reset">();
  const confirmationDialog = useRef<HTMLElement>(null);
  const active = useRef(true);
  const fileTitle = title.trim();
  const exportName =
    fileTitle
      .replace(/[^\p{L}\p{N} ._-]+/gu, "-")
      .replace(/^\.+|[ .-]+$/g, "")
      .trim() || "Fotokarte";
  const desktop = (window as Window & { pywebview?: { api?: NativeAlbumSave } }).pywebview?.api;
  const bounds = useViewport ? viewportSnapshot : opening.bounds;
  const framingChanged = framing.zoom !== 100 || framing.horizontal !== 0 || framing.vertical !== 0;
  const queryingCrop = !opening.journey && framingChanged;
  const queryBounds = useMemo(
    () => (queryingCrop ? albumPhotoQueryBounds(bounds, framing) : bounds),
    [bounds, framing, queryingCrop],
  );
  const dimensions = useMemo(
    () =>
      sizeUnit === "mm"
        ? {
            width: Math.round((Number(width) * dpi) / MM_PER_INCH),
            height: Math.round((Number(height) * dpi) / MM_PER_INCH),
          }
        : { width: Number(width), height: Number(height) },
    [dpi, height, sizeUnit, width],
  );
  const validCustomDimensions = useMemo(
    () => albumOutputSize("custom", dpi, dimensions),
    [dpi, dimensions],
  );
  useEffect(() => {
    if (validCustomDimensions) setLastCustomDimensions(validCustomDimensions);
  }, [validCustomDimensions]);
  const savedDimensions = validCustomDimensions ?? lastCustomDimensions;
  const size = albumOutputSize(format, dpi, dimensions);
  const validColors = useMemo(() => normalizedColors(colors), [colors]);
  const availableColorFields = colorFields.filter(
    ([field]) => style !== "satellite" || field === "paper" || field === "accent",
  );
  const invalidColor = availableColorFields.some(([field]) =>
    Boolean(colors[field]?.trim() && !normalizeAlbumColor(colors[field])),
  );
  const canRender = Boolean(sourceReady && size && !invalidColor);
  const printDesign: AlbumDraft = {
    version: 1,
    title: fileTitle,
    subtitle: subtitle.trim(),
    format,
    dimensions: savedDimensions,
    dpi,
    palette,
    accent,
    colors: validColors,
    formatting,
    contextPercent,
    markerScale,
    useViewport,
    transports,
    style,
    showNames,
    showPeriod,
    showStopsList,
    fullBleed,
    framing,
    markerStyle,
    showPlaceNames,
    showRoute,
    placeNames: Object.fromEntries(
      Object.entries(placeNames).flatMap(([id, name]) => (name.trim() ? [[id, name.trim()]] : [])),
    ),
    stopAnchors,
    stopOverrides,
    viewportSnapshot: useViewport ? viewportSnapshot : undefined,
    source: restoredSource ?? initialOpening.source,
  };
  const currentDesign =
    format === "book-spread" ? { ...printDesign, foldGuide, foldWidth } : printDesign;
  const printDesignKey = JSON.stringify([
    printDesign,
    format === "custom" && !size ? [width, height] : undefined,
    invalidColor ? colors : undefined,
  ]);
  const designKey =
    format === "book-spread" ? `${printDesignKey}:${foldGuide}:${foldWidth}` : printDesignKey;
  const savedDesign = useRef({ design: currentDesign, key: designKey });
  const dirty = savedDesign.current.key !== designKey;
  const markDesignSaved = () => {
    savedDesign.current = { design: currentDesign, key: designKey };
  };
  const draftStatus = dirty
    ? "Änderungen am Entwurf sind noch nicht gespeichert."
    : draftPersisted
      ? "Entwurf im Album gespeichert."
      : "Für dieses Album ist noch kein Entwurf gespeichert.";
  const defaultColors = albumPaletteColors(palette, accent, Boolean(opening.journey), style);
  const stops = useMemo(() => {
    if (!opening.journey) return undefined;
    const places = describeJourneyPlaces(opening.journey.stops, data?.places);
    return opening.journey.stops.map((stop) => {
      const location = places.get(stop.id);
      return {
        ...stop,
        title: location?.nearby
          ? `Bei ${location.nearby.name}`
          : (location?.coordinates ?? `Stopp ${stop.number}`),
        placeName: location?.nearby?.name,
        subtitle: `${location?.sharedName ? `${location.coordinates} · ` : ""}${journeyStopLabel(stop)}${stop.uncertain ? " · Zeitfolge unsicher" : ""}`,
      };
    });
  }, [opening, data?.places]);
  const stopsById = useMemo(() => new Map(stops?.map((stop) => [stop.id, stop])), [stops]);
  const stopToName = stopsById.get(nameStopId) ?? stops?.[0];
  const placeIndex = data?.places;
  const points = useMemo(
    () =>
      data?.points?.map((point) => ({
        ...point,
        placeName:
          showPlaceNames && placeIndex
            ? findNearbyPlace(placeIndex, point.latitude, point.longitude)?.name
            : undefined,
      })),
    [data?.points, placeIndex, showPlaceNames],
  );
  const legs = useMemo(
    () =>
      opening.journey?.connections.flatMap((leg) => {
        const start = stopsById.get(leg.from_stop_id);
        const end = stopsById.get(leg.to_stop_id);
        return start && end ? [{ key: legKey(leg), start, end }] : [];
      }),
    [opening, stopsById],
  );
  const annotations = useMemo(
    () =>
      resolveAlbumAnnotations(
        stops ?? [],
        new Set(legs?.map(({ key }) => key)),
        placeNames,
        transports,
        stopAnchors,
        stopOverrides,
      ),
    [stops, legs, placeNames, transports, stopAnchors, stopOverrides],
  );
  const annotationStopNames = annotations.places.keys;
  const annotationLegs = annotations.legs.keys;
  const stopQuery = searchKey(stopSearch.trim());
  const matchingStops = stops?.filter(
    (stop) =>
      !stopQuery ||
      searchKey(
        `${stop.number} ${stop.title} ${stop.subtitle} ${placeNames[annotationStopNames[stop.id]] ?? ""}`,
      ).includes(stopQuery),
  );
  const annotationOverrides = annotations.overrides.keys;
  const overrideFor = (id: string) => stopOverrides[annotationOverrides[id]];
  const printRoute = useMemo(() => {
    const visibleStops = (stops ?? []).flatMap((stop) => {
      const override = stopOverrides[annotationOverrides[stop.id]];
      if (override?.hidden) return [];
      const name = placeNames[annotationStopNames[stop.id]]?.trim();
      if (override?.latitude !== undefined && override.longitude !== undefined) {
        const { latitude, longitude } = override;
        const { nearby, coordinates } = describeJourneyPlaces(
          [{ id: stop.id, latitude, longitude }],
          placeIndex,
        ).get(stop.id)!;
        return [
          {
            ...stop,
            latitude,
            longitude,
            title: name || (nearby ? `Bei ${nearby.name}` : coordinates),
            placeName: name || nearby?.name,
            customPlaceName: Boolean(name),
            subtitle: `${journeyStopLabel(stop)}${stop.uncertain ? " · Zeitfolge unsicher" : ""}`,
          },
        ];
      }
      return [{ ...stop, ...(name && { title: name, placeName: name, customPlaceName: true }) }];
    });
    const byId = new Map(visibleStops.map((stop) => [stop.id, stop]));
    const arrivals = new Map<string, AlbumTransport>();
    const connections = opening.journey?.connections.flatMap((leg) => {
      const from = byId.get(leg.from_stop_id);
      const to = byId.get(leg.to_stop_id);
      if (!from || !to) return [];
      const transport = transports[annotationLegs[legKey(leg)]];
      if (transport) arrivals.set(to.id, transport);
      return [{ from, to, transport }];
    });
    return {
      byId,
      stops: opening.journey
        ? visibleStops.map((stop) => ({ ...stop, arrivalMode: arrivals.get(stop.id) }))
        : undefined,
      connections,
    };
  }, [
    stops,
    stopOverrides,
    annotationOverrides,
    placeNames,
    annotationStopNames,
    placeIndex,
    opening.journey,
    transports,
    annotationLegs,
  ]);
  const allStopsHidden = Boolean(stops?.length && !printRoute.stops?.length);
  const unresolvedHiddenStop = annotations.overrides.unresolved.some(
    (id) => stopOverrides[id].hidden,
  );
  const canBuildPreview = canRender && !unresolvedHiddenStop && !allStopsHidden;
  const renderKey = `${printDesignKey}:${retry}:${onlineExportDetails}:${onlineSatelliteDetails}:${localPrintRelief}:${detailRetry}`;
  const pages =
    canBuildPreview &&
    rendered?.key === renderKey &&
    rendered.opening === opening &&
    rendered.data === data
      ? rendered.pages
      : [];
  const page = pages[pageIndex];
  const pageFilename = `${exportName}${page && page.total > 1 ? `-${String(page.number).padStart(2, "0")}` : ""}.png`;
  const previewCount = unresolvedHiddenStop ? 0 : (rendered?.pages.length ?? 0);
  const canExportArchive = previewCount > 1 && previewCount <= MAX_ALBUM_ARCHIVE_PAGES;
  const previewIndex = Math.min(pageIndex, Math.max(0, previewCount - 1));
  const previewPage = unresolvedHiddenStop ? undefined : rendered?.pages[previewIndex];
  const proofVisible = originalSize && (!compactLayout || pane === "preview");
  const proofReady = Boolean(preview && preview.page === previewPage && !allStopsHidden);
  useLayoutEffect(() => {
    const element = proof.current;
    if (!proofVisible || !element || !proofReady) return;
    element.scrollLeft = (element.scrollWidth - element.clientWidth) / 2;
    element.scrollTop = (element.scrollHeight - element.clientHeight) / 2;
  }, [proofVisible, proofReady, previewPage?.width, previewPage?.height, previewIndex]);

  const error =
    sourceResult?.error || dataError || (renderError?.key === renderKey ? renderError.text : "");
  const updatingPreview = (!sourceReady || (canBuildPreview && !page)) && !error;
  const foldFraction = foldWidth / albumBookDimensions["book-spread"][0];
  const foldCollisions =
    format === "book-spread" && foldGuide
      ? (page?.foldMarkers?.filter(
          ({ center, radius }) => Math.abs(center - 0.5) <= radius + foldFraction / 2,
        ).length ?? 0)
      : 0;
  const canExport = Boolean(page);
  const printSize =
    format === "book-landscape" || format === "book-portrait" || format === "book-spread"
      ? albumBookDimensions[format]
      : size &&
        (nominalPrintSizes[format as string] ?? [
          Math.round((size.width / dpi) * MM_PER_INCH * 10) / 10,
          Math.round((size.height / dpi) * MM_PER_INCH * 10) / 10,
        ]);
  const selectedOverride = stopToName && overrideFor(stopToName.id);
  const visibleStopCount = printRoute.stops?.length ?? 0;
  const canReanchor = (
    id: string,
    {
      exceptName,
      exceptLeg,
      exceptOverride,
    }: { exceptName?: string; exceptLeg?: string; exceptOverride?: string } = {},
  ) =>
    !annotations.conflictingAnchors.has(id) ||
    ((!placeNames[id] || exceptName === id) &&
      (!stopOverrides[id] || exceptOverride === id) &&
      !Object.keys(transports).some(
        (key) => key !== exceptLeg && transports[key] && key.split(":").includes(id),
      ));
  const requestClose = () => {
    if (busy) return;
    if (dirty) {
      setDraftError(undefined);
      setLeaveDesign("close");
    } else onClose();
  };
  useModalFocus(dialog, requestClose, !busy, true, undefined, () => {
    if (!proofVisible) return false;
    setOriginalSize(false);
    proofToggle.current?.focus();
    return true;
  });
  useModalFocus(confirmationDialog, () => setLeaveDesign(undefined), !busy, Boolean(leaveDesign));

  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);

  useEffect(() => {
    if (!restoredSource || !sourceNeedsFetch || !initialOpening.albumId) return;
    const controller = new AbortController();
    const albumId = initialOpening.albumId;
    let poll: number | undefined;
    const load = async () => {
      try {
        const result = await fetchMapDraftSource(restoredSource, albumId, controller.signal);
        if (controller.signal.aborted) return;
        if (result.indexing === true) {
          setRestored({ source: restoredSource, retry, indexing: true });
          poll = window.setTimeout(() => void load(), 2500);
        } else setRestored({ source: restoredSource, retry, result });
      } catch (failure) {
        if (!controller.signal.aborted)
          setRestored({
            source: restoredSource,
            retry,
            error:
              failure instanceof Error
                ? failure.message
                : "Die gespeicherte Fotoauswahl konnte nicht geladen werden.",
          });
      }
    };
    void load();
    return () => {
      controller.abort();
      window.clearTimeout(poll);
    };
  }, [initialOpening.albumId, restoredSource, retry, sourceNeedsFetch]);

  useEffect(() => {
    if (!sourceReady) return;
    const controller = new AbortController();
    setDataError("");
    setData(null);
    const timer = window.setTimeout(
      () => {
        const places = loadJourneyPlaces().catch(() => undefined);
        const dates = {
          from_date: opening.fromDate || undefined,
          to_date: opening.toDate || undefined,
          album_id: opening.albumId,
          favorites_only: opening.favoritesOnly,
        };
        const viewport = { ...queryBounds, grid_columns: 18, grid_rows: 12 };
        const mapPoints = opening.journey
          ? Promise.resolve(undefined)
          : opening.locationPhotoIds || opening.hasSelection || queryingCrop
            ? fetchSelectedMapPoints(
                viewport,
                {
                  ...dates,
                  image_ids: opening.locationPhotoIds,
                  bounds: opening.hasSelection ? opening.bounds : queryingCrop ? bounds : undefined,
                },
                controller.signal,
              )
            : fetchMapPoints({ ...viewport, ...dates }, controller.signal);
        void Promise.all([mapPoints, places])
          .then(([map, indexedPlaces]) => {
            if (!controller.signal.aborted) setData({ points: map?.points, places: indexedPlaces });
          })
          .catch((failure) => {
            if (!controller.signal.aborted)
              setDataError(
                failure instanceof Error
                  ? failure.message
                  : "Die Karte konnte nicht geladen werden.",
              );
          });
      },
      queryingCrop ? 180 : 0,
    );
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [opening, bounds, queryBounds, queryingCrop, retry, sourceReady]);

  useEffect(() => {
    if (!data || !canBuildPreview) return;
    let current = true;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void buildMapAlbumArtwork({
        format,
        dimensions: savedDimensions,
        dpi,
        title: fileTitle,
        subtitle: subtitle.trim(),
        period: showPeriod ? albumPeriod(opening) : undefined,
        palette,
        accent,
        colors: validColors,
        formatting,
        style,
        showCountryNames: showNames,
        showStopsList,
        bounds,
        contextPercent,
        markerScale,
        fullBleed,
        framing,
        markerStyle,
        showPlaceNames,
        showRoute,
        points,
        stops: printRoute.stops,
        connections: printRoute.connections,
        loadDetails: onlineExportDetails
          ? async (frame, size) => {
              const requested = visiblePrintStreetTiles(frame, size);
              const tiles = await loadStreetTiles(
                requested,
                printTiles.current,
                controller.signal,
                API_BASE,
              );
              return { tiles, partial: tiles.length < requested.length };
            }
          : undefined,
        loadSatelliteDetails:
          style === "satellite" && onlineSatelliteDetails
            ? (frame, size) =>
                loadPrintRaster("satellite", frame, size, controller.signal, API_BASE)
            : undefined,
        loadReliefDetails:
          style === "landscape" && localPrintRelief
            ? (frame, size) => loadPrintRelief(frame, size, controller.signal)
            : undefined,
        fitJourney: Boolean(opening.journey && !useViewport),
        journeyPadding: opening.journeyDetail === "city" ? 0.014 : 0.09,
      })
        .then((pages) => {
          if (current) {
            setRenderError(undefined);
            setPageIndex((index) => Math.min(index, pages.length - 1));
            setRendered({ key: renderKey, opening, data, pages });
          }
        })
        .catch((failure) => {
          if (current)
            setRenderError({
              key: renderKey,
              text:
                failure instanceof Error
                  ? failure.message
                  : "Die Vorschau konnte nicht erstellt werden.",
            });
        });
    }, 120);
    return () => {
      current = false;
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [
    data,
    canBuildPreview,
    fileTitle,
    format,
    savedDimensions,
    dpi,
    opening,
    palette,
    accent,
    validColors,
    formatting,
    style,
    showNames,
    showPeriod,
    showStopsList,
    subtitle,
    renderKey,
    bounds,
    contextPercent,
    markerScale,
    printRoute,
    useViewport,
    fullBleed,
    framing,
    markerStyle,
    showPlaceNames,
    showRoute,
    points,
    onlineExportDetails,
    onlineSatelliteDetails,
    localPrintRelief,
  ]);

  useEffect(() => {
    if (!previewPage) {
      setPreview(undefined);
      return;
    }
    const url = URL.createObjectURL(
      new Blob([previewPage.svg], { type: "image/svg+xml;charset=utf-8" }),
    );
    setPreview({ page: previewPage, url });
    return () => URL.revokeObjectURL(url);
  }, [previewPage]);

  const beginExport = (format: "PNG" | "ZIP") => {
    const savedDraft = Boolean(opening.albumId && draftPersisted && !dirty);
    return beginOperationActivity({
      title: `Fotobuch als ${format} exportieren`,
      target: {
        page: "map",
        mapAlbumId: opening.albumId,
        mapAlbumDraft: savedDraft ? true : undefined,
      },
      linkLabel: savedDraft
        ? "Gespeicherten Entwurf öffnen"
        : opening.albumId
          ? "Karte zum Album öffnen"
          : "Karte öffnen",
    });
  };

  const save = async () => {
    if (!page || !canExport || busy || exportInFlight.current) return;
    exportInFlight.current = true;
    const activity = beginExport("PNG");
    setSaving("page");
    setExportStage("rendering");
    setExportError(undefined);
    try {
      const png = await mapAlbumPageToPng(page);
      if (!active.current) return;
      const filename = pageFilename;
      let result: NativeSaveResult | undefined;
      if (desktop?.save_album_png) {
        const data = await pngBase64(png);
        if (!active.current) return;
        setExportStage("native");
        result = await desktop.save_album_png(filename, data);
      } else {
        downloadFile(png, filename);
      }
      if (result?.status === "cancelled") return;
      if (result?.status === "error")
        throw new Error(result.message || "Das PNG konnte nicht gespeichert werden.");
      const text = result ? "PNG gespeichert." : "PNG-Download wurde gestartet.";
      activity.complete(text);
      if (!active.current) return;
      if (!onSaveDraft && pages.length === 1) markDesignSaved();
      setLastExport({ key: designKey, text });
    } catch (failure) {
      if (active.current) activity.fail("Der PNG-Export konnte nicht abgeschlossen werden.");
      if (active.current)
        setExportError({
          key: designKey,
          text:
            failure instanceof Error ? failure.message : "Das PNG konnte nicht gespeichert werden.",
        });
    } finally {
      exportInFlight.current = false;
      if (active.current) setSaving(undefined);
    }
  };

  const saveArchive = async () => {
    if (
      !canExport ||
      busy ||
      exportInFlight.current ||
      pages.length < 2 ||
      pages.length > MAX_ALBUM_ARCHIVE_PAGES
    )
      return;
    exportInFlight.current = true;
    const activity = beginExport("ZIP");
    setSaving("archive");
    setExportStage("rendering");
    setExportError(undefined);
    try {
      const pngFiles: Blob[] = [];
      const nativePages: string[] = [];
      let bytes = 0;
      for (const [index, currentPage] of pages.entries()) {
        setArchivePage(index + 1);
        const png = await mapAlbumPageToPng(currentPage);
        if (!active.current) return;
        bytes += png.size;
        if (png.size > MAX_ALBUM_PAGE_BYTES || bytes > MAX_ALBUM_ARCHIVE_BYTES) {
          throw new Error("Das ZIP ist zu groß. Speichere die Seiten einzeln.");
        }
        if (desktop?.save_album_zip) nativePages.push(await pngBase64(png));
        else pngFiles.push(png);
      }
      if (!active.current) return;
      const filename = `${exportName}.zip`;
      let result: NativeSaveResult | undefined;
      if (desktop?.save_album_zip) {
        setExportStage("native");
        result = await desktop.save_album_zip(filename, nativePages);
      } else {
        setExportStage("packing");
        const archive = await archiveMapAlbumPages(pngFiles);
        if (!active.current) return;
        downloadFile(archive, filename);
      }
      if (result?.status === "cancelled") return;
      if (result?.status === "error")
        throw new Error(result.message || "Das ZIP konnte nicht gespeichert werden.");
      const text = result ? "ZIP gespeichert." : "ZIP-Download wurde gestartet.";
      activity.complete(text);
      if (!active.current) return;
      if (!onSaveDraft) markDesignSaved();
      setLastExport({ key: designKey, text });
    } catch (failure) {
      if (active.current) activity.fail("Der ZIP-Export konnte nicht abgeschlossen werden.");
      if (active.current)
        setExportError({
          key: designKey,
          text:
            failure instanceof Error ? failure.message : "Das ZIP konnte nicht gespeichert werden.",
        });
    } finally {
      exportInFlight.current = false;
      if (active.current) setSaving(undefined);
    }
  };

  const changeSizeUnit = (unit: "px" | "mm") => {
    if (unit === sizeUnit) return;
    const convert = (value: string, pixels: number) =>
      value
        ? String(unit === "px" ? pixels : Number(((pixels * MM_PER_INCH) / dpi).toFixed(2)))
        : "";
    setWidth(convert(width, dimensions.width));
    setHeight(convert(height, dimensions.height));
    setSizeUnit(unit);
  };

  const saveDraft = async (closeAfterSave = false) => {
    if (!onSaveDraft || !canRender || busy) return;
    setSavingDraft(true);
    setDraftError(undefined);
    setResetKey(undefined);
    try {
      const retainedAnchors = new Map<string, string[]>();
      const keep = (sourceId: string, currentId?: string) => {
        const current = currentId === undefined ? undefined : stopsById.get(currentId);
        const anchors = stopAnchors[sourceId] ?? (current && albumStopAnchors(current));
        if (anchors?.length) retainedAnchors.set(sourceId, anchors);
      };
      const placeTargets = Object.fromEntries(
        Object.entries(annotationStopNames).map(([target, source]) => [source, target]),
      );
      const legTargets = Object.fromEntries(
        Object.entries(annotationLegs).map(([target, source]) => [source, target]),
      );
      for (const id of Object.keys(currentDesign.placeNames)) keep(id, placeTargets[id]);
      const overrideTargets = Object.fromEntries(
        Object.entries(annotationOverrides).map(([target, source]) => [source, target]),
      );
      for (const id of Object.keys(stopOverrides)) keep(id, overrideTargets[id]);
      for (const [id, mode] of Object.entries(transports)) {
        if (!mode) continue;
        const [from, to] = id.split(":");
        const [currentFrom, currentTo] = legTargets[id]?.split(":") ?? [];
        keep(from, currentFrom);
        keep(to, currentTo);
      }
      await onSaveDraft({ ...currentDesign, stopAnchors: Object.fromEntries(retainedAnchors) });
      if (active.current) {
        markDesignSaved();
        setDraftPersisted(true);
        if (closeAfterSave) onClose();
      }
    } catch (failure) {
      if (active.current)
        setDraftError({
          key: designKey,
          text:
            failure instanceof Error
              ? failure.message
              : "Der Entwurf konnte nicht gespeichert werden.",
        });
    } finally {
      if (active.current) setSavingDraft(false);
    }
  };

  const changeColor = (field: keyof AlbumCustomColors, value: string) => {
    setColors((previous) => ({ ...previous, [field]: value }));
  };

  const changeFormatting = <Key extends keyof AlbumFormatting>(
    field: Key,
    value: AlbumFormatting[Key],
  ) => {
    setFormatting((previous) => ({ ...previous, [field]: value }));
  };

  const updatePlaceName = (id: string, value: string, previousId = id) => {
    setPlaceNames((names) => {
      const next = { ...names };
      delete next[previousId];
      if (value) next[id] = value;
      return next;
    });
  };

  const updateOverride = (id: string, override?: AlbumStopOverride, previousId = id) => {
    setStopOverrides((previous) => {
      const next = { ...previous };
      delete next[previousId];
      if (override && (override.hidden || override.latitude !== undefined)) next[id] = override;
      return next;
    });
  };
  const changeSelectedOverride = (override: AlbumStopOverride) => {
    if (!stopToName) return;
    const source = annotationOverrides[stopToName.id];
    if (!source) reanchor(stopToName.id);
    updateOverride(source ?? stopToName.id, override);
  };

  const updateTransport = (id: string, mode?: AlbumTransport, previousId = id) => {
    setTransports((modes) => {
      const next = { ...modes };
      delete next[previousId];
      if (mode) next[id] = mode;
      return next;
    });
  };

  const reanchor = (...stopIds: string[]) => {
    if (!stopIds.length) return;
    setStopAnchors((previous) => {
      const next = { ...previous };
      for (const id of stopIds) {
        const stop = stopsById.get(id);
        if (stop && (!next[id] || annotations.conflictingAnchors.has(id)))
          next[id] = albumStopAnchors(stop);
      }
      return next;
    });
  };

  const focusAnnotationRecovery = () => {
    requestAnimationFrame(() =>
      (recoverySummary.current ?? routeHeading.current)?.focus({ preventScroll: true }),
    );
  };

  const updateFraming = (next: AlbumFraming) => {
    setFraming(next);
    setPageIndex(0);
  };
  const panFraming = (axis: "horizontal" | "vertical", direction: number) => {
    const step = Math.round(1800 / framing.zoom) * direction;
    updateFraming({ ...framing, [axis]: frameValue(framing[axis] + step, -200, 200, 0) });
  };
  const focusPreview = () => {
    previewArea.current?.focus({ preventScroll: true });
    previewArea.current?.scrollIntoView({ block: "start" });
  };
  const switchPane = (next: typeof pane) => {
    if (next === pane) return;
    paneScroll.current[pane] = body.current?.scrollTop ?? 0;
    setPane(next);
  };
  const jumpToSection = (id: string, expand = false) => {
    if (compactLayout) switchPane("design");
    requestAnimationFrame(() => {
      const heading = body.current?.querySelector<HTMLElement>("#" + id);
      const details = heading?.parentElement?.querySelector("details");
      if (expand && details) details.open = true;
      heading?.focus({ preventScroll: true });
      heading?.scrollIntoView({ block: "start" });
    });
  };
  const fitAllStops = () => {
    focusPreview();
    setUseViewport(false);
    updateFraming(defaultAlbumFraming);
  };
  const discardChanges = () => {
    if (leaveDesign === "close") {
      onClose();
      return;
    }
    const initial = savedDesign.current.design;
    setTitle(initial.title);
    setSubtitle(initial.subtitle);
    setFormat(initial.format);
    setFoldGuide(initial.foldGuide ?? true);
    setFoldWidth(initial.foldWidth ?? foldWidthSettings.defaultValue);
    setSizeUnit("px");
    setWidth(String(initial.dimensions.width));
    setHeight(String(initial.dimensions.height));
    setDpi(initial.dpi);
    setLastCustomDimensions(initial.dimensions);
    setPalette(initial.palette);
    setAccent(initial.accent);
    setColors(initial.colors);
    setFormatting(initial.formatting);
    setContextPercent(initial.contextPercent);
    setMarkerScale(initial.markerScale);
    setUseViewport(initial.useViewport);
    setViewportSnapshot(initial.viewportSnapshot ?? opening.viewport);
    setTransports(initial.transports);
    setStyle(initial.style);
    setShowNames(initial.showNames);
    setShowPeriod(initial.showPeriod);
    setLayout(initial.fullBleed ? "bleed" : initial.showStopsList ? "list" : "map");
    setFraming(initial.framing);
    setMarkerStyle(initial.markerStyle);
    setShowPlaceNames(initial.showPlaceNames);
    setShowRoute(initial.showRoute);
    setPlaceNames(initial.placeNames);
    setStopOverrides(initial.stopOverrides ?? {});
    setStopSearch("");
    setStopAnchors(initial.stopAnchors ?? {});
    setLeaveDesign(undefined);
    setDraftError(undefined);
    setExportError(undefined);
    setResetKey(savedDesign.current.key);
  };

  return createPortal(
    <div className="gps-album-overlay">
      <section
        ref={dialog}
        className="gps-album-dialog"
        data-pane={pane}
        data-compact={compactLayout || undefined}
        data-narrow={viewportWidth <= 540 || undefined}
        role="dialog"
        aria-modal="true"
        aria-labelledby="gps-album-title"
        aria-hidden={leaveDesign ? true : undefined}
      >
        <header className="gps-album-dialog__header">
          <div className="gps-album-dialog__heading">
            <h2 id="gps-album-title">Fotobuchbild erstellen</h2>
            {opening.scopeTitle && <p className="gps-album-dialog__scope">{opening.scopeTitle}</p>}
          </div>
          <ActionPopover label="Zum Gestaltungsabschnitt springen" triggerText="Abschnitte">
            {[
              ["gps-album-page-group", "Seite und Druckformat"],
              ["gps-album-area-group", "Ausschnitt"],
              ["gps-album-output-group", "Gestaltung"],
              ...(stopToName ? [["gps-album-route-group", "Route und Stopps"]] : []),
            ].map(([id, title]) => (
              <button
                type="button"
                className="secondary-button"
                key={id}
                onClick={() => jumpToSection(id)}
              >
                {title}
              </button>
            ))}
          </ActionPopover>
          <button type="button" data-initial-focus onClick={requestClose} disabled={busy}>
            Schließen
          </button>
        </header>
        <ModeSwitch
          label="Fotobuchansicht"
          className="gps-album-dialog__pane-switch"
          value={pane}
          onChange={switchPane}
          options={[
            { value: "preview", label: "Vorschau", controls: `${paneId}-preview` },
            { value: "design", label: "Gestaltung", controls: `${paneId}-design` },
          ]}
        />
        <div className="gps-album-dialog__body" ref={body}>
          <section
            ref={previewArea}
            className="gps-album-dialog__preview-area"
            id={`${paneId}-preview`}
            aria-label="Druckvorschau"
            tabIndex={-1}
          >
            <div className="gps-album-dialog__proof-tools">
              <h3>Druckvorschau</h3>
              <button
                type="button"
                ref={proofToggle}
                aria-label="Vorschau in Originalgröße"
                aria-pressed={originalSize}
                title={originalSize ? "Ganze Seite anzeigen" : "Details in Originalgröße prüfen"}
                disabled={!previewPage || allStopsHidden}
                onClick={() => {
                  setOriginalSize(!originalSize);
                  if (!originalSize) requestAnimationFrame(() => proof.current?.focus());
                }}
              >
                <Icon name="search" size={16} /> {originalSize ? "Einpassen" : "100 %"}
              </button>
            </div>
            <div
              ref={proof}
              data-original-size={originalSize || undefined}
              tabIndex={originalSize ? 0 : undefined}
              role={originalSize ? "region" : undefined}
              aria-label={originalSize ? "Vergrößerte Vorschau" : undefined}
              className="gps-album-dialog__preview"
              data-print-online-detail={page?.onlineDetail}
              data-print-online-satellite={page?.onlineSatellite}
              data-print-relief={page?.printRelief}
              aria-busy={updatingPreview && !allStopsHidden}
            >
              {!allStopsHidden &&
                !unresolvedHiddenStop &&
                preview &&
                preview.page === previewPage && (
                  <div className="gps-album-dialog__preview-image">
                    <img
                      src={preview.url}
                      width={preview.page.width}
                      height={preview.page.height}
                      alt="Vorschau des Fotobuchbildes"
                    />
                    {format === "book-spread" && foldGuide && previewIndex === 0 && (
                      <span
                        className="gps-album-dialog__fold-guide"
                        aria-hidden="true"
                        style={{ width: `${foldFraction * 100}%` }}
                      />
                    )}
                  </div>
                )}
              {allStopsHidden ? (
                <p role="alert">
                  Blende mindestens einen Stopp ein, um eine Reisekarte zu exportieren.
                </p>
              ) : unresolvedHiddenStop ? (
                <p>Ordne zuerst die ausgeblendeten Stopps zu.</p>
              ) : (
                !preview && !updatingPreview && <p>Die Druckvorschau erscheint hier.</p>
              )}
            </div>
            {originalSize && (
              <p className="gps-album-dialog__usage">
                Scrolle, um Details zu prüfen. Der Export enthält die ganze Seite.
              </p>
            )}
            <div className="gps-album-dialog__preview-context">
              {previewCount > 1 && (
                <div role="group" aria-label="Fotobuchseiten" className="gps-album-dialog__pages">
                  <button
                    type="button"
                    aria-label="Vorherige Seite"
                    disabled={busy || previewIndex === 0}
                    onClick={() => {
                      setPageIndex(previewIndex - 1);
                    }}
                  >
                    ‹
                  </button>
                  <span>
                    Seite {previewIndex + 1} von {previewCount}
                  </span>
                  <button
                    type="button"
                    aria-label="Nächste Seite"
                    disabled={busy || previewIndex >= previewCount - 1}
                    onClick={() => {
                      setPageIndex(previewIndex + 1);
                    }}
                  >
                    ›
                  </button>
                </div>
              )}
              {size && printSize && (
                <span className="gps-album-dialog__dimensions">
                  {millimeters.format(printSize[0])} × {millimeters.format(printSize[1])} mm · {dpi}{" "}
                  dpi · {size.width} × {size.height} px
                </span>
              )}
            </div>
            {updatingPreview && !allStopsHidden && (
              <p className="gps-album-dialog__feedback" role="status">
                {sourceResult?.indexing
                  ? "Aufnahmeorte und -zeiten werden geprüft. Die Vorschau erscheint danach."
                  : preview
                    ? "Vorschau wird aktualisiert …"
                    : "Vorschau wird erstellt …"}
              </p>
            )}
            {foldCollisions > 0 && (
              <p className="gps-album-dialog__feedback" role="status">
                {countWithLabel(foldCollisions, "Kartenmarkierung", "Kartenmarkierungen")} in der
                Falzzone. Bei Bedarf kannst du den Kartenausschnitt verschieben.
              </p>
            )}
            {unresolvedHiddenStop && (
              <p className="gps-album-dialog__feedback" role="alert">
                Ordne den ausgeblendeten Stopp neu zu oder entferne die Korrektur. Erst dann ist der
                Export möglich.{" "}
                <button
                  type="button"
                  onClick={() => {
                    const summary = recoverySummary.current;
                    const panel = summary?.closest("details");
                    if (panel) panel.open = true;
                    (
                      panel?.querySelector<HTMLElement>("[data-hidden-stop-recovery] select") ??
                      summary
                    )?.focus();
                  }}
                >
                  Zu den Stoppkorrekturen
                </button>
              </p>
            )}
            {page?.onlineDetail === "wide" && (
              <p role="status" className="gps-album-dialog__feedback">
                Wähle einen kleineren Kartenausschnitt, um Straßen und Gebäude einzubetten.
              </p>
            )}
            {(page?.onlineDetail === "partial" || page?.onlineDetail === "unavailable") && (
              <p role="status" className="gps-album-dialog__feedback">
                {page.onlineDetail === "partial"
                  ? "Einige Online-Kartendetails fehlen. Lücken zeigt die Offline-Karte."
                  : "Online-Kartendetails sind gerade nicht verfügbar. Die Vorschau zeigt die Offline-Karte."}{" "}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    previewArea.current?.focus({ preventScroll: true });
                    setDetailRetry((value) => value + 1);
                  }}
                >
                  Online-Kartendetails erneut laden
                </button>
              </p>
            )}
            {!size && (
              <p className="gps-album-dialog__feedback">
                {format === "custom"
                  ? "Prüfe die Bildgröße. Jede Kante braucht 1200 bis 4800 Pixel, das Bild höchstens 16 Millionen Pixel."
                  : `Bei ${dpi} dpi wäre das Bild zu groß. Es darf höchstens ${format === "book-spread" ? "18" : "16"} Millionen Pixel haben. Wähle eine niedrigere Auflösung, zum Beispiel 300 dpi.`}
              </p>
            )}
            {invalidColor && (
              <p className="gps-album-dialog__feedback">
                Prüfe die Hexcodes unter „Eigene Farben“.
              </p>
            )}
            {page && (
              <div className="gps-album-dialog__coverage">
                <p className="gps-album-dialog__feedback" role="status">
                  {page.visibleStopCount !== undefined && stops
                    ? `${page.visibleStopCount} von ${visibleStopCount} ${visibleStopCount === 1 ? "Stopp" : "Stopps"} im Kartenausschnitt`
                    : `${countWithLabel(page.visiblePhotoCount ?? 0, "Foto", "Fotos")} im Kartenausschnitt`}
                </p>
                {page.number === 1 && (
                  <button
                    type="button"
                    className="gps-album-dialog__frame-link"
                    onClick={() => jumpToSection("gps-album-area-group", true)}
                  >
                    Zum Ausschnitt <Icon name="forward" size={16} />
                  </button>
                )}
                {stops &&
                  page.visibleStopCount !== undefined &&
                  page.visibleStopCount < visibleStopCount && (
                    <button type="button" disabled={busy} onClick={fitAllStops}>
                      Ganze Auswahl einrahmen
                    </button>
                  )}
              </div>
            )}
            {error && (
              <p className="gps-album-dialog__feedback" role="alert">
                {error}{" "}
                <button
                  type="button"
                  onClick={() => {
                    previewArea.current?.focus({ preventScroll: true });
                    setData(null);
                    setRenderError(undefined);
                    setRetry((value) => value + 1);
                  }}
                >
                  Erneut versuchen
                </button>
              </p>
            )}
            {page?.landscapeFallback && page.printRelief !== "partial" && (
              <p className="gps-album-dialog__feedback" role="status">
                Das Relief konnte nicht geladen werden. Die Vorschau zeigt die Standardkarte.
              </p>
            )}
            {page?.satelliteFallback && (
              <p className="gps-album-dialog__feedback" role="status">
                Die Satellitenübersicht konnte nicht geladen werden. Die Standardkarte füllt die
                fehlenden Bereiche.
              </p>
            )}
            {(page?.onlineSatellite === "partial" || page?.onlineSatellite === "unavailable") && (
              <p role="status" className="gps-album-dialog__feedback">
                {page.onlineSatellite === "partial"
                  ? "Einige Satellitenkacheln fehlen. Die darunterliegende Karte füllt die Lücken."
                  : "Online-Satellitendetails sind gerade nicht verfügbar."}{" "}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    previewArea.current?.focus({ preventScroll: true });
                    setDetailRetry((value) => value + 1);
                  }}
                >
                  Satellitendetails erneut laden
                </button>
              </p>
            )}
            {(page?.printRelief === "partial" ||
              (page?.printRelief === "unavailable" && !page.landscapeFallback)) && (
              <p className="gps-album-dialog__feedback" role="status">
                {page.printRelief === "partial"
                  ? page.landscapeFallback
                    ? "Einige Reliefkacheln fehlen. Die Standardkarte füllt die Lücken."
                    : "Einige Reliefkacheln fehlen. Die Reliefübersicht füllt die Lücken."
                  : "Die feineren Reliefdaten sind nicht verfügbar. Die Vorschau zeigt die Reliefübersicht."}
              </p>
            )}
            {page?.printReliefLimited && (
              <p className="gps-album-dialog__feedback" role="status">
                Die verfügbaren Reliefdaten liefern für diesen Ausschnitt weniger Details als die
                gewählte Druckauflösung.
              </p>
            )}
            {page?.satelliteResolutionLimited && (
              <p className="gps-album-dialog__feedback" role="status">
                Die Druckdatei behält ihre Pixelmaße. Die verfügbaren Satellitenkacheln liefern für
                diesen Ausschnitt weniger Bilddetails als die gewählte Druckauflösung.
              </p>
            )}
            {page?.satelliteSoftAtPrintScale && !onlineSatelliteDetails && (
              <p className="gps-album-dialog__feedback" role="status">
                Die Offline-Satellitenübersicht wirkt bei dieser Vergrößerung weich. Feine
                Satellitendetails kannst du unter „Darstellung“ einbetten.
              </p>
            )}
            {style === "satellite" && page?.number === 1 && !page.satelliteFallback && (
              <a
                className="gps-map__credit"
                href={satelliteSource.url}
                target="_blank"
                rel="noreferrer"
              >
                {satelliteSource.name}
              </a>
            )}
            <p className="gps-album-dialog__usage gps-album-dialog__print-tip">
              {format === "book-spread"
                ? "Füge das PNG über beide Seiten ein. Prüfe Falz und Beschnitt im Fotobuchprogramm."
                : fullBleed
                  ? "Ziehe das PNG im Fotobuch bis zum Beschnittrand. Prüfe, ob alle Markierungen sichtbar bleiben."
                  : "Füge das PNG als Foto ein. Prüfe Größe und Beschnitt im Fotobuchprogramm."}
            </p>
            {previewCount > MAX_ALBUM_ARCHIVE_PAGES && (
              <p className="gps-album-dialog__feedback">
                Das ZIP-Archiv umfasst bis zu {MAX_ALBUM_ARCHIVE_PAGES} Seiten. Hier kannst du jede
                Seite einzeln als PNG speichern.
              </p>
            )}
          </section>
          <section
            className="gps-album-dialog__editor"
            id={`${paneId}-design`}
            aria-label="Fotobuchgestaltung"
          >
            <section
              className="gps-album-dialog__option-group"
              aria-labelledby="gps-album-page-group"
            >
              <h3 id="gps-album-page-group" tabIndex={-1}>
                Seite und Druckformat
              </h3>
              <fieldset className="gps-album-dialog__options" disabled={busy}>
                {!fullBleed && (
                  <label className="gps-album-dialog__title-field">
                    Titel
                    <input
                      value={title}
                      placeholder="Ohne Titel"
                      maxLength={72}
                      onChange={(event) => {
                        setTitle(event.target.value);
                      }}
                    />
                  </label>
                )}
                <label className="gps-album-dialog__format-field">
                  <span id="gps-album-layout">Layout</span>
                  <select
                    aria-labelledby="gps-album-layout"
                    value={layout}
                    onChange={(event) => {
                      setLayout(event.target.value as AlbumLayout);
                      setPageIndex(0);
                    }}
                  >
                    <option value="map">Karte auf einer Seite</option>
                    <option value="bleed">Randlose Karte</option>
                    {opening.journey && <option value="list">Karte mit Stoppliste</option>}
                  </select>
                </label>
                <label className="gps-album-dialog__format-field">
                  <span id="gps-album-format">Format</span>
                  <select
                    aria-labelledby="gps-album-format"
                    value={format}
                    onChange={(event) => {
                      const next = event.target.value as AlbumFormat;
                      setFormat(next);
                      if (next !== "custom" && !albumOutputSize(next, dpi)) setDpi(300);
                    }}
                  >
                    {formatOptions.map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                    {draft?.format === "square" && (
                      <option value="square">Quadratisch (25,4 × 25,4 cm)</option>
                    )}
                  </select>
                </label>
                {format === "book-spread" && (
                  <div className="gps-album-dialog__fold-options">
                    <label className="gps-album-dialog__fold-toggle">
                      <input
                        type="checkbox"
                        checked={foldGuide}
                        onChange={(event) => setFoldGuide(event.target.checked)}
                      />{" "}
                      Falzzone anzeigen
                    </label>
                    {foldGuide && (
                      <label className="gps-album-dialog__fold-width">
                        <span>Breite der Falzzone (mm)</span>
                        <input
                          type="range"
                          min={foldWidthSettings.min}
                          max={foldWidthSettings.max}
                          step={foldWidthSettings.step}
                          value={foldWidth}
                          aria-valuetext={`${foldWidth} mm`}
                          onChange={(event) => setFoldWidth(Number(event.target.value))}
                        />
                        <output aria-hidden="true">{foldWidth} mm</output>
                      </label>
                    )}
                    <p className="gps-album-dialog__feedback">
                      Die Falzzone dient als Vorschauhilfe. Prüfe Falz und Beschnitt im
                      Fotobuchprogramm.
                    </p>
                  </div>
                )}
                {format === "custom" && (
                  <>
                    <label>
                      Einheit der Bildgröße
                      <select
                        value={sizeUnit}
                        onChange={(event) =>
                          changeSizeUnit(event.target.value === "mm" ? "mm" : "px")
                        }
                      >
                        <option value="px">Pixel (px)</option>
                        <option value="mm">Millimeter (mm)</option>
                      </select>
                    </label>
                    <label>
                      Breite ({sizeUnit})
                      <input
                        type="number"
                        inputMode={sizeUnit === "mm" ? "decimal" : "numeric"}
                        min={sizeUnit === "px" ? 1200 : 0}
                        max={sizeUnit === "px" ? 4800 : undefined}
                        step={sizeUnit === "px" ? 1 : 0.01}
                        value={width}
                        onChange={(event) => {
                          setWidth(event.target.value);
                        }}
                        aria-invalid={!size}
                        aria-describedby={!size ? "gps-album-dimensions-error" : undefined}
                      />
                    </label>
                    <label>
                      Höhe ({sizeUnit})
                      <input
                        type="number"
                        inputMode={sizeUnit === "mm" ? "decimal" : "numeric"}
                        min={sizeUnit === "px" ? 1200 : 0}
                        max={sizeUnit === "px" ? 4800 : undefined}
                        step={sizeUnit === "px" ? 1 : 0.01}
                        value={height}
                        onChange={(event) => {
                          setHeight(event.target.value);
                        }}
                        aria-invalid={!size}
                        aria-describedby={!size ? "gps-album-dimensions-error" : undefined}
                      />
                    </label>
                    {!size && (
                      <p
                        role="alert"
                        id="gps-album-dimensions-error"
                        className="gps-album-dialog__field-error"
                      >
                        {sizeUnit === "mm"
                          ? `Wähle je Kante ${millimeters.format((1200 * MM_PER_INCH) / dpi)} bis ${millimeters.format((4800 * MM_PER_INCH) / dpi)} mm bei ${dpi} dpi.`
                          : "Wähle je Kante 1200 bis 4800 px."}{" "}
                        Verwende höchstens 16 Megapixel und ein Seitenverhältnis zwischen 1 zu 2 und
                        2 zu 1.
                      </p>
                    )}
                  </>
                )}
              </fieldset>
              <details className="gps-album-dialog__details">
                <summary>Bildgröße und Auflösung</summary>
                <fieldset disabled={busy}>
                  <label>
                    <span id="gps-album-dpi">Druckauflösung</span>
                    <select
                      aria-labelledby="gps-album-dpi"
                      value={dpi}
                      onChange={(event) => {
                        setDpi(Number(event.target.value) as AlbumDpi);
                      }}
                    >
                      {albumDensities.map((density) => (
                        <option
                          key={density}
                          value={density}
                          disabled={format !== "custom" && !albumOutputSize(format, density)}
                        >
                          {density} dpi
                        </option>
                      ))}
                    </select>
                  </label>
                  <p className="gps-album-dialog__feedback">
                    {format === "custom" && sizeUnit === "px"
                      ? "Die Pixelzahl bleibt gleich. Je höher die Auflösung, desto kleiner ist das gedruckte Bild."
                      : "300 dpi eignen sich für Fotobücher. Eine höhere Auflösung vergrößert die Datei, kann aber fehlende Kartendetails nicht ergänzen."}
                  </p>
                  {format === "square-300" && (
                    <p className="gps-album-dialog__feedback">
                      Für 30 × 30 cm stehen bis zu 300 dpi zur Wahl.
                    </p>
                  )}
                </fieldset>
              </details>
            </section>
            {onSaveDraft && (
              <section
                className="gps-album-dialog__option-group"
                aria-labelledby="gps-album-draft-group"
              >
                <h3 id="gps-album-draft-group">Entwurf im Album</h3>
                <p className="gps-album-dialog__feedback" role="status">
                  {draftStatus}
                </p>
                <button
                  type="button"
                  disabled={!canRender || busy || (!dirty && draftPersisted)}
                  onClick={() => void saveDraft()}
                >
                  {savingDraft ? "Entwurf wird gespeichert …" : "Entwurf im Album speichern"}
                </button>
                {draftError?.key === designKey && (
                  <p className="gps-album-dialog__feedback" role="alert">
                    {draftError.text}
                  </p>
                )}
              </section>
            )}
            <section
              className="gps-album-dialog__option-group"
              aria-labelledby="gps-album-area-group"
            >
              <h3 id="gps-album-area-group" tabIndex={-1}>
                Ausschnitt
              </h3>
              {canChangeArea && (
                <fieldset
                  className="gps-album-dialog__options gps-album-dialog__options--context"
                  disabled={busy}
                >
                  <label>
                    <span id="gps-album-area">Kartenbereich</span>
                    <select
                      aria-labelledby="gps-album-area"
                      value={useViewport ? "viewport" : "selection"}
                      onChange={(event) => {
                        const useVisibleArea = event.target.value === "viewport";
                        if (useVisibleArea) setViewportSnapshot(opening.viewport);
                        setUseViewport(useVisibleArea);
                        updateFraming(defaultAlbumFraming);
                      }}
                    >
                      <option value="selection">
                        {opening.journey ? "Ganze Auswahl einrahmen" : "Gewählter Bereich"}
                      </option>
                      <option value="viewport">Sichtbarer Kartenausschnitt</option>
                    </select>
                  </label>
                </fieldset>
              )}
              <details className="gps-album-dialog__details">
                <summary>Ausschnitt anpassen</summary>
                <fieldset disabled={busy} className="gps-album-dialog__framing">
                  <label>
                    <span id="gps-album-frame">Bildausschnitt</span>
                    <select
                      aria-labelledby="gps-album-frame"
                      value={
                        contextPercent === 0 ? "close" : contextPercent === 52 ? "wide" : "custom"
                      }
                      onChange={(event) => {
                        setContextPercent(
                          event.target.value === "wide"
                            ? 52
                            : event.target.value === "custom"
                              ? 25
                              : 0,
                        );
                      }}
                    >
                      <option value="close">Eng einrahmen</option>
                      <option value="wide">Mehr Umgebung</option>
                      <option value="custom">Individuell</option>
                    </select>
                  </label>
                  <label className="gps-album-dialog__slider">
                    <span>Umgebung</span>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      value={contextPercent}
                      onChange={(event) => {
                        setContextPercent(Number(event.target.value));
                      }}
                      aria-label="Umgebung"
                      aria-valuetext={`${contextPercent} Prozent`}
                    />
                    <span aria-hidden="true">{contextPercent} %</span>
                  </label>
                  <p className="gps-album-dialog__feedback">
                    Zoom und Pfeile ändern, welche {opening.journey ? "Stopps" : "Fotos"} im Bild
                    sind.
                  </p>
                  <label className="gps-album-dialog__slider">
                    <span>Zoom</span>
                    <input
                      type="range"
                      min={50}
                      max={400}
                      step={5}
                      value={framing.zoom}
                      aria-label="Zoom"
                      aria-valuetext={`${framing.zoom} Prozent`}
                      onChange={(event) =>
                        updateFraming({ ...framing, zoom: Number(event.target.value) })
                      }
                    />
                    <span aria-hidden="true">{framing.zoom} %</span>
                  </label>
                  <div
                    className="gps-album-dialog__pan"
                    role="group"
                    aria-label="Ausschnitt verschieben"
                  >
                    <button
                      type="button"
                      title="Nach links"
                      aria-label="Ausschnitt nach links"
                      onClick={() => panFraming("horizontal", -1)}
                    >
                      ←
                    </button>
                    <button
                      type="button"
                      title="Nach rechts"
                      aria-label="Ausschnitt nach rechts"
                      onClick={() => panFraming("horizontal", 1)}
                    >
                      →
                    </button>
                    <button
                      type="button"
                      title="Nach oben"
                      aria-label="Ausschnitt nach oben"
                      onClick={() => panFraming("vertical", 1)}
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      title="Nach unten"
                      aria-label="Ausschnitt nach unten"
                      onClick={() => panFraming("vertical", -1)}
                    >
                      ↓
                    </button>
                  </div>
                  <button
                    type="button"
                    disabled={!framingChanged}
                    onClick={() => updateFraming(defaultAlbumFraming)}
                  >
                    Ausschnitt zurücksetzen
                  </button>
                </fieldset>
              </details>
            </section>
            <section
              className="gps-album-dialog__option-group"
              aria-labelledby="gps-album-output-group"
            >
              <h3 id="gps-album-output-group" tabIndex={-1}>
                Gestaltung
              </h3>
              <fieldset
                className="gps-album-dialog__options gps-album-dialog__options--context"
                disabled={busy}
              >
                <label>
                  <span id="gps-album-palette">Farbwelt</span>
                  <select
                    aria-labelledby="gps-album-palette"
                    value={palette}
                    onChange={(event) => {
                      setPalette(
                        isChoice(["coast", "ink"], event.target.value)
                          ? event.target.value
                          : "sand",
                      );
                    }}
                  >
                    <option value="sand">Sand &amp; Salbei</option>
                    <option value="coast">Küste &amp; Schiefer</option>
                    <option value="ink">Tinte &amp; Papier</option>
                  </select>
                </label>
              </fieldset>
              <details className="gps-album-dialog__details">
                <summary tabIndex={0}>Darstellung</summary>
                <fieldset disabled={busy}>
                  <label>
                    <span id="gps-album-style">Kartenstil</span>
                    <select
                      aria-labelledby="gps-album-style"
                      value={style}
                      onChange={(event) => {
                        setStyle(event.target.value as MapStyle);
                      }}
                    >
                      <option value="standard">Standard</option>
                      <option value="landscape">Landschaft</option>
                      <option value="satellite">Satellit</option>
                    </select>
                  </label>
                  {style === "landscape" && (
                    <label>
                      <input
                        type="checkbox"
                        checked={localPrintRelief}
                        onChange={(event) => setLocalPrintRelief(event.target.checked)}
                      />{" "}
                      Feinere Reliefdetails verwenden
                    </label>
                  )}
                  {style === "satellite" && (
                    <>
                      <label>
                        <input
                          type="checkbox"
                          checked={onlineSatelliteDetails}
                          disabled={unresolvedHiddenStop}
                          aria-describedby="gps-album-satellite-note"
                          onChange={(event) => setOnlineSatelliteDetails(event.target.checked)}
                        />
                        Hochauflösende Satellitendetails einbetten
                      </label>
                      <p id="gps-album-satellite-note">
                        Lädt bei EOX Satellitenkacheln für den Druckausschnitt. Die Auswahl gilt für
                        dieses geöffnete Fotobuch.
                      </p>
                    </>
                  )}
                  <label>
                    <input
                      type="checkbox"
                      checked={onlineExportDetails}
                      disabled={unresolvedHiddenStop}
                      aria-describedby="gps-album-online-note"
                      onChange={(event) => setOnlineExportDetails(event.target.checked)}
                    />{" "}
                    Straßen und Gebäude einbetten
                  </label>
                  <p id="gps-album-online-note">
                    Ruft bei kleinen Ausschnitten die sichtbaren Kartenkacheln bei OpenFreeMap ab.
                    Die Auswahl gilt für dieses geöffnete Fotobuch.
                  </p>
                  {!showStopsList && (
                    <label>
                      Markierungen
                      <select
                        value={markerStyle}
                        onChange={(event) => {
                          setMarkerStyle(event.target.value as AlbumMarkerStyle);
                        }}
                      >
                        <option value="standard">
                          {opening.journey ? "Stopps und Anzahl bei Wiederbesuchen" : "Fotoanzahl"}
                        </option>
                        <option value="dots">Punkte</option>
                        <option value="none">Ausblenden</option>
                      </select>
                    </label>
                  )}
                  <label className="gps-album-dialog__slider">
                    <span>Markergröße</span>
                    <input
                      type="range"
                      min={70}
                      max={140}
                      value={markerScale}
                      onChange={(event) => {
                        setMarkerScale(Number(event.target.value));
                      }}
                      disabled={!showStopsList && markerStyle === "none"}
                      aria-label="Markergröße"
                      aria-valuetext={`${markerScale} Prozent`}
                    />
                    <span aria-hidden="true">{markerScale} %</span>
                  </label>
                  <label>
                    <span id="gps-album-accent">
                      {opening.journey ? "Routenfarbe" : "Markerfarbe"}
                    </span>
                    <span
                      className="gps-album-dialog__swatch"
                      aria-hidden="true"
                      style={{
                        backgroundColor: normalizeAlbumColor(colors.accent) ?? defaultColors.accent,
                      }}
                    />
                    <select
                      aria-labelledby="gps-album-accent"
                      value={accent}
                      onChange={(event) => {
                        setAccent(event.target.value as AlbumAccent);
                        changeColor("accent", "");
                      }}
                    >
                      {Object.entries(albumAccents).map(([value, { name }]) => (
                        <option key={value} value={value}>
                          {name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <input
                      type="checkbox"
                      checked={showNames}
                      onChange={(event) => {
                        setShowNames(event.target.checked);
                      }}
                    />{" "}
                    Ländernamen
                  </label>
                  {!showStopsList && (
                    <label>
                      <input
                        type="checkbox"
                        checked={showPlaceNames}
                        disabled={markerStyle === "none"}
                        onChange={(event) => {
                          setShowPlaceNames(event.target.checked);
                        }}
                      />{" "}
                      Ortsnamen an Markierungen
                    </label>
                  )}
                  {opening.journey && (
                    <label>
                      <input
                        type="checkbox"
                        checked={showRoute}
                        onChange={(event) => {
                          setShowRoute(event.target.checked);
                        }}
                      />{" "}
                      Verbindungslinien
                    </label>
                  )}
                  {!fullBleed && (
                    <label>
                      <input
                        type="checkbox"
                        checked={showPeriod}
                        onChange={(event) => {
                          setShowPeriod(event.target.checked);
                        }}
                      />{" "}
                      Zeitraum im Bild
                    </label>
                  )}
                </fieldset>
              </details>
              <details className="gps-album-dialog__details gps-album-dialog__colors">
                <summary tabIndex={0}>Eigene Farben</summary>
                <fieldset disabled={busy}>
                  {availableColorFields.map(([field, label]) => {
                    const draft = colors[field] ?? "";
                    const selected = normalizeAlbumColor(draft);
                    return (
                      <div className="gps-album-dialog__color" key={field}>
                        <span>{label}</span>
                        <input
                          type="color"
                          aria-label={`${label} auswählen`}
                          value={selected ?? defaultColors[field]}
                          onChange={(event) => changeColor(field, event.target.value)}
                        />
                        <input
                          type="text"
                          aria-label={`${label} als Hexcode`}
                          value={draft}
                          maxLength={7}
                          placeholder={defaultColors[field]}
                          autoComplete="off"
                          spellCheck={false}
                          aria-invalid={Boolean(draft.trim() && !selected)}
                          aria-describedby={invalidColor ? "gps-album-colors-error" : undefined}
                          onChange={(event) => changeColor(field, event.target.value)}
                        />
                      </div>
                    );
                  })}
                  {invalidColor && (
                    <p
                      role="alert"
                      id="gps-album-colors-error"
                      className="gps-album-dialog__field-error"
                    >
                      Gib einen Hexcode mit drei oder sechs Stellen ein, etwa #3B91A8.
                    </p>
                  )}
                  <button
                    type="button"
                    disabled={!Object.values(colors).some(Boolean)}
                    onClick={() => {
                      setColors({});
                    }}
                  >
                    Eigene Farben zurücksetzen
                  </button>
                </fieldset>
              </details>
              {!fullBleed && (
                <details className="gps-album-dialog__details">
                  <summary tabIndex={0}>Schrift und Layout</summary>
                  <fieldset disabled={busy}>
                    <label>
                      Unterzeile (optional)
                      <input
                        value={subtitle}
                        maxLength={100}
                        onChange={(event) => {
                          setSubtitle(event.target.value);
                        }}
                      />
                    </label>
                    <label>
                      Schrift
                      <select
                        aria-label="Schrift"
                        value={formatting.typeface ?? "sans"}
                        onChange={(event) => {
                          changeFormatting(
                            "typeface",
                            event.target.value === "sans" ? "sans" : "serif",
                          );
                        }}
                      >
                        <option value="serif">Klassisch (Serifen)</option>
                        <option value="sans">Modern (serifenlos)</option>
                      </select>
                    </label>
                    <label>
                      Titelausrichtung
                      <select
                        aria-label="Titelausrichtung"
                        value={formatting.alignment ?? "left"}
                        onChange={(event) => {
                          changeFormatting(
                            "alignment",
                            event.target.value === "center" ? "center" : "left",
                          );
                        }}
                      >
                        <option value="left">Links</option>
                        <option value="center">Zentriert</option>
                      </select>
                    </label>
                    <label className="gps-album-dialog__slider">
                      <span>Titelgröße</span>
                      <input
                        type="range"
                        min={75}
                        max={130}
                        value={formatting.titleScale ?? 100}
                        aria-label="Titelgröße"
                        aria-valuetext={`${formatting.titleScale ?? 100} Prozent`}
                        onChange={(event) =>
                          changeFormatting("titleScale", Number(event.target.value))
                        }
                      />
                      <span aria-hidden="true">{formatting.titleScale ?? 100} %</span>
                    </label>
                    <label>
                      Seitenränder
                      <select
                        aria-label="Seitenränder"
                        value={formatting.margins ?? "normal"}
                        onChange={(event) => {
                          changeFormatting(
                            "margins",
                            event.target.value as AlbumFormatting["margins"],
                          );
                        }}
                      >
                        <option value="narrow">Schmal</option>
                        <option value="normal">Normal</option>
                        <option value="wide">Breit</option>
                      </select>
                    </label>
                    {opening.journey && showStopsList && (
                      <label>
                        Spalten der Stoppliste
                        <select
                          aria-label="Spalten der Stoppliste"
                          value={formatting.listColumns ?? 2}
                          onChange={(event) => {
                            changeFormatting("listColumns", event.target.value === "1" ? 1 : 2);
                          }}
                        >
                          <option value="1">Eine Spalte</option>
                          <option value="2">Zwei Spalten</option>
                        </select>
                      </label>
                    )}
                  </fieldset>
                </details>
              )}
            </section>
            {stopToName && (
              <section
                className="gps-album-dialog__option-group"
                aria-labelledby="gps-album-route-group"
              >
                <h3 id="gps-album-route-group" ref={routeHeading} tabIndex={-1}>
                  Route und Stopps
                </h3>
                {!!(
                  annotations.places.unresolved.length ||
                  annotations.legs.unresolved.length ||
                  annotations.overrides.unresolved.length
                ) && (
                  <details className="gps-album-dialog__details">
                    <summary ref={recoverySummary}>
                      {annotations.overrides.unresolved.length
                        ? "Nicht zugeordnete Angaben und Stoppkorrekturen"
                        : "Nicht zugeordnete Beschriftungen und Verkehrsmittel"}
                    </summary>
                    <p>
                      Die Stopps oder Etappen haben sich geändert. Die Angaben bleiben im Entwurf
                      gespeichert. Wähle ein neues Ziel oder entferne die Angabe.
                    </p>
                    <fieldset disabled={busy} className="gps-album-dialog__stop-names">
                      {annotations.places.unresolved.map((id) => (
                        <div key={id}>
                          <label>
                            Ortsname „{placeNames[id]}“ zuordnen
                            <select
                              value=""
                              onChange={(event) => {
                                const target = event.currentTarget.value;
                                if (target) {
                                  updatePlaceName(target, placeNames[id], id);
                                  reanchor(target);
                                  focusAnnotationRecovery();
                                }
                              }}
                            >
                              <option value="">Stopp auswählen</option>
                              {stops
                                ?.filter(
                                  ({ id: target }) =>
                                    !annotationStopNames[target] &&
                                    (!placeNames[target] || target === id) &&
                                    canReanchor(target, { exceptName: id }),
                                )
                                .map((stop) => (
                                  <option value={stop.id} key={stop.id}>
                                    {stop.number}. {stop.title}
                                  </option>
                                ))}
                            </select>
                          </label>
                          <button
                            type="button"
                            onClick={() => {
                              updatePlaceName(id, "");
                              focusAnnotationRecovery();
                            }}
                            aria-label={`Ortsname „${placeNames[id]}“ entfernen`}
                          >
                            Entfernen
                          </button>
                        </div>
                      ))}
                      {annotations.overrides.unresolved.map((id) => (
                        <div
                          key={id}
                          data-hidden-stop-recovery={stopOverrides[id].hidden || undefined}
                        >
                          <label>
                            Stoppkorrektur zuordnen
                            <select
                              value=""
                              onChange={(event) => {
                                const target = event.currentTarget.value;
                                if (!target) return;
                                updateOverride(target, stopOverrides[id], id);
                                reanchor(target);
                                focusAnnotationRecovery();
                              }}
                            >
                              <option value="">Stopp auswählen</option>
                              {stops
                                ?.filter(
                                  ({ id: target }) =>
                                    !annotationOverrides[target] &&
                                    (!stopOverrides[target] || target === id) &&
                                    canReanchor(target, { exceptOverride: id }) &&
                                    (!stopOverrides[id].hidden || visibleStopCount > 1),
                                )
                                .map((stop) => (
                                  <option value={stop.id} key={stop.id}>
                                    {stop.number}. {stop.title}
                                  </option>
                                ))}
                            </select>
                          </label>
                          <p>
                            {stopOverrides[id].hidden ? "Ausgeblendet" : "Verschobene Position"}
                            {stopOverrides[id].latitude !== undefined &&
                              ` · ${stopOverrides[id].latitude}, ${stopOverrides[id].longitude}`}
                          </p>
                          <button
                            type="button"
                            onClick={() => {
                              updateOverride(id);
                              focusAnnotationRecovery();
                            }}
                          >
                            Stoppkorrektur entfernen
                          </button>
                        </div>
                      ))}
                      {annotations.legs.unresolved.map((id) => {
                        const mode = transports[id];
                        if (!mode) return null;
                        return (
                          <div key={id}>
                            <label>
                              Verkehrsmittel „{albumTransports[mode].label}“ zuordnen
                              <select
                                value=""
                                onChange={(event) => {
                                  const target = event.currentTarget.value;
                                  if (target) {
                                    updateTransport(target, mode, id);
                                    reanchor(...target.split(":"));
                                    focusAnnotationRecovery();
                                  }
                                }}
                              >
                                <option value="">Etappe auswählen</option>
                                {legs
                                  ?.filter(
                                    ({ key, start, end }) =>
                                      !annotationLegs[key] &&
                                      (!transports[key] || key === id) &&
                                      [start.id, end.id].every((stopId) =>
                                        canReanchor(stopId, { exceptLeg: id }),
                                      ),
                                  )
                                  .map(({ key, start, end }) => (
                                    <option key={key} value={key}>
                                      {start.number}. {start.title} → {end.number}. {end.title}
                                      {(!printRoute.byId.has(start.id) ||
                                        !printRoute.byId.has(end.id)) &&
                                        " (ausgeblendet)"}
                                    </option>
                                  ))}
                              </select>
                            </label>
                            <button
                              type="button"
                              onClick={() => {
                                updateTransport(id);
                                focusAnnotationRecovery();
                              }}
                              aria-label={`Verkehrsmittel „${albumTransports[mode].label}“ entfernen`}
                            >
                              Entfernen
                            </button>
                          </div>
                        );
                      })}
                    </fieldset>
                  </details>
                )}
                <details className="gps-album-dialog__details">
                  <summary>Stopps beschriften</summary>
                  <fieldset disabled={busy} className="gps-album-dialog__stop-names">
                    <p>
                      Änderungen gelten für diese Fotobuchkarte. Die Nummern entsprechen dem
                      Reiseverlauf.
                    </p>
                    <div className="gps-album-dialog__search">
                      <span>Stopps suchen</span>
                      <SearchField
                        label="Stopps suchen"
                        placeholder="Ort, Datum oder Nummer"
                        value={stopSearch}
                        onChange={setStopSearch}
                      />
                    </div>
                    {stopQuery && (
                      <p role="status">
                        {countWithLabel(
                          matchingStops?.length ?? 0,
                          "passender Stopp",
                          "passende Stopps",
                        )}
                      </p>
                    )}
                    <label>
                      Stopp
                      <select
                        aria-label="Stopp"
                        value={stopToName.id}
                        onChange={(event) => setNameStopId(event.target.value)}
                      >
                        {matchingStops?.every((stop) => stop.id !== stopToName.id) && (
                          <option value={stopToName.id}>
                            {stopToName.number}. {stopToName.title} · aktuell gewählt
                          </option>
                        )}
                        {matchingStops?.map((stop) => (
                          <option key={stop.id} value={stop.id}>
                            {stop.number}. {stop.title}
                            {overrideFor(stop.id)?.hidden ? " · ausgeblendet" : ""}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Eigener Ortsname
                      <input
                        value={placeNames[annotationStopNames[stopToName.id]] ?? ""}
                        maxLength={60}
                        disabled={
                          annotations.places.unresolved.includes(stopToName.id) ||
                          (!annotationStopNames[stopToName.id] && !canReanchor(stopToName.id))
                        }
                        placeholder={stopToName.placeName ?? stopToName.title}
                        onChange={(event) => {
                          const storedId = annotationStopNames[stopToName.id];
                          if (!storedId && annotations.conflictingAnchors.has(stopToName.id))
                            reanchor(stopToName.id);
                          updatePlaceName(storedId ?? stopToName.id, event.target.value);
                        }}
                      />
                    </label>
                    <p>
                      Ermittelte Position: {stopToName.latitude.toFixed(5)},{" "}
                      {stopToName.longitude.toFixed(5)}
                    </p>
                    <fieldset
                      className="gps-album-dialog__stop-overrides"
                      disabled={
                        !annotationOverrides[stopToName.id] &&
                        (!canReanchor(stopToName.id) ||
                          Object.keys(stopOverrides).length >= MAX_ALBUM_STOP_OVERRIDES)
                      }
                    >
                      <label className="gps-album-dialog__stop-visibility">
                        <input
                          type="checkbox"
                          checked={Boolean(selectedOverride?.hidden)}
                          disabled={!selectedOverride?.hidden && visibleStopCount <= 1}
                          onChange={(event) =>
                            changeSelectedOverride({
                              ...selectedOverride,
                              hidden: event.target.checked,
                            })
                          }
                        />
                        Stopp im Fotobuch ausblenden
                      </label>
                      <PrintStopPosition
                        key={stopToName.id}
                        latitude={selectedOverride?.latitude ?? stopToName.latitude}
                        longitude={selectedOverride?.longitude ?? stopToName.longitude}
                        corrected={selectedOverride?.latitude !== undefined}
                        places={placeIndex}
                        onApply={(latitude, longitude) =>
                          changeSelectedOverride({ ...selectedOverride, latitude, longitude })
                        }
                        onReset={() => changeSelectedOverride({ hidden: selectedOverride?.hidden })}
                      />
                    </fieldset>
                  </fieldset>
                </details>
                {Boolean(legs?.length) && (
                  <details className="gps-album-dialog__details gps-album-dialog__route">
                    <summary tabIndex={0}>Route gestalten</summary>
                    <p>
                      Die Vorschläge beruhen auf Luftlinie und Aufnahmezeiten. Erst deine Auswahl
                      erscheint im Fotobuch.
                    </p>
                    <fieldset disabled={busy} aria-label="Verkehrsmittel pro Etappe">
                      {legs?.map((leg) => {
                        const { key } = leg;
                        const visibleStart = printRoute.byId.get(leg.start.id);
                        const visibleEnd = printRoute.byId.get(leg.end.id);
                        const hidden = !visibleStart || !visibleEnd;
                        const start = visibleStart ?? leg.start;
                        const end = visibleEnd ?? leg.end;
                        const controlId = `gps-album-transport-${key}`;
                        const storedKey = annotationLegs[key] ?? key;
                        const unresolved =
                          annotations.legs.unresolved.includes(key) ||
                          (!annotationLegs[key] &&
                            ![start.id, end.id].every((id) => canReanchor(id)));
                        const selectedMode = transports[annotationLegs[key]];
                        const suggestion =
                          !hidden && !unresolved && !selectedMode
                            ? journeyTransportSuggestion(start, end)
                            : undefined;
                        const changeTransport = (mode?: AlbumTransport) => {
                          if (!annotationLegs[key] && mode)
                            reanchor(
                              ...[start.id, end.id].filter((id) =>
                                annotations.conflictingAnchors.has(id),
                              ),
                            );
                          updateTransport(storedKey, mode);
                        };
                        return (
                          <div key={key} className="gps-album-dialog__leg">
                            <label>
                              <span id={`gps-album-leg-${key}`}>
                                {start.number}. {start.title} → {end.number}. {end.title}
                                {hidden && " (ausgeblendet)"}
                              </span>
                              <span className="gps-album-dialog__transport-select">
                                {selectedMode && <JourneyTransportIcon mode={selectedMode} />}
                                <select
                                  id={controlId}
                                  aria-labelledby={`gps-album-leg-${key}`}
                                  disabled={unresolved || hidden}
                                  value={selectedMode ?? ""}
                                  onChange={(event) => {
                                    changeTransport(
                                      event.target.value
                                        ? (event.target.value as AlbumTransport)
                                        : undefined,
                                    );
                                  }}
                                >
                                  <option value="">Nicht angegeben</option>
                                  {Object.entries(albumTransports).map(([value, { label }]) => (
                                    <option key={value} value={value}>
                                      {label}
                                    </option>
                                  ))}
                                </select>
                              </span>
                            </label>
                            {suggestion && (
                              <div className="gps-album-dialog__transport-hint">
                                <span>{suggestion.evidence}</span>
                                {suggestion.modes.map((mode) => (
                                  <button
                                    key={mode}
                                    type="button"
                                    onClick={() => {
                                      changeTransport(mode);
                                      document.getElementById(controlId)?.focus();
                                    }}
                                    aria-label={`${albumTransports[mode].label} für Etappe ${start.number} bis ${end.number} übernehmen`}
                                  >
                                    <JourneyTransportIcon mode={mode} />
                                    {albumTransports[mode].label}
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </fieldset>
                  </details>
                )}
              </section>
            )}
            <div className="gps-album-dialog__reset">
              <button
                type="button"
                disabled={!dirty || busy}
                onClick={() => setLeaveDesign("reset")}
              >
                Gestaltung zurücksetzen
              </button>
              {resetKey === designKey && (
                <p className="gps-album-dialog__feedback" role="status">
                  Gestaltung zurückgesetzt.
                </p>
              )}
            </div>
          </section>
        </div>
        <footer className="gps-album-dialog__footer">
          {!saving && lastExport?.key !== designKey && exportError?.key !== designKey && page && (
            <p className="gps-album-dialog__file">
              {canExportArchive ? `${page.total} Seiten · ein PNG pro Seite im ZIP` : pageFilename}
            </p>
          )}
          <div className="gps-album-dialog__exports" role="group" aria-label="Datei exportieren">
            <button
              type="button"
              className={canExportArchive ? undefined : "gps-album-dialog__export-primary"}
              disabled={!canExport || busy}
              onClick={() => void save()}
            >
              {saving === "page"
                ? "PNG wird erstellt …"
                : previewCount > 1
                  ? "Diese Seite als PNG speichern"
                  : "PNG speichern"}
            </button>
            {canExportArchive && (
              <button
                type="button"
                className="gps-album-dialog__export-primary"
                disabled={!canExport || busy}
                onClick={() => void saveArchive()}
              >
                {saving === "archive" ? "ZIP wird erstellt …" : "Alle Seiten als ZIP speichern"}
              </button>
            )}
          </div>
          {exportError?.key === designKey && (
            <p className="gps-album-dialog__feedback" role="alert">
              {exportError.text}
            </p>
          )}
          {lastExport?.key === designKey && !saving && !exportError && (
            <p className="gps-album-dialog__feedback" role="status">
              {lastExport.text}
            </p>
          )}
          {saving && (
            <p className="gps-album-dialog__feedback" role="status">
              {exportStage === "native"
                ? "Im Desktopdialog einen Speicherort wählen und die Datei speichern."
                : exportStage === "packing"
                  ? "Die gerenderten Seiten werden als ZIP gepackt …"
                  : saving === "archive"
                    ? `Seite ${archivePage} von ${pages.length} wird für das ZIP vorbereitet.`
                    : "Die Druckseite wird als PNG gerendert …"}
            </p>
          )}
        </footer>
      </section>
      {leaveDesign && (
        <div className="gps-album-overlay gps-album-confirm-overlay">
          <section
            className="gps-album-confirm"
            ref={confirmationDialog}
            role="dialog"
            aria-modal="true"
            aria-labelledby="gps-album-confirm-title"
          >
            <h2 id="gps-album-confirm-title">
              {leaveDesign === "close" && onSaveDraft
                ? "Ungespeicherte Änderungen am Fotobuch"
                : "Änderungen am Fotobuch verwerfen?"}
            </h2>
            <p>
              {leaveDesign === "close"
                ? onSaveDraft && canRender
                  ? "Speichere die Änderungen im Album oder verwirf sie."
                  : "Beim Verwerfen gehen deine Änderungen an der Gestaltung verloren."
                : "Die Gestaltung kehrt zum vorherigen Stand zurück."}
            </p>
            {lastExport && <p>Bereits exportierte Dateien bleiben erhalten.</p>}
            {draftError?.key === designKey && (
              <p className="gps-album-dialog__feedback" role="alert">
                {draftError.text}
              </p>
            )}
            <div>
              <button
                type="button"
                className="secondary-button"
                data-initial-focus
                disabled={busy}
                onClick={() => setLeaveDesign(undefined)}
              >
                Weiter bearbeiten
              </button>
              <button
                type="button"
                className="secondary-button"
                disabled={busy}
                onClick={discardChanges}
              >
                Entwurf verwerfen
              </button>
              {leaveDesign === "close" && onSaveDraft && canRender && (
                <button
                  type="button"
                  className="primary-button"
                  disabled={busy}
                  onClick={() => void saveDraft(true)}
                >
                  {savingDraft ? "Entwurf wird gespeichert …" : "Entwurf speichern und schließen"}
                </button>
              )}
            </div>
          </section>
        </div>
      )}
    </div>,
    document.body,
  );
}

function PrintStopPosition({
  latitude,
  longitude,
  corrected,
  places,
  onApply,
  onReset,
}: {
  latitude: number;
  longitude: number;
  corrected: boolean;
  places?: readonly JourneyPlace[];
  onApply: (latitude: number, longitude: number) => void;
  onReset: () => void;
}) {
  const errorId = useId();
  const applyButton = useRef<HTMLButtonElement>(null);
  const [north, setNorth] = useState(String(latitude));
  const [east, setEast] = useState(String(longitude));
  const [invalid, setInvalid] = useState(false);
  const [placeSearch, setPlaceSearch] = useState("");
  const placeQuery = searchKey(placeSearch.trim());
  const suggestions =
    placeQuery.length >= 2
      ? places?.filter(([, , name]) => searchKey(name).includes(placeQuery)).slice(0, 8)
      : undefined;
  useEffect(() => {
    setNorth(String(latitude));
    setEast(String(longitude));
    setInvalid(false);
  }, [latitude, longitude]);
  const parse = (value: string) =>
    /^[-+]?(?:\d+(?:[.,]\d+)?|[.,]\d+)$/.test(value.trim())
      ? Number(value.trim().replace(",", "."))
      : Number.NaN;
  return (
    <div className="gps-album-dialog__stop-position">
      {!!places?.length && (
        <div>
          <div className="gps-album-dialog__search">
            <span>Ort als Position suchen</span>
            <SearchField
              label="Ort als Position suchen"
              placeholder="Ortsname"
              value={placeSearch}
              onChange={setPlaceSearch}
            />
          </div>
          {suggestions?.length ? (
            <label>
              Ortsvorschlag
              <select
                value=""
                onChange={(event) => {
                  if (event.target.value === "") return;
                  const [lat, lon] = suggestions[Number(event.target.value)];
                  setNorth(String(lat));
                  setEast(String(lon));
                  setInvalid(false);
                }}
              >
                <option value="">Position in die Felder übernehmen</option>
                {suggestions.map(([lat, lon, name], index) => (
                  <option key={index} value={index}>
                    {name} · {lat.toFixed(2)}, {lon.toFixed(2)}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            suggestions && <p role="status">Kein Ortsvorschlag gefunden.</p>
          )}
        </div>
      )}
      <label>
        Breitengrad
        <input
          type="text"
          inputMode="decimal"
          value={north}
          aria-invalid={invalid || undefined}
          aria-describedby={invalid ? errorId : undefined}
          onChange={(event) => {
            setNorth(event.target.value);
            setInvalid(false);
          }}
        />
      </label>
      <label>
        Längengrad
        <input
          type="text"
          inputMode="decimal"
          value={east}
          aria-invalid={invalid || undefined}
          aria-describedby={invalid ? errorId : undefined}
          onChange={(event) => {
            setEast(event.target.value);
            setInvalid(false);
          }}
        />
      </label>
      {invalid && (
        <p role="alert" id={errorId}>
          Gib einen Breitengrad von −90 bis 90 und einen Längengrad von −180 bis 180 ein.
        </p>
      )}
      <div className="gps-map-discovery__actions">
        <button
          ref={applyButton}
          type="button"
          onClick={() => {
            const nextLatitude = parse(north);
            const nextLongitude = parse(east);
            if (
              !Number.isFinite(nextLatitude) ||
              !Number.isFinite(nextLongitude) ||
              Math.abs(nextLatitude) > 90 ||
              Math.abs(nextLongitude) > 180
            ) {
              setInvalid(true);
              return;
            }
            setNorth(String(nextLatitude));
            setEast(String(nextLongitude));
            onApply(nextLatitude, nextLongitude);
          }}
        >
          Position übernehmen
        </button>
        {corrected && (
          <button
            type="button"
            onClick={() => {
              applyButton.current?.focus();
              onReset();
            }}
          >
            Ermittelte Position verwenden
          </button>
        )}
      </div>
    </div>
  );
}
