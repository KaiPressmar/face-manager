import React, {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  FaceImage,
  fetchImageDetail,
  fetchImages,
  fetchImportQueue,
  ImagePage,
  type AutoClusterTaskState,
  type ImportQueueState,
  type MediaFilter,
} from "../../utils/api";
import PhotoDateFilter from "./PhotoDateFilter";
import { navigationHash, parseNavigationHash } from "../../utils/navigation";
import type { GeoPhotoSelection } from "../../utils/geoPhotoSelection";
import { Icon } from "../shared/Icon";
import { OptionGroup } from "../shared/OptionGroup";
import LibraryFilterBar from "../shared/LibraryFilterBar";
import ImageGrid, { type FaceOverlayMode, type ImageGridSize } from "./ImageGrid";
import PhotoTimelineFilter, { monthLabel } from "./PhotoTimelineFilter";
import { SELECT_ALL_CAP, useSelectAllPhotos, type PhotoListQuery } from "./useSelectAllPhotos";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import PhotoComparisonDialog from "./PhotoComparisonDialog";
import { SavedPhotoFilters } from "../shared/SavedFilters";
import { countWithLabel } from "../../utils/germanFormatting";
import FolderFilterModal from "../shared/FolderFilterModal";
import FolderPickerModal from "../shared/FolderPickerModal";
import AlbumPickerDialog, { AlbumLibraryDialog } from "../shared/AlbumPickerDialog";
import {
  removePhotoAlbumImages,
  updatePhotoAlbum,
  usePhotoAlbums,
  type PhotoAlbum,
} from "../../utils/photoAlbums";
import { subscribeToConnectionStatus, subscribeToTopic } from "../../utils/events";
import { workspaceLayoutScale } from "../../utils/workspaceZoom";
import type { NavigateToFaceGroup } from "./FaceOverlay";
import type { VisualSearchScope } from "../visual-search/VisualSearchDialog";
import { useWorkspaceNavigation } from "../../hooks/useWorkspaceNavigation";
import { useUiPreferences } from "../../hooks/useUiPreferences";
import { useFavoritesRefresh } from "../../utils/favorites";
import { favoriteResultMessage, updateFavoritesChunked } from "../shared/favoriteChunks";
import { FavoriteHeartIcon } from "../shared/FavoriteToggle";
import { useBoundedPanel } from "../layout/useBoundedPanel";

const SemanticSearchDialog = lazy(() => import("../visual-search/SemanticSearchDialog"));
const VisualSearchDialog = lazy(() => import("../visual-search/VisualSearchDialog"));

export type ImageGroupingMode = "date" | "folder";
export type SortDirection = "desc" | "asc";

const PAGE_SIZE = 120;
const REFRESH_PAGE_SIZE = 200;
const MAX_GEOMETRY_REQUESTS = 4;
const LIVE_REFRESH_BATCH_MS = 2500;
const FINAL_REFRESH_DELAY_MS = 120;
const USER_IDLE_DELAY_MS = 900;
const PHOTO_SEARCH_DELAY_MS = 250;
const PHOTO_SEARCH_MAX_LENGTH = 1024;
const IMAGE_GRID_SIZE_OPTIONS: Array<{
  value: ImageGridSize;
  label: string;
}> = [
  { value: "xsmall", label: "Sehr klein" },
  { value: "small", label: "Klein" },
  { value: "medium", label: "Mittel" },
  { value: "large", label: "Groß" },
];

interface ResolvedImageGeometry {
  source: FaceImage;
  detail: FaceImage;
}

interface PhotoWorkspace {
  folders: string[];
  persons: string[];
  statuses: string[];
  photoSearch?: string;
  mediaType?: MediaFilter;
  sortBy: ImageGroupingMode;
  sortDirection: SortDirection;
  queryKey: string;
  loadedCount: number;
  scrollTop: number;
  selection?: number[];
  /** The list starts at this offset after a jump on the timeline. */
  jump?: PhotoJump;
}

/** A jump on the timeline: the list starts at `offset` instead of the first photo of the query. */
interface PhotoJump {
  queryKey: string;
  offset: number;
  month: string | null;
}

type PhotoWorkspacePosition = Pick<
  PhotoWorkspace,
  "queryKey" | "loadedCount" | "scrollTop" | "selection"
>;
type AlbumStatus = { text: string; error?: boolean; action?: { label: string; run: () => void } };
type PhotoRefresh = "import-progress" | "import-completed" | "full";
type PhotoLibraryUpdate = { reason?: string; source?: "import" | "recluster" };
const REFRESH_PRIORITY: Record<PhotoRefresh, number> = {
  "import-progress": 1,
  "import-completed": 2,
  full: 3,
};
type ReclusterStatus = NonNullable<AutoClusterTaskState["task"]>["status"];
const reclusterStopped = (status?: ReclusterStatus) =>
  status === "paused" || status === "completed" || status === "cancelled" || status === "failed";

function applyImageGeometry(image: FaceImage, geometry?: ResolvedImageGeometry): FaceImage {
  if (!geometry || (image.image_width && image.image_height)) return image;
  const { source, detail } = geometry;
  if (
    source.image_path !== image.image_path ||
    source.content_hash !== image.content_hash ||
    detail.id !== image.id ||
    detail.content_hash !== image.content_hash ||
    !detail.image_width ||
    !detail.image_height
  )
    return image;

  const originalFaces = new Map(source.faces.map((face) => [face.id, face]));
  const orientedFaces = new Map(detail.faces.map((face) => [face.id, face]));
  // Preserve the page's face filters and assignments. A cached correction can
  // only be reused while the corresponding original coordinates still match.
  const faces = image.faces.flatMap((face) => {
    const original = originalFaces.get(face.id);
    const oriented = orientedFaces.get(face.id);
    if (
      !original ||
      !oriented ||
      original.bbox_x !== face.bbox_x ||
      original.bbox_y !== face.bbox_y ||
      original.bbox_w !== face.bbox_w ||
      original.bbox_h !== face.bbox_h
    )
      return [];
    return [
      {
        ...face,
        bbox_x: oriented.bbox_x,
        bbox_y: oriented.bbox_y,
        bbox_w: oriented.bbox_w,
        bbox_h: oriented.bbox_h,
      },
    ];
  });
  return faces.length === image.faces.length
    ? {
        ...image,
        image_width: detail.image_width,
        image_height: detail.image_height,
        faces,
      }
    : image;
}

// A photo outside the loaded window can still belong to the selection.
async function findMissingSelectedPhotos(
  selected: Iterable<number>,
  loaded: { has(id: number): boolean },
  signal: AbortSignal,
): Promise<Set<number>> {
  const unchecked = [...selected].filter((id) => !loaded.has(id));
  const missing = new Set<number>();
  for (let start = 0; start < unchecked.length && !signal.aborted; start += REFRESH_PAGE_SIZE) {
    const ids = unchecked.slice(start, start + REFRESH_PAGE_SIZE);
    try {
      const page = await fetchImages({ selection: { image_ids: ids }, limit: ids.length, signal });
      if (page.has_more || page.total !== page.items.length) continue;
      const confirmed = new Set(page.items.map((image) => image.id));
      for (const id of ids) if (!confirmed.has(id)) missing.add(id);
    } catch {
      // Keep selections when the exact lookup cannot confirm whether the photo exists.
    }
  }
  return missing;
}

/** The person a link such as `#/bilder/person/<Name>` asks to preselect, if the address is one. */
function requestedPersonFromAddress(): string | undefined {
  const entry = parseNavigationHash(window.location.hash);
  return entry.page === "people" ? entry.personName?.trim() || undefined : undefined;
}

interface PeoplePageProps {
  active: boolean;
  suspended: boolean;
  onLibraryEmptyChange?: (empty: boolean) => void;
  onNavigateToCluster: NavigateToFaceGroup;
  onOpenPeople: () => void;
  geoSelection?: GeoPhotoSelection;
  onChangeGeoSelection: (selection?: GeoPhotoSelection) => void;
  onOpenAlbumMap?: (id: string, openDraft?: boolean) => void;
  onOpenPhotoMap?: (id: number) => void;
  onManageFolders: () => void;
}

