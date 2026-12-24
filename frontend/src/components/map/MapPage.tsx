import ActionPopover from "../shared/ActionPopover";
import { OptionGroup } from "../shared/OptionGroup";
import { ActionButton } from "../shared/ActionButton";
import { ModeSwitch } from "../shared/ModeSwitch";
import { Icon } from "../shared/Icon";
import LoadingStatus from "../shared/LoadingStatus";
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  API_BASE,
  apiFetch,
  fetchMapPoints,
  imageThumbnailUrl,
  fetchSelectedMapPoints,
  readApiError,
  type MapImage,
  type MapImageCursor,
  type MapPoint,
  type MapPointsResponse,
} from "../../utils/api";
import WorldMap, {
  boundsForView,
  countryLabels,
  normalizedView,
  type MapStyle,
  type MapBounds,
  type MapGrid,
  type MapView,
} from "./WorldMap";
import MapGallery, { type MapGalleryOpening } from "./MapGallery";
import MapPhotoTile from "./MapPhotoTile";
import MapAlbumDialog, { type MapAlbumOpening } from "./MapAlbumDialog";
import MapJourney, { journeyStopLabel } from "./MapJourney";
import MapVisits from "./MapVisits";
import MapTrips from "./MapTrips";
import MapObservedPlaces from "./MapObservedPlaces";
import AlbumPickerDialog from "../shared/AlbumPickerDialog";
import type { HelpMapAction } from "../shared/helpTopics";
import {
  updatePhotoAlbum,
  usePhotoAlbums,
  type AlbumJourney,
  type PhotoAlbum,
} from "../../utils/photoAlbums";
import {
  applyTripSelection,
  photoIdsForTrip,
  selectedTripDays,
  type TravelHome,
  type TripSelection,
} from "./journeyTrips";
import { fitAlbumJourney } from "./MapAlbumArtwork";
import {
  fetchJourney,
  fetchMapSelection,
  fetchMapYears,
  hasMapCoordinates,
  MAP_PHOTO_PAGE_SIZE,
  omitInferredPhotos,
  type Journey,
  type JourneyDetail,
} from "./mapData";
import { useAutoLoadMore } from "./useAutoLoadMore";
import { describeMapDates, formatMapDate, parseMapDate } from "./mapDates";
import { readMapDraftSource } from "./mapDraftSource";
import { mapViewportWidth, subscribeToMapViewport } from "./mapViewport";
import { countWithLabel } from "../../utils/germanFormatting";
import type { GeoPhotoSelection } from "../../utils/geoPhotoSelection";
import { subscribeToTopic } from "../../utils/events";
import { useFavoritesRefresh } from "../../utils/favorites";
import { FavoriteHeartIcon } from "../shared/FavoriteToggle";
import { useWorkspaceNavigation } from "../../hooks/useWorkspaceNavigation";
import { useUiPreferences } from "../../hooks/useUiPreferences";
import "./map.css";
import "./cartography.css";
import "./map-workspace.css";

const PAGE_SIZE = MAP_PHOTO_PAGE_SIZE;
const MAX_IMAGE_REQUEST_SIZE = 200;
const MAP_LIBRARY_EVENTS = new Set([
  "database_import",
  "delete_image",
  "image_path_cleanup",
  "image_rename",
  "import_completed",
  "albums_changed",
]);
const EMPTY_POINTS: MapPoint[] = [];
const EMPTY_IMAGES: MapImage[] = [];
type MapResult<T> = { key: string; data: T | null; error: string };
type DateFields = { from: string; to: string };
type MapPane = "map" | "results";
type DateError = { field: keyof DateFields | "both"; text: string };
const reversedDates: DateError = {
  field: "both",
  text: "Das Enddatum muss am oder nach dem Startdatum liegen.",
};
type ImagePage = {
  items: MapImage[];
  total: number;
  nextCursor: MapImageCursor | null;
  extended: boolean;
};
type MapImageResult = MapResult<ImagePage> & { revision: number };
const OFFLINE_PLACE_ZOOM = 24;
const INITIAL_VIEW: MapView = { longitude: 0, latitude: 0, zoom: 1 };
const REGIONS: { label: string; view: MapView }[] = [
  { label: "Welt", view: INITIAL_VIEW },
  { label: "Europa", view: { longitude: 12, latitude: 51, zoom: 5 } },
  { label: "Nordamerika", view: { longitude: -100, latitude: 43, zoom: 3 } },
  { label: "Südamerika", view: { longitude: -62, latitude: -18, zoom: 3 } },
  { label: "Asien", view: { longitude: 105, latitude: 34, zoom: 3 } },
  { label: "Afrika", view: { longitude: 20, latitude: 1, zoom: 3 } },
  { label: "Ozeanien", view: { longitude: 138, latitude: -27, zoom: 3 } },
];

interface Props {
  active: boolean;
  helpAction?: HelpMapAction;
  choosingHelpTrip?: boolean;
  onHelpTripSelected?: () => void;
  openAlbumId?: string;
  openAlbumDraft?: { id: string; sequence: number };
  openPhotoId?: number;
  onReturnToPhoto?: () => void;
  returnToPhotoLabel?: string;
  onAlbumChange?: (albumId?: string, options?: { replace?: boolean }) => void;
  onNavigateToCluster: (clusterId: number, personName?: string | null) => void;
  onOpenImages?: (selection: GeoPhotoSelection) => void;
}

interface MapWorkspace {
  view: MapView;
  mode: "locations" | "journey";
  region: MapBounds | null;
  regionName: string;
  fromDate: string;
  toDate: string;
  datePreset: string;
  dateDraft?: DateFields;
  dateEntryError?: DateError;
  albumId: string;
  favoritesOnly?: boolean;
  journeyDetail: JourneyDetail;
  journeyStopId?: string;
  includeInferred: boolean;
  home?: TravelHome;
  trip?: TripSelection;
  resultScroll: number;
  compactPane: MapPane;
  filtersOpen: boolean;
  loadedResults?: MapImageResult;
  journeyOrigin?: JourneyOrigin;
  photoContextId?: number;
  discoverTrips?: number;
  tripSearch?: string;
}

type JourneyOrigin = Pick<
  MapWorkspace,
  | "view"
  | "mode"
  | "region"
  | "regionName"
  | "fromDate"
  | "toDate"
  | "datePreset"
  | "journeyDetail"
  | "journeyStopId"
  | "includeInferred"
  | "trip"
  | "compactPane"
  | "resultScroll"
  | "discoverTrips"
  | "tripSearch"
> & {
  previous?: JourneyOrigin;
};

const formatter = new Intl.NumberFormat("de-DE");
const formatCount = (count: number) => formatter.format(count);
const shortDate = new Intl.DateTimeFormat("de-DE", {
  day: "numeric",
  month: "short",
  timeZone: "UTC",
});
const year = new Date().getFullYear();

const countries = [...countryLabels].sort((a, b) => a.name.localeCompare(b.name, "de"));
const countryOptions = countries.map(({ code, name }) => (
  <option key={code} value={code}>
    {name}
  </option>
));

function viewForBounds(bounds: MapBounds): MapView {
  // The interactive map has fixed world edges. Show both sides of a date-line crossing.
  if (bounds.west > bounds.east || bounds.west < -180 || bounds.east > 180) return INITIAL_VIEW;
  return normalizedView({
    longitude: (bounds.west + bounds.east) / 2,
    latitude: (bounds.south + bounds.north) / 2,
    zoom: Math.min(360 / (bounds.east - bounds.west), 180 / (bounds.north - bounds.south)) * 0.9,
  });
}

function journeyView(journey: Journey, detail: JourneyDetail) {
  return viewForBounds(
    fitAlbumJourney(journey.stops, journey.connections, detail === "city" ? 0.008 : 0.08),
  );
}