const PeoplePage: React.FC<PeoplePageProps> = ({
  active,
  suspended,
  onLibraryEmptyChange,
  onNavigateToCluster,
  onOpenPeople,
  geoSelection,
  onChangeGeoSelection,
  onOpenAlbumMap,
  onOpenPhotoMap,
  onManageFolders,
}) => {
  const [images, setImages] = useState<FaceImage[]>([]);
  const [availablePersons, setAvailablePersons] = useState<string[]>([]);
  // A link from a profile (`#/bilder/person/<Name>`) opens the list with that person preselected.
  const [selectedPersons, setSelectedPersons] = useState<string[]>(() => {
    const requested = requestedPersonFromAddress();
    return requested ? [requested] : [];
  });
  // The person from `#/bilder/person/<Name>` must not stay in the address once the chip is gone: a reload
  // would apply the preselection again. Re-writing the same selection drops it from the hash.
  const dropRequestedPerson = (persons: string[]) => {
    const requested = requestedPersonFromAddress();
    if (requested && !persons.includes(requested)) onChangeGeoSelection(geoSelection);
  };
  const changePersons = (persons: string[]) => {
    setSelectedPersons(persons);
    dropRequestedPerson(persons);
  };
  const [photoSearchDraft, setPhotoSearchDraft] = useState("");
  const [photoSearch, setPhotoSearch] = useState("");
  const [displayedPhotoSearch, setDisplayedPhotoSearch] = useState("");
  const [mediaType, setMediaType] = useState<MediaFilter>();
  const photoSearchInput = useRef<HTMLInputElement>(null);
  const searchModesId = useId();
  const searchModesButton = useRef<HTMLButtonElement>(null);
  const searchModesPanel = useRef<HTMLDivElement>(null);
  const [searchModesOpen, setSearchModesOpen] = useState(false);
  useBoundedPanel(searchModesOpen, searchModesButton, searchModesPanel);
  const [showFolderFilter, setShowFolderFilter] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [importPending, setImportPending] = useState(false);
  const [selectedFolders, setSelectedFolders] = useState<string[]>([]);
  const [showAlbumLibrary, setShowAlbumLibrary] = useState(false);
  const [showVisualSearch, setShowVisualSearch] = useState(false);
  const [showSemanticSearch, setShowSemanticSearch] = useState(false);
  const [albumPickerIds, setAlbumPickerIds] = useState<readonly number[] | null>(null);
  const [albumRemoval, setAlbumRemoval] = useState<{
    albumId: string;
    name: string;
    ids: number[];
  } | null>(null);
  const albumLibraryButton = useRef<HTMLButtonElement>(null);
  const albumSelectionButton = useRef<HTMLButtonElement>(null);
  const albumSelectionToolbar = useRef<HTMLDivElement>(null);
  const albumSelectionScopeId = useId();
  const selectionMoreButton = useRef<HTMLButtonElement>(null);
  const selectionMorePanel = useRef<HTMLDivElement>(null);
  const selectionMoreId = useId();
  const [selectionMoreOpen, setSelectionMoreOpen] = useState(false);
  useBoundedPanel(selectionMoreOpen, selectionMoreButton, selectionMorePanel);
  const enterSelectionFromToolbar = useRef(false);
  const selectionViewAnchor = useRef<{ scroller: HTMLElement; imageId: string; offset: number }>();
  const selectionReturnFocus = useRef<HTMLButtonElement>();
  const [selectedAlbumImages, setSelectedAlbumImages] = useState<ReadonlySet<number> | null>(null);
  const selectedAlbumImagesRef = useRef(selectedAlbumImages);
  const selectionAnchor = useRef<number | null>(null);
  const [comparison, setComparison] = useState<readonly [FaceImage, FaceImage]>();
  const photoSelectionActive = selectedAlbumImages !== null;
  const [albumStatus, setAlbumStatus] = useState<AlbumStatus>();
  const [albumPending, setAlbumPending] = useState(false);
  const albumMutation = useRef(false);
  const {
    albums,
    loading: albumsLoading,
    error: albumsError,
    reload: reloadAlbums,
  } = usePhotoAlbums(active);
  const albumId = geoSelection?.album_id;
  const activeAlbum = albums.find((album) => album.id === albumId);
  const favoritesOnly = Boolean(geoSelection?.favorites_only);
  // Archived faces are hidden unless explicitly filtered for.
  const [faceStatuses, setFaceStatuses] = useState<string[]>([]);
  const {
    values: {
      image_grid_size: imageGridSize,
      photo_face_overlay_mode: faceOverlayMode,
      photo_date_grouping: dateGrouping,
      photo_folder_grouping: folderGrouping,
    },
    setPreference,
  } = useUiPreferences();
  const [queryRevision, setQueryRevision] = useState(0);
  const [libraryGridRevision, setLibraryGridRevision] = useState(0);
  const [isLoading, setIsLoading] = useState(true);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState(false);
  const [refreshError, setRefreshError] = useState(false);
  const [retryLoad, setRetryLoad] = useState(0);
  const [retryRefresh, setRetryRefresh] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [totalImages, setTotalImages] = useState(0);
  const totalImagesRef = useRef(0);
  const [newPhotos, setNewPhotos] = useState(0);
  const newPhotosRef = useRef(0);
  const showNewPhotos = useRef(false);
  const galleryOpen = useRef(false);
  const onGalleryOpenChange = useCallback((open: boolean) => {
    galleryOpen.current = open;
  }, []);
  // Unfiltered library size, so the bar can say "162 von 3.000".
  const [libraryTotal, setLibraryTotal] = useState<number | null>(null);
  const [groupingMode, setGroupingMode] = useState<ImageGroupingMode>("date");
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
  const [displayedQueryKey, setDisplayedQueryKey] = useState("");
  const [jump, setJump] = useState<PhotoJump>();
  const photoQuery = useMemo<PhotoListQuery>(
    () => ({
      folders: selectedFolders,
      persons: selectedPersons,
      faceStatuses,
      mediaType,
      selection: geoSelection,
      search: photoSearch,
      sortBy: groupingMode,
      sortDirection,
    }),
    [
      faceStatuses,
      geoSelection,
      groupingMode,
      mediaType,
      photoSearch,
      selectedFolders,
      selectedPersons,
      sortDirection,
    ],
  );
  // Keep the key format used by remembered workspace positions.
  const filterQueryKey = useMemo(() => {
    const { selection, search, folders, persons, faceStatuses, sortBy, sortDirection } = photoQuery;
    return JSON.stringify({
      folders,
      persons,
      faceStatuses,
      geoSelection: selection,
      photoSearch: search,
      sortBy,
      sortDirection,
      mediaType: photoQuery.mediaType,
    });
  }, [photoQuery]);
  // After a jump on the timeline the list starts at `baseOffset`: images[0] is photo #baseOffset of the query.
  // The jump only applies to the filters it was made for.
  const baseOffset = jump && jump.queryKey === filterQueryKey ? jump.offset : 0;
  const requestedQueryKey = baseOffset ? `${filterQueryKey}#${baseOffset}` : filterQueryKey;
  const searchResultsPending = displayedPhotoSearch !== photoSearchDraft.trim();
  const staleResults = searchResultsPending || displayedQueryKey !== requestedQueryKey;
  const {
    progress: selectAllProgress,
    cancel: cancelSelectAll,
    selectAll,
  } = useSelectAllPhotos(
    photoQuery,
    requestedQueryKey,
    active && photoSelectionActive && !staleResults,
  );
  const latestQueryRef = useRef(0);
  const queryRequestRef = useRef<AbortController | null>(null);
  const loadMoreRequestRef = useRef(0);
  const loadingPageRef = useRef<number>();
  const isFetchingFirstPageRef = useRef(true);
  const isMountedRef = useRef(true);
  const loadedCountRef = useRef(PAGE_SIZE);
  const prefetchedPageRef = useRef<ImagePage | null>(null);
  const prefetchedOffsetRef = useRef<number | null>(null);
  const prefetchPromiseRef = useRef<Promise<void> | null>(null);
  const prefetchRequestOffset = useRef<number>();
  const refreshImagesRequestRef = useRef<AbortController | null>(null);
  const requestedGeometryRef = useRef(new WeakSet<FaceImage>());
  const geometryQueueRef = useRef(new Map<number, FaceImage>());
  const geometryRequestsRef = useRef(new Map<number, AbortController>());
  const resolvedGeometryRef = useRef(new Map<number, ResolvedImageGeometry>());
  const queryKeyRef = useRef("");
  const pageHeaderRef = useRef<HTMLElement | null>(null);
  const refreshAnchorRef = useRef<{
    scroller: HTMLElement;
    imageId: string;
    offset: number;
    requestId: number;
  }>();
  const pendingResume = useRef<PhotoWorkspacePosition>();
  const loadedResume = useRef<{ position: PhotoWorkspacePosition; requestId: number }>();
  const liveRefreshTimerRef = useRef<number | null>(null);
  const hasActivatedLiveRefreshRef = useRef(false);
  const liveRevision = useRef(0);
  const appliedLiveRevision = useRef(0);
  const pendingPhotoRefresh = useRef<PhotoRefresh>();
  const reclusterChangedPhotos = useRef(false);
  const reclusterStatus = useRef<ReclusterStatus>();
  const photoConnection = useRef<"connecting" | "open" | "closed">();
  const photoConnectionOpened = useRef(false);
  const handledRetry = useRef(0);
  // Only a favorites-filtered list changes with a heart; other lists keep their
  // loaded pages and show the live state through the favorites store.
  useFavoritesRefresh(favoritesOnly, () => {
    cancelSelectAll();
    setRetryRefresh((value) => value + 1);
  });

  useLayoutEffect(() => {
    selectedAlbumImagesRef.current = selectedAlbumImages;
  }, [selectedAlbumImages]);

  useLayoutEffect(() => {
    selectionAnchor.current = null;
  }, [requestedQueryKey]);

  // Ending the selection removes the toolbar above the grid. Keep the photos where they were.
  useLayoutEffect(() => {
    if (photoSelectionActive) return;
    selectionReturnFocus.current?.focus({ preventScroll: true });
    selectionReturnFocus.current = undefined;
    const anchor = selectionViewAnchor.current;
    if (!anchor) return;
    selectionViewAnchor.current = undefined;
    const card = anchor.scroller.querySelector<HTMLElement>(`[data-image-id="${anchor.imageId}"]`);
    if (!card) return;
    const offset =
      (card.getBoundingClientRect().top - anchor.scroller.getBoundingClientRect().top) /
      workspaceLayoutScale();
    anchor.scroller.scrollTop += offset - anchor.offset;
  }, [photoSelectionActive]);

  useLayoutEffect(() => {
    const toolbar = albumSelectionToolbar.current;
    const viewport = toolbar?.closest<HTMLElement>(".page-content");
    if (!active || !photoSelectionActive || !toolbar || !viewport) return;

    if (enterSelectionFromToolbar.current) {
      enterSelectionFromToolbar.current = false;
      toolbar.focus({ preventScroll: true });
    }

    const measure = () =>
      viewport.style.setProperty("--photo-selection-height", `${toolbar.offsetHeight}px`);
    measure();
    const observer =
      typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(measure);
    observer?.observe(toolbar);
    return () => {
      observer?.disconnect();
      viewport.style.removeProperty("--photo-selection-height");
    };
  }, [active, photoSelectionActive]);

  const removeMissingAlbumPhotos = useCallback((missing: ReadonlySet<number>) => {
    if (!missing.size) return;
    setSelectedAlbumImages((current) => {
      if (!current || ![...missing].some((id) => current.has(id))) return current;
      return new Set([...current].filter((id) => !missing.has(id)));
    });
    setAlbumPickerIds((current) => {
      if (!current?.some((id) => missing.has(id))) return current;
      const remaining = current.filter((id) => !missing.has(id));
      return remaining.length ? remaining : null;
    });
  }, []);

  const { checkpoint } = useWorkspaceNavigation<PhotoWorkspace>("people", {
    captureScrollTop: () =>
      pendingResume.current?.queryKey === requestedQueryKey
        ? pendingResume.current.scrollTop
        : undefined,
    capture: () => {
      const resume =
        pendingResume.current?.queryKey === requestedQueryKey ? pendingResume.current : undefined;
      return {
        folders: selectedFolders,
        persons: selectedPersons,
        statuses: faceStatuses,
        photoSearch: photoSearchDraft,
        mediaType,
        sortBy: groupingMode,
        sortDirection,
        queryKey: requestedQueryKey,
        loadedCount: resume?.loadedCount ?? images.length,
        jump: baseOffset ? jump : undefined,
        scrollTop:
          resume?.scrollTop ?? pageHeaderRef.current?.closest(".page-content")?.scrollTop ?? 0,
        selection:
          resume?.selection ??
          (selectedAlbumImages && displayedQueryKey === requestedQueryKey
            ? [...selectedAlbumImages]
            : undefined),
      };
    },
    restore: (snapshot) => {
      cancelSelectAll();
      pendingResume.current = snapshot;
      loadedResume.current = undefined;
      setSelectedFolders(snapshot?.folders ?? []);
      // Without a remembered view the address decides, e.g. a profile link that preselects a person.
      const requested = snapshot ? undefined : requestedPersonFromAddress();
      setSelectedPersons(snapshot?.persons ?? (requested ? [requested] : []));
      setJump(snapshot?.jump);
      setFaceStatuses(snapshot?.statuses ?? []);
      setPhotoSearchDraft(snapshot?.photoSearch ?? "");
      setPhotoSearch(snapshot?.photoSearch?.trim() ?? "");
      setMediaType(snapshot?.mediaType);
      setGroupingMode(snapshot?.sortBy ?? "date");
      setSortDirection(snapshot?.sortDirection ?? "desc");
      setSelectedAlbumImages(null);
      setComparison(undefined);
      setAlbumPickerIds(null);
      setShowAlbumLibrary(false);
      setShowVisualSearch(false);
      setShowSemanticSearch(false);
      setSearchModesOpen(false);
      setShowFolderFilter(false);
      setShowImport(false);
      setIsLoading(true);
      setQueryRevision((value) => value + 1);
    },
  });

  useEffect(() => {
    const nextSearch = photoSearchDraft.trim();
    if (nextSearch === photoSearch) return;
    const timer = window.setTimeout(() => setPhotoSearch(nextSearch), PHOTO_SEARCH_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [photoSearch, photoSearchDraft]);

  useLayoutEffect(() => {
    const anchor = refreshAnchorRef.current;
    refreshAnchorRef.current = undefined;
    if (!active || !anchor || latestQueryRef.current !== anchor.requestId) return;
    const card = anchor.scroller.querySelector<HTMLElement>(`[data-image-id="${anchor.imageId}"]`);
    if (!card) return;
    const offset =
      (card.getBoundingClientRect().top - anchor.scroller.getBoundingClientRect().top) /
      workspaceLayoutScale();
    anchor.scroller.scrollTop += offset - anchor.offset;
  }, [active, images]);

  // Apply history scroll in the same render that makes the refreshed grid
  // interactive, so it cannot overwrite the next scroll or history entry.
  useLayoutEffect(() => {
    if (isLoading) return;
    const resume = loadedResume.current;
    loadedResume.current = undefined;
    if (
      !resume ||
      resume.position !== pendingResume.current ||
      resume.requestId !== latestQueryRef.current
    )
      return;
    pageHeaderRef.current?.closest(".page-content")?.scrollTo({ top: resume.position.scrollTop });
    pendingResume.current = undefined;
  }, [images, isLoading]);

  const clearGeometryRequests = useCallback(() => {
    geometryRequestsRef.current.forEach((request) => request.abort());
    geometryRequestsRef.current.clear();
    geometryQueueRef.current.clear();
    resolvedGeometryRef.current.clear();
    requestedGeometryRef.current = new WeakSet();
  }, []);

  const resolveImageGeometry = useCallback(async (image: FaceImage, signal: AbortSignal) => {
    for (let attempt = 0; attempt < 2 && !signal.aborted; attempt += 1) {
      try {
        const detail = await fetchImageDetail(image.id, signal, { resolveGeometry: true });
        const geometry = { source: image, detail };
        if (signal.aborted || applyImageGeometry(image, geometry) === image) return;
        if (image.content_hash) resolvedGeometryRef.current.set(image.id, geometry);
        setImages((current) =>
          signal.aborted
            ? current
            : current.map((item) =>
                item === image || (image.content_hash && item.id === image.id)
                  ? applyImageGeometry(item, geometry)
                  : item,
              ),
        );
        return;
      } catch {
        // A preview can succeed while the geometry request is temporarily busy.
        if (attempt === 0 && !signal.aborted) {
          await new Promise<void>((resolve) => window.setTimeout(resolve, 400));
        }
      }
    }
  }, []);

  const drainGeometryQueue = useCallback(
    function drain() {
      for (const image of geometryQueueRef.current.values()) {
        if (geometryRequestsRef.current.size >= MAX_GEOMETRY_REQUESTS) return;
        if (geometryRequestsRef.current.has(image.id)) continue;
        geometryQueueRef.current.delete(image.id);
        if (applyImageGeometry(image, resolvedGeometryRef.current.get(image.id)) !== image)
          continue;
        const request = new AbortController();
        geometryRequestsRef.current.set(image.id, request);
        void resolveImageGeometry(image, request.signal).finally(() => {
          if (geometryRequestsRef.current.get(image.id) === request)
            geometryRequestsRef.current.delete(image.id);
          drain();
        });
      }
    },
    [resolveImageGeometry],
  );

  const requestImageGeometry = useCallback(
    (image: FaceImage) => {
      if (isFetchingFirstPageRef.current || requestedGeometryRef.current.has(image)) return;
      requestedGeometryRef.current.add(image);
      geometryQueueRef.current.set(image.id, image);
      drainGeometryQueue();
    },
    [drainGeometryQueue],
  );

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      latestQueryRef.current += 1;
      loadMoreRequestRef.current += 1;
      clearGeometryRequests();
    };
  }, [clearGeometryRequests]);

  useEffect(() => {
    loadedCountRef.current = Math.max(PAGE_SIZE, images.length || PAGE_SIZE);
  }, [images.length]);

  const scheduleNextPagePrefetch = async (
    requestId: number,
    offset: number,
    expectedQueryKey: string,
  ) => {
    if (prefetchPromiseRef.current || prefetchedOffsetRef.current === offset) return;
    const signal = queryRequestRef.current?.signal;

    const prefetchPromise: Promise<void> = (async () => {
      const page = await fetchImages({
        ...photoQuery,
        limit: PAGE_SIZE,
        offset,
        signal,
        prefetch: true,
      });
      if (
        signal?.aborted ||
        !isMountedRef.current ||
        prefetchPromiseRef.current !== prefetchPromise ||
        latestQueryRef.current !== requestId ||
        queryKeyRef.current !== expectedQueryKey ||
        page.offset !== offset
      ) {
        return;
      }

      prefetchedPageRef.current = page;
      prefetchedOffsetRef.current = offset;
    })();

    prefetchPromiseRef.current = prefetchPromise;
    prefetchRequestOffset.current = offset;
    try {
      await prefetchPromise;
    } catch {
      // Load more can make a normal request when the speculative fetch fails.
    } finally {
      if (prefetchPromiseRef.current === prefetchPromise) {
        prefetchPromiseRef.current = null;
        prefetchRequestOffset.current = undefined;
      }
    }
  };

  useEffect(() => {
    let isMounted = true;
    const request = new AbortController();
    queryRequestRef.current = request;
    const requestId = latestQueryRef.current + 1;
    const queryKey = requestedQueryKey;
    const queryChanged = queryKeyRef.current !== queryKey;
    newPhotosRef.current = 0;
    showNewPhotos.current = false;
    setNewPhotos(0);
    latestQueryRef.current = requestId;
    clearGeometryRequests();
    queryKeyRef.current = queryKey;
    prefetchedPageRef.current = null;
    prefetchedOffsetRef.current = null;
    prefetchPromiseRef.current = null;
    prefetchRequestOffset.current = undefined;
    loadMoreRequestRef.current += 1;
    loadingPageRef.current = undefined;
    isFetchingFirstPageRef.current = true;
    const resume = pendingResume.current?.queryKey === queryKey ? pendingResume.current : undefined;
    pendingResume.current = resume;
    if (queryChanged && !resume) {
      pageHeaderRef.current?.closest(".page-content")?.scrollTo({ top: 0 });
    }
    setIsLoading(true);
    setIsLoadingMore(false);
    setLoadError(false);
    setLoadMoreError(false);
    setRefreshError(false);

    const loadImages = async () => {
      try {
        const targetCount = Math.max(PAGE_SIZE, resume?.loadedCount ?? 0);
        const items: FaceImage[] = [];
        let page: ImagePage;
        do {
          page = await fetchImages({
            ...photoQuery,
            limit: Math.min(REFRESH_PAGE_SIZE, targetCount - items.length),
            offset: baseOffset + items.length,
            signal: request.signal,
          });
          if (!isMounted || latestQueryRef.current !== requestId) return;
          items.push(...page.items);
        } while (items.length < targetCount && page.items.length > 0 && page.has_more);

        if (baseOffset > 0 && items.length === 0) {
          // The library changed since the timeline was read: nothing starts there any more.
          setJump(undefined);
          return;
        }

        const restoredSelection = resume?.selection;
        let missing: ReadonlySet<number> | undefined;
        if (restoredSelection?.length) {
          missing = await findMissingSelectedPhotos(
            restoredSelection,
            new Set(items.map((image) => image.id)),
            request.signal,
          );
          if (request.signal.aborted || !isMounted || latestQueryRef.current !== requestId) return;
        }
        setImages(items);
        setDisplayedPhotoSearch(photoSearch);
        setDisplayedQueryKey(queryKey);
        setAvailablePersons(page.available_persons);
        totalImagesRef.current = page.total;
        setTotalImages(page.total);
        setHasMore(page.has_more);
        setLoadError(false);
        loadedCountRef.current = Math.max(PAGE_SIZE, items.length);
        if (resume && pendingResume.current === resume) {
          loadedResume.current = { position: resume, requestId };
          if (restoredSelection) {
            setSelectedAlbumImages(new Set(restoredSelection.filter((id) => !missing?.has(id))));
          }
        }
        if (page.has_more) {
          void scheduleNextPagePrefetch(requestId, baseOffset + loadedCountRef.current, queryKey);
        }
      } catch (error) {
        if (request.signal.aborted || !isMounted || latestQueryRef.current !== requestId) return;
        console.error("Bilder konnten nicht geladen werden:", error);
        setLoadError(true);
      } finally {
        if (isMounted && latestQueryRef.current === requestId) {
          isFetchingFirstPageRef.current = false;
          setIsLoading(false);
        }
      }
    };

    void loadImages();

    return () => {
      isMounted = false;
      request.abort();
      if (queryRequestRef.current === request) queryRequestRef.current = null;
    };
  }, [baseOffset, clearGeometryRequests, photoQuery, queryRevision, retryLoad]);

  useEffect(() => {
    cancelSelectAll();
    setSelectedAlbumImages(null);
  }, [cancelSelectAll, faceStatuses, geoSelection, photoSearch, selectedFolders, selectedPersons]);

  useEffect(() => {
    const closeGalleryAfterRestore = (update: { reason?: string }) => {
      if (update?.reason !== "database_import") return;
      cancelSelectAll();
      latestQueryRef.current += 1;
      loadMoreRequestRef.current += 1;
      loadingPageRef.current = undefined;
      isFetchingFirstPageRef.current = true;
      loadedCountRef.current = PAGE_SIZE;
      prefetchedPageRef.current = null;
      prefetchedOffsetRef.current = null;
      prefetchPromiseRef.current = null;
      prefetchRequestOffset.current = undefined;
      clearGeometryRequests();
      pendingResume.current = undefined;
      loadedResume.current = undefined;
      queryRequestRef.current?.abort();
      refreshImagesRequestRef.current?.abort();
      setImages([]);
      setDisplayedQueryKey("");
      setShowAlbumLibrary(false);
      setAlbumPickerIds(null);
      setSelectedAlbumImages(null);
      setAlbumStatus(undefined);
      setAvailablePersons([]);
      totalImagesRef.current = 0;
      setTotalImages(0);
      setLibraryTotal(null);
      setHasMore(false);
      setIsLoading(true);
      setIsLoadingMore(false);
      setQueryRevision((value) => value + 1);
      setLibraryGridRevision((value) => value + 1);
    };
    // A list that starts at a timeline jump must not shift under the user when photos arrive.
    const keepPhotoView = () =>
      galleryOpen.current ||
      selectedAlbumImagesRef.current !== null ||
      baseOffset > 0 ||
      (pageHeaderRef.current?.closest(".page-content")?.scrollTop ?? 0) >= 80;
    const queueRefreshKind = (kind: PhotoRefresh) => {
      const current = pendingPhotoRefresh.current;
      if (!current || REFRESH_PRIORITY[kind] >= REFRESH_PRIORITY[current])
        pendingPhotoRefresh.current = kind;
    };
    const markDirty = (kind: PhotoRefresh) => {
      queueRefreshKind(kind);
      liveRevision.current += 1;
    };
    const storeLiveChange = (update: PhotoLibraryUpdate) => {
      closeGalleryAfterRestore(update);
      if (update?.reason === "image_deleted") cancelSelectAll();
      if (update?.reason === "library_identity") return false;
      if (update?.reason === "database_import") {
        reclusterChangedPhotos.current = false;
        reclusterStatus.current = undefined;
        pendingPhotoRefresh.current = undefined;
      }
      if (update?.reason === "background_progress" && update.source === "recluster") {
        // Individual group commits may change many photo memberships. Let the
        // review view follow checkpoints; refresh the photo grid after the pass.
        if (reclusterStopped(reclusterStatus.current)) {
          markDirty("full");
          return true;
        }
        reclusterChangedPhotos.current = true;
        return false;
      }
      if (
        update?.reason === "background_progress" &&
        !update.source &&
        loadedCountRef.current > REFRESH_PAGE_SIZE &&
        !keepPhotoView()
      )
        return false;
      if (update?.reason === "autocluster") reclusterChangedPhotos.current = false;
      if (update?.reason === "background_progress" && update.source === "import") {
        markDirty("import-progress");
      } else if (
        update?.reason === "import_completed" ||
        update?.reason === "background_progress"
      ) {
        markDirty("import-completed");
      } else {
        markDirty("full");
      }
      return true;
    };
    const subscribeRefresh = (refresh: (delay: number, replace: boolean) => void) => {
      const unsubscribeClusters = subscribeToTopic<PhotoLibraryUpdate>("clusters", (update) => {
        if (!storeLiveChange(update)) return;
        const checkpoint = update?.reason === "background_progress";
        refresh(checkpoint ? LIVE_REFRESH_BATCH_MS : FINAL_REFRESH_DELAY_MS, !checkpoint);
      });
      const unsubscribeTasks = subscribeToTopic<AutoClusterTaskState>("autocluster", ({ task }) => {
        reclusterStatus.current = task?.status;
        if (!reclusterChangedPhotos.current || !reclusterStopped(task?.status)) return;
        reclusterChangedPhotos.current = false;
        markDirty("full");
        refresh(FINAL_REFRESH_DELAY_MS, true);
      });
      const unsubscribeConnection = subscribeToConnectionStatus((status) => {
        const previous = photoConnection.current;
        photoConnection.current = status;
        if (status !== "open") return;
        if (photoConnectionOpened.current && previous !== "open") {
          markDirty("full");
          refresh(FINAL_REFRESH_DELAY_MS, true);
        }
        photoConnectionOpened.current = true;
      });
      return () => {
        unsubscribeClusters();
        unsubscribeTasks();
        unsubscribeConnection();
      };
    };
    if (!active) return subscribeRefresh(() => {});
    let isMounted = true;
    const libraryTotalRequest = new AbortController();
    let refreshInFlight = false;
    let refreshPending = false;
    let userBusyUntil = 0;
    const captureViewportAnchor = (fresh: ReadonlyMap<number, FaceImage>, requestId: number) => {
      const scroller = pageHeaderRef.current?.closest(".page-content");
      if (!(scroller instanceof HTMLElement) || scroller.scrollTop < 80) {
        return null;
      }
      const viewport = scroller.getBoundingClientRect();
      const scale = workspaceLayoutScale();
      for (const card of scroller.querySelectorAll<HTMLElement>("[data-image-id]")) {
        const imageId = card.dataset.imageId ?? "";
        if (!fresh.has(Number(imageId))) continue;
        const { top, bottom } = card.getBoundingClientRect();
        if (bottom > viewport.top && top < viewport.bottom) {
          return { scroller, imageId, offset: (top - viewport.top) / scale, requestId };
        }
      }
      return null;
    };

    const refreshVisibleImages = async (preserveViewport: boolean, kind: PhotoRefresh) => {
      const requestId = latestQueryRef.current;
      const request = new AbortController();
      refreshImagesRequestRef.current = request;
      const count = loadedCountRef.current;
      try {
        const deepImport = kind === "import-progress" && count > REFRESH_PAGE_SIZE;
        if (
          kind !== "full" &&
          !showNewPhotos.current &&
          (deepImport || keepPhotoView() || newPhotosRef.current > 0)
        ) {
          const preview = await fetchImages({
            ...photoQuery,
            limit: 1,
            signal: request.signal,
          });
          if (request.signal.aborted || !isMounted || latestQueryRef.current !== requestId)
            return false;
          const added = Math.max(0, preview.total - totalImagesRef.current);
          newPhotosRef.current = added;
          setNewPhotos(added);
          if (added > 0 || kind === "import-progress") return true;
        }

        const freshById = new Map<number, FaceImage>();
        let offset = 0;
        let page: ImagePage;
        do {
          page = await fetchImages({
            ...photoQuery,
            limit: Math.min(REFRESH_PAGE_SIZE, count - offset),
            offset: baseOffset + offset,
            signal: request.signal,
          });
          if (request.signal.aborted || !isMounted || latestQueryRef.current !== requestId)
            return false;
          page.items.forEach((image) => freshById.set(image.id, image));
          offset += page.items.length;
        } while (offset < count && page.items.length > 0 && page.has_more);

        freshById.forEach((image, id) => {
          freshById.set(id, applyImageGeometry(image, resolvedGeometryRef.current.get(id)));
        });
        const selected = selectedAlbumImagesRef.current;
        if (selected?.size) {
          const missing = await findMissingSelectedPhotos(selected, freshById, request.signal);
          if (request.signal.aborted || !isMounted || latestQueryRef.current !== requestId)
            return false;
          removeMissingAlbumPhotos(missing);
        }
        const fresh = Array.from(freshById.values());
        const anchor = preserveViewport ? captureViewportAnchor(freshById, requestId) : null;
        refreshAnchorRef.current = anchor ?? undefined;
        // Keep existing cards at their current array index while the user is
        // below the top. New imports are appended to this live snapshot instead
        // of redistributing the masonry columns underneath the user's pointer.
        setImages((current) => {
          if (request.signal.aborted || !isMounted || latestQueryRef.current !== requestId)
            return current;
          if (!anchor) return fresh;
          const stable = current
            .map((image) => freshById.get(image.id))
            .filter((image): image is FaceImage => image !== undefined);
          const knownIds = new Set(stable.map((image) => image.id));
          return [...stable, ...fresh.filter((image) => !knownIds.has(image.id))];
        });
        setAvailablePersons(page.available_persons);
        totalImagesRef.current = page.total;
        setTotalImages(page.total);
        newPhotosRef.current = 0;
        showNewPhotos.current = false;
        setNewPhotos(0);
        setDisplayedQueryKey(requestedQueryKey);
        setDisplayedPhotoSearch(photoSearch);
        setHasMore(page.has_more);
        setLoadError(false);
        prefetchedPageRef.current = null;
        prefetchedOffsetRef.current = null;
        prefetchPromiseRef.current = null;
        prefetchRequestOffset.current = undefined;
        loadedCountRef.current = Math.max(PAGE_SIZE, fresh.length);
        if (page.has_more) {
          void scheduleNextPagePrefetch(
            requestId,
            baseOffset + loadedCountRef.current,
            queryKeyRef.current,
          );
        }
        return true;
      } catch (error) {
        if (!request.signal.aborted && isMounted && latestQueryRef.current === requestId) {
          console.error("Live-Aktualisierung der Bilder fehlgeschlagen:", error);
        }
        return false;
      } finally {
        if (refreshImagesRequestRef.current === request) refreshImagesRequestRef.current = null;
      }
    };

    const refreshLibraryTotal = async () => {
      const requestId = latestQueryRef.current;
      try {
        const page = await fetchImages({ limit: 1, offset: 0, signal: libraryTotalRequest.signal });
        if (isMounted && latestQueryRef.current === requestId) setLibraryTotal(page.total);
        return true;
      } catch (error) {
        if (isMounted && !libraryTotalRequest.signal.aborted)
          console.error("Bibliotheksgröße konnte nicht geladen werden:", error);
        return false;
      }
    };

    const runRefresh = async (preserveViewport = true) => {
      if (document.visibilityState !== "visible") return;
      if (isLoadingMore || isFetchingFirstPageRef.current) {
        scheduleRefresh(preserveViewport, USER_IDLE_DELAY_MS);
        return;
      }
      const idleIn = userBusyUntil - performance.now();
      if (idleIn > 0) {
        scheduleRefresh(preserveViewport, idleIn + 50);
        return;
      }
      if (refreshInFlight) {
        refreshPending = true;
        return;
      }
      refreshInFlight = true;
      const requestId = latestQueryRef.current;
      const revision = liveRevision.current;
      const kind = pendingPhotoRefresh.current ?? "full";
      pendingPhotoRefresh.current = undefined;
      const preserveDuringImport =
        kind === "import-progress" &&
        !showNewPhotos.current &&
        (loadedCountRef.current > REFRESH_PAGE_SIZE || keepPhotoView() || newPhotosRef.current > 0);
      try {
        const [imagesUpdated, totalUpdated] = await Promise.all([
          refreshVisibleImages(preserveViewport, kind),
          preserveDuringImport ? Promise.resolve(true) : refreshLibraryTotal(),
        ]);
        if (isMounted && latestQueryRef.current === requestId) {
          if (imagesUpdated && totalUpdated) {
            appliedLiveRevision.current = revision;
          } else {
            queueRefreshKind(kind);
          }
          setRefreshError(!imagesUpdated || !totalUpdated);
        }
      } finally {
        refreshInFlight = false;
        if (isMounted && refreshPending) {
          refreshPending = false;
          scheduleRefresh(true, LIVE_REFRESH_BATCH_MS);
        }
      }
    };

    const scheduleRefresh = (
      preserveViewport = true,
      delay = LIVE_REFRESH_BATCH_MS,
      replacePending = false,
    ) => {
      if (liveRefreshTimerRef.current !== null) {
        if (!replacePending) return;
        window.clearTimeout(liveRefreshTimerRef.current);
      }
      // Coalesce rapid import/reclustering checkpoints. Existing cards stay
      // visually anchored while new results are folded into the live list.
      liveRefreshTimerRef.current = window.setTimeout(() => {
        liveRefreshTimerRef.current = null;
        void runRefresh(preserveViewport);
      }, delay);
    };

    const refreshIfChanged = () => {
      if (
        document.visibilityState === "visible" &&
        liveRevision.current !== appliedLiveRevision.current
      ) {
        scheduleRefresh(true, FINAL_REFRESH_DELAY_MS, true);
      }
    };
    const noteUserActivity = () => {
      userBusyUntil = performance.now() + USER_IDLE_DELAY_MS;
    };

    document.addEventListener("visibilitychange", refreshIfChanged);
    document.addEventListener("scroll", noteUserActivity, true);
    document.addEventListener("pointerdown", noteUserActivity, true);
    window.addEventListener("focus", refreshIfChanged);
    const unsubscribeRefresh = subscribeRefresh((delay, replace) =>
      scheduleRefresh(true, delay, replace),
    );

    if (retryRefresh !== handledRetry.current) {
      handledRetry.current = retryRefresh;
      scheduleRefresh(true, FINAL_REFRESH_DELAY_MS, true);
    } else if (hasActivatedLiveRefreshRef.current) {
      refreshIfChanged();
    } else {
      hasActivatedLiveRefreshRef.current = true;
      void refreshLibraryTotal().then((updated) => {
        if (isMounted && !updated) setRefreshError(true);
      });
    }

    return () => {
      isMounted = false;
      libraryTotalRequest.abort();
      refreshImagesRequestRef.current?.abort();
      refreshImagesRequestRef.current = null;
      if (liveRefreshTimerRef.current !== null) {
        window.clearTimeout(liveRefreshTimerRef.current);
        liveRefreshTimerRef.current = null;
      }
      unsubscribeRefresh();
      document.removeEventListener("visibilitychange", refreshIfChanged);
      document.removeEventListener("scroll", noteUserActivity, true);
      document.removeEventListener("pointerdown", noteUserActivity, true);
      window.removeEventListener("focus", refreshIfChanged);
    };
  }, [
    active,
    baseOffset,
    cancelSelectAll,
    clearGeometryRequests,
    isLoadingMore,
    photoQuery,
    queryRevision,
    removeMissingAlbumPhotos,
    requestedQueryKey,
    retryRefresh,
  ]);

  const loadMoreImages = async () => {
    if (
      !isMountedRef.current ||
      staleResults ||
      isLoading ||
      loadingPageRef.current !== undefined ||
      isFetchingFirstPageRef.current ||
      refreshImagesRequestRef.current ||
      loadError ||
      !hasMore
    )
      return;
    const loadMoreRequest = ++loadMoreRequestRef.current;
    const requestId = latestQueryRef.current;
    const signal = queryRequestRef.current?.signal;
    const offset = baseOffset + loadedCountRef.current;
    const takePrefetchedPage = () => {
      if (prefetchedOffsetRef.current !== offset) return null;
      const page = prefetchedPageRef.current;
      prefetchedPageRef.current = null;
      prefetchedOffsetRef.current = null;
      return page;
    };

    const appendPage = (page: ImagePage) => {
      const pageItems = page.items.map((image) =>
        applyImageGeometry(image, resolvedGeometryRef.current.get(image.id)),
      );
      setImages((current) => {
        const merged = new Map(current.map((image) => [image.id, image]));
        pageItems.forEach((image) => merged.set(image.id, image));
        const next = Array.from(merged.values());
        loadedCountRef.current = next.length;
        return next;
      });
      setAvailablePersons(page.available_persons);
      setTotalImages(page.total);
      setHasMore(page.has_more);
      setLoadMoreError(false);
      if (page.has_more) {
        void scheduleNextPagePrefetch(requestId, offset + page.items.length, queryKeyRef.current);
      }
    };

    const cachedPage = takePrefetchedPage();
    if (cachedPage) {
      appendPage(cachedPage);
      return;
    }

    loadingPageRef.current = loadMoreRequest;
    setIsLoadingMore(true);
    setLoadMoreError(false);
    try {
      if (prefetchRequestOffset.current === offset)
        await prefetchPromiseRef.current?.catch(() => undefined);
      if (signal?.aborted || latestQueryRef.current !== requestId) return;
      const page =
        takePrefetchedPage() ??
        (await fetchImages({
          ...photoQuery,
          limit: PAGE_SIZE,
          offset,
          signal,
        }));
      if (
        signal?.aborted ||
        !isMountedRef.current ||
        latestQueryRef.current !== requestId ||
        loadMoreRequestRef.current !== loadMoreRequest
      )
        return;
      appendPage(page);
    } catch (error) {
      if (
        signal?.aborted ||
        !isMountedRef.current ||
        latestQueryRef.current !== requestId ||
        loadMoreRequestRef.current !== loadMoreRequest
      )
        return;
      console.error("Weitere Bilder konnten nicht geladen werden:", error);
      setLoadMoreError(true);
    } finally {
      if (loadingPageRef.current === loadMoreRequest) loadingPageRef.current = undefined;
      if (isMountedRef.current && loadMoreRequestRef.current === loadMoreRequest)
        setIsLoadingMore(false);
    }
  };

  const hasActiveFilters =
    Boolean(geoSelection || photoSearchDraft.trim() || mediaType) ||
    selectedPersons.length > 0 ||
    selectedFolders.length > 0 ||
    faceStatuses.length > 0;
  const otherFiltersActive =
    Boolean(photoSearchDraft.trim() || mediaType) ||
    selectedPersons.length > 0 ||
    selectedFolders.length > 0 ||
    faceStatuses.length > 0 ||
    Boolean(
      geoSelection &&
      Object.entries(geoSelection).some(
        ([key, value]) => key !== "favorites_only" && value !== undefined,
      ),
    );
  // An album without further filters that shows no photo has no photos yet.
  const emptyAlbumView =
    Boolean(albumId) &&
    !favoritesOnly &&
    !photoSearchDraft.trim() &&
    !mediaType &&
    selectedPersons.length === 0 &&
    selectedFolders.length === 0 &&
    faceStatuses.length === 0 &&
    !(
      geoSelection &&
      Object.entries(geoSelection).some(([key, value]) => key !== "album_id" && value !== undefined)
    ) &&
    !isLoading &&
    !loadError &&
    !staleResults &&
    images.length === 0;
  // Only the unfiltered total can decide whether setup is still required.
  // The current result may legitimately be empty for a status/person/folder.
  const knownLibraryTotal =
    libraryTotal ?? (!hasActiveFilters && !staleResults ? totalImages : null);
  const libraryIsEmpty =
    !isLoading && !loadError && !albumId && totalImages === 0 && knownLibraryTotal === 0;

  useEffect(() => {
    if (active) onLibraryEmptyChange?.(libraryIsEmpty);
  }, [active, libraryIsEmpty, onLibraryEmptyChange]);

  useEffect(() => {
    if (!active || !libraryIsEmpty) return;
    let live = true;
    let receivedEvent = false;
    const applyQueue = (queue: ImportQueueState) => {
      setImportPending(
        queue.jobs.some((job) =>
          ["queued", "waiting_for_source", "running", "paused", "cancelling"].includes(job.status),
        ),
      );
    };
    const unsubscribe = subscribeToTopic<ImportQueueState>("imports", (queue) => {
      receivedEvent = true;
      applyQueue(queue);
    });
    void fetchImportQueue()
      .then((queue) => {
        if (live && !receivedEvent) applyQueue(queue);
      })
      .catch(() => {
        // The activity panel exposes connection and import errors.
      });
    return () => {
      live = false;
      unsubscribe();
    };
  }, [active, libraryIsEmpty]);

  const imageGridSizeIndex = Math.max(
    0,
    IMAGE_GRID_SIZE_OPTIONS.findIndex((option) => option.value === imageGridSize),
  );

  const openPhotoSearchMode = (mode: "visual" | "semantic") => {
    searchModesButton.current?.focus({ preventScroll: true });
    setSearchModesOpen(false);
    if (mode === "visual") setShowVisualSearch(true);
    else setShowSemanticSearch(true);
  };

  const pageHeader = (
    <header ref={pageHeaderRef} className="people-page-heading people-page-heading--with-actions">
      <h1>Bilder</h1>
      <button
        type="button"
        className="secondary-button"
        data-help-anchor="folders"
        onClick={onManageFolders}
      >
        <Icon name="folder" />
        Ordner verwalten
      </button>
    </header>
  );
  const importDialog = showImport && (
    <FolderPickerModal
      onClose={(started) => {
        if (started.length) setImportPending(true);
        setShowImport(false);
      }}
    />
  );
  const resetFilters = () => {
    pendingResume.current = undefined;
    setAlbumStatus(undefined);
    setPhotoSearchDraft("");
    setPhotoSearch("");
    setMediaType(undefined);
    setSelectedPersons([]);
    setSelectedFolders([]);
    setFaceStatuses([]);
    if (geoSelection) onChangeGeoSelection();
    else dropRequestedPerson([]);
  };
  const setAlbumFilter = (album?: PhotoAlbum, record = false) => {
    if (record && album?.id !== albumId) checkpoint();
    setShowAlbumLibrary(false);
    onChangeGeoSelection({ ...geoSelection, album_id: album?.id });
  };
  const openAlbumLibrary = () => {
    setAlbumStatus(undefined);
    setShowAlbumLibrary(true);
  };
  const startDate = geoSelection?.from_date;
  const endDate = geoSelection?.to_date;
  const displayDate = (value: string) =>
    new Date(`${value}T12:00:00`).toLocaleDateString("de-DE", { dateStyle: "medium" });
  let dateRange = "";
  if (startDate && endDate) {
    dateRange =
      startDate === endDate
        ? displayDate(startDate)
        : `${displayDate(startDate)} – ${displayDate(endDate)}`;
  } else if (startDate) {
    dateRange = `Ab ${displayDate(startDate)}`;
  } else if (endDate) {
    dateRange = `Bis ${displayDate(endDate)}`;
  }
  const searchPersonNames = selectedPersons.length ? selectedPersons : undefined;
  const searchScopeLabel = [
    albumId && (activeAlbum ? `Album „${activeAlbum.name}“` : "Aktuelles Album"),
    searchPersonNames?.join(", "),
    dateRange && `Aufnahmezeitraum: ${dateRange}`,
    favoritesOnly && "Nur Favoriten",
  ]
    .filter(Boolean)
    .join(" · ");
  const photoScopeFilterCount = [
    albumId,
    geoSelection?.bounds,
    geoSelection?.import_job_id,
    geoSelection?.image_ids,
    dateRange,
    favoritesOnly,
    mediaType,
  ].filter(Boolean).length;
  const selectionScope = [
    albumId && (activeAlbum?.name ? `Album „${activeAlbum.name}“` : "Aktuelles Album"),
    displayedPhotoSearch && `Dateisuche „${displayedPhotoSearch}“`,
    geoSelection?.visual_search === "semantic" && "Inhaltssuche",
    geoSelection?.visual_search === true && "Ähnliche Fotos",
    geoSelection?.bounds && "Kartenausschnitt",
    geoSelection?.import_job_id && "Ausgewählter Import",
    geoSelection?.image_ids &&
      !geoSelection.visual_search &&
      (geoSelection.album_suggestion_label || "Reisestopp"),
    favoritesOnly && "Favoriten",
    mediaType === "photo" ? "Nur Fotos" : mediaType === "video" ? "Nur Videos" : "",
    dateRange,
    selectedFolders.length && countWithLabel(selectedFolders.length, "Ordner", "Ordner"),
    selectedPersons.length && countWithLabel(selectedPersons.length, "Person", "Personen"),
    faceStatuses.length && "Prüfstatus",
  ]
    .filter(Boolean)
    .join(" · ");
  const omittedSearchFilters = [
    selectedFolders.length ? "Ordner" : "",
    faceStatuses.length ? "Prüfstatus" : "",
    photoSearch || displayedPhotoSearch ? "Dateiname oder Pfad" : "",
    geoSelection?.bounds ? "Kartenausschnitt" : "",
    geoSelection?.import_job_id ? "Import" : "",
    geoSelection?.image_ids ? "Aktuell angezeigte Fotomenge" : "",
    mediaType ? "Medientyp" : "",
  ].filter(Boolean);
  const visualSearchScope: VisualSearchScope | undefined =
    searchScopeLabel || omittedSearchFilters.length
      ? {
          label: searchScopeLabel || undefined,
          omitted: omittedSearchFilters,
          albumId,
          personNames: searchPersonNames,
          fromDate: startDate,
          toDate: endDate,
          favoritesOnly: favoritesOnly ? true : undefined,
        }
      : undefined;
  const setFavoritesFilter = (enabled: boolean) => {
    if (enabled === favoritesOnly) return;
    checkpoint();
    onChangeGeoSelection({ ...geoSelection, favorites_only: enabled ? true : undefined });
  };
  const changeMediaType = (type?: MediaFilter) => {
    if (type === mediaType) return;
    checkpoint();
    setMediaType(type);
  };
  const setDateRange = (from?: string, to?: string) => {
    if (startDate === from && endDate === to) return;
    checkpoint();
    onChangeGeoSelection({ ...geoSelection, from_date: from, to_date: to });
  };
  const jumpToOffset = (offset: number, month: string | null) => {
    if (offset <= 0) {
      returnToStart();
      return;
    }
    if (offset === baseOffset) {
      pageHeaderRef.current?.closest(".page-content")?.scrollTo({ top: 0 });
      return;
    }
    checkpoint();
    pendingResume.current = undefined;
    setJump({ queryKey: filterQueryKey, offset, month });
  };
  const returnToStart = () => {
    if (!baseOffset) {
      pageHeaderRef.current?.closest(".page-content")?.scrollTo({ top: 0 });
      return;
    }
    pendingResume.current = undefined;
    setJump(undefined);
  };
  // Months need the file date order; an explicit list of photos (similar-photo search) has no timeline.
  const timelineAvailable = groupingMode === "date" && geoSelection?.image_ids === undefined;
  const exactScopeLabel = geoSelection?.album_suggestion_label || "Reisestopp";
  const activeFilterChips =
    geoSelection?.import_job_id ||
    albumId ||
    geoSelection?.bounds ||
    mediaType ||
    startDate ||
    endDate ||
    geoSelection?.image_ids ||
    favoritesOnly ? (
      <>
        {geoSelection?.import_job_id && (
          <button
            type="button"
            data-remove-filter
            aria-label="Importfilter entfernen"
            onClick={() => onChangeGeoSelection({ ...geoSelection, import_job_id: undefined })}
          >
            Ausgewählter Import <b aria-hidden="true">×</b>
          </button>
        )}
        {albumId && (
          <button
            type="button"
            data-remove-filter
            aria-label="Albumfilter entfernen"
            onClick={() => setAlbumFilter()}
          >
            {activeAlbum?.name ?? "Album"} <b aria-hidden="true">×</b>
          </button>
        )}
        {activeAlbum && onOpenAlbumMap && albumId && !emptyAlbumView && (
          <button
            type="button"
            className="library-active-filters__action"
            onClick={() => onOpenAlbumMap(albumId)}
          >
            Auf Karte zeigen
          </button>
        )}
        {geoSelection?.bounds && (
          <button
            type="button"
            data-remove-filter
            aria-label="Kartenausschnitt entfernen"
            onClick={() => onChangeGeoSelection({ ...geoSelection, bounds: undefined })}
          >
            Kartenausschnitt <b aria-hidden="true">×</b>
          </button>
        )}
        {favoritesOnly && (
          <button
            type="button"
            data-remove-filter
            aria-label="Favoritenfilter entfernen"
            onClick={() => setFavoritesFilter(false)}
          >
            Favoriten <b aria-hidden="true">×</b>
          </button>
        )}
        {mediaType && (
          <button
            type="button"
            data-remove-filter
            aria-label="Medienfilter entfernen"
            onClick={() => changeMediaType()}
          >
            {mediaType === "photo" ? "Nur Fotos" : "Nur Videos"} <b aria-hidden="true">×</b>
          </button>
        )}
        {(startDate || endDate) && (
          <button
            type="button"
            data-remove-filter
            aria-label="Aufnahmezeitraum entfernen"
            onClick={() => setDateRange()}
          >
            {dateRange} <b aria-hidden="true">×</b>
          </button>
        )}
        {geoSelection?.image_ids && (
          <button
            type="button"
            data-remove-filter
            aria-label={
              geoSelection.visual_search === "semantic"
                ? "Treffer der Inhaltssuche entfernen"
                : geoSelection.visual_search
                  ? "Filter für ähnliche Fotos entfernen"
                  : geoSelection.album_suggestion_label
                    ? "Albumvorschlag entfernen"
                    : "Reisestopp entfernen"
            }
            onClick={() =>
              onChangeGeoSelection({
                ...geoSelection,
                image_ids: undefined,
                visual_search: undefined,
                album_suggestion_label: undefined,
              })
            }
          >
            {geoSelection.visual_search === "semantic"
              ? "Inhaltssuche"
              : geoSelection.visual_search
                ? "Ähnliche Fotos"
                : exactScopeLabel}{" "}
            <b aria-hidden="true">×</b>
          </button>
        )}
      </>
    ) : undefined;
  const selectedCount = selectedAlbumImages?.size ?? 0;
  const selectionBlocked = albumPending || staleResults || isLoading || loadError;
  const bulkActionsBlocked = selectionBlocked || selectAllProgress !== null;
  const comparisonPhotos =
    selectedCount === 2
      ? images.filter((image) => image.media_type !== "video" && selectedAlbumImages?.has(image.id))
      : [];
  const comparisonHint =
    selectedCount === 2 && comparisonPhotos.length !== 2
      ? "Wähle zwei Fotos. Videos werden in der Galerie abgespielt."
      : selectedCount !== 2
        ? "Genau 2 Fotos auswählen"
        : undefined;
  const toggleAlbumPhoto = useCallback(
    (id: number, extend: boolean) => {
      if (bulkActionsBlocked) return;
      if (extend && selectionAnchor.current !== null) {
        const start = images.findIndex((image) => image.id === selectionAnchor.current);
        const end = images.findIndex((image) => image.id === id);
        if (start >= 0 && end >= 0) {
          const range = images.slice(Math.min(start, end), Math.max(start, end) + 1);
          setSelectedAlbumImages(
            (current) => current && new Set([...current, ...range.map((image) => image.id)]),
          );
          return;
        }
      }

      selectionAnchor.current = id;
      setSelectedAlbumImages((current) => {
        const next = new Set(current ?? []);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      });
    },
    [bulkActionsBlocked, images],
  );
  const selectShown = () => {
    if (bulkActionsBlocked) return;
    selectionAnchor.current = null;
    setSelectedAlbumImages(
      (current) => new Set([...(current ?? []), ...images.map((image) => image.id)]),
    );
  };
  const selectAllHits = () => {
    if (bulkActionsBlocked || totalImages <= images.length) return;
    setAlbumStatus(undefined);
    void selectAll(totalImages, {
      onComplete: (ids) => {
        selectionAnchor.current = null;
        setSelectedAlbumImages((current) => current && new Set([...current, ...ids]));
        setAlbumStatus({
          text:
            totalImages > SELECT_ALL_CAP
              ? `Es sind nur die ersten ${SELECT_ALL_CAP.toLocaleString("de-DE")} Treffer gewählt.`
              : `${countWithLabel(ids.length, "Treffer", "Treffer")} gewählt.`,
        });
      },
      onError: (error) => {
        setAlbumStatus({
          text:
            error instanceof Error ? error.message : "Die Treffer konnten nicht gewählt werden.",
          error: true,
        });
      },
    });
  };
  // Remember which photo is on screen, so closing the toolbar does not move the grid.
  const rememberViewportAnchor = () => {
    const scroller = pageHeaderRef.current?.closest(".page-content");
    if (!(scroller instanceof HTMLElement)) return;
    const top = scroller.getBoundingClientRect().top;
    for (const card of scroller.querySelectorAll<HTMLElement>("[data-image-id]")) {
      const bounds = card.getBoundingClientRect();
      if (bounds.bottom > top && card.dataset.imageId) {
        selectionViewAnchor.current = {
          scroller,
          imageId: card.dataset.imageId,
          offset: (bounds.top - top) / workspaceLayoutScale(),
        };
        return;
      }
    }
  };
  const closeSelectionMore = (focusButton = true) => {
    if (focusButton) selectionMoreButton.current?.focus({ preventScroll: true });
    setSelectionMoreOpen(false);
  };
  const endSelection = () => {
    if (albumPending) return;
    const target =
      images.length > 0 && !staleResults && !isLoading && !loadError
        ? albumSelectionButton.current
        : albumLibraryButton.current;
    selectionReturnFocus.current = target ?? undefined;
    selectionAnchor.current = null;
    cancelSelectAll();
    rememberViewportAnchor();
    setSelectionMoreOpen(false);
    setAlbumStatus(undefined);
    setSelectedAlbumImages(null);
  };
  const updateActiveAlbum = async (removal?: NonNullable<typeof albumRemoval>) => {
    if (
      !albumId ||
      albumMutation.current ||
      bulkActionsBlocked ||
      (removal && removal.albumId !== albumId)
    ) {
      if (removal) throw new Error("Die Albumauswahl ist nicht verfügbar. Lade die Fotos erneut.");
      return;
    }
    const ids = removal?.ids ?? [...(selectedAlbumImages ?? [])];
    if (!removal && ids.length !== 1) return;
    albumMutation.current = true;
    setAlbumPending(true);
    setAlbumStatus(undefined);
    try {
      if (!removal) {
        await updatePhotoAlbum(albumId, { cover_image_id: ids[0] });
        setAlbumStatus({ text: "Titelbild gespeichert." });
      } else {
        await removePhotoAlbumImages(albumId, ids);
        setRetryLoad((value) => value + 1);
        setAlbumStatus({ text: "Fotos aus dem Album entfernt." });
      }
      rememberViewportAnchor();
      setSelectionMoreOpen(false);
      setSelectedAlbumImages(null);
    } catch (error) {
      if (removal) throw error;
      setAlbumStatus({
        text: error instanceof Error ? error.message : "Das Album konnte nicht bearbeitet werden.",
        error: true,
      });
    } finally {
      albumMutation.current = false;
      setAlbumPending(false);
    }
  };
  // Marks every selected photo, including ones that are not loaded in the grid.
  const updateSelectedFavorites = async (favorite: boolean) => {
    if (albumMutation.current || bulkActionsBlocked || !selectedAlbumImages?.size) return;
    const ids = [...selectedAlbumImages];
    albumMutation.current = true;
    setAlbumPending(true);
    setAlbumStatus(undefined);
    try {
      const result = await updateFavoritesChunked(ids, favorite);
      if (result.changedLibrary) return;
      selectionAnchor.current = null;
      rememberViewportAnchor();
      setSelectionMoreOpen(false);
      if (result.confirmed !== ids.length) {
        setSelectedAlbumImages(new Set(result.unsent));
        setAlbumStatus({ text: favoriteResultMessage(result, ids.length), error: true });
        return;
      }
      setSelectedAlbumImages(null);
      setAlbumStatus({
        text: `${countWithLabel(ids.length, "Foto", "Fotos")} ${favorite ? "zu Favoriten hinzugefügt" : "aus Favoriten entfernt"}.`,
      });
      window.requestAnimationFrame(() =>
        albumSelectionButton.current?.focus({ preventScroll: true }),
      );
    } catch (error) {
      setAlbumStatus({
        text:
          error instanceof Error
            ? error.message
            : "Die Favoriten konnten nicht gespeichert werden.",
        error: true,
      });
    } finally {
      albumMutation.current = false;
      setAlbumPending(false);
    }
  };
  const albumDialogs = (
    <>
      {albumRemoval && (
        <ConfirmActionDialog
          title="Fotos aus dem Album entfernen?"
          confirmLabel="Fotos entfernen"
          onConfirm={() => updateActiveAlbum(albumRemoval)}
          onClose={() => setAlbumRemoval(null)}
          returnFocusRef={albumLibraryButton}
          errorMessage="Die Fotos konnten nicht aus dem Album entfernt werden."
        >
          <p>
            {countWithLabel(albumRemoval.ids.length, "Foto", "Fotos")} aus „{albumRemoval.name}“
            entfernen? Die Fotos bleiben in der Bibliothek.
          </p>
        </ConfirmActionDialog>
      )}
      {showAlbumLibrary && (
        <AlbumLibraryDialog
          suspended={albumPickerIds !== null}
          albums={albums}
          loading={albumsLoading}
          error={albumsError}
          reload={reloadAlbums}
          activeAlbumId={albumId}
          onClose={() => setShowAlbumLibrary(false)}
          onSelect={(album) => setAlbumFilter(album, true)}
          onCreate={() => setAlbumPickerIds([])}
        />
      )}
      {albumPickerIds !== null && (
        <AlbumPickerDialog
          imageIds={albumPickerIds}
          onClose={() => setAlbumPickerIds(null)}
          onSaved={(album, { created }) => {
            cancelSelectAll();
            const empty = albumPickerIds.length === 0;
            if (empty) setAlbumFilter(album, true);
            rememberViewportAnchor();
            setSelectionMoreOpen(false);
            setSelectedAlbumImages(null);
            // The slot stays where the toolbar was; the album can be opened from it.
            setAlbumStatus({
              text: created
                ? `Album „${album.name}“ erstellt.`
                : `Fotos zu Album „${album.name}“ ergänzt.`,
              action:
                empty || album.id === albumId
                  ? undefined
                  : {
                      label: "Album anzeigen",
                      run: () => {
                        setAlbumStatus(undefined);
                        setAlbumFilter(album, true);
                        albumLibraryButton.current?.focus({ preventScroll: true });
                      },
                    },
            });
          }}
        />
      )}
    </>
  );

  if (suspended) return null;

  if (libraryIsEmpty) {
    return (
      <>
        {pageHeader}
        <section className="collection-start" aria-labelledby="collection-start-title">
          <div className="collection-start__intro">
            <h2 id="collection-start-title">Deine Fotos an einem Ort</h2>
            <p>
              Wähle Bilderordner von deinem Gerät oder einem verbundenen Laufwerk. Face Manager
              erfasst auch ihre Unterordner.
            </p>
            {importPending && (
              <p className="collection-start__notice" role="status">
                Deine Quellen stehen unter „Aktivitäten“. Sobald Fotos eingelesen sind, erscheinen
                sie hier.
              </p>
            )}
            <button className="neon-button" onClick={() => setShowImport(true)} type="button">
              {importPending ? "Weitere Ordner hinzufügen" : "Bilderordner auswählen"}
            </button>
            <button
              className="text-button collection-start__albums"
              type="button"
              onClick={openAlbumLibrary}
            >
              Alben öffnen
            </button>
          </div>
          <ul className="collection-start__steps">
            <li>
              <strong>Doppelte Fotos zusammenfassen</strong>
              <span>Identische Dateien erscheinen einmal. Alle Speicherorte bleiben erhalten.</span>
            </li>
            <li>
              <strong>Ähnliche Gesichter gruppieren</strong>
              <span>Face Manager sucht passende Gruppen und schlägt bekannte Personen vor.</span>
            </li>
            <li>
              <strong>Personen Namen geben</strong>
              <span>Ein Name pro Gruppe genügt. Vorschläge prüfst du unter „Personen“.</span>
            </li>
          </ul>
        </section>
        {importDialog}
        {albumDialogs}
      </>
    );
  }

  return (
    <>
      {pageHeader}
      {!isLoading &&
        !loadError &&
        !hasActiveFilters &&
        availablePersons.length === 1 &&
        availablePersons[0] === "Unbekannt" && (
          <div className="collection-next">
            <p>
              Deine ersten Gesichter sind bereit. Gib einer Gruppe einen Namen, um ihre Fotos
              zusammen zu finden.
            </p>
            <button className="secondary-button" type="button" onClick={onOpenPeople}>
              Personen zuordnen
            </button>
          </div>
        )}
      {newPhotos > 0 && (
        <div className="collection-next">
          <p role="status">
            {newPhotos === 1
              ? "1 neues Foto verfügbar"
              : `${newPhotos.toLocaleString("de-DE")} neue Fotos verfügbar`}
          </p>
          <button
            type="button"
            className="secondary-button"
            onClick={() => {
              showNewPhotos.current = true;
              setRetryRefresh((value) => value + 1);
            }}
          >
            Anzeigen
          </button>
        </div>
      )}
      <LibraryFilterBar
        persons={availablePersons}
        selectedPersons={selectedPersons}
        onPersonsChange={changePersons}
        sortBy={groupingMode}
        sortDirection={sortDirection}
        onSortChange={(nextSortBy, nextDirection) => {
          setGroupingMode(nextSortBy);
          setSortDirection(nextDirection);
        }}
        selectedFolders={selectedFolders}
        onRemoveFolder={(folder) =>
          setSelectedFolders((current) => current.filter((entry) => entry !== folder))
        }
        onOpenFolderFilter={() => setShowFolderFilter(true)}
        resultCount={isLoading || staleResults || loadError ? null : totalImages}
        updatingPhotos={images.length > 0 && (isLoading || staleResults)}
        totalCount={libraryTotal}
        resultNoun="Bilder"
        resultSingular="Bild"
        resultsUnavailable={loadError}
        panelContext={active ? queryRevision : -1}
        photoSelectionActive={photoSelectionActive}
        photoSearch={
          <div className="photo-library-search">
            <form
              className="filter-bar__photo-search"
              role="search"
              aria-label="Fotobibliothek"
              data-help-anchor="photo-search"
              onSubmit={(event) => {
                event.preventDefault();
                setPhotoSearch(photoSearchDraft.trim());
              }}
            >
              <button
                type="submit"
                className="photo-library-search__submit"
                aria-label="Suchen"
                title="Suchen"
              >
                <Icon name="search" />
              </button>
              <div className="photo-library-search__field">
                <input
                  ref={photoSearchInput}
                  className="filter-bar__search"
                  type="search"
                  aria-label="Fotos suchen"
                  autoComplete="off"
                  maxLength={PHOTO_SEARCH_MAX_LENGTH}
                  placeholder="Dateiname oder Pfad"
                  title="Nach Dateiname oder Ordnerpfad suchen (Strg+F)"
                  aria-keyshortcuts="Control+F"
                  onKeyDown={(event) => {
                    if (
                      event.key !== "Escape" ||
                      !photoSearchDraft ||
                      event.nativeEvent.isComposing
                    )
                      return;
                    event.stopPropagation();
                    event.preventDefault();
                    setPhotoSearchDraft("");
                    setPhotoSearch("");
                  }}
                  value={photoSearchDraft}
                  onChange={(event) => setPhotoSearchDraft(event.target.value)}
                />
                {photoSearchDraft && (
                  <button
                    type="button"
                    className="photo-library-search__clear"
                    aria-label="Suche leeren"
                    title="Suche leeren (Esc)"
                    aria-keyshortcuts="Escape"
                    onClick={() => {
                      setPhotoSearchDraft("");
                      setPhotoSearch("");
                      photoSearchInput.current?.focus({ preventScroll: true });
                    }}
                  >
                    ×
                  </button>
                )}
              </div>
            </form>
            <div
              className="photo-library-search__modes"
              onBlur={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget)) setSearchModesOpen(false);
              }}
              onKeyDown={(event) => {
                if (!searchModesOpen || event.key !== "Escape") return;
                event.preventDefault();
                event.stopPropagation();
                searchModesButton.current?.focus({ preventScroll: true });
                setSearchModesOpen(false);
              }}
            >
              <button
                ref={searchModesButton}
                type="button"
                className="filter-bar__control"
                data-help-anchor="visual-photo-search"
                aria-label="Sucharten"
                title="Sucharten"
                aria-expanded={searchModesOpen}
                aria-controls={searchModesId}
                onClick={() => setSearchModesOpen((open) => !open)}
              >
                <Icon name="chevron" />
                <span>Sucharten</span>
              </button>
              <div
                ref={searchModesPanel}
                id={searchModesId}
                hidden={!searchModesOpen}
                className="photo-library-search__modes-panel"
                role="group"
                aria-label="Weitere Fotosuchen"
              >
                <button
                  type="button"
                  aria-label="Dateiname oder Pfad"
                  onClick={() => {
                    setSearchModesOpen(false);
                    photoSearchInput.current?.focus({ preventScroll: true });
                  }}
                >
                  <Icon name="search" />
                  <span>
                    Dateiname oder Pfad<small>Im Suchfeld eingeben</small>
                  </span>
                </button>
                <button
                  type="button"
                  aria-label="Mit Bild suchen"
                  aria-haspopup="dialog"
                  onClick={() => openPhotoSearchMode("visual")}
                >
                  <Icon name="photos" />
                  <span>
                    Mit Bild suchen<small>Ähnliche Aufnahmen finden</small>
                  </span>
                </button>
                <button
                  type="button"
                  aria-label="Fotos nach Inhalt suchen"
                  aria-haspopup="dialog"
                  onClick={() => openPhotoSearchMode("semantic")}
                >
                  <Icon name="grid" />
                  <span>
                    Fotos nach Inhalt suchen<small>Ein Motiv beschreiben</small>
                  </span>
                </button>
                <a href={navigationHash({ page: "map" })} onClick={() => setSearchModesOpen(false)}>
                  <Icon name="map" />
                  <span>
                    Auf Karte suchen<small>Zur Karte der Bibliothek wechseln</small>
                  </span>
                </a>
              </div>
            </div>
          </div>
        }
        faceStatuses={faceStatuses}
        onFaceStatusesChange={setFaceStatuses}
        onResetFilters={hasActiveFilters ? resetFilters : undefined}
        dateFilter={
          <>
            <OptionGroup
              label="Medientyp"
              value={mediaType ?? "all"}
              options={[
                { value: "all", label: "Alle Medien" },
                { value: "photo", label: "Fotos" },
                { value: "video", label: "Videos" },
              ]}
              onChange={(value) => changeMediaType(value === "all" ? undefined : value)}
            />
            <PhotoDateFilter from={startDate} to={endDate} onApply={setDateRange} />
            <a href={navigationHash({ page: "albums", albumSuggestions: true })}>
              Ereignis, Reise oder Urlaub auswählen
            </a>
          </>
        }
        photoTools={
          <>
            {timelineAvailable && (
              <PhotoTimelineFilter
                filterKey={filterQueryKey}
                onJump={jumpToOffset}
                query={photoQuery}
              />
            )}
            <SavedPhotoFilters
              value={{
                search: photoSearchDraft.trim(),
                folders: selectedFolders,
                persons: selectedPersons,
                statuses: faceStatuses,
                fromDate: startDate,
                toDate: endDate,
                ...(favoritesOnly && { favoritesOnly: true }),
              }}
              canSave={
                !mediaType &&
                !geoSelection?.bounds &&
                !geoSelection?.image_ids &&
                !geoSelection?.import_job_id &&
                !geoSelection?.visual_search &&
                !albumId
              }
              onApply={({
                search,
                folders,
                persons,
                statuses,
                fromDate,
                toDate,
                favoritesOnly: onlyFavorites,
              }) => {
                checkpoint();
                pendingResume.current = undefined;
                // A saved filter without the favorites field clears the favorites filter.
                if (geoSelection || fromDate || toDate || onlyFavorites) {
                  onChangeGeoSelection({
                    from_date: fromDate,
                    to_date: toDate,
                    favorites_only: onlyFavorites === true ? true : undefined,
                  });
                }
                setPhotoSearchDraft(search);
                setPhotoSearch(search);
                setMediaType(undefined);
                setSelectedFolders(folders);
                changePersons(persons);
                setFaceStatuses(statuses);
              }}
            />
          </>
        }
        activeFilters={activeFilterChips}
        photoScopeFilterCount={photoScopeFilterCount}
        quickFilters={
          <>
            <button
              type="button"
              className={`filter-bar__control filter-bar__control--album${albumId ? " filter-bar__control--active" : ""}`}
              aria-haspopup="dialog"
              aria-label="Albumfilter"
              title="Suche auf ein Album beschränken"
              aria-description="Die aktuelle Suche auf ein Album beschränken"
              ref={albumLibraryButton}
              onClick={openAlbumLibrary}
            >
              <Icon name="album" />
              <span>Albumfilter</span>
            </button>
            <button
              type="button"
              className={`filter-bar__control filter-bar__control--favorites${favoritesOnly ? " filter-bar__control--active" : ""}`}
              data-help-anchor="photo-favorites"
              aria-label="Favoriten"
              aria-pressed={favoritesOnly}
              title={favoritesOnly ? "Nur Favoriten werden angezeigt" : "Nur Favoriten anzeigen"}
              onClick={() => setFavoritesFilter(!favoritesOnly)}
            >
              <FavoriteHeartIcon filled={favoritesOnly} />
              <span>Favoriten</span>
            </button>
          </>
        }
        actions={
          (isLoading || images.length > 0 || selectedAlbumImages !== null) && (
            <button
              type="button"
              className="filter-bar__control photo-library-select"
              ref={albumSelectionButton}
              aria-label="Fotos auswählen"
              aria-pressed={selectedAlbumImages !== null}
              disabled={albumPending || staleResults || isLoading || loadError}
              onClick={() => {
                setAlbumStatus(undefined);
                selectionAnchor.current = null;
                enterSelectionFromToolbar.current = true;
                setSelectedAlbumImages(new Set());
              }}
            >
              <Icon name="select" />
              <span>
                <span className="photo-library-select__noun">Fotos </span>auswählen
              </span>
            </button>
          )
        }
      >
        {groupingMode === "date" ? (
          <OptionGroup<typeof dateGrouping>
            label="Gruppierung nach Dateidatum"
            value={dateGrouping}
            options={[
              { value: "none", label: "Keine Gruppierung" },
              { value: "year", label: "Jahr" },
              { value: "month", label: "Monat" },
              { value: "day", label: "Tag" },
            ]}
            onChange={(mode) => setPreference("photo_date_grouping", mode)}
          />
        ) : (
          <OptionGroup<"none" | "folder">
            label="Gruppierung"
            value={folderGrouping ? "folder" : "none"}
            options={[
              { value: "none", label: "Keine Gruppierung" },
              { value: "folder", label: "Ordner" },
            ]}
            onChange={(mode) => setPreference("photo_folder_grouping", mode === "folder")}
          />
        )}
        <label
          className="filter-bar__grid-size"
          title={`Bildgröße im Raster: ${IMAGE_GRID_SIZE_OPTIONS[imageGridSizeIndex].label}`}
        >
          <span className="filter-bar__grid-size-label">Bildgröße</span>
          <span
            className="filter-bar__grid-size-icon filter-bar__grid-size-icon--small"
            aria-hidden="true"
          >
            <Icon name="grid" />
          </span>
          <input
            type="range"
            min="0"
            max={IMAGE_GRID_SIZE_OPTIONS.length - 1}
            step="1"
            value={imageGridSizeIndex}
            aria-label="Bildgröße im Raster"
            aria-valuetext={IMAGE_GRID_SIZE_OPTIONS[imageGridSizeIndex].label}
            style={
              {
                "--grid-size-position": `${
                  (imageGridSizeIndex / (IMAGE_GRID_SIZE_OPTIONS.length - 1)) * 100
                }%`,
              } as React.CSSProperties
            }
            onChange={(event) => {
              const option = IMAGE_GRID_SIZE_OPTIONS[Number(event.target.value)];
              if (!option) return;
              setPreference("image_grid_size", option.value);
            }}
          />
          <span
            className="filter-bar__grid-size-icon filter-bar__grid-size-icon--large"
            aria-hidden="true"
          >
            <Icon name="grid" />
          </span>
          <output>{IMAGE_GRID_SIZE_OPTIONS[imageGridSizeIndex].label}</output>
        </label>
        <OptionGroup<FaceOverlayMode>
          label="Gesichtsmarkierungen"
          value={faceOverlayMode}
          options={[
            { value: "all", label: "Alle Gesichter" },
            { value: "assigned", label: "Nur zugeordnete Gesichter" },
            { value: "none", label: "Keine Markierungen" },
          ]}
          onChange={(mode) => setPreference("photo_face_overlay_mode", mode)}
        />
      </LibraryFilterBar>

      {selectedAlbumImages && (
        <div
          ref={albumSelectionToolbar}
          className="photo-selection-toolbar"
          role="group"
          aria-label="Fotoauswahl"
          aria-describedby={selectionScope ? albumSelectionScopeId : undefined}
          tabIndex={-1}
        >
          <div className="photo-selection-toolbar__context">
            <span className="photo-selection-toolbar__count" role="status">
              {selectAllProgress
                ? `${selectAllProgress.loaded.toLocaleString("de-DE")} von ${selectAllProgress.total.toLocaleString("de-DE")} werden gewählt …`
                : `${selectedCount.toLocaleString("de-DE")} ausgewählt`}
            </span>
            {selectionScope && (
              <span
                className="photo-selection-toolbar__scope"
                id={albumSelectionScopeId}
                title={selectionScope}
              >
                {selectionScope}
              </span>
            )}
          </div>
          {selectAllProgress && (
            <button type="button" className="secondary-button" onClick={cancelSelectAll}>
              Abbrechen
            </button>
          )}
          <button
            type="button"
            className="neon-button"
            aria-label="Zum Album hinzufügen"
            disabled={bulkActionsBlocked || selectedCount === 0}
            onClick={() => setAlbumPickerIds([...selectedAlbumImages])}
          >
            <span>
              Zum Album
              <span className="photo-selection-toolbar__album-label-suffix"> hinzufügen</span>
            </span>
          </button>
          <div className="photo-selection-toolbar__actions">
            <button
              type="button"
              className="secondary-button"
              title="Alle ausgewählten Fotos als Favoriten markieren"
              disabled={bulkActionsBlocked || selectedCount === 0}
              onClick={() => void updateSelectedFavorites(true)}
            >
              Zu Favoriten
            </button>
            {albumId && (
              <button
                type="button"
                className="secondary-button photo-selection-toolbar__remove"
                disabled={bulkActionsBlocked || selectedCount === 0}
                onClick={() =>
                  setAlbumRemoval({
                    albumId,
                    name: activeAlbum?.name ?? "Album",
                    ids: [...selectedAlbumImages],
                  })
                }
              >
                Aus Album entfernen
              </button>
            )}
            <div
              className="photo-selection-more"
              onBlur={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget)) setSelectionMoreOpen(false);
              }}
              onKeyDown={(event) => {
                if (!selectionMoreOpen || event.key !== "Escape") return;
                event.preventDefault();
                event.stopPropagation();
                closeSelectionMore();
              }}
            >
              <button
                ref={selectionMoreButton}
                type="button"
                className="secondary-button"
                aria-expanded={selectionMoreOpen}
                aria-controls={selectionMoreId}
                onClick={() => setSelectionMoreOpen((open) => !open)}
              >
                Mehr
              </button>
              <div
                ref={selectionMorePanel}
                id={selectionMoreId}
                hidden={!selectionMoreOpen}
                className="photo-selection-more__panel"
                role="group"
                aria-label="Weitere Auswahlaktionen"
              >
                <button
                  type="button"
                  className="secondary-button"
                  disabled={bulkActionsBlocked}
                  onClick={() => {
                    selectShown();
                    closeSelectionMore();
                  }}
                >
                  Geladene Fotos wählen ({images.length.toLocaleString("de-DE")})
                </button>
                {totalImages > images.length && (
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={bulkActionsBlocked}
                    onClick={() => {
                      selectAllHits();
                      closeSelectionMore();
                    }}
                  >
                    {totalImages > SELECT_ALL_CAP
                      ? `Ersten ${SELECT_ALL_CAP.toLocaleString("de-DE")} Treffer wählen`
                      : `Alle ${totalImages.toLocaleString("de-DE")} Treffer wählen`}
                  </button>
                )}
                <button
                  type="button"
                  className="secondary-button"
                  disabled={selectionBlocked || (selectedCount === 0 && !selectAllProgress)}
                  onClick={() => {
                    cancelSelectAll();
                    selectionAnchor.current = null;
                    setSelectedAlbumImages(new Set());
                    closeSelectionMore();
                  }}
                >
                  Auswahl aufheben
                </button>
                <button
                  type="button"
                  className="secondary-button"
                  title="Alle ausgewählten Fotos aus den Favoriten entfernen"
                  disabled={bulkActionsBlocked || selectedCount === 0}
                  onClick={() => void updateSelectedFavorites(false)}
                >
                  Aus Favoriten
                </button>
                <button
                  type="button"
                  className="secondary-button"
                  aria-disabled={Boolean(comparisonHint) || undefined}
                  aria-describedby={comparisonHint ? "compare-photos-hint" : undefined}
                  title={comparisonHint}
                  disabled={
                    selectedCount === 2 && (bulkActionsBlocked || comparisonPhotos.length !== 2)
                  }
                  onClick={() => {
                    if (selectedCount === 2 && comparisonPhotos.length === 2) {
                      setComparison([comparisonPhotos[0], comparisonPhotos[1]]);
                      closeSelectionMore();
                    }
                  }}
                >
                  Fotos vergleichen
                </button>
                {comparisonHint && (
                  <span id="compare-photos-hint" className="photo-selection-toolbar__hint">
                    {comparisonHint}
                  </span>
                )}
                {albumId && selectedCount === 1 && (
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={bulkActionsBlocked}
                    onClick={() => void updateActiveAlbum()}
                  >
                    Als Titelbild festlegen
                  </button>
                )}
              </div>
            </div>
          </div>
          <button
            type="button"
            className="secondary-button photo-selection-toolbar__close"
            aria-label="Auswahl beenden"
            title="Auswahl beenden"
            disabled={albumPending}
            onClick={endSelection}
          >
            ×
          </button>
        </div>
      )}
      {/* Keep the live region mounted without reserving space above the photos. */}
      <div className="photo-status-slot" role="status" aria-live="polite">
        {albumStatus && !albumStatus.error && (
          <p className="image-grid-status">
            {albumStatus.text}
            {albumStatus.action && (
              <>
                {" "}
                <button type="button" className="secondary-button" onClick={albumStatus.action.run}>
                  {albumStatus.action.label}
                </button>
              </>
            )}
          </p>
        )}
      </div>
      {albumStatus?.error && (
        <p className="image-grid-status" role="alert">
          {albumStatus.text}
        </p>
      )}

      {baseOffset > 0 && (
        <div className="image-grid-status photo-jump-chip">
          <button
            type="button"
            className="secondary-button"
            onClick={returnToStart}
            title="Zurück zum ersten Foto der Liste"
          >
            {jump?.month ? `Ab ${monthLabel(jump.month)}` : "Ab Fotos ohne Dateidatum"} · Zum Anfang
          </button>
        </div>
      )}

      {loadError && (
        <div className="image-grid-status" role="alert">
          Die Auswahl konnte nicht geladen werden.{" "}
          {images.length > 0 && "Der letzte geladene Stand bleibt sichtbar. "}
          <button type="button" onClick={() => setRetryLoad((value) => value + 1)}>
            Erneut laden
          </button>
        </div>
      )}
      {refreshError && !loadError && (
        <div className="image-grid-status" role="alert">
          Die Bibliothek konnte nicht aktualisiert werden.{" "}
          <button type="button" onClick={() => setRetryRefresh((value) => value + 1)}>
            Erneut versuchen
          </button>
        </div>
      )}
      {loadMoreError && !loadError && (
        <div className="image-grid-status" role="alert">
          Weitere Bilder konnten nicht geladen werden.{" "}
          <button type="button" onClick={() => void loadMoreImages()}>
            Erneut versuchen
          </button>
        </div>
      )}

      {(!loadError || (!searchResultsPending && images.length > 0)) && (
        <ImageGrid
          key={libraryGridRevision}
          active={active}
          images={images}
          // A new search keeps the previous photos, dimmed and inert, so the page does not blank out.
          isLoading={(isLoading || staleResults) && images.length === 0}
          interactionsDisabled={staleResults || isLoading || loadError}
          gallerySelectionStale={staleResults}
          isUpdating={isLoading}
          isStale={staleResults && images.length > 0}
          hasMore={hasMore && !staleResults && !loadMoreError && !loadError}
          hasUnloadedPhotos={totalImages > images.length}
          totalPhotos={totalImages}
          isLoadingMore={isLoadingMore}
          faceOverlayMode={faceOverlayMode}
          gridSize={imageGridSize}
          grouping={groupingMode === "date" ? dateGrouping : folderGrouping ? "folder" : "none"}
          onNavigateToCluster={onNavigateToCluster}
          onOpenPhotoMap={onOpenPhotoMap}
          visualSearchScope={visualSearchScope}
          onGalleryOpenChange={onGalleryOpenChange}
          galleryReturnFocusRef={albumLibraryButton}
          onLoadMore={loadMoreImages}
          onImageGeometryNeeded={requestImageGeometry}
          emptyState={
            emptyAlbumView
              ? {
                  title: "Dieses Album ist noch leer.",
                  text: "Öffne die Bilderübersicht, wähle mit „Fotos auswählen“ Fotos aus und füge sie mit „Zum Album hinzufügen“ hinzu.",
                }
              : favoritesOnly
                ? otherFiltersActive
                  ? {
                      title: "Keine Favoriten für diese Filter.",
                      text: "Ändere die aktiven Filter, um andere Bilder zu sehen.",
                    }
                  : {
                      title:
                        "Noch keine Favoriten. Markiere Fotos mit dem Herz, um sie hier zu sammeln.",
                    }
                : undefined
          }
          photoSelection={selectedAlbumImages ?? undefined}
          selectionActionsBlocked={selectAllProgress !== null}
          onToggleSelection={toggleAlbumPhoto}
          onRemoveFromAlbum={
            albumId && !selectionBlocked
              ? (ids) => setAlbumRemoval({ albumId, name: activeAlbum?.name ?? "Album", ids })
              : undefined
          }
          onSelectShown={selectShown}
          onEndSelection={endSelection}
          onAddToAlbum={(ids) => {
            if (!selectionBlocked) setAlbumPickerIds(ids);
          }}
          onManualFaceSaved={(detail, faceId) => {
            if (faceStatuses.length && !faceStatuses.includes("active")) return;
            const face = detail.faces.find((item) => item.id === faceId);
            if (!face || !detail.image_width || !detail.image_height) return;
            setImages((current) =>
              current.map((image) => {
                if (
                  image.id !== detail.id ||
                  image.content_hash !== detail.content_hash ||
                  image.faces.some((item) => item.id === faceId)
                )
                  return image;
                const oriented = applyImageGeometry(image, { source: image, detail });
                if (
                  oriented.image_width !== detail.image_width ||
                  oriented.image_height !== detail.image_height
                )
                  return image;
                return { ...oriented, faces: [...oriented.faces, face] };
              }),
            );
          }}
          onImageDeleted={(imageId) => {
            cancelSelectAll();
            removeMissingAlbumPhotos(new Set([imageId]));
            setImages((current) => current.filter((image) => image.id !== imageId));
            totalImagesRef.current = Math.max(0, totalImagesRef.current - 1);
            setTotalImages(totalImagesRef.current);
            setLibraryTotal((current) => (current === null ? current : Math.max(0, current - 1)));
          }}
        />
      )}

      {active && comparison && (
        <PhotoComparisonDialog
          photos={comparison}
          favorites
          onClose={() => setComparison(undefined)}
        />
      )}

      {showFolderFilter && (
        <FolderFilterModal
          selected={selectedFolders}
          onClose={() => setShowFolderFilter(false)}
          onManageFolders={() => {
            setShowFolderFilter(false);
            onManageFolders();
          }}
          onApply={(folders) => {
            setSelectedFolders(folders);
            setShowFolderFilter(false);
          }}
        />
      )}
      {importDialog}
      {albumDialogs}
      {active && showSemanticSearch && (
        <Suspense fallback={null}>
          <SemanticSearchDialog
            scope={
              searchScopeLabel
                ? {
                    album_id: albumId,
                    person_names: searchPersonNames,
                    from_date: startDate,
                    to_date: endDate,
                    ...(favoritesOnly && { favoritesOnly: true as const }),
                  }
                : undefined
            }
            scopeLabel={searchScopeLabel}
            omitted={omittedSearchFilters}
            onClose={() => setShowSemanticSearch(false)}
          />
        </Suspense>
      )}
      {active && showVisualSearch && (
        <Suspense fallback={null}>
          <VisualSearchDialog
            scope={visualSearchScope}
            onClose={() => setShowVisualSearch(false)}
          />
        </Suspense>
      )}
    </>
  );
};

export default PeoplePage;