const MapPage: React.FC<Props> = ({
  active,
  openAlbumId,
  openAlbumDraft,
  openPhotoId,
  onReturnToPhoto,
  returnToPhotoLabel,
  onAlbumChange,
  onNavigateToCluster,
  onOpenImages,
  helpAction,
  choosingHelpTrip,
  onHelpTripSelected,
}) => {
  const fitAlbumOnOpen = useRef<string>();
  const [showPreviews, setShowPreviews] = useState(true);
  const [view, setView] = useState<MapView>(INITIAL_VIEW);
  const [mode, setMode] = useState<"locations" | "journey">("locations");
  const {
    values: { map_style: mapStyle, map_country_names: showNames, map_online_details: allowDetails },
    loading: preferencesLoading,
    failure: preferenceFailure,
    setPreference,
  } = useUiPreferences();
  // Wait for the stored opt-out before mounting any layer that requests external tiles.
  const preferencesReady =
    !preferencesLoading && preferenceFailure !== "load" && preferenceFailure !== "library-recovery";
  const onlineDetails = preferencesReady && allowDetails;
  const [journeyResult, setJourneyResult] = useState<MapResult<Journey> | null>(null);
  const [journeyStopId, setJourneyStopId] = useState<string | undefined>();
  const [journeyOrigin, setJourneyOrigin] = useState<JourneyOrigin>();
  const [discoverTrips, setDiscoverTrips] = useState(0);
  const [photoRouteResult, setPhotoRouteResult] = useState<{
    id: number;
    photo?: MapImage;
    error?: string;
  }>();
  const [photoRouteRetry, setPhotoRouteRetry] = useState(0);
  const appliedPhotoRoute = useRef<number>();
  const photoRoute = photoRouteResult?.id === openPhotoId ? photoRouteResult : undefined;
  const routePhoto = photoRoute?.photo;
  const routePhotoDay = routePhoto?.captured_at?.slice(0, 10);
  const photoDay =
    routePhotoDay && parseMapDate(routePhotoDay) === routePhotoDay ? routePhotoDay : undefined;
  const [stopGroup, setStopGroup] = useState<string[]>();
  const framedJourney = useRef<string>();
  const preserveRestoredView = useRef(false);
  const [journeyRetry, setJourneyRetry] = useState(0);
  const [journeyDetail, setJourneyDetail] = useState<JourneyDetail>("trip");
  const [includeInferred, setIncludeInferred] = useState(true);
  const isJourney = mode === "journey";
  const [pointGrid, setPointGrid] = useState<MapGrid | null>(null);
  const [region, setRegion] = useState<MapBounds | null>(null);
  const [regionName, setRegionName] = useState("");
  const [selectMode, setSelectMode] = useState(false);
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [dateDraft, setDateDraft] = useState<DateFields>();
  const [dateEntryError, setDateEntryError] = useState<DateError>();
  const [datePreset, setDatePreset] = useState("all");
  const [mapYears, setMapYears] = useState<{ key: string; years: string[] }>();
  const [viewportWidth, setViewportWidth] = useState(mapViewportWidth);
  const [workspaceWidth, setWorkspaceWidth] = useState(0);
  const workspaceRef = useRef<HTMLDivElement>(null);
  const compactLayout = workspaceWidth ? workspaceWidth < 780 : viewportWidth <= 960;
  const wideHeader = workspaceWidth >= 1120;
  const wasCompact = useRef(compactLayout);
  const [compactPane, setCompactPane] = useState<MapPane>("map");
  const [queryPanel, setQueryPanel] = useState<"filters" | "places">();
  const filtersOpen = queryPanel === "filters";
  const placesOpen = queryPanel === "places";
  const placeInput = useRef<HTMLInputElement>(null);
  const [tripSearch, setTripSearch] = useState("");
  const placesButton = useRef<HTMLButtonElement>(null);
  const [selectionOpen, setSelectionOpen] = useState(false);
  const filtersButton = useRef<HTMLButtonElement>(null);
  const selectionButton = useRef<HTMLButtonElement>(null);
  const workspaceControls = useRef<HTMLDivElement>(null);
  const filterPanel = useRef<HTMLElement>(null);
  const selectionPanel = useRef<HTMLElement>(null);
  const photoActionsArea = useRef<HTMLDivElement>(null);
  const stopGranularitySelect = useRef<HTMLSelectElement>(null);
  const selectionSummary = useRef<HTMLElement>(null);
  const photobookButton = useRef<HTMLButtonElement>(null);
  const mapPaneButton = useRef<HTMLButtonElement>(null);
  const resultsPaneButton = useRef<HTMLButtonElement>(null);
  const mapPanelRef = useRef<HTMLElement>(null);
  const focusResults = useRef(false);
  const savedResultScroll = useRef(0);
  const [pointsResult, setPointsResult] = useState<MapResult<MapPointsResponse> | null>(null);
  const [imagesResult, setImagesResult] = useState<MapImageResult | null>(null);
  const [moreLoading, setMoreLoading] = useState(false);
  const [moreError, setMoreError] = useState("");
  const resultsRef = useRef<HTMLElement>(null);
  const stopPhotosRef = useRef<HTMLHeadingElement>(null);
  const stopOpener = useRef<HTMLButtonElement>();
  const focusStopPhotos = useRef(false);
  const restoreResultScroll = useRef<number>();
  const moreController = useRef<AbortController | null>(null);
  const galleryOpenerRef = useRef<HTMLElement | null>(null);
  const albumOpenerRef = useRef<HTMLButtonElement | null>(null);
  const [visits, setVisits] = useState<{ selection: GeoPhotoSelection; label: string }>();
  const [gallery, setGallery] = useState<MapGalleryOpening | null>(null);
  const [album, setAlbum] = useState<MapAlbumOpening | null>(null);
  const openedDraftRequest = useRef<number>();
  const [pointRefresh, setPointRefresh] = useState(0);
  const [imageRefresh, setImageRefresh] = useState(0);
  const [libraryRevision, setLibraryRevision] = useState(0);
  const libraryGeneration = useRef(0);
  const [placeLibraryEpoch, setPlaceLibraryEpoch] = useState(0);
  const [albumId, setAlbumId] = useState("");
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  const savedDraftAlbum = useRef<PhotoAlbum>();
  const {
    albums: albumList,
    loading: albumsLoading,
    error: albumsError,
    reload: reloadAlbums,
  } = usePhotoAlbums(active);
  const [checkedAlbumRoute, setCheckedAlbumRoute] = useState<{
    id: string;
    album?: PhotoAlbum;
    missing?: true;
    error?: string;
  }>();
  const albumRouteCheck = checkedAlbumRoute?.id === openAlbumId ? checkedAlbumRoute : undefined;
  const albumRouteInList = Boolean(
    openAlbumId && albumList.some((item) => item.id === openAlbumId),
  );
  const checkedAlbum = albumRouteCheck?.album;
  const albums = useMemo(
    () => (checkedAlbum && !albumRouteInList ? [...albumList, checkedAlbum] : albumList),
    [albumList, albumRouteInList, checkedAlbum],
  );
  const listedAlbum = albums.find((item) => item.id === albumId);
  const selectedAlbum =
    listedAlbum &&
    savedDraftAlbum.current?.id === albumId &&
    savedDraftAlbum.current.updated_at > listedAlbum.updated_at
      ? savedDraftAlbum.current
      : listedAlbum;
  const [home, setHome] = useState<TravelHome>();
  const [trip, setTrip] = useState<TripSelection>();
  const [saveSelection, setSaveSelection] = useState<{
    selection: GeoPhotoSelection;
    label: string;
    journey?: AlbumJourney;
    initialName?: string;
  }>();
  const [savedTrip, setSavedTrip] = useState<{ album: PhotoAlbum; book: MapAlbumOpening }>();
  const savedTripRef = useRef<HTMLParagraphElement>(null);
  const focusSavedTrip = useRef(false);
  const albumPickerOpener = useRef<HTMLElement | null>(null);
  const openedAlbumRoute = useRef<string>();
  const [albumRouteRevision, setAlbumRouteRevision] = useState(0);
  const [routeNotice, setRouteNotice] = useState("");
  const showResultsPane = !compactLayout || compactPane === "results";
  const resultsScroller = () =>
    compactLayout ? resultsRef.current?.closest(".page-content") : resultsRef.current;

  useLayoutEffect(() => {
    const workspace = workspaceRef.current;
    if (!workspace) return;
    const measure = () => {
      const workspaceSize = workspace.clientWidth;
      const windowSize = mapViewportWidth();
      const compact = workspaceSize ? workspaceSize < 780 : windowSize <= 960;
      if (compact && !wasCompact.current) {
        const focused = document.activeElement;
        if (resultsRef.current?.contains(focused)) setCompactPane("results");
        else if (mapPanelRef.current?.contains(focused)) setCompactPane("map");
      }
      wasCompact.current = compact;
      setWorkspaceWidth(workspaceSize);
      setViewportWidth(windowSize);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(workspace);
    const unsubscribe = subscribeToMapViewport(measure);
    return () => {
      observer.disconnect();
      unsubscribe();
    };
  }, []);

  const { checkpoint } = useWorkspaceNavigation<MapWorkspace>("map", {
    capture: () => ({
      view,
      mode,
      region,
      regionName,
      fromDate,
      toDate,
      datePreset,
      dateDraft,
      dateEntryError,
      albumId,
      favoritesOnly,
      journeyDetail,
      journeyStopId,
      includeInferred,
      home,
      trip,
      compactPane,
      filtersOpen,
      journeyOrigin,
      photoContextId: appliedPhotoRoute.current,
      discoverTrips,
      tripSearch,
      resultScroll: showResultsPane
        ? (resultsScroller()?.scrollTop ?? 0)
        : savedResultScroll.current,
      loadedResults:
        imageResult?.data?.extended && imageResult.revision === libraryRevision
          ? imageResult
          : undefined,
    }),
    restore: (saved) => {
      fitAlbumOnOpen.current = undefined;
      setView(saved?.view ?? INITIAL_VIEW);
      setMode(saved?.mode ?? "locations");
      setRegion(saved?.region ?? null);
      setRegionName(saved?.regionName ?? "");
      setFromDate(saved?.fromDate ?? "");
      setToDate(saved?.toDate ?? "");
      setDatePreset(saved?.datePreset ?? "all");
      setDateDraft(saved?.dateDraft);
      setDateEntryError(saved?.dateEntryError);
      setAlbumId(saved?.albumId ?? "");
      setFavoritesOnly(saved?.favoritesOnly === true);
      setJourneyDetail(saved?.journeyDetail ?? "trip");
      setJourneyStopId(saved?.journeyStopId);
      setStopGroup(undefined);
      framedJourney.current = undefined;
      preserveRestoredView.current = saved?.mode === "journey";
      if (saved?.loadedResults) setImagesResult(saved.loadedResults);
      setIncludeInferred(saved?.includeInferred ?? true);
      setHome(saved?.home);
      setTrip(saved?.trip);
      setJourneyOrigin(saved?.journeyOrigin);
      setDiscoverTrips(saved?.discoverTrips ?? 0);
      setTripSearch(saved?.tripSearch ?? "");
      appliedPhotoRoute.current = saved?.photoContextId;
      setPhotoRouteResult((result) => (result?.id === saved?.photoContextId ? result : undefined));
      setSelectMode(false);
      setRouteNotice("");
      setSavedTrip(undefined);
      setCompactPane(saved?.compactPane ?? "map");
      setQueryPanel((saved?.filtersOpen ?? Boolean(saved?.dateEntryError)) ? "filters" : undefined);
      setSelectionOpen(false);
      openedAlbumRoute.current = saved?.albumId || undefined;
      restoreResultScroll.current = saved?.resultScroll ?? 0;
      setAlbumRouteRevision((revision) => revision + 1);
    },
  });

  const hasInvalidDates = Boolean(fromDate && toDate && fromDate > toDate);
  const dateError = dateEntryError ?? (hasInvalidDates ? reversedDates : undefined);
  const waitingForRouteAlbum = Boolean(openAlbumId && albumId !== openAlbumId);
  const canShowResults =
    !hasInvalidDates && !waitingForRouteAlbum && (!openPhotoId || Boolean(photoRoute));
  const canLoad = active && canShowResults;
  const showPoints = canShowResults && !isJourney && pointGrid !== null;
  const canLoadPoints = active && showPoints;
  const handleGridChange = useCallback((grid: MapGrid) => {
    setPointGrid((current) =>
      current?.columns === grid.columns && current.rows === grid.rows ? current : grid,
    );
  }, []);
  const viewport = useMemo(() => boundsForView(view), [view]);
  const filterBounds = region || viewport;
  const areaInView =
    !region ||
    (viewport.west <= (region.west > region.east ? -180 : region.west) + 0.0001 &&
      viewport.east >= (region.west > region.east ? 180 : region.east) - 0.0001 &&
      viewport.south <= region.south + 0.0001 &&
      viewport.north >= region.north - 0.0001);
  const regionChoice = isJourney
    ? region
      ? REGIONS.some((item) => item.label === regionName)
        ? regionName
        : "custom"
      : "Welt"
    : REGIONS.find((item) => JSON.stringify(item.view) === JSON.stringify(view))?.label || "custom";
  const queryFrom = trip?.day || fromDate;
  const queryTo = trip?.day || toDate;
  const shownDates = dateDraft ?? { from: formatMapDate(fromDate), to: formatMapDate(toDate) };
  const dates = {
    from_date: queryFrom || undefined,
    to_date: queryTo || undefined,
    album_id: albumId || undefined,
    favorites_only: favoritesOnly ? (true as const) : undefined,
  };
  // A background refresh can keep displaying the last route for this exact selection.
  const journeyKey = JSON.stringify([
    queryFrom,
    queryTo,
    region,
    journeyDetail,
    albumId,
    favoritesOnly,
  ]);
  const journeyState =
    isJourney && canShowResults && journeyResult?.key === journeyKey ? journeyResult : null;
  const baseJourney = journeyState?.data;
  const tripsSource = baseJourney ?? (trip ? journeyResult?.data : null);
  const journey = useMemo(() => {
    if (!baseJourney) return baseJourney;
    const scope = includeInferred ? baseJourney : omitInferredPhotos(baseJourney);
    return trip ? applyTripSelection(scope, photoIdsForTrip(trip)) : scope;
  }, [baseJourney, includeInferred, trip]);
  const journeyFrameKey = JSON.stringify([
    journeyKey,
    trip?.trip.id,
    trip?.includeArrival,
    trip?.includeDeparture,
  ]);
  const journeyStop = journey?.stops.find((stop) => stop.id === journeyStopId);
  const stopDay = journeyStop?.start.slice(0, 10);
  const showImages = canShowResults && (!isJourney || Boolean(journeyStop));
  const canLoadImages = active && showImages;
  const locationPhotoIds = useMemo(
    () => (!isJourney && trip ? [...photoIdsForTrip(trip)] : undefined),
    [isJourney, trip],
  );
  const selection: GeoPhotoSelection =
    isJourney && journeyStop
      ? { ...dates, image_ids: journeyStop.image_ids }
      : { ...dates, bounds: filterBounds, image_ids: locationPhotoIds };
  const stopMembership = useMemo(() => journeyStop?.image_ids.join(","), [journeyStop]);
  const inferredIds = useMemo(
    () =>
      journeyStop?.inferred_image_ids?.length ? new Set(journeyStop.inferred_image_ids) : undefined,
    [journeyStop],
  );
  const journeySelection: GeoPhotoSelection | undefined = journey?.photo_count
    ? { ...dates, image_ids: journey.stops.flatMap((stop) => stop.image_ids) }
    : undefined;
  const pointQuery = {
    ...viewport,
    ...dates,
    grid_columns: pointGrid?.columns,
    grid_rows: pointGrid?.rows,
  };
  const pointSelection =
    region || locationPhotoIds
      ? { ...dates, bounds: region ?? undefined, image_ids: locationPhotoIds }
      : undefined;
  const filterKey = JSON.stringify(
    isJourney ? ["journey", journeyKey, journeyStopId, stopMembership] : selection,
  );
  // A library update refreshes the current query without hiding its last results.
  const pointKey = JSON.stringify([pointQuery, pointSelection]);
  const pointResult = showPoints && pointsResult?.key === pointKey ? pointsResult : null;
  const imageResult = showImages && imagesResult?.key === filterKey ? imagesResult : null;
  const points = pointResult?.data;
  const collection = pointsResult?.data;
  // Only frame a newly opened album, never a restored view or a manual pan.
  useLayoutEffect(() => {
    if (!albumId || fitAlbumOnOpen.current !== albumId) return;
    if (view !== INITIAL_VIEW || region || isJourney || fromDate || toDate || pointResult?.error) {
      fitAlbumOnOpen.current = undefined;
      return;
    }
    if (!points) return;
    fitAlbumOnOpen.current = undefined;
    if (!points.points.length) return;
    const frame = viewForBounds({
      west: Math.min(...points.points.map((p) => p.west)),
      east: Math.max(...points.points.map((p) => p.east)),
      north: Math.max(...points.points.map((p) => p.north)),
      south: Math.min(...points.points.map((p) => p.south)),
    });
    if (frame.zoom > 1) setView({ ...frame, zoom: Math.min(frame.zoom, OFFLINE_PLACE_ZOOM) });
  }, [albumId, view, region, isJourney, fromDate, toDate, points, pointResult?.error]);
  const images = imageResult?.data?.items ?? EMPTY_IMAGES;
  const imageTotal = imageResult?.data?.total ?? 0;
  const nextCursor = imageResult?.data?.nextCursor;
  const canLoadMore = Boolean(nextCursor) && imageResult?.revision === libraryRevision;
  const hasExtendedResults = imageResult?.data?.extended ?? false;
  const pointsLoading = showPoints && !pointResult;
  const imagesLoading = showImages && !imageResult;
  const waitingForScope = Boolean(
    (waitingForRouteAlbum && !albumsError && !albumRouteCheck?.error) ||
    (openPhotoId && !photoRoute),
  );
  const waitingForPhotos = imagesLoading || waitingForScope;
  const waitingForStops = isJourney && !journeyStop && canLoad && !journeyState;
  const openedGallery = active ? gallery : null;
  const yearsKey = JSON.stringify([albumId, favoritesOnly]);
  const availableYears = mapYears?.key === yearsKey ? mapYears.years : [];

  const clearGallery = useCallback(() => setGallery(null), []);
  useEffect(() => {
    if (!active) {
      clearGallery();
      setVisits(undefined);
      setAlbum(null);
      setSaveSelection(undefined);
    }
  }, [active, clearGallery]);

  useEffect(() => {
    if (!active || !openPhotoId) return;
    const controller = new AbortController();
    const id = openPhotoId;
    void fetchMapSelection({ image_ids: [id] }, 1, null, controller.signal)
      .then(({ items }) => {
        if (controller.signal.aborted) return;
        const photo = items.find((item) => item.id === id && hasMapCoordinates(item));
        setPhotoRouteResult(photo ? { id, photo } : { id });
        if (!photo || appliedPhotoRoute.current === id) return;
        appliedPhotoRoute.current = id;
        const day = photo.captured_at?.slice(0, 10) ?? "";
        const date = parseMapDate(day) === day ? day : "";
        setView(
          normalizedView({ latitude: photo.latitude, longitude: photo.longitude, zoom: 1600 }),
        );
        setFavoritesOnly(false);
        setRegion(null);
        setRegionName("");
        setFromDate(date);
        setToDate(date);
        setDatePreset(date ? "custom" : "all");
        setCompactPane("map");
      })
      .catch((reason) => {
        if (!controller.signal.aborted)
          setPhotoRouteResult({
            id,
            error:
              reason instanceof Error
                ? reason.message
                : "Der Aufnahmeort konnte nicht geladen werden.",
          });
      });
    return () => controller.abort();
  }, [active, libraryRevision, openPhotoId, photoRouteRetry]);

  useEffect(() => {
    if (!openAlbumId || albumRouteInList) {
      setCheckedAlbumRoute(undefined);
      return;
    }
    if (!active || albumsLoading || albumsError || albumRouteCheck) return;
    const controller = new AbortController();
    const generation = libraryGeneration.current;
    const isCurrent = () => !controller.signal.aborted && generation === libraryGeneration.current;
    void apiFetch(`${API_BASE}/albums/${encodeURIComponent(openAlbumId)}`, {
      signal: controller.signal,
    })
      .then(async (response) => {
        if (response.status === 404) {
          if (isCurrent()) setCheckedAlbumRoute({ id: openAlbumId, missing: true });
          return;
        }
        if (!response.ok)
          throw new Error(await readApiError(response, "Das Album konnte nicht geladen werden."));
        const album = (await response.json()) as PhotoAlbum;
        if (isCurrent()) setCheckedAlbumRoute({ id: openAlbumId, album });
      })
      .catch((reason) => {
        if (isCurrent())
          setCheckedAlbumRoute({
            id: openAlbumId,
            error:
              reason instanceof Error ? reason.message : "Das Album konnte nicht geladen werden.",
          });
      });
    return () => controller.abort();
  }, [
    active,
    albumRouteCheck,
    albumRouteInList,
    albumsError,
    albumsLoading,
    openAlbumId,
    placeLibraryEpoch,
  ]);

  useLayoutEffect(() => {
    if (!active || albumsLoading || albumsError) return;
    const requestedId = openAlbumId || albumId;
    if (!requestedId) {
      openedAlbumRoute.current = undefined;
      return;
    }
    const target = albums.find((item) => item.id === requestedId);
    if (!target) {
      // Album-list notifications can arrive after navigation to a newly created album.
      if (openAlbumId && !albumRouteCheck?.missing) return;
      openedAlbumRoute.current = undefined;
      setAlbumId("");
      setTrip(undefined);
      setJourneyStopId(undefined);
      setRouteNotice("Dieses Album ist nicht mehr verfügbar. Der Albumfilter wurde entfernt.");
      if (openAlbumId) onAlbumChange?.(undefined, { replace: true });
      return;
    }
    if (openedAlbumRoute.current === requestedId) return;
    openedAlbumRoute.current = requestedId;
    fitAlbumOnOpen.current = target.journey ? undefined : requestedId;
    setAlbumId(requestedId);
    setRegion(null);
    setRegionName("");
    setTrip(undefined);
    setJourneyOrigin(undefined);
    setJourneyStopId(undefined);
    setStopGroup(undefined);
    preserveRestoredView.current = false;
    setView(INITIAL_VIEW);
    setMode(target.journey ? "journey" : "locations");
    setJourneyDetail(target.journey?.detail ?? "trip");
    setFromDate(target.journey?.from_date ?? "");
    setToDate(target.journey?.to_date ?? "");
    setDateDraft(undefined);
    setDateEntryError(undefined);
    setDatePreset(target.journey?.from_date || target.journey?.to_date ? "custom" : "all");
    setSavedTrip(undefined);
  }, [
    active,
    albumId,
    albumRouteCheck?.missing,
    albumRouteRevision,
    albums,
    albumsError,
    albumsLoading,
    onAlbumChange,
    openAlbumId,
  ]);

  useEffect(() => {
    if (!active || waitingForRouteAlbum) return;
    const controller = new AbortController();
    void fetchMapYears(albumId, controller.signal, favoritesOnly)
      .then((years) => {
        if (!controller.signal.aborted) setMapYears({ key: yearsKey, years });
      })
      .catch(() => {
        // Manual date filters remain available when the year list cannot load.
      });
    return () => controller.abort();
  }, [
    active,
    albumId,
    favoritesOnly,
    yearsKey,
    libraryRevision,
    pointRefresh,
    waitingForRouteAlbum,
  ]);

  useEffect(() => {
    if (
      !active ||
      !isJourney ||
      !journey?.stops.length ||
      framedJourney.current === journeyFrameKey
    )
      return;
    framedJourney.current = journeyFrameKey;
    if (preserveRestoredView.current) preserveRestoredView.current = false;
    else setView(journeyView(journey, journeyDetail));
  }, [active, isJourney, journey, journeyDetail, journeyFrameKey]);

  useEffect(() => {
    setStopGroup(undefined);
  }, [journeyFrameKey]);

  useLayoutEffect(() => {
    if (!active || !showResultsPane || !journeyStop || !focusStopPhotos.current) return;
    focusStopPhotos.current = false;
    stopPhotosRef.current?.focus({ preventScroll: true });
    stopPhotosRef.current?.scrollIntoView({ block: "nearest" });
  }, [active, journeyStop, showResultsPane]);

  useEffect(() => {
    if (!canLoad || !isJourney) return;
    const controller = new AbortController();
    void fetchJourney(
      queryFrom,
      queryTo,
      region,
      journeyDetail,
      controller.signal,
      albumId,
      favoritesOnly,
    )
      .then((data) => {
        if (!controller.signal.aborted) setJourneyResult({ key: journeyKey, data, error: "" });
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setJourneyResult((current) => ({
            key: journeyKey,
            data: current?.key === journeyKey ? current.data : null,
            error:
              error instanceof Error
                ? error.message
                : "Der Standortverlauf konnte nicht geladen werden.",
          }));
      });
    return () => controller.abort();
  }, [
    canLoad,
    isJourney,
    queryFrom,
    queryTo,
    region,
    journeyDetail,
    journeyKey,
    journeyRetry,
    albumId,
    favoritesOnly,
    libraryRevision,
  ]);

  useEffect(() => {
    if (!active || !journey?.indexing || openedGallery) return;
    const timer = window.setTimeout(() => setJourneyRetry((value) => value + 1), 5000);
    return () => window.clearTimeout(timer);
  }, [active, journey, openedGallery]);

  useEffect(() => {
    let timer: number | undefined;
    const unsubscribe = subscribeToTopic<{ reason?: string }>("clusters", (update) => {
      if (!update?.reason || !MAP_LIBRARY_EVENTS.has(update.reason)) return;
      if (update.reason === "albums_changed")
        setCheckedAlbumRoute((checked) => (checked?.album ? undefined : checked));
      if (update.reason === "database_import") {
        libraryGeneration.current += 1;
        savedDraftAlbum.current = undefined;
        setCheckedAlbumRoute(undefined);
        clearGallery();
        setJourneyResult(null);
        setPointsResult(null);
        setImagesResult(null);
        setAlbum(null);
        setSaveSelection(undefined);
        setSavedTrip(undefined);
        setAlbumId("");
        setTrip(undefined);
        setHome(undefined);
        setJourneyStopId(undefined);
        setJourneyOrigin(undefined);
        setPhotoRouteResult(undefined);
        setPlaceLibraryEpoch(libraryGeneration.current);
        window.clearTimeout(timer);
        timer = undefined;
        setLibraryRevision((value) => value + 1);
        return;
      }
      if (timer !== undefined) return;
      timer = window.setTimeout(() => {
        timer = undefined;
        setLibraryRevision((value) => value + 1);
      }, 150);
    });
    return () => {
      unsubscribe();
      window.clearTimeout(timer);
    };
  }, [clearGallery]);

  // With the favorites filter active, a changed heart changes the result lists.
  useFavoritesRefresh(favoritesOnly, () => setLibraryRevision((value) => value + 1));

  useEffect(() => {
    if (!canLoadPoints) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      const request = pointSelection
        ? fetchSelectedMapPoints(pointQuery, pointSelection, controller.signal)
        : fetchMapPoints(pointQuery, controller.signal);
      void request
        .then((data) => {
          if (!controller.signal.aborted) setPointsResult({ key: pointKey, data, error: "" });
        })
        .catch((reason) => {
          if (!controller.signal.aborted)
            setPointsResult((current) => ({
              key: pointKey,
              data: current?.key === pointKey ? current.data : null,
              error:
                reason instanceof Error
                  ? reason.message
                  : "Standorte konnten nicht geladen werden.",
            }));
        });
    }, 180);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
    // The key encodes every query value.
  }, [canLoadPoints, pointKey, pointRefresh, libraryRevision]);

  useLayoutEffect(() => {
    if (restoreResultScroll.current !== undefined) return;
    savedResultScroll.current = 0;
    if (!compactLayout) resultsRef.current?.scrollTo({ top: 0 });
  }, [filterKey]);

  useLayoutEffect(() => {
    if (!active || !showResultsPane || !resultsRef.current) return;
    if (focusResults.current) {
      focusResults.current = false;
      resultsRef.current.focus({ preventScroll: true });
    }
    if (restoreResultScroll.current === undefined) return;
    if (canLoad && (canLoadImages ? !imageResult : isJourney && !journeyState)) return;
    resultsScroller()?.scrollTo({ top: restoreResultScroll.current });
    restoreResultScroll.current = undefined;
  }, [
    active,
    albumRouteRevision,
    canLoad,
    canLoadImages,
    imageResult,
    isJourney,
    journeyState,
    showResultsPane,
  ]);

  useEffect(() => {
    setMoreError("");
    return () => {
      moreController.current?.abort();
    };
  }, [canLoadImages, filterKey, libraryRevision]);

  useEffect(() => {
    if (!canLoadImages) return;
    const current = imagesResult?.key === filterKey ? imagesResult : null;
    if (current?.revision === libraryRevision && current.data?.extended && !current.error) return;
    const controller = new AbortController();
    const publish = (result: MapImageResult) => {
      if (controller.signal.aborted || moreController.current?.signal.aborted === false) return;
      setImagesResult((latest) => {
        // Pagination may already have delivered a newer, more complete result.
        if (
          latest !== current &&
          latest?.key === filterKey &&
          latest.revision === libraryRevision &&
          latest.data?.extended
        )
          return latest;
        return result;
      });
    };
    const refresh = async () => {
      try {
        // Refill the visible extent and publish the items and new cursor together.
        const target = Math.max(PAGE_SIZE, current?.data?.items.length ?? 0);
        const items: MapImage[] = [];
        let cursor: MapImageCursor | null = null;
        let page;
        do {
          page = await fetchMapSelection(
            selection,
            Math.min(MAX_IMAGE_REQUEST_SIZE, target - items.length),
            cursor,
            controller.signal,
          );
          if (controller.signal.aborted) return;
          items.push(...page.items);
          cursor = page.next_cursor;
        } while (items.length < target && cursor && page.items.length > 0);
        publish({
          key: filterKey,
          revision: libraryRevision,
          data: {
            items,
            total: page.total,
            nextCursor: cursor,
            extended: current?.data?.extended ?? false,
          },
          error: "",
        });
      } catch (reason) {
        publish({
          key: filterKey,
          revision: current?.revision ?? libraryRevision,
          data: current?.data ?? null,
          error: reason instanceof Error ? reason.message : "Fotos konnten nicht geladen werden.",
        });
      }
    };
    const timer = window.setTimeout(() => {
      void refresh();
    }, 180);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [canLoadImages, filterKey, imageRefresh, libraryRevision]);

  useEffect(() => {
    if (!canLoad || !points?.indexing || openedGallery || moreLoading) return;
    const timer = window.setTimeout(() => {
      setPointRefresh((value) => value + 1);
      if (!hasExtendedResults) setImageRefresh((value) => value + 1);
    }, 5000);
    return () => window.clearTimeout(timer);
  }, [
    canLoad,
    pointKey,
    filterKey,
    pointRefresh,
    points?.indexing,
    openedGallery,
    moreLoading,
    hasExtendedResults,
  ]);

  const commitDates = useCallback((draft: DateFields) => {
    const from = parseMapDate(draft.from);
    const to = parseMapDate(draft.to);
    if (from === null || to === null) {
      setDateEntryError(
        from === null && to === null
          ? { field: "both", text: "Gib zwei gültige Kalenderdaten ein." }
          : from === null
            ? { field: "from", text: "Gib bei „Von“ ein gültiges Kalenderdatum ein." }
            : { field: "to", text: "Gib bei „Bis“ ein gültiges Kalenderdatum ein." },
      );
      return;
    }
    if (from && to && from > to) {
      setDateEntryError(reversedDates);
      return;
    }
    setDateEntryError(undefined);
    setDateDraft(undefined);
    setFromDate(from);
    setToDate(to);
    setTrip(undefined);
    setDatePreset(from || to ? "custom" : "all");
    setJourneyStopId(undefined);
  }, []);

  const editDate = (field: keyof DateFields, value: string) => {
    setDateEntryError(undefined);
    setDateDraft({ ...shownDates, [field]: value });
  };

  const clearDateDraft = useCallback(() => {
    setDateDraft(undefined);
    setDateEntryError(undefined);
  }, []);

  const applyDateRange = (from: string, to: string, preset = "custom") => {
    clearDateDraft();
    setTrip(undefined);
    setFromDate(from);
    setToDate(to);
    setDatePreset(preset);
    setJourneyStopId(undefined);
  };

  const setPreset = (value: string) => {
    clearDateDraft();
    setTrip(undefined);
    setDatePreset(value);
    setJourneyStopId(undefined);
    if (value === "all") {
      setFromDate("");
      setToDate("");
    } else if (value === "last-30-days") {
      const today = new Date();
      const start = new Date(today);
      start.setDate(start.getDate() - 29);
      const localDate = (date: Date) =>
        `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
      setFromDate(localDate(start));
      setToDate(localDate(today));
    } else if (value === "this-year") {
      setFromDate(`${year}-01-01`);
      setToDate(`${year}-12-31`);
    } else if (value === "last-year") {
      setFromDate(`${year - 1}-01-01`);
      setToDate(`${year - 1}-12-31`);
    } else if (value.startsWith("year-")) {
      const selected = value.slice(5);
      setFromDate(`${selected}-01-01`);
      setToDate(`${selected}-12-31`);
    }
  };
  const dateLabel = describeMapDates(queryFrom, queryTo);
  const photoScope = journeyStop
    ? `Stopp ${journeyStop.number}`
    : regionName || (region ? "Gewählter Bereich" : "Sichtbarer Kartenausschnitt");
  const scopeLabels = [
    photoScope,
    dateLabel,
    selectedAlbum?.name,
    favoritesOnly && "Favoriten",
    !isJourney && trip?.title,
  ].filter(Boolean);
  const resultsContext = journeyStop
    ? [journeyStopLabel(journeyStop), regionName, selectedAlbum?.name, favoritesOnly && "Favoriten"]
        .filter(Boolean)
        .join(" · ")
    : compactLayout && (regionName || dateLabel || selectedAlbum || favoritesOnly)
      ? scopeLabels.join(" · ")
      : "";
  const hasFilters = !!(region || queryFrom || queryTo || albumId || favoritesOnly || trip);
  const activeFilterCount = [
    region,
    queryFrom || queryTo,
    albumId,
    favoritesOnly,
    !isJourney && trip,
  ].filter(Boolean).length;
  const areaScopeLabel = region ? "Fester Bereich" : "Sichtbarer Kartenausschnitt";
  const selectionCount = isJourney
    ? journey
      ? `${countWithLabel(journey.stops.length, "Stopp", "Stopps")} · ${countWithLabel(journey.photo_count, "Foto", "Fotos")}`
      : undefined
    : imagesLoading
      ? "Fotos werden geladen …"
      : imageResult?.data
        ? countWithLabel(imageTotal, "Foto", "Fotos")
        : undefined;
  const onlyDates = Boolean(
    dateLabel && !region && view.zoom === INITIAL_VIEW.zoom && !albumId && !favoritesOnly,
  );
  const onlyFavorites = Boolean(
    favoritesOnly && !region && !dateLabel && !albumId && !trip && view.zoom === INITIAL_VIEW.zoom,
  );
  const selectRegion = (bounds: MapBounds | null, name = "") => {
    setRegion(bounds);
    setRegionName(name);
    setJourneyStopId(undefined);
    setStopGroup(undefined);
    setSelectMode(false);
  };
  const reset = () => {
    if (albumId) onAlbumChange?.(undefined);
    else checkpoint();
    openedAlbumRoute.current = undefined;
    setRouteNotice("");
    selectRegion(null);
    setPreset("all");
    setAlbumId("");
    setFavoritesOnly(false);
    setJourneyOrigin(undefined);
  };
  const toggleFavoritesOnly = () => {
    checkpoint();
    setFavoritesOnly((value) => !value);
    setRouteNotice("");
    setTrip(undefined);
    setJourneyOrigin(undefined);
    setJourneyStopId(undefined);
  };
  const clearArea = () => {
    selectRegion(null);
  };
  const showArea = () => {
    if (region) setView(viewForBounds(region));
  };
  const changeOnlineDetails = (enabled: boolean) => {
    setPreference("map_online_details", enabled);
    if (!enabled || !region || !regionName || isJourney || view.zoom !== OFFLINE_PLACE_ZOOM) return;
    const frame = viewForBounds(region);
    if (
      frame.longitude === view.longitude &&
      frame.latitude === view.latitude &&
      frame.zoom > view.zoom
    )
      setView(frame);
  };
  const changeTrip = (next?: TripSelection) => {
    if (next?.day && !selectedTripDays(next).includes(next.day)) next = { ...next, day: "" };
    if (next?.trip.id !== trip?.trip.id || next?.day !== trip?.day) checkpoint();
    if (next && !next.source) {
      next = {
        ...next,
        source: {
          fromDate: fromDate || undefined,
          toDate: toDate || undefined,
          bounds: region ?? undefined,
          detail: journeyDetail,
        },
      };
    }
    clearDateDraft();
    setTrip(next);
    setJourneyStopId(undefined);
    if (next && next.trip.id !== trip?.trip.id && compactLayout && !choosingHelpTrip) {
      requestAnimationFrame(() =>
        (compactPane === "map" ? mapPaneButton.current : resultsPaneButton.current)?.focus({
          preventScroll: true,
        }),
      );
    }
  };
  const openAlbumPicker = (opener: HTMLElement, chosen: GeoPhotoSelection, travel = false) => {
    setSavedTrip(undefined);
    albumPickerOpener.current = opener;
    const source = travel
      ? trip?.title || "Verlauf"
      : chosen.image_ids
        ? "Ausgewählte Fotos"
        : areaScopeLabel;
    const label = [
      source,
      travel || !region ? undefined : regionName,
      describeMapDates(chosen.from_date, chosen.to_date),
      chosen.album_id && selectedAlbum?.name,
      chosen.favorites_only && "Favoriten",
    ]
      .filter(Boolean)
      .join(" · ");
    setSaveSelection({
      selection: chosen,
      label,
      ...(travel && {
        initialName: trip?.title || `Reise ${tripDays[0] || queryFrom}`.trim(),
        journey: {
          detail: journeyDetail,
          from_date: tripDays[0],
          to_date: tripDays[tripDays.length - 1],
          arrival_included: trip?.includeArrival,
          departure_included: trip?.includeDeparture,
        },
      }),
    });
  };
  const tripDays = useMemo(
    () => journey?.stops.flatMap((stop) => [stop.start.slice(0, 10), stop.end.slice(0, 10)]).sort(),
    [journey],
  );
  const tripDates = trip
    ? describeMapDates(trip.trip.days[0], trip.trip.days[trip.trip.days.length - 1])
    : "";
  const tripLabel = [trip?.title, tripDates].filter(Boolean).join(" · ");
  const activeTripDays = useMemo(() => (trip ? selectedTripDays(trip) : []), [trip]);
  const activeTripPeriod = trip?.day
    ? formatMapDate(trip.day)
    : describeMapDates(activeTripDays[0] ?? "", activeTripDays[activeTripDays.length - 1] ?? "");
  const startJourney = (scope: "area" | "period", aroundDay?: string, tripQuery = "") => {
    setTripSearch(tripQuery);
    checkpoint();
    if (!journeyOrigin || (isJourney && scope === "period"))
      setJourneyOrigin({
        view,
        mode,
        region,
        regionName,
        fromDate,
        toDate,
        datePreset,
        journeyDetail,
        journeyStopId,
        includeInferred,
        trip,
        compactPane,
        discoverTrips,
        tripSearch,
        previous: journeyOrigin,
        resultScroll: showResultsPane
          ? (resultsScroller()?.scrollTop ?? 0)
          : savedResultScroll.current,
      });
    if (scope === "area") {
      // Keep an explicit photo scope exact. Missing positions inferred from nearby
      // photos can still be included using the checkbox in the stop list.
      if (hasFilters || view.zoom > INITIAL_VIEW.zoom) setIncludeInferred(false);
      if (!region && view.zoom > INITIAL_VIEW.zoom) selectRegion(viewport);
    } else {
      selectRegion(null);
      setTrip(undefined);
      setDiscoverTrips((value) => value + 1);
      if (aroundDay) {
        const center = Date.parse(`${aroundDay}T12:00:00Z`);
        const day = (offset: number) =>
          new Date(center + offset * 86_400_000).toISOString().slice(0, 10);
        applyDateRange(day(-3), day(3));
      }
    }
    framedJourney.current = undefined;
    preserveRestoredView.current = false;
    setMode("journey");
    setJourneyStopId(undefined);
    setStopGroup(undefined);
    setSelectMode(false);
    if (compactLayout && scope === "period") {
      setQueryPanel(undefined);
      setSelectionOpen(false);
      setCompactPane("results");
    }
    if (scope === "period")
      requestAnimationFrame(() => {
        if (compactLayout) resultsRef.current?.closest(".page-content")?.scrollTo({ top: 0 });
        (compactLayout ? resultsRef.current : selectionSummary.current)?.focus({
          preventScroll: true,
        });
      });
  };
  const returnToJourneyOrigin = (origin = journeyOrigin, keepModeFocus = false) => {
    if (!origin) return;
    checkpoint();
    setJourneyOrigin(origin.previous);
    setDiscoverTrips(origin.discoverTrips ?? 0);
    setTripSearch(origin.tripSearch ?? "");
    setView(origin.view);
    setMode(origin.mode);
    setRegion(origin.region);
    setRegionName(origin.regionName);
    applyDateRange(origin.fromDate, origin.toDate, origin.datePreset);
    setJourneyDetail(origin.journeyDetail);
    setJourneyStopId(origin.journeyStopId);
    setIncludeInferred(origin.includeInferred);
    setTrip(origin.trip);
    setCompactPane(origin.compactPane);
    setSelectionOpen(false);
    setStopGroup(undefined);
    framedJourney.current = undefined;
    preserveRestoredView.current = origin.mode === "journey";
    restoreResultScroll.current = origin.resultScroll;
    if (keepModeFocus) return;
    requestAnimationFrame(() =>
      (compactLayout
        ? origin.compactPane === "map"
          ? mapPaneButton.current
          : resultsPaneButton.current
        : (selectionSummary.current ?? placeInput.current)
      )?.focus({ preventScroll: true }),
    );
  };
  const changeMode = (next: typeof mode) => {
    if (mode === next) return;
    setQueryPanel(undefined);
    setSelectionOpen(false);
    clearDateDraft();
    if (trip) {
      checkpoint();
      framedJourney.current = undefined;
      preserveRestoredView.current = false;
      setMode(next);
      setStopGroup(undefined);
      setSelectMode(false);
      return;
    }
    if (next === "journey") {
      startJourney("area");
    } else {
      let origin = journeyOrigin;
      while (origin?.mode === "journey") origin = origin.previous;
      if (origin) {
        returnToJourneyOrigin(origin, true);
        return;
      }
      checkpoint();
      setMode(next);
      setStopGroup(undefined);
      setSelectMode(false);
    }
  };
  const handledHelpAction = useRef<number>();
  useEffect(() => {
    if (!active || !helpAction || handledHelpAction.current === helpAction.sequence) return;
    handledHelpAction.current = helpAction.sequence;
    changeMode("journey");
    if (compactLayout) setCompactPane("results");
    if (helpAction.type === "choose-trip" && trip) onHelpTripSelected?.();
  }, [active, changeMode, compactLayout, helpAction, onHelpTripSelected, trip]);
  const showStopDay = (day: string) => {
    if (trip && selectedTripDays(trip).includes(day)) changeTrip({ ...trip, day });
    else {
      checkpoint();
      applyDateRange(day, day);
    }
  };
  const chooseAlbum = (id: string) => {
    if (albumId === id) return;
    onAlbumChange?.(id || undefined);
    openedAlbumRoute.current = id || undefined;
    setRouteNotice("");
    setAlbumId(id);
    setTrip(undefined);
    setJourneyOrigin(undefined);
    setJourneyStopId(undefined);
  };
  const closeAlbumPicker = () => {
    setSaveSelection(undefined);
    const didSaveTrip = focusSavedTrip.current;
    focusSavedTrip.current = false;
    requestAnimationFrame(() => {
      if (didSaveTrip) savedTripRef.current?.focus();
      else albumPickerOpener.current?.focus();
    });
  };
  const switchCompactPane = (pane: MapPane, fromPaneAction = false) => {
    if (pane === compactPane) return;
    if (compactPane === "results") savedResultScroll.current = resultsScroller()?.scrollTop ?? 0;
    setSelectionOpen(false);
    setQueryPanel(undefined);
    clearDateDraft();
    if (fromPaneAction) resultsRef.current?.closest(".page-content")?.scrollTo({ top: 0 });
    if (pane === "map") {
      if (fromPaneAction) mapPaneButton.current?.focus({ preventScroll: true });
    } else if (fromPaneAction) {
      restoreResultScroll.current = 0;
      focusResults.current = true;
    } else {
      restoreResultScroll.current ??= savedResultScroll.current;
    }
    setCompactPane(pane);
  };
  const closeFilters = () => {
    clearDateDraft();
    setQueryPanel(undefined);
    (placesOpen ? (compactLayout ? placesButton : placeInput) : filtersButton).current?.focus({
      preventScroll: true,
    });
  };
  const closeSelection = () => {
    setSelectionOpen(false);
    selectionButton.current?.focus({ preventScroll: true });
  };
  useEffect(() => {
    if (!active || !(queryPanel || selectionOpen)) return;
    const dismissOutside = (event: PointerEvent) => {
      if (!(event.target instanceof Node)) return;
      if (event.target instanceof Element && event.target.closest('[aria-modal="true"]')) return;
      if (!workspaceControls.current?.contains(event.target) && (queryPanel || selectionOpen)) {
        setQueryPanel(undefined);
        setSelectionOpen(false);
        clearDateDraft();
      }
    };
    document.addEventListener("pointerdown", dismissOutside);
    return () => document.removeEventListener("pointerdown", dismissOutside);
  }, [active, queryPanel, selectionOpen, clearDateDraft]);
  const selectJourneyStop = (id: string, opener?: HTMLButtonElement) => {
    const stop = journey?.stops.find((item) => item.id === id);
    if (!stop) return;
    stopOpener.current = opener;
    focusStopPhotos.current = true;
    setJourneyStopId(id);
    if (
      stop.longitude < viewport.west ||
      stop.longitude > viewport.east ||
      stop.latitude < viewport.south ||
      stop.latitude > viewport.north
    ) {
      setView(
        normalizedView({ latitude: stop.latitude, longitude: stop.longitude, zoom: view.zoom }),
      );
    }
    if (compactLayout) {
      switchCompactPane("results", true);
      focusResults.current = false;
    }
  };

  const showStopGroup = (ids: string[]) => {
    setJourneyStopId(undefined);
    setStopGroup(ids);
    if (compactLayout) switchCompactPane("results", true);
    else resultsRef.current?.focus();
  };

  const makePhotobookOpening = useCallback(
    (sourceAlbum?: PhotoAlbum): MapAlbumOpening => {
      const selectedDays = trip && !trip.day ? (tripDays ?? activeTripDays) : undefined;
      const from = selectedDays?.[0] ?? queryFrom;
      const to = selectedDays?.[selectedDays.length - 1] ?? queryTo;
      const newTravelAlbum = Boolean(sourceAlbum && sourceAlbum.id !== albumId);
      const firstStop = trip && ((trip.includeArrival && trip.trip.arrival) || trip.trip.core[0]);
      const lastStop =
        trip &&
        ((trip.includeDeparture && trip.trip.departure) ||
          trip.trip.core[trip.trip.core.length - 1]);
      return {
        bounds: filterBounds,
        viewport,
        hasSelection: Boolean(region),
        fromDate: from,
        toDate: to,
        style: mapStyle,
        favoritesOnly: favoritesOnly ? (true as const) : undefined,
        albumId: sourceAlbum?.id || albumId || undefined,
        draft: sourceAlbum?.layout_draft,
        showCountryNames: showNames,
        scopeTitle: trip?.title || sourceAlbum?.name || regionName || undefined,
        journeyDetail,
        locationPhotoIds,
        journey: isJourney ? (journey ?? undefined) : undefined,
        replaySource: newTravelAlbum,
        source: {
          bounds: filterBounds,
          viewport,
          hasSelection: Boolean(region),
          ...(favoritesOnly ? { favoritesOnly: true as const } : {}),
          fromDate: from || undefined,
          toDate: to || undefined,
          journey: isJourney
            ? {
                fromDate: queryFrom || undefined,
                toDate: queryTo || undefined,
                bounds: region ?? undefined,
                detail: journeyDetail,
                includeInferred,
              }
            : undefined,
          trip:
            !newTravelAlbum && trip?.source && firstStop && lastStop
              ? { ...trip.source, firstStopId: firstStop.id, lastStopId: lastStop.id }
              : undefined,
        },
      };
    },
    [
      activeTripDays,
      albumId,
      favoritesOnly,
      filterBounds,
      includeInferred,
      isJourney,
      journey,
      journeyDetail,
      locationPhotoIds,
      mapStyle,
      queryFrom,
      queryTo,
      region,
      regionName,
      showNames,
      trip,
      tripDays,
      viewport,
    ],
  );
  const layoutDraft = selectedAlbum?.layout_draft;
  const hasSavedPhotobookScope = Boolean(
    layoutDraft && "source" in layoutDraft && readMapDraftSource(layoutDraft.source),
  );
  const canOpenPhotobook =
    canLoad &&
    (hasSavedPhotobookScope ||
      (!dateDraft && (isJourney ? Boolean(journey?.stops.length) : Boolean(imageTotal))));

  useEffect(() => {
    if (
      !active ||
      !openAlbumDraft ||
      openAlbumDraft.sequence === openedDraftRequest.current ||
      selectedAlbum?.id !== openAlbumDraft.id ||
      openAlbumId !== openAlbumDraft.id
    )
      return;
    if (!selectedAlbum.layout_draft) {
      openedDraftRequest.current = openAlbumDraft.sequence;
      setRouteNotice("In diesem Album ist kein Fotobuchentwurf mehr gespeichert.");
      onAlbumChange?.(openAlbumId, { replace: true });
      return;
    }
    if (!canOpenPhotobook) {
      const empty = isJourney
        ? journey && !journey.indexing && !journey.stops.length
        : imageResult?.data && !imageResult.error && !imageResult.data.total && !points?.indexing;
      if (!empty) return;
      openedDraftRequest.current = openAlbumDraft.sequence;
      setRouteNotice(
        "Der Fotobuchentwurf braucht Fotos mit Standort. In diesem Album sind derzeit keine passenden Fotos vorhanden.",
      );
      onAlbumChange?.(openAlbumId, { replace: true });
      return;
    }
    openedDraftRequest.current = openAlbumDraft.sequence;
    albumOpenerRef.current = null;
    setAlbum(makePhotobookOpening(selectedAlbum));
    // The address is an instruction to open the editor, not editor state.
    // Consume it so closing via browser Back never rewrites another history entry.
    onAlbumChange?.(openAlbumId, { replace: true });
  }, [
    active,
    canOpenPhotobook,
    imageResult,
    isJourney,
    journey,
    makePhotobookOpening,
    onAlbumChange,
    openAlbumDraft,
    openAlbumId,
    points?.indexing,
    selectedAlbum,
  ]);

  const openPhotobook = (
    opener: HTMLButtonElement,
    opening = makePhotobookOpening(selectedAlbum),
  ) => {
    albumOpenerRef.current = opener;
    setAlbum(opening);
  };
  const openGallery = (opener: HTMLElement, index: number | null, selecting = false) => {
    galleryOpenerRef.current = opener;
    setGallery({
      selecting,
      selection,
      index,
      items: images,
      total: imageTotal,
      cursor: nextCursor ?? null,
      inferredImageIds: journeyStop?.inferred_image_ids,
      label: scopeLabels.join(" · "),
    });
  };
  const openInImages = (chosen: GeoPhotoSelection) => {
    clearGallery();
    onOpenImages?.(chosen);
  };
  const handleMarkerClick = (marker: MapPoint) => {
    selectRegion({
      west: marker.west,
      east: marker.east,
      south: marker.south,
      north: marker.north,
    });
    if (view.zoom < 8)
      setView({
        longitude: marker.longitude,
        latitude: marker.latitude,
        zoom: Math.min(8, view.zoom * 2),
      });
    if (compactLayout) switchCompactPane("results", true);
  };
  const closeGallery = () => {
    clearGallery();
    const opener = galleryOpenerRef.current;
    window.requestAnimationFrame(() => {
      if (opener?.isConnected && !opener.closest("[hidden]")) opener.focus();
      else if (showResultsPane) resultsRef.current?.focus();
      else resultsPaneButton.current?.focus();
    });
  };
  const closeAlbum = () => {
    setAlbum(null);
    window.requestAnimationFrame(() => {
      const opener = albumOpenerRef.current;
      if (opener?.isConnected && !opener.disabled && !opener.closest("[hidden]"))
        opener.focus({ preventScroll: true });
      else if (
        photobookButton.current &&
        !photobookButton.current.disabled &&
        !photobookButton.current.closest("[hidden]")
      ) {
        photobookButton.current.focus({ preventScroll: true });
      } else if (compactLayout) mapPaneButton.current?.focus({ preventScroll: true });
      else resultsRef.current?.focus({ preventScroll: true });
    });
  };
  const loadMore = async () => {
    if (moreController.current || !canLoadImages || !canLoadMore || !nextCursor) return;
    const controller = new AbortController();
    const loadedImages = images;
    moreController.current = controller;
    setMoreLoading(true);
    setMoreError("");
    try {
      const page = await fetchMapSelection(selection, PAGE_SIZE, nextCursor, controller.signal);
      if (controller.signal.aborted) return;
      const seen = new Set(loadedImages.map((image) => image.id));
      setImagesResult({
        key: filterKey,
        revision: libraryRevision,
        data: {
          items: loadedImages.concat(page.items.filter((image) => !seen.has(image.id))),
          total: page.total,
          nextCursor: page.next_cursor,
          extended: true,
        },
        error: "",
      });
    } catch (reason) {
      if (!controller.signal.aborted)
        setMoreError(
          reason instanceof Error ? reason.message : "Weitere Fotos konnten nicht geladen werden.",
        );
    } finally {
      if (moreController.current === controller) {
        moreController.current = null;
        setMoreLoading(false);
      }
    }
  };
  const moreSentinel = useAutoLoadMore(
    canLoadMore && !moreLoading && !moreError && canLoadImages,
    () => void loadMore(),
  );

  const viewportControl = !isJourney && (
    <label className="gps-page__field gps-page__viewport-field">
      <span>Kartenausschnitt</span>
      <select
        value={regionChoice}
        aria-label="Kartenausschnitt"
        aria-describedby={region ? "gps-viewport-help" : undefined}
        onChange={(event) => {
          const item = REGIONS.find((entry) => entry.label === event.target.value);
          if (item) setView(item.view);
        }}
      >
        <option value="custom" disabled>
          Eigener Ausschnitt
        </option>
        {REGIONS.map((item) => (
          <option key={item.label}>{item.label}</option>
        ))}
      </select>
      {region && <small id="gps-viewport-help">Verschiebt nur die Karte.</small>}
    </label>
  );
  const photobookAction = (
    <ActionButton
      icon="book"
      variant="quiet"
      ref={photobookButton}
      className="gps-page__photobook"
      data-help-anchor="photobook"
      disabled={!canOpenPhotobook}
      aria-describedby={dateError ? "gps-date-error" : undefined}
      onClick={(event) => openPhotobook(event.currentTarget)}
    >
      {selectedAlbum?.layout_draft ? "Fotobuchentwurf öffnen" : "Fotobuchbild gestalten"}
    </ActionButton>
  );

  const selectionActions = (
    <div className="gps-page__selection-actions">
      {isJourney && (region || journeyOrigin?.mode === "journey") && (
        <div
          className="gps-results-actions gps-page__scope-actions"
          role="group"
          aria-label="Reisen"
        >
          {region && routePhoto && photoDay && (
            <button
              type="button"
              title="Drei Tage vor und nach der Aufnahme, an allen Orten"
              onClick={() => startJourney("period", photoDay)}
            >
              Reisen um den Aufnahmetag
            </button>
          )}
          {region && !routePhoto && canLoad && (
            <button type="button" onClick={() => startJourney("period")}>
              {queryFrom || queryTo ? "Reisen im Zeitraum (alle Orte)" : "Reisen an allen Orten"}
            </button>
          )}
          {journeyOrigin?.mode === "journey" && (
            <button type="button" onClick={() => returnToJourneyOrigin()}>
              {journeyOrigin.regionName
                ? `Zurück zum Verlauf in ${journeyOrigin.regionName}`
                : "Zurück zum vorherigen Verlauf"}
            </button>
          )}
        </div>
      )}
      {(compactLayout || journeyStop) && photobookAction}
    </div>
  );

  // The menu item unmounts when opened. Return focus to the persistent trigger.
  const photoMenuTrigger = (fallback: HTMLElement) =>
    photoActionsArea.current?.querySelector<HTMLButtonElement>("button[aria-expanded]") ?? fallback;

  const canBrowseVisits = !isJourney && !trip && imageTotal > 1;
  const photoActions = images.length > 0 && (
    <div
      className="gps-results-actions gps-page__photo-actions"
      data-visits={canBrowseVisits || undefined}
      role="group"
      aria-label="Aktionen für Fototreffer"
      ref={photoActionsArea}
    >
      <ActionButton
        icon={canBrowseVisits ? undefined : "grid"}
        variant="primary"
        aria-label="Galerie öffnen"
        aria-describedby="gps-result-count"
        title="Treffer in der Kartengalerie öffnen"
        onClick={(event) => openGallery(event.currentTarget, null)}
      >
        Galerie
      </ActionButton>
      {canBrowseVisits && (
        <ActionButton
          title="Fototage, Reisen und Ereignisse finden"
          aria-haspopup="dialog"
          onClick={() => setVisits({ selection, label: scopeLabels.join(" · ") })}
        >
          Besuche
        </ActionButton>
      )}
      <button
        type="button"
        title="Fotos auswählen"
        aria-label="Fotos auswählen"
        className="gps-page__mark-photos"
        onClick={(event) => openGallery(event.currentTarget, null, true)}
      >
        <Icon name="select" />
      </button>
      <ActionPopover key={filterKey} label="Weitere Fotoaktionen" triggerText="…">
        {onOpenImages && (
          <ActionButton
            icon="photos"
            aria-describedby="gps-result-count"
            title="Alle aktuellen Kartentreffer in die Bilderübersicht übernehmen"
            onClick={() => openInImages(selection)}
          >
            In „Bilder“ öffnen
          </ActionButton>
        )}
        <ActionButton
          icon="album"
          aria-describedby="gps-result-count"
          onClick={(event) => openAlbumPicker(photoMenuTrigger(event.currentTarget), selection)}
        >
          Zum Album hinzufügen
        </ActionButton>
        {!isJourney && region && (
          <ActionButton
            icon="map"
            onClick={() => {
              const frame = viewForBounds(region);
              setView(normalizedView({ ...frame, zoom: Math.min(frame.zoom, 12000) }));
              if (compactLayout) {
                switchCompactPane("map", true);
                requestAnimationFrame(() => mapPaneButton.current?.focus({ preventScroll: true }));
              }
            }}
          >
            Fotoorte auf Karte zeigen
          </ActionButton>
        )}
        {stopDay && (queryFrom !== stopDay || queryTo !== stopDay) && (
          <ActionButton icon="history" onClick={() => showStopDay(stopDay)}>
            {`${shortDate.format(new Date(stopDay))} zeigen`}
          </ActionButton>
        )}
      </ActionPopover>
    </div>
  );

  const tripSummary = isJourney && trip && (
    <section className="gps-page__trip-context" aria-label="Ausgewählte Reise">
      <div>
        <h2>{trip.title || "Ausgewählte Reise"}</h2>
        <p>{activeTripPeriod}</p>
      </div>
      <button
        type="button"
        className="secondary-button"
        onClick={() => {
          changeTrip(undefined);
          setSelectionOpen(false);
          requestAnimationFrame(() => {
            const panel = document.querySelector<HTMLDetailsElement>(".gps-map-trips");
            if (panel) {
              panel.open = true;
              panel.querySelector<HTMLElement>("summary")?.focus();
            }
          });
        }}
      >
        Zurück zu den Reisen
      </button>
    </section>
  );

  const stopGranularity = (
    <label className="gps-page__field gps-page__field--detail">
      <span>Stoppabstand</span>
      <select
        ref={stopGranularitySelect}
        aria-label="Stoppabstand"
        value={journeyDetail}
        onChange={(event) => {
          const detail = event.target.value === "city" ? "city" : "trip";
          checkpoint();
          preserveRestoredView.current = detail === "city" && Boolean(journeyStop);
          if (detail === "city" && journeyStop) {
            setView(
              normalizedView({
                latitude: journeyStop.latitude,
                longitude: journeyStop.longitude,
                zoom: Math.max(1600, view.zoom),
              }),
            );
          }
          setJourneyDetail(detail);
          setJourneyStopId(undefined);
          if (journeyStop) requestAnimationFrame(() => stopGranularitySelect.current?.focus());
        }}
      >
        <option value="trip">Reiseüberblick</option>
        <option value="city">Stadt und Spaziergang</option>
      </select>
    </label>
  );

  const inferredAction = Boolean(baseJourney?.inferred_location_count) && (
    <div className="gps-journey-inference">
      <label>
        <input
          type="checkbox"
          checked={includeInferred}
          onChange={(event) => setIncludeInferred(event.target.checked)}
          aria-describedby="gps-journey-inference-note"
        />
        Passende Fotos ohne Standort einbeziehen
      </label>
      <p id="gps-journey-inference-note">
        Einzelne Fotos oder kurze Serien können zu einem Stopp passen, wenn sie zwischen Aufnahmen
        mit verlässlichen Zeiten und nahe beieinanderliegenden Standorten liegen.
      </p>
    </div>
  );
  const journeyActions = isJourney && (
    <>
      {journeySelection && (
        <div className="gps-results-actions gps-page__journey-actions">
          {onOpenImages && (
            <button type="button" onClick={() => openInImages(journeySelection)}>
              <Icon name="photos" size={16} /> Verlauf in Bilder öffnen
            </button>
          )}
          {!trip && journey && (
            <button
              type="button"
              data-help-anchor="map-save-trip"
              onClick={(event) => openAlbumPicker(event.currentTarget, journeySelection, true)}
            >
              <Icon name="album" size={16} /> Reisealbum erstellen
            </button>
          )}
        </div>
      )}
    </>
  );

  const tripDiscovery = isJourney && canShowResults && !journeyState?.error && (
    <MapTrips
      key={discoverTrips}
      initiallyOpen={discoverTrips > 0}
      initialSearch={tripSearch}
      helpOpenRequest={
        active && helpAction?.type === "choose-trip" ? helpAction.sequence : undefined
      }
      focusHelpSelection={choosingHelpTrip}
      journey={tripsSource}
      home={home}
      onClearHome={() => setHome(undefined)}
      selection={trip}
      canSave={Boolean(journeySelection)}
      onChange={(next) => {
        changeTrip(next);
        if (choosingHelpTrip && next && next.trip.id !== trip?.trip.id) onHelpTripSelected?.();
      }}
      onSave={(opener) => {
        if (journeySelection && journey) openAlbumPicker(opener, journeySelection, true);
      }}
    />
  );

  const focusFilterScope = () => {
    requestAnimationFrame(() =>
      (filtersOpen
        ? filterPanel.current
        : (selectionSummary.current ?? filtersButton.current)
      )?.focus({ preventScroll: true }),
    );
  };

  const albumReturn =
    openAlbumId &&
    selectedAlbum?.id === openAlbumId &&
    onReturnToPhoto &&
    returnToPhotoLabel === "Zurück zum Album";
  const filterChips = hasFilters && (
    <div className="gps-page__filters" role="group" aria-label="Aktive Filter">
      {region && (
        <button
          type="button"
          onClick={() => {
            clearArea();
            focusFilterScope();
          }}
          aria-label={`Bereichsfilter entfernen: ${regionName || "Gewählter Bereich"}`}
        >
          {regionName || "Gewählter Bereich"} <span aria-hidden="true">×</span>
        </button>
      )}
      {dateLabel && (
        <button
          type="button"
          onClick={() => {
            if (trip?.day) changeTrip({ ...trip, day: "" });
            else setPreset("all");
            focusFilterScope();
          }}
          aria-label={`Zeitfilter entfernen: ${dateLabel}`}
        >
          {queryFrom.endsWith("-01-01") && queryTo === queryFrom.slice(0, 4) + "-12-31"
            ? queryFrom.slice(0, 4)
            : dateLabel}{" "}
          <span aria-hidden="true">×</span>
        </button>
      )}
      {trip && !isJourney && (
        <button
          type="button"
          onClick={() => {
            changeTrip(undefined);
            focusFilterScope();
          }}
          aria-label={`Reisefilter entfernen: ${tripLabel || "Ausgewählte Reise"}`}
        >
          Reise {tripLabel} <span aria-hidden="true">×</span>
        </button>
      )}
      {selectedAlbum && (
        <div className="gps-page__album-chip">
          {albumReturn && !compactLayout && (
            <button
              type="button"
              aria-label={returnToPhotoLabel}
              title={`Zurück zum Album „${selectedAlbum.name}“`}
              onClick={onReturnToPhoto}
            >
              <Icon name="back" size={16} /> <span>{selectedAlbum.name}</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              chooseAlbum("");
              focusFilterScope();
            }}
            aria-label={`Albumfilter entfernen: ${selectedAlbum.name}`}
          >
            {(!albumReturn || compactLayout) && selectedAlbum.name}{" "}
            <span aria-hidden="true">×</span>
          </button>
        </div>
      )}
      {favoritesOnly && (
        <button
          type="button"
          onClick={() => {
            toggleFavoritesOnly();
            focusFilterScope();
          }}
          aria-label="Favoritenfilter entfernen"
        >
          Favoriten <span aria-hidden="true">×</span>
        </button>
      )}
      <button
        type="button"
        className="gps-page__reset"
        title="Filter zurücksetzen"
        aria-label="Filter zurücksetzen"
        onClick={() => {
          reset();
          focusFilterScope();
        }}
      >
        <Icon name="history" size={16} /> <span>Filter zurücksetzen</span>
      </button>
    </div>
  );

  const locationTotals = !isJourney && (
    <>
      <span>
        {collection
          ? countWithLabel(collection.located_total, "Foto mit Standort", "Fotos mit Standort")
          : "… Fotos mit Standort"}
      </span>
      <span>
        {collection
          ? countWithLabel(
              Math.max(
                0,
                collection.library_total - collection.located_total - collection.pending_total,
              ),
              "Foto ohne Standort",
              "Fotos ohne Standort",
            )
          : "… Fotos ohne Standort"}
      </span>
      {!!collection?.pending_total && (
        <span className="gps-page__pending">
          {formatCount(collection.pending_total)} werden noch geprüft
        </span>
      )}
    </>
  );

  const journeyArea = trip
    ? trip.title || "Ausgewählte Reise"
    : region
      ? regionName || "Gewählter Bereich"
      : !isJourney && view.zoom > INITIAL_VIEW.zoom
        ? "Sichtbarer Kartenausschnitt"
        : "Alle Regionen";
  const journeyScope = [journeyArea, dateLabel, selectedAlbum?.name, favoritesOnly && "Favoriten"]
    .filter(Boolean)
    .join(" · ");
  const journeyExplanation = `Aufnahmeorte nach Aufnahmezeit verbinden. ${journeyScope}`;
  const showLocationTotalsAbove =
    !compactLayout && !isJourney && !hasFilters && !waitingForRouteAlbum;
  const albumLoadStatus =
    waitingForRouteAlbum &&
    (albumsError || albumRouteCheck?.error ? (
      <p className="gps-page__error" role="alert">
        {albumsError || albumRouteCheck?.error}{" "}
        <button
          type="button"
          onClick={() => {
            setCheckedAlbumRoute(undefined);
            reloadAlbums();
          }}
        >
          Erneut versuchen
        </button>
      </p>
    ) : (
      <p className="gps-page__route-note" role="status">
        Album wird geladen …
      </p>
    ));
  const selectionControls = (
    <section
      className="gps-page__selection gps-page__current-selection"
      aria-label="Kartenkontext"
      ref={selectionSummary}
      tabIndex={-1}
    >
      <div className="gps-page__selection-information">
        {albumLoadStatus ||
          (showLocationTotalsAbove ? (
            <div className="gps-page__collection" role="group" aria-label="Standortzahlen">
              {locationTotals}
            </div>
          ) : (
            <>
              <div className="gps-page__selection-scope">
                <span>
                  {!compactLayout && (
                    <Icon name={isJourney ? "route" : region ? "lock" : "frame"} size={16} />
                  )}
                  {journeyStop
                    ? "Gesamter Verlauf"
                    : region
                      ? compactLayout
                        ? regionName || "Gewählter Bereich"
                        : "Fester Bereichsfilter"
                      : isJourney
                        ? trip
                          ? "Verlauf der Reise"
                          : "Verlauf in allen Regionen"
                        : "Sichtbarer Kartenausschnitt"}
                </span>
                {(compactLayout || isJourney) && (
                  <span className="gps-page__selection-count" role="status">
                    {selectionCount}
                  </span>
                )}
                {compactLayout && (
                  <span className="gps-page__scope-context" title={journeyScope}>
                    {[
                      journeyStop && regionName,
                      dateLabel,
                      selectedAlbum?.name,
                      favoritesOnly && "Favoriten",
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                )}
              </div>
              {!compactLayout && filterChips}
            </>
          ))}
      </div>
    </section>
  );

  const mapActions = (
    <div className="gps-page__map-actions" role="group" aria-label="Auswahl auf der Karte">
      <button
        type="button"
        data-help-anchor="map-area"
        title="Mit Umschalt und linker Maustaste direkt einen Bereich aufziehen"
        className={selectMode ? "gps-page__tool--active" : ""}
        aria-pressed={selectMode}
        onClick={() => {
          setSelectMode(!selectMode);
          if (!selectMode && compactLayout)
            requestAnimationFrame(() => {
              const canvas = mapPanelRef.current?.querySelector<SVGSVGElement>(".gps-map__svg");
              canvas?.focus({ preventScroll: true });
              canvas?.scrollIntoView({ block: "center" });
            });
        }}
      >
        <Icon name={selectMode ? "close" : "drawArea"} size={17} />{" "}
        {selectMode ? "Auswahl beenden" : "Bereich zeichnen"}
      </button>
      {(!region || isJourney || selectMode) && (
        <button
          type="button"
          title="Ausschnitt fixieren (auf der Karte Umschalt+Enter)"
          onClick={() => {
            selectRegion(viewport);
            if (compactLayout && !isJourney) switchCompactPane("results", true);
          }}
        >
          <Icon name="lock" size={16} /> Ausschnitt fixieren
        </button>
      )}
      {region && !isJourney && (
        <button
          type="button"
          onClick={() => {
            clearArea();
            (compactLayout ? mapPaneButton : selectionSummary).current?.focus({
              preventScroll: true,
            });
          }}
        >
          <Icon name="unlock" size={16} /> Fixierung lösen
        </button>
      )}
      {!areaInView && !selectMode && (
        <button type="button" onClick={showArea}>
          <Icon name="frame" size={16} /> Filterbereich zeigen
        </button>
      )}
      {isJourney && Boolean(journey?.stops.length) && (
        <button
          type="button"
          onClick={() => {
            if (journey) setView(journeyView(journey, journeyDetail));
          }}
        >
          <Icon name="frame" size={16} /> Route einpassen
        </button>
      )}
    </div>
  );

  const renderMapTools = (zoom: React.ReactNode, pan: React.ReactNode) => (
    <div className="gps-page__map-tools">
      <div className="gps-page__navigation" role="group" aria-label="Kartensteuerung">
        <div className="gps-map__controls">{zoom}</div>
        <div data-help-anchor="map-position">
          <ActionPopover label="Karte positionieren" icon="map" keepMounted closeOnAction={false}>
            <div className="gps-map-options">
              {viewportControl}
              <label>
                Land auf Karte finden
                <select
                  aria-label="Land auf Karte finden"
                  value=""
                  onChange={(event) => {
                    const country = countries.find((item) => item.code === event.target.value);
                    if (country) setView(normalizedView(country.focus));
                  }}
                >
                  <option value="">Land auswählen</option>
                  {countryOptions}
                </select>
              </label>

              <div role="group" aria-label="Karte verschieben" className="gps-page__directions">
                {pan}
              </div>
              <small>
                Auf der Karte mit Umschalt und linker Maustaste einen Bereich aufziehen. Mit
                Umschalt+Enter den Ausschnitt fixieren, mit Esc abbrechen.
              </small>
            </div>
          </ActionPopover>
        </div>
        <div className="gps-page__layers" data-online={onlineDetails || undefined}>
          <ActionPopover label="Kartendarstellung" icon="layers" keepMounted closeOnAction={false}>
            <OptionGroup<MapStyle>
              label="Kartenstil"
              value={mapStyle}
              options={[
                { value: "standard", label: "Standard" },
                { value: "landscape", label: "Landschaft" },
                { value: "satellite", label: "Satellit" },
              ]}
              onChange={(style) => setPreference("map_style", style)}
            />
            <div className="gps-map-options">
              <label>
                <input
                  type="checkbox"
                  checked={showNames}
                  onChange={(event) => {
                    setPreference("map_country_names", event.target.checked);
                  }}
                />
                Ländernamen anzeigen
              </label>
              {!isJourney && (
                <label>
                  <input
                    type="checkbox"
                    checked={showPreviews}
                    onChange={(event) => setShowPreviews(event.target.checked)}
                  />
                  Fotovorschauen anzeigen
                </label>
              )}
              <div className="gps-page__online-details">
                <small>Kartenübersicht und Fotobuch-Export funktionieren offline.</small>
                <label>
                  <input
                    type="checkbox"
                    disabled={!preferencesReady}
                    checked={onlineDetails}
                    aria-describedby="gps-online-details-note"
                    onChange={(event) => changeOnlineDetails(event.target.checked)}
                  />
                  Kartendetails online
                </label>
                <span id="gps-online-details-note">
                  Beim Zoomen erhalten EOX und OpenFreeMap den angefragten Bereich und deine
                  IP-Adresse. Fotos bleiben auf dem Gerät. Die Einstellung wird gespeichert.
                </span>
              </div>
            </div>
          </ActionPopover>
        </div>
      </div>
      {mapActions}
      {!compactLayout && (
        <button
          type="button"
          className="gps-page__skip"
          onClick={() => resultsRef.current?.focus()}
        >
          {isJourney && !journeyStop ? "Zur Stoppliste springen" : "Zur Fotoliste springen"}
        </button>
      )}
    </div>
  );

  return (
    <div
      ref={workspaceRef}
      className="gps-page"
      data-wide={wideHeader || undefined}
      data-compact={compactLayout || undefined}
      data-narrow={viewportWidth <= 540 || undefined}
      data-small={viewportWidth <= 620 || undefined}
      data-laptop={(!compactLayout && workspaceWidth < 920) || undefined}
    >
      <div className="gps-page__top">
        <header className="gps-page__header">
          {onReturnToPhoto && (openPhotoId || openAlbumId) && !(albumReturn && !compactLayout) && (
            <button
              type="button"
              className="secondary-button gps-page__return"
              aria-label={returnToPhotoLabel ?? "Zu den Bildern"}
              title={returnToPhotoLabel ?? "Zu den Bildern"}
              onClick={onReturnToPhoto}
            >
              <Icon name="back" size={16} />
              <span>{returnToPhotoLabel ?? "Zu den Bildern"}</span>
            </button>
          )}
          <h1>Fotokarte</h1>
          <ModeSwitch
            label="Kartenmodus"
            className="gps-map-options__modes"
            value={isJourney ? "journey" : "locations"}
            options={[
              {
                value: "locations",
                label: "Standorte",
                icon: compactLayout ? undefined : "map",
                anchor: "map-locations",
                description: "Fotos nach Aufnahmeort auf der Karte anzeigen.",
              },
              {
                value: "journey",
                label: "Verlauf",
                icon: compactLayout ? undefined : "route",
                anchor: "map-journey",
                description: journeyExplanation,
              },
            ]}
            onChange={changeMode}
          />
          {!compactLayout && !wideHeader && !journeyStop && photobookAction}
        </header>
        <div
          className="gps-page__workspace-controls"
          ref={workspaceControls}
          onKeyDown={(event) => {
            if (event.key !== "Escape" || event.defaultPrevented || !(queryPanel || selectionOpen))
              return;
            event.preventDefault();
            event.stopPropagation();
            if (queryPanel) closeFilters();
            else closeSelection();
          }}
        >
          {compactLayout && (
            <ModeSwitch
              label="Kartenansicht"
              className="gps-map-options__modes gps-page__pane-switch"
              value={compactPane}
              options={[
                { value: "map", label: "Karte", controls: "gps-map-panel", ref: mapPaneButton },
                {
                  value: "results",
                  label: isJourney ? "Stopps" : "Fotos",
                  controls: "gps-map-results",
                  ref: resultsPaneButton,
                },
              ]}
              onChange={switchCompactPane}
            />
          )}
          {compactLayout && (
            <button
              type="button"
              className="gps-page__places-button"
              ref={placesButton}
              data-help-anchor="map-search"
              aria-expanded={placesOpen}
              aria-controls="gps-map-places"
              aria-label="Fotoorte suchen"
              title="Fotoorte suchen (Strg+F)"
              aria-keyshortcuts="Control+F"
              onClick={() => {
                if (placesOpen) closeFilters();
                else {
                  setSelectionOpen(false);
                  clearDateDraft();
                  setQueryPanel("places");
                }
              }}
            >
              <Icon name="search" size={16} />
              <span>Fotoorte suchen</span>
            </button>
          )}
          <MapObservedPlaces
            key={placeLibraryEpoch}
            active={active && placesOpen}
            compact={compactLayout}
            searchField={placeInput}
            scope={[
              region && "Alle Orte",
              dateLabel,
              selectedAlbum?.name,
              favoritesOnly && "Favoriten",
            ]
              .filter(Boolean)
              .join(" · ")}
            onOpen={() => {
              if (placesOpen) return;
              setSelectionOpen(false);
              clearDateDraft();
              setQueryPanel("places");
            }}
            onClose={closeFilters}
            onDay={(day) => {
              checkpoint();
              applyDateRange(day, day);
              closeFilters();
            }}
            onTrips={(term) => {
              setQueryPanel(undefined);
              startJourney("period", undefined, term);
            }}
            revision={libraryRevision}
            from={fromDate}
            to={toDate}
            albumId={albumId}
            favoritesOnly={favoritesOnly}
            onSelect={(place, period) => {
              checkpoint();
              selectRegion(place.bounds, place.name);
              setTrip(undefined);
              const frame = viewForBounds(place.bounds);
              // Offline, keep neighboring towns visible instead of zooming into blank terrain.
              setView(
                onlineDetails
                  ? frame
                  : { ...frame, zoom: Math.min(OFFLINE_PLACE_ZOOM, frame.zoom) },
              );
              if (period) applyDateRange(period.from, period.to);
              closeFilters();
              if (compactLayout && isJourney && compactPane !== "map")
                switchCompactPane("map", true);
            }}
            onSetHome={
              isJourney
                ? (place) => {
                    setHome(place);
                    closeFilters();
                  }
                : undefined
            }
          />
          <button
            type="button"
            ref={filtersButton}
            className="gps-page__filter-button"
            data-help-anchor="map-filters"
            title="Kartenfilter (Strg+Umschalt+F)"
            aria-keyshortcuts="Control+Shift+F"
            aria-expanded={filtersOpen}
            aria-controls="gps-map-filters"
            aria-describedby={activeFilterCount ? "gps-map-active-filters" : undefined}
            onClick={() => {
              if (filtersOpen) closeFilters();
              else {
                setQueryPanel("filters");
                requestAnimationFrame(() => filterPanel.current?.focus({ preventScroll: true }));
              }
              setSelectionOpen(false);
            }}
          >
            <Icon name="filter" size={16} />
            <span className="gps-page__tool-label">Kartenfilter</span>
            {compactLayout && activeFilterCount > 0 && (
              <span aria-hidden="true">{activeFilterCount}</span>
            )}
          </button>
          {(compactLayout || journeyStop) && (
            <button
              type="button"
              ref={selectionButton}
              className="gps-page__filter-button"
              data-help-anchor="map-selection"
              aria-label="Aktionen"
              title="Aktionen"
              aria-expanded={selectionOpen}
              aria-controls="gps-map-selection"
              onClick={() => {
                if (selectionOpen) closeSelection();
                else {
                  setSelectionOpen(true);
                  requestAnimationFrame(() =>
                    selectionPanel.current?.focus({ preventScroll: true }),
                  );
                }
                setQueryPanel(undefined);
                clearDateDraft();
              }}
            >
              <Icon name="more" size={16} />
              <span className="gps-page__tool-label">Aktionen</span>
            </button>
          )}
          {activeFilterCount > 0 && (
            <span id="gps-map-active-filters" hidden>
              {countWithLabel(activeFilterCount, "Filter aktiv", "Filter aktiv")}
            </span>
          )}
          <section
            className="gps-page__workspace-popover gps-page__query-controls"
            id="gps-map-filters"
            ref={filterPanel}
            aria-label="Kartenfilter"
            tabIndex={-1}
            hidden={!filtersOpen}
          >
            <div className="gps-page__query-header">
              <strong>Kartenfilter</strong>
              <ActionButton
                variant="quiet"
                className="gps-page__filter-done"
                onClick={closeFilters}
              >
                {dateDraft ? "Entwurf verwerfen" : "Fertig"}
              </ActionButton>
            </div>
            {compactLayout && filterChips}
            <div className="gps-page__toolbar">
              {isJourney && (
                <label className="gps-page__field gps-page__field--region">
                  <span>Verlaufsbereich</span>
                  <select
                    aria-label="Verlaufsbereich"
                    value={regionChoice}
                    onChange={(event) => {
                      const item = REGIONS.find((entry) => entry.label === event.target.value);
                      if (!item) return;
                      setView(item.view);
                      selectRegion(
                        item.view === INITIAL_VIEW ? null : boundsForView(item.view),
                        item.label,
                      );
                    }}
                  >
                    <option value="custom" disabled>
                      Eigener Ausschnitt
                    </option>
                    {REGIONS.map((item) => (
                      <option key={item.label}>{item.label}</option>
                    ))}
                  </select>
                </label>
              )}
              <label className="gps-page__field gps-page__field--period">
                <span>Zeitraum</span>
                <select
                  data-help-anchor="map-period"
                  aria-label="Zeitraum"
                  value={dateDraft ? "custom" : datePreset}
                  onChange={(event) => {
                    if (event.target.value === "custom") setDateDraft(shownDates);
                    else setPreset(event.target.value);
                  }}
                >
                  <option value="all">Alle Zeiten</option>
                  <option value="last-30-days">Letzte 30 Tage</option>
                  <option value="this-year">Dieses Jahr</option>
                  <option value="last-year">Letztes Jahr</option>
                  {(availableYears.length > 0 || datePreset.startsWith("year-")) && (
                    <optgroup label="Aufnahmejahre">
                      {datePreset.startsWith("year-") &&
                        !availableYears.includes(datePreset.slice(5)) && (
                          <option value={datePreset}>{datePreset.slice(5)}</option>
                        )}
                      {availableYears.map((item) => (
                        <option key={item} value={`year-${item}`}>
                          {item}
                        </option>
                      ))}
                    </optgroup>
                  )}
                  <option value="custom">Eigener Zeitraum</option>
                </select>
              </label>
              {(datePreset === "custom" || dateDraft) &&
                (
                  [
                    ["from", "Von"],
                    ["to", "Bis"],
                  ] as const
                ).map(([field, label]) => {
                  const invalid = dateError?.field === field || dateError?.field === "both";
                  return (
                    <label key={field} className="gps-page__field">
                      <span>{label}</span>
                      <input
                        type="text"
                        inputMode="numeric"
                        autoComplete="off"
                        maxLength={10}
                        placeholder="TT.MM.JJJJ"
                        value={shownDates[field]}
                        aria-invalid={invalid}
                        aria-describedby={`gps-date-help${invalid ? " gps-date-error" : ""}`}
                        onChange={(event) => editDate(field, event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" && dateDraft) commitDates(dateDraft);
                        }}
                      />
                    </label>
                  );
                })}
              {(datePreset === "custom" || dateDraft) && (
                <div className="gps-page__date-actions">
                  <p id="gps-date-help" className="gps-page__date-help">
                    TT.MM.JJJJ, z. B. 05.07.2025. Beide Tage zählen.
                  </p>
                  {dateDraft && (
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => {
                        if (
                          parseMapDate(dateDraft.from) === "" &&
                          parseMapDate(dateDraft.to) === ""
                        )
                          filterPanel.current
                            ?.querySelector<HTMLSelectElement>('[data-help-anchor="map-period"]')
                            ?.focus();
                        commitDates(dateDraft);
                      }}
                    >
                      Zeitraum anwenden
                    </button>
                  )}
                </div>
              )}
              <div className="gps-page__sources" role="group" aria-label="Fotoauswahl">
                {(albums.length > 0 || albumId) && (
                  <label className="gps-page__field">
                    <span>Album</span>
                    <select
                      aria-label="Album"
                      value={albumId}
                      onChange={(event) => chooseAlbum(event.target.value)}
                    >
                      <option value="">Alle Fotos</option>
                      {albums.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.name}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <div className="gps-page__field gps-page__field--favorites">
                  <span aria-hidden="true">Fotos</span>
                  <button
                    type="button"
                    className="gps-page__favorites-toggle"
                    data-help-anchor="map-favorites"
                    aria-pressed={favoritesOnly}
                    onClick={toggleFavoritesOnly}
                  >
                    <FavoriteHeartIcon filled={favoritesOnly} />
                    Favoriten
                  </button>
                </div>
              </div>
            </div>
            {dateError && !placesOpen && (
              <p id="gps-date-error" role="alert">
                {dateError.text}
                {dateDraft && " Bis zur Korrektur gilt der letzte gültige Zeitraum."}
              </p>
            )}
          </section>

          <section
            className="gps-page__workspace-popover gps-page__selection-popover"
            id="gps-map-selection"
            aria-label="Aktionen für den Kartenbereich"
            ref={selectionPanel}
            tabIndex={-1}
            hidden={!selectionOpen || (!compactLayout && !journeyStop)}
          >
            {(compactLayout || journeyStop) && selectionActions}
          </section>
        </div>
        {wideHeader && !journeyStop && photobookAction}
        {!compactLayout && selectionControls}
      </div>
      {dateError && !filtersOpen && (
        <div className="gps-page__error">
          <p id="gps-date-error" role="alert">
            {dateError.text}
            {dateDraft && " Bis zur Korrektur gilt der letzte gültige Zeitraum."}
          </p>
          {!filtersOpen && (
            <button
              type="button"
              onClick={() => {
                setSelectionOpen(false);
                setQueryPanel("filters");
                requestAnimationFrame(() =>
                  filterPanel.current
                    ?.querySelector<HTMLInputElement>("input[aria-invalid='true']")
                    ?.focus(),
                );
              }}
            >
              Zeitraum korrigieren
            </button>
          )}
        </div>
      )}
      {routeNotice && (
        <p className="gps-page__route-note" role="status">
          {routeNotice}
        </p>
      )}
      {openPhotoId && (
        <div className="gps-page__route-note gps-page__photo-context">
          {routePhoto ? (
            <p>
              <strong>Aufnahmeort von {routePhoto.filename}</strong>
              {photoDay && ` · ${formatMapDate(photoDay)}`}
            </p>
          ) : !photoRoute ? (
            <LoadingStatus>Aufnahmeort wird geladen …</LoadingStatus>
          ) : (
            <p role="alert">
              {photoRoute.error || "Für dieses Foto ist kein Standort mehr verfügbar."}
              {photoRoute.error && (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    setPhotoRouteResult(undefined);
                    setPhotoRouteRetry((value) => value + 1);
                  }}
                >
                  Erneut versuchen
                </button>
              )}
            </p>
          )}
        </div>
      )}
      {compactLayout &&
        (!showResultsPane || isJourney || waitingForRouteAlbum) &&
        selectionControls}
      {savedTrip && (
        <div className="gps-page__album-success">
          <p ref={savedTripRef} tabIndex={-1} role="status">
            Reisealbum „{savedTrip.album.name}“ erstellt.
          </p>
          <button
            type="button"
            disabled={albumsLoading || !albums.some((item) => item.id === savedTrip.album.id)}
            onClick={() => {
              if (onAlbumChange) onAlbumChange(savedTrip.album.id);
              else {
                checkpoint();
                setAlbumId(savedTrip.album.id);
              }
            }}
          >
            Reisealbum öffnen
          </button>
          <button
            type="button"
            onClick={(event) => {
              const listed = albums.find(({ id }) => id === savedTrip.album.id);
              const latest =
                listed && listed.updated_at > savedTrip.album.updated_at ? listed : savedTrip.album;
              openPhotobook(event.currentTarget, { ...savedTrip.book, draft: latest.layout_draft });
            }}
          >
            Zum Fotobuch des Reisealbums
          </button>
        </div>
      )}
      <div className="gps-page__layout">
        <section
          ref={mapPanelRef}
          className="gps-page__map-card"
          id="gps-map-panel"
          aria-label="Fotostandorte auf der Weltkarte"
          hidden={compactLayout && showResultsPane}
        >
          {pointResult?.error && (
            <div className="gps-page__error" role="alert">
              {pointResult.error}{" "}
              <button
                type="button"
                onClick={() => {
                  setPointRefresh((value) => value + 1);
                }}
              >
                Erneut versuchen
              </button>
            </div>
          )}
          <WorldMap
            view={view}
            onViewChange={setView}
            points={points?.points ?? EMPTY_POINTS}
            grid={points ? { columns: points.grid_columns, rows: points.grid_rows } : null}
            onGridChange={handleGridChange}
            selection={region}
            style={mapStyle}
            showCountryNames={showNames}
            workspaceControls={renderMapTools}
            onlineDetails={onlineDetails && active && (!compactLayout || compactPane === "map")}
            onEnableOnlineDetails={preferencesReady ? () => changeOnlineDetails(true) : undefined}
            journeyStops={journey?.stops}
            journeyConnections={journey?.connections}
            activeJourneyStop={journeyStopId}
            onJourneyStopClick={selectJourneyStop}
            onJourneyGroupClick={showStopGroup}
            onSelectionChange={selectRegion}
            onCancelSelection={() => setSelectMode(false)}
            previewUrl={
              active && showPreviews && !isJourney && (!compactLayout || !showResultsPane)
                ? imageThumbnailUrl
                : undefined
            }
            onMarkerClick={handleMarkerClick}
            selectionMode={selectMode}
          />
          {(selectMode || (region && pointsLoading && !isJourney)) && (
            <div className="gps-page__map-foot" role="status">
              {selectMode
                ? "Bereich mit Maus oder einem Finger aufziehen"
                : "Kartenausschnitt wird aktualisiert …"}
            </div>
          )}
          {compactLayout && !showResultsPane && !isJourney && images.length > 0 && (
            <div
              className="gps-page__filmstrip"
              role="group"
              aria-label="Fotovorschau im Ausschnitt"
            >
              {images.slice(0, 4).map((image, index) => (
                <button
                  key={image.id}
                  type="button"
                  aria-label={`${image.filename} öffnen`}
                  onClick={(event) => openGallery(event.currentTarget, index)}
                >
                  <img src={imageThumbnailUrl(image)} alt="" />
                </button>
              ))}
              <button
                type="button"
                onClick={() => switchCompactPane("results", true)}
                aria-label="Alle Fototreffer anzeigen"
              >
                <Icon name="grid" size={18} />
                {imageTotal > 4 && <span>+{formatCount(imageTotal - 4)}</span>}
              </button>
            </div>
          )}
        </section>
        <section
          ref={resultsRef}
          id="gps-map-results"
          tabIndex={-1}
          className="gps-page__results"
          data-stop-list={(isJourney && !journeyStop) || undefined}
          aria-label={
            isJourney ? "Standortverlauf und Fotos" : "Fotos im gewählten Kartenausschnitt"
          }
          aria-busy={waitingForPhotos || waitingForStops}
          hidden={!showResultsPane}
        >
          {isJourney && !journeyStop && (
            <>
              {tripSummary}
              {tripDiscovery}
              {!trip && <h2>Chronologische Stopps</h2>}
              {selectedAlbum?.journey && (
                <p className="gps-page__results-hint">
                  Reisealbum
                  {selectedAlbum.journey.arrival_included && " · Anreise enthalten"}
                  {selectedAlbum.journey.departure_included && " · Rückreise enthalten"}
                </p>
              )}
              {journeyState?.error && (
                <p className="gps-page__error" role="alert">
                  {journeyState.error}{" "}
                  <button
                    type="button"
                    onClick={() => {
                      setJourneyResult(null);
                      setJourneyRetry((value) => value + 1);
                    }}
                  >
                    Erneut versuchen
                  </button>
                </p>
              )}
              {stopGranularity}
              {compactLayout && journeyActions}
              {waitingForStops && (
                <div className="gps-page__stops">
                  <LoadingStatus>Standortverlauf wird geladen …</LoadingStatus>
                  <div className="gps-page__pending-stops" aria-hidden="true">
                    {[0, 1, 2].map((row) => (
                      <div key={row}>
                        <span className="loading-placeholder" />
                        <span className="loading-placeholder" />
                        <span className="loading-placeholder" />
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
          {(!isJourney || journeyStop) && (
            <>
              <div className="gps-page__results-head">
                <div>
                  <h2
                    ref={journeyStop ? stopPhotosRef : undefined}
                    tabIndex={journeyStop ? -1 : undefined}
                  >
                    {journeyStop
                      ? `Fotos von Stopp ${journeyStop.number}`
                      : !compactLayout
                        ? region
                          ? regionName || "Gewählter Bereich"
                          : view.zoom === INITIAL_VIEW.zoom
                            ? "Alle Standorte"
                            : "Im Ausschnitt"
                        : region
                          ? regionName || "Fotos im gewählten Bereich"
                          : "Fotos im Kartenausschnitt"}
                  </h2>
                </div>
                <span id="gps-result-count" role={isJourney ? "status" : undefined}>
                  {waitingForPhotos
                    ? "Lädt …"
                    : imageResult?.data
                      ? countWithLabel(imageTotal, "Foto", "Fotos")
                      : "–"}
                </span>
              </div>
              {resultsContext && <p className="gps-page__results-hint">{resultsContext}</p>}
              {journeyStop && (
                <div className="gps-results-actions">
                  <button
                    type="button"
                    onClick={() => {
                      setJourneyStopId(undefined);
                      setSelectionOpen(false);
                      requestAnimationFrame(() => {
                        const opener = stopOpener.current;
                        if (opener?.isConnected && !opener.closest("[hidden]")) opener.focus();
                        else resultsRef.current?.focus();
                      });
                    }}
                  >
                    <Icon name="back" size={16} /> Zur Stoppliste
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setView(
                        normalizedView({
                          latitude: journeyStop.latitude,
                          longitude: journeyStop.longitude,
                          zoom: Math.max(view.zoom, journeyDetail === "city" ? 6400 : 3200),
                        }),
                      );
                      if (compactLayout) switchCompactPane("map", true);
                    }}
                  >
                    <Icon name="map" size={16} /> Stopp auf Karte zeigen
                  </button>
                  {stopGranularity}
                </div>
              )}
              {waitingForPhotos ? (
                <div className="gps-page__pending-actions" aria-hidden="true">
                  {onOpenImages && <span className="loading-placeholder" />}
                  <span className="loading-placeholder" />
                  <span className="loading-placeholder" />
                </div>
              ) : (
                photoActions
              )}
              {journeyStop && inferredAction}
              {imageResult?.error && (
                <div className="gps-page__error" role="alert">
                  {imageResult.error}{" "}
                  <button
                    type="button"
                    onClick={() => {
                      setImageRefresh((value) => value + 1);
                    }}
                  >
                    Erneut versuchen
                  </button>
                </div>
              )}
              {imageResult?.data && !imageResult.error && imageTotal === 0 && (
                <div className="gps-page__empty">
                  <strong>
                    {points?.indexing
                      ? "Deine Fotokarte entsteht gerade."
                      : favoritesOnly
                        ? onlyFavorites
                          ? "Noch keine Favoriten mit Standort."
                          : "Keine Favoriten für diese Filter."
                        : collection?.located_total === 0
                          ? "Noch keine Fotos mit Standort."
                          : onlyDates
                            ? "Keine Fotos mit Standort in diesem Zeitraum."
                            : "Hier sind noch keine Fotos."}
                  </strong>
                  <p>
                    {points?.indexing
                      ? "Fotos mit Standort erscheinen automatisch, sobald sie gefunden werden."
                      : favoritesOnly
                        ? onlyFavorites
                          ? "Markiere Fotos mit dem Herz, um sie hier zu sammeln."
                          : "Wähle einen anderen Kartenausschnitt oder entferne einen Filter."
                        : collection?.located_total === 0
                          ? "Sobald Fotos mit gespeicherten Standortdaten hinzugefügt werden, findest du sie hier."
                          : onlyDates
                            ? "Wähle andere Aufnahmetage oder zeige alle Zeiten."
                            : region
                              ? "Löse den Bereich, um die Fotos im sichtbaren Ausschnitt zu sehen."
                              : "Verschiebe die Karte oder vergrößere den Ausschnitt."}
                  </p>
                  {!points?.indexing &&
                    !isJourney &&
                    !trip &&
                    !onlyFavorites &&
                    !onlyDates &&
                    hasFilters && (
                      <button
                        type="button"
                        onClick={() => {
                          if (favoritesOnly) toggleFavoritesOnly();
                          else if (region) clearArea();
                          else if (view.zoom > INITIAL_VIEW.zoom) setView(INITIAL_VIEW);
                          else if (dateLabel) setPreset("all");
                          else chooseAlbum("");
                          resultsRef.current?.focus({ preventScroll: true });
                        }}
                      >
                        {favoritesOnly
                          ? "Auch andere Fotos zeigen"
                          : region
                            ? "Bereich entfernen"
                            : view.zoom > INITIAL_VIEW.zoom
                              ? "Weltweit suchen"
                              : dateLabel
                                ? "Zeitraum entfernen"
                                : "Alle Alben zeigen"}
                      </button>
                    )}
                  {onlyDates ? (
                    <button type="button" onClick={() => setPreset("all")}>
                      Alle Zeiten zeigen
                    </button>
                  ) : (
                    !points?.indexing &&
                    (hasFilters || view.zoom > INITIAL_VIEW.zoom) && (
                      <button
                        type="button"
                        onClick={() => {
                          reset();
                          setView(INITIAL_VIEW);
                          requestAnimationFrame(() =>
                            (compactLayout ? resultsRef.current : filtersButton.current)?.focus({
                              preventScroll: true,
                            }),
                          );
                        }}
                      >
                        Alle Standorte anzeigen
                      </button>
                    )
                  )}
                </div>
              )}
              {waitingForPhotos && (
                <div className="gps-page__skeletons" aria-hidden="true">
                  {Array.from({ length: 6 }, (_, index) => (
                    <div key={index} className="loading-placeholder" />
                  ))}
                </div>
              )}
              <div className="gps-page__grid">
                {images.map((image, index) => (
                  <MapPhotoTile
                    key={image.id}
                    image={image}
                    inferred={inferredIds?.has(image.id)}
                    onOpen={(event) => openGallery(event.currentTarget, index)}
                  />
                ))}
              </div>
              {imageResult?.data && (hasExtendedResults || nextCursor) && (
                <p className="gps-page__loaded-count" role="status">
                  {images.length.toLocaleString("de-DE")} von {imageTotal.toLocaleString("de-DE")}{" "}
                  Fotos geladen
                </p>
              )}
              {moreError && (
                <p className="gps-page__error" role="alert">
                  {moreError}
                </p>
              )}
              {nextCursor && (
                <div
                  ref={moreSentinel as React.Ref<HTMLDivElement>}
                  className="gps-page__sentinel"
                  aria-hidden="true"
                />
              )}
              {nextCursor && (
                <button
                  type="button"
                  className="gps-page__more"
                  disabled={moreLoading || !canLoadMore}
                  onClick={() => void loadMore()}
                >
                  {moreLoading
                    ? "Weitere Fotos werden geladen …"
                    : moreError
                      ? "Weitere Fotos erneut laden"
                      : "Weitere Fotos laden"}
                </button>
              )}
            </>
          )}
          {isJourney && journey && (
            <div className="gps-page__stops" hidden={Boolean(journeyStop)}>
              <MapJourney
                key={journeyFrameKey}
                journey={journey}
                onSelect={selectJourneyStop}
                stopGroup={stopGroup}
                onClearGroup={() => setStopGroup(undefined)}
                areaFiltered={Boolean(region)}
                onClearArea={clearArea}
                onClearDates={fromDate || toDate ? () => setPreset("all") : undefined}
                showLegDistances={Boolean(trip)}
              />
              {!journeyStop && inferredAction}
            </div>
          )}
          {isJourney && !compactLayout && !journeyStop && (
            <div className="gps-page__travel-tools">
              {journeyActions}
              {selectionActions}
            </div>
          )}
        </section>
      </div>
      <aside className="gps-page__collection" aria-label="Standortübersicht">
        {isJourney ? (
          <span className="gps-page__legend">
            <Icon name="route" size={16} /> Gestrichelte Linien verbinden Aufnahmeorte in zeitlicher
            Reihenfolge.
          </span>
        ) : !showLocationTotalsAbove ? (
          locationTotals
        ) : (
          <span className="gps-page__legend">
            <Icon name="map" size={16} /> Mit Umschalt und Ziehen einen Bereich wählen.
          </span>
        )}
        <span className="gps-page__touch-hint">Mit zwei Fingern zoomen</span>
        {mapStyle === "satellite" ? (
          <a
            className="gps-map__credit"
            href="https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/"
            target="_blank"
            rel="noreferrer"
          >
            NASA Earth Observatory · Natural Earth
          </a>
        ) : (
          <a
            className="gps-map__credit"
            href="https://www.naturalearthdata.com/"
            target="_blank"
            rel="noreferrer"
          >
            Kartendaten: Natural Earth
          </a>
        )}
      </aside>
      {active && visits && (
        <MapVisits
          selection={visits.selection}
          label={visits.label}
          albums={albums}
          onClose={() => setVisits(undefined)}
          onDay={(day) => {
            setVisits(undefined);
            applyDateRange(day, day);
          }}
          onOpen={(chosen) => {
            setVisits(undefined);
            openInImages(chosen);
          }}
        />
      )}
      {openedGallery && (
        <MapGallery
          opening={openedGallery}
          onClose={closeGallery}
          onOpenImages={onOpenImages ? openInImages : undefined}
          onNavigateToCluster={onNavigateToCluster}
          onAddToAlbum={openAlbumPicker}
        />
      )}
      {active && album && (
        <MapAlbumDialog
          opening={album}
          onClose={closeAlbum}
          onSaveDraft={
            album.albumId
              ? async (draft) => {
                  const generation = libraryGeneration.current;
                  const saved = await updatePhotoAlbum(album.albumId!, { layout_draft: draft });
                  if (generation !== libraryGeneration.current) return;
                  savedDraftAlbum.current = saved;
                  setSavedTrip((trip) =>
                    trip?.album.id === saved.id ? { ...trip, album: saved } : trip,
                  );
                }
              : undefined
          }
        />
      )}
      {active && saveSelection && (
        <AlbumPickerDialog
          selection={saveSelection.selection}
          scopeLabel={saveSelection.label}
          initialName={saveSelection.initialName}
          journey={saveSelection.journey}
          onSaved={(savedAlbum) => {
            if (!saveSelection.journey) return;
            setSavedTrip({
              album: savedAlbum,
              book: { ...makePhotobookOpening(savedAlbum), scopeTitle: savedAlbum.name },
            });
            focusSavedTrip.current = true;
          }}
          onClose={closeAlbumPicker}
        />
      )}
    </div>
  );
};

export default MapPage;
