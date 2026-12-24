import React, {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import FaceOverlay, { type NavigateToFaceGroup } from "./FaceOverlay";
import { assignLabelLanes, collapsedUnnamedFaces } from "../../utils/faceLabels";
import { usePersonLabeler, usePersonStoreReady } from "../../utils/personNames";
import FullscreenImageGallery from "./FullscreenImageGallery";
import {
  API_BASE,
  apiFetch,
  deleteImage,
  FaceImage,
  imageThumbnailUrl,
  openImageLocation,
} from "../../utils/api";
import { copyTextToClipboard } from "../../utils/clipboard";
import { photoMediaRequestEpoch, subscribeToPhotoSourceRecovery } from "../../utils/events";
import { workspaceLayoutScale } from "../../utils/workspaceZoom";
import { useFavorite } from "../../utils/favorites";
import { favoriteResultMessage, updateFavoritesChunked } from "../shared/favoriteChunks";
import FavoriteToggle from "../shared/FavoriteToggle";
import { Icon } from "../shared/Icon";
import { formatMediaTime } from "./GalleryMotion";
import {
  CARD_GAP,
  GROUP_HEADER_HEIGHT,
  type PhotoGrouping,
  galleryDimensions,
  photosInWindow,
  photoWindowBand,
  PHOTO_WINDOW_BAND,
  positionPhotos,
  type CachedPreview,
} from "./photoGridLayout";
import "./ImageGrid.css";
import type { VisualSearchScope } from "../visual-search/VisualSearchDialog";

/** Which face markers to draw on a picture. */
export type FaceOverlayMode = "all" | "assigned" | "none";
/** Visual density of the photo grid. */
export type ImageGridSize = "xsmall" | "small" | "medium" | "large";

function needsImageGeometry(image: FaceImage) {
  return image.faces.length > 0 && (!image.image_width || !image.image_height);
}

interface ImageGridProps {
  active: boolean;
  images: FaceImage[];
  isLoading: boolean;
  interactionsDisabled: boolean;
  gallerySelectionStale: boolean;
  isUpdating: boolean;
  /** The photos belong to an earlier query: shown dimmed and inert until the new result arrives. */
  isStale?: boolean;
  hasMore: boolean;
  hasUnloadedPhotos: boolean;
  totalPhotos?: number;
  isLoadingMore: boolean;
  faceOverlayMode: FaceOverlayMode;
  gridSize: ImageGridSize;
  grouping?: PhotoGrouping;
  onNavigateToCluster: NavigateToFaceGroup;
  onOpenPhotoMap?: (id: number) => void;
  visualSearchScope?: VisualSearchScope;
  onGalleryOpenChange: (open: boolean) => void;
  galleryReturnFocusRef: RefObject<HTMLElement>;
  onLoadMore: () => void;
  onImageGeometryNeeded: (image: FaceImage) => void;
  onImageDeleted: (imageId: number) => void;
  onManualFaceSaved: (detail: FaceImage, faceId: number) => void;
  photoSelection?: ReadonlySet<number>;
  selectionActionsBlocked: boolean;
  onToggleSelection: (id: number, extend: boolean) => void;
  /** Offered in the context menu for the selection (or the clicked photo) while an album is open. */
  onRemoveFromAlbum?: (ids: number[]) => void;
  onSelectShown: () => void;
  onEndSelection: () => void;
  onAddToAlbum: (ids: number[]) => void;
  /** Replaces the generic empty message, e.g. for the favorites filter. */
  emptyState?: { title: string; text?: string };
}

const BREAKPOINT_COLUMNS: Record<ImageGridSize, Record<string, number>> = {
  xsmall: {
    default: 8,
    1900: 7,
    1650: 6,
    1400: 5,
    1100: 4,
    850: 3,
    620: 2,
  },
  small: {
    default: 6,
    1800: 5,
    1400: 4,
    1000: 3,
    700: 2,
    480: 1,
  },
  medium: {
    default: 4,
    1400: 3,
    900: 2,
    600: 1,
  },
  large: {
    default: 3,
    1400: 2,
    800: 1,
  },
};

/** Photos before and after the focused one that stay mounted, so keyboard focus can move on. */
const FOCUS_NEIGHBOURS = 3;
const COLUMN_PRELOAD_VIEWPORTS = 1.5;
const GRID_PRELOAD_VIEWPORTS = 2.5;
const ImageCard = React.memo(function ImageCard({
  img,
  previewUrl,
  active,
  interactionsDisabled,
  faceOverlayMode,
  onNavigateToCluster,
  onImageGeometryNeeded,
  onOpen,
  onTogglePhoto,
  selecting,
  selected,
  copyImagePath,
  revealImage,
  previews,
  onPreviewRatioChanged,
}: {
  img: FaceImage;
  previewUrl: string;
  active: boolean;
  interactionsDisabled: boolean;
  faceOverlayMode: FaceOverlayMode;
  onNavigateToCluster: NavigateToFaceGroup;
  onImageGeometryNeeded: (image: FaceImage) => void;
  onOpen: (imageId: number) => void;
  onTogglePhoto: (imageId: number, extend: boolean) => void;
  selecting: boolean;
  selected: boolean;
  copyImagePath: (event: React.MouseEvent<HTMLButtonElement>, image: FaceImage) => Promise<void>;
  revealImage: (event: React.MouseEvent<HTMLButtonElement>, image: FaceImage) => Promise<void>;
  previews: Map<string, CachedPreview>;
  onPreviewRatioChanged: () => void;
}) {
  // Cards unmount when they leave the window or change columns on resize. Retain their
  // preview state across those remounts, but render thumbnail load/retry updates in each card.
  const [{ preview, retry, failureEpoch }, setCachedPreview] = useState<CachedPreview>(
    () => previews.get(previewUrl) ?? {},
  );
  const previewSrc = imageThumbnailUrl(img, retry);
  const requestEpoch = useMemo(() => photoMediaRequestEpoch(), [previewSrc]);
  const cardRef = useRef<HTMLDivElement>(null);
  const personLabelsReady = usePersonStoreReady();
  const labelOf = usePersonLabeler();
  const updatePreview = useCallback(
    (next: CachedPreview) => {
      previews.set(previewUrl, next);
      const oldSize = galleryDimensions(img, preview);
      const newSize = galleryDimensions(img, next.preview);
      if ((oldSize?.h ?? 1) / (oldSize?.w ?? 1) !== (newSize?.h ?? 1) / (newSize?.w ?? 1))
        onPreviewRatioChanged();
      setCachedPreview(next);
    },
    [img, onPreviewRatioChanged, preview, previewUrl, previews],
  );
  const retryPreview = useCallback(() => {
    const card = cardRef.current;
    if (card?.querySelector(".image-gallery-card__retry") === document.activeElement) {
      card
        .querySelector<HTMLButtonElement>(".image-gallery-card__open")
        ?.focus({ preventScroll: true });
    }
    updatePreview({ retry: Math.max(Date.now(), (retry ?? 0) + 1) });
  }, [retry, updatePreview]);

  useEffect(() => {
    if (!active || preview !== "error" || failureEpoch === undefined) return;
    return subscribeToPhotoSourceRecovery(
      [img.image_path, ...img.locations.map((location) => location.path)],
      failureEpoch,
      retryPreview,
    );
  }, [active, failureEpoch, img, preview, retryPreview]);

  useEffect(() => {
    if (
      active &&
      faceOverlayMode !== "none" &&
      preview &&
      preview !== "error" &&
      needsImageGeometry(img)
    ) {
      onImageGeometryNeeded(img);
    }
  }, [active, faceOverlayMode, img, onImageGeometryNeeded, preview]);

  const previewSize = preview === "error" ? null : preview;
  const imageSize =
    img.image_width && img.image_height ? { w: img.image_width, h: img.image_height } : null;
  const size = galleryDimensions(img, preview);
  const sourceSize =
    imageSize && size?.w === imageSize.w && size?.h === imageSize.h ? imageSize : null;
  const aspectRatio = size ? `${size.w} / ${size.h}` : "1/1";
  const pendingAnalysisId = useId();
  const showPendingAnalysis = img.face_analysis_pending && !selecting;
  const isVideo = img.media_type === "video";

  return (
    <div
      ref={cardRef}
      data-image-id={img.id}
      className={`image-gallery-card${isVideo ? " image-gallery-card--video" : ""}${selected ? " image-gallery-card--selected" : ""}`}
      style={{ aspectRatio }}
    >
      {preview === "error" ? (
        <span className="image-gallery-card__error">Vorschau nicht verfügbar</span>
      ) : (
        <img
          key={previewSrc}
          src={previewSrc}
          loading="lazy"
          decoding="async"
          onLoad={(event) => {
            const { naturalWidth, naturalHeight } = event.currentTarget;
            if (preview?.w === naturalWidth && preview.h === naturalHeight) return;
            updatePreview({ retry, preview: { w: naturalWidth, h: naturalHeight } });
          }}
          onError={() => {
            updatePreview({ retry, preview: "error", failureEpoch: requestEpoch });
          }}
          alt={interactionsDisabled ? img.filename || "Foto" : ""}
        />
      )}

      <button
        type="button"
        className="image-gallery-card__open"
        aria-label={
          selecting
            ? `${img.filename || "Bild"} auswählen`
            : isVideo
              ? `${img.filename || "Video"} abspielen`
              : `${img.filename || "Bild"} in Galerie öffnen`
        }
        aria-describedby={showPendingAnalysis ? pendingAnalysisId : undefined}
        aria-pressed={selecting ? selected : undefined}
        disabled={interactionsDisabled}
        onClick={(event) => {
          if (selecting || event.ctrlKey || event.metaKey || event.shiftKey)
            onTogglePhoto(img.id, event.shiftKey);
          else onOpen(img.id);
        }}
        onKeyDown={(event) => {
          if (event.key !== " " || selecting) return;
          event.preventDefault();
          onTogglePhoto(img.id, event.shiftKey);
        }}
      >
        {selecting && (
          <span className="image-gallery-card__selection" aria-hidden="true">
            {selected && "✓"}
          </span>
        )}
      </button>
      {selecting && (
        <button
          type="button"
          className="image-gallery-card__preview"
          aria-label={`${img.filename || "Bild"} in Galerie öffnen`}
          title="In Galerie öffnen"
          disabled={interactionsDisabled}
          onClick={() => onOpen(img.id)}
        />
      )}
      {preview === "error" && (
        <button
          type="button"
          className="secondary-button image-gallery-card__retry"
          disabled={interactionsDisabled}
          aria-label={`Vorschau von ${img.filename || "Bild"} erneut laden`}
          onClick={retryPreview}
        >
          Vorschau erneut laden
        </button>
      )}

      {!selecting && (
        <div className="image-file-actions">
          <button
            type="button"
            disabled={interactionsDisabled}
            tabIndex={-1}
            title="Vollständigen Dateipfad kopieren"
            aria-label={`Dateipfad von ${img.filename || "Bild"} kopieren`}
            onClick={(event) => void copyImagePath(event, img)}
            onKeyDown={(event) => event.stopPropagation()}
          >
            Pfad
          </button>
          <button
            type="button"
            disabled={interactionsDisabled}
            tabIndex={-1}
            title="Datei im Explorer oder Dateimanager anzeigen"
            aria-label={`Speicherort von ${img.filename || "Bild"} öffnen`}
            onClick={(event) => void revealImage(event, img)}
            onKeyDown={(event) => event.stopPropagation()}
          >
            Ordner
          </button>
        </div>
      )}

      {img.location_count > 1 && (
        <span
          className="image-location-count"
          title={img.locations.map((location) => location.path).join("\n")}
        >
          {img.location_count} Speicherorte
        </span>
      )}

      <FavoriteToggle
        imageId={img.id}
        loaded={img.is_favorite}
        filename={img.filename || "Bild"}
        variant={selecting ? "badge" : "overlay"}
        className="image-gallery-card__favorite"
        disabled={interactionsDisabled}
      />

      {showPendingAnalysis && (
        <span id={pendingAnalysisId} className="image-gallery-card__face-analysis">
          Gesichtsanalyse ausstehend
        </span>
      )}
      {isVideo && !selecting && (
        <span className="image-gallery-card__duration" aria-hidden="true">
          <Icon name="play" size={14} />
          {img.duration_ms ? formatMediaTime(img.duration_ms) : "Video"}
        </span>
      )}

      {preview !== "error" && !selecting && !showPendingAnalysis && !isVideo && (
        <span className="image-open-cue" aria-hidden="true">
          <span className="image-open-cue__icon">↗</span>
          <span>Vollbild öffnen</span>
        </span>
      )}

      {!selecting &&
        !isVideo &&
        faceOverlayMode !== "none" &&
        personLabelsReady &&
        sourceSize &&
        previewSize &&
        (() => {
          const visibleFaces = img.faces.filter(
            (face) => faceOverlayMode === "all" || Boolean(face.person_name),
          );
          // Many unnamed faces would cover each other with identical labels: one chip counts them.
          const collapsed = collapsedUnnamedFaces(visibleFaces);
          const lanes = assignLabelLanes(
            collapsed ? visibleFaces.filter((face) => !collapsed.has(face.id)) : visibleFaces,
            sourceSize.w,
            3,
            labelOf,
          );
          return (
            <>
              {visibleFaces.map((face) => (
                <FaceOverlay
                  key={face.id}
                  face={face}
                  naturalWidth={sourceSize.w}
                  naturalHeight={sourceSize.h}
                  stackIndex={lanes.get(face.id) ?? 0}
                  showLabel={!collapsed?.has(face.id)}
                  disabled={interactionsDisabled}
                  onNavigateToCluster={onNavigateToCluster}
                />
              ))}
              {collapsed && (
                <button
                  type="button"
                  className="hologram-count-chip"
                  disabled={interactionsDisabled}
                  aria-label={`${collapsed.size} Gesichter ohne Namen, ${img.filename || "Bild"} in Galerie öffnen`}
                  onClick={() => onOpen(img.id)}
                >
                  {collapsed.size} Gesichter
                </button>
              )}
            </>
          );
        })()}
    </div>
  );
});

/** Context menu entry for one photo; reads the live state from the favorites store. */
function SingleFavoriteMenuItem({
  image,
  onSelect,
}: {
  image: FaceImage;
  onSelect: (favorite: boolean) => void;
}) {
  const { favorite } = useFavorite(image.id, image.is_favorite);
  return (
    <button type="button" role="menuitem" tabIndex={-1} onClick={() => onSelect(!favorite)}>
      {favorite ? "Aus Favoriten entfernen" : "Als Favorit markieren"}
    </button>
  );
}

const ImageGrid: React.FC<ImageGridProps> = ({
  active,
  images,
  isLoading,
  interactionsDisabled,
  gallerySelectionStale,
  isUpdating,
  isStale = false,
  hasMore,
  hasUnloadedPhotos,
  totalPhotos,
  isLoadingMore,
  faceOverlayMode,
  gridSize,
  grouping = "none",
  onNavigateToCluster,
  onOpenPhotoMap,
  visualSearchScope,
  onGalleryOpenChange,
  galleryReturnFocusRef,
  onLoadMore,
  onImageGeometryNeeded,
  onImageDeleted,
  onManualFaceSaved,
  photoSelection,
  selectionActionsBlocked,
  onToggleSelection,
  onRemoveFromAlbum,
  onSelectShown,
  onEndSelection,
  onAddToAlbum,
  emptyState,
}) => {
  const [gallerySelection, setGallerySelection] = useState<{
    photo: FaceImage;
    index: number;
  } | null>(null);
  const galleryImageId = gallerySelection?.photo.id ?? null;
  const galleryReturnPhoto = useRef<number>();
  const openPhotoMap = useCallback(
    (id: number) => {
      galleryReturnPhoto.current = id;
      onOpenPhotoMap?.(id);
    },
    [onOpenPhotoMap],
  );
  const galleryOpenerId = useRef<number | null>(null);
  const [closingGalleryOpener, setClosingGalleryOpener] = useState<number | null>(null);
  const [focusedPhotoId, setFocusedPhotoId] = useState<number | null>(null);
  const listedGalleryIndex =
    galleryImageId === null ? -1 : images.findIndex((image) => image.id === galleryImageId);
  const retainedGalleryPhoto = listedGalleryIndex < 0 ? gallerySelection : null;
  const galleryIndex = retainedGalleryPhoto
    ? Math.min(retainedGalleryPhoto.index, images.length)
    : listedGalleryIndex;
  const galleryImages = useMemo(() => {
    if (!retainedGalleryPhoto) return images;
    // Keep the open photo in the modal sequence without putting it back in the filtered grid.
    return [
      ...images.slice(0, galleryIndex),
      retainedGalleryPhoto.photo,
      ...images.slice(galleryIndex),
    ];
  }, [galleryIndex, images, retainedGalleryPhoto]);
  const returningToGallery = galleryReturnPhoto.current === galleryImageId;
  const galleryOpen =
    active &&
    !gallerySelectionStale &&
    !isUpdating &&
    (listedGalleryIndex >= 0 || (retainedGalleryPhoto !== null && !returningToGallery));
  useEffect(() => {
    onGalleryOpenChange(galleryOpen);
    return () => onGalleryOpenChange(false);
  }, [galleryOpen, onGalleryOpenChange]);
  const [photoMenu, setPhotoMenu] = useState<{
    id: number;
    x: number;
    y: number;
    opener: HTMLElement;
  }>();
  const photoMenuRef = useRef<HTMLDivElement>(null);
  const menuImage = photoMenu && images.find((image) => image.id === photoMenu.id);
  const menuSelection = menuImage && photoSelection?.has(menuImage.id) ? photoSelection : undefined;
  const menuSelectionBlocked = Boolean(menuSelection) && selectionActionsBlocked;
  const dismissPhotoMenu = useCallback(
    (returnFocus = false) => {
      if (returnFocus) photoMenu?.opener.focus({ preventScroll: true });
      setPhotoMenu(undefined);
    },
    [photoMenu],
  );

  useLayoutEffect(() => {
    if (!photoMenu) return;
    if (!active || interactionsDisabled || !menuImage) {
      setPhotoMenu(undefined);
      return;
    }
    photoMenuRef.current?.querySelector("button")?.focus({ preventScroll: true });
  }, [active, interactionsDisabled, menuImage?.id, photoMenu]);

  useEffect(() => {
    if (!photoMenu) return;
    const dismissOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !photoMenuRef.current?.contains(event.target))
        dismissPhotoMenu();
    };
    document.addEventListener("pointerdown", dismissOutside);
    window.addEventListener("resize", dismissPhotoMenuOnResize);
    function dismissPhotoMenuOnResize() {
      dismissPhotoMenu();
    }
    return () => {
      document.removeEventListener("pointerdown", dismissOutside);
      window.removeEventListener("resize", dismissPhotoMenuOnResize);
    };
  }, [dismissPhotoMenu, photoMenu]);

  const openPhotoMenu = (target: EventTarget | null, x?: number, y?: number) => {
    if (!active || interactionsDisabled || !(target instanceof Element)) return false;
    const card = target.closest<HTMLElement>("[data-image-id]");
    const opener = card?.querySelector<HTMLButtonElement>(".image-gallery-card__open");
    if (!card || !opener) return false;
    const bounds = opener.getBoundingClientRect();
    const scale = workspaceLayoutScale();
    const inline = (x ?? bounds.left) / scale;
    const block = (y ?? bounds.bottom) / scale;
    const id = Number(card.dataset.imageId);
    // Items are 36px high; the multi-selection entries add a row and may wrap.
    const menuHeight = photoSelection?.has(id) && photoSelection.size > 1 ? 330 : 265;
    setPhotoMenu({
      id,
      opener,
      x: Math.max(4, Math.min(inline, window.innerWidth / scale - 226)),
      y: Math.max(4, Math.min(block, window.innerHeight / scale - menuHeight)),
    });
    return true;
  };

  const currentImagesRef = useRef(images);
  const [fileActionMessage, setFileActionMessage] = useState<string | null>(null);
  const fileActionTimerRef = useRef<number | null>(null);
  const previews = useRef(new Map<string, CachedPreview>());
  const onLoadMoreRef = useRef(onLoadMore);
  const gridRef = useRef<HTMLDivElement | null>(null);
  const breakpointCols = BREAKPOINT_COLUMNS[gridSize];
  const [viewport, setViewport] = useState({ width: 0, bandTop: 0, height: 0, columns: 1 });
  const [previewRevision, updatePreviewRevision] = useState(0);
  const onPreviewRatioChanged = useCallback(() => updatePreviewRevision((value) => value + 1), []);
  // Every size uses the positioned grid: the DOM follows the list order, which is also the tab order.
  const positioned = useMemo(
    () =>
      viewport.width > 0
        ? positionPhotos(images, viewport.width, viewport.columns, previews.current, grouping)
        : null,
    [images, grouping, previewRevision, viewport.columns, viewport.width],
  );
  const windowPhotos = useMemo(() => {
    if (!positioned) return [];
    const overscan = Math.max(650, viewport.height);
    // Cover the whole band so the viewport and overscan stay filled until the next update.
    const visible = photosInWindow(
      positioned.columns,
      viewport.bandTop - overscan,
      viewport.bandTop + PHOTO_WINDOW_BAND + viewport.height + overscan,
    );
    const pinned = new Set([
      focusedPhotoId,
      galleryImageId === null ? closingGalleryOpener : galleryOpenerId.current,
    ]);
    // Tab and Shift+Tab continue in list order: keep the neighbours of the focused photo mounted, too.
    const focused = focusedPhotoId === null ? undefined : positioned.byId.get(focusedPhotoId);
    if (focused) {
      for (let offset = -FOCUS_NEIGHBOURS; offset <= FOCUS_NEIGHBOURS; offset += 1) {
        const neighbour = images[focused.index + offset];
        if (neighbour) pinned.add(neighbour.id);
      }
    }
    pinned.forEach((id) => {
      const photo = id === null ? undefined : positioned.byId.get(id);
      if (photo && !visible.includes(photo)) visible.push(photo);
    });
    return visible.sort((left, right) => left.index - right.index);
  }, [
    closingGalleryOpener,
    focusedPhotoId,
    galleryImageId,
    images,
    positioned,
    viewport.height,
    viewport.bandTop,
  ]);
  /** Class of the focused photo control that opened the gallery, or null when focus was elsewhere. */
  const galleryOpenedFromPhoto = useRef<string | null>(null);
  const openGallery = useCallback((id: number) => {
    const index = currentImagesRef.current.findIndex((image) => image.id === id);
    if (index < 0) return;
    galleryOpenerId.current = id;
    // Only a gallery opened from a focused photo hands focus back to a photo; otherwise the modal
    // restores focus to whatever had it before (for example a heading action).
    const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    galleryOpenedFromPhoto.current = active?.closest(`[data-image-id="${id}"]`)
      ? (active.classList[0] ?? null)
      : null;
    setGallerySelection({ photo: currentImagesRef.current[index], index });
  }, []);
  const galleryFocusPhoto = useRef<number | null>(null);
  const closeGallery = () => {
    // Focus returns to the photo shown last, not to the one that opened the gallery.
    // Keep that card mounted if it is outside the window.
    // When the gallery still shows the opener, the modal's own focus return is already right.
    const focusPhoto =
      galleryOpenedFromPhoto.current && galleryImageId !== galleryOpenerId.current
        ? galleryImageId
        : null;
    galleryFocusPhoto.current = focusPhoto;
    setClosingGalleryOpener(focusPhoto ?? galleryOpenerId.current);
    setGallerySelection(null);
  };
  useEffect(() => {
    const id = galleryFocusPhoto.current;
    if (galleryOpen || id === null) return;
    galleryFocusPhoto.current = null;
    // Runs after the modal's own cleanup, which focused the opener.
    const card = gridRef.current?.querySelector<HTMLElement>(`[data-image-id="${id}"]`);
    const control = galleryOpenedFromPhoto.current;
    (
      card?.querySelector<HTMLElement>(`.${CSS.escape(control ?? "image-gallery-card__open")}`) ??
      card?.querySelector<HTMLElement>(".image-gallery-card__open")
    )?.focus();
  }, [galleryOpen]);
  useEffect(() => {
    if (closingGalleryOpener !== null) setClosingGalleryOpener(null);
  }, [closingGalleryOpener]);

  useEffect(
    () => () => {
      if (fileActionTimerRef.current !== null) {
        window.clearTimeout(fileActionTimerRef.current);
      }
    },
    [],
  );

  useLayoutEffect(() => {
    currentImagesRef.current = images;
    onLoadMoreRef.current = onLoadMore;
    if (!gallerySelection) return;
    if (returningToGallery) {
      if (!active || gallerySelectionStale || isUpdating) return;
      galleryReturnPhoto.current = undefined;
    }
    if (gallerySelectionStale || isUpdating || (returningToGallery && listedGalleryIndex < 0)) {
      setGallerySelection(null);
      return;
    }
    const listedPhoto = images[listedGalleryIndex];
    if (
      listedPhoto &&
      (gallerySelection.photo !== listedPhoto || gallerySelection.index !== listedGalleryIndex)
    ) {
      setGallerySelection({ photo: listedPhoto, index: listedGalleryIndex });
    }
  }, [
    active,
    gallerySelection,
    gallerySelectionStale,
    images,
    isUpdating,
    listedGalleryIndex,
    onLoadMore,
    returningToGallery,
  ]);

  useEffect(() => {
    if (!galleryOpen || listedGalleryIndex >= 0 || galleryImageId === null) return;
    const request = new AbortController();
    // A photo can disappear from a refreshed page because its order or filter
    // membership changed. Only an authoritative detail 404 confirms deletion.
    void apiFetch(`${API_BASE}/images/${galleryImageId}/detail`, {
      signal: request.signal,
      cache: "no-store",
    })
      .then(async (response) => {
        if (!response.ok && response.status !== 404) return;
        const detail: FaceImage | null = response.ok ? await response.json() : null;
        if (request.signal.aborted) return;
        setGallerySelection((current) =>
          current?.photo.id !== galleryImageId
            ? current
            : detail
              ? { ...current, photo: detail }
              : null,
        );
      })
      .catch(() => {
        /* Keep the last photo when the detail request fails. */
      });
    return () => request.abort();
  }, [galleryImageId, galleryOpen, images, listedGalleryIndex]);

  useLayoutEffect(() => {
    if (!active) return;
    const grid = gridRef.current;
    const scrollContainer = grid?.closest<HTMLElement>(".page-content");
    if (!grid || !scrollContainer) return;
    let frame = 0;

    const check = () => {
      frame = 0;
      const scale = workspaceLayoutScale();
      const containerRect = scrollContainer.getBoundingClientRect();
      const viewportHeight = scrollContainer.clientHeight;
      const gridRect = grid.getBoundingClientRect();
      const top = (containerRect.top - gridRect.top) / scale;
      const breakpoint = Object.keys(breakpointCols)
        .map(Number)
        .filter((width) => window.innerWidth <= width)
        .sort((left, right) => left - right)[0];
      const columns = breakpointCols[breakpoint] ?? breakpointCols.default;
      const width = grid.clientWidth;
      const bandTop = photoWindowBand(top);
      setViewport((current) =>
        current.width === width &&
        current.bandTop === bandTop &&
        current.height === viewportHeight &&
        current.columns === columns
          ? current
          : { width, bandTop, height: viewportHeight, columns },
      );

      if (isLoading || isLoadingMore || !hasMore || !positioned) return;
      const gridRemaining = (gridRect.bottom - containerRect.bottom) / scale;
      const shortestColumnRemaining = positioned.shortestColumn - top - viewportHeight;
      if (
        shortestColumnRemaining <= viewportHeight * COLUMN_PRELOAD_VIEWPORTS ||
        gridRemaining <= viewportHeight * GRID_PRELOAD_VIEWPORTS
      ) {
        onLoadMoreRef.current();
      }
    };

    const scheduleCheck = () => {
      if (!frame) frame = window.requestAnimationFrame(check);
    };
    check();
    scrollContainer.addEventListener("scroll", scheduleCheck, { passive: true });
    window.addEventListener("resize", scheduleCheck);

    let resizeObserver: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(scheduleCheck);
      resizeObserver.observe(grid);
      resizeObserver.observe(scrollContainer);
    }

    return () => {
      scrollContainer.removeEventListener("scroll", scheduleCheck);
      window.removeEventListener("resize", scheduleCheck);
      resizeObserver?.disconnect();
      window.cancelAnimationFrame(frame);
    };
  }, [active, breakpointCols, hasMore, images.length, isLoading, isLoadingMore, positioned]);

  useEffect(() => {
    const image = images[listedGalleryIndex];
    if (active && image && needsImageGeometry(image)) onImageGeometryNeeded(image);
  }, [active, images, listedGalleryIndex, onImageGeometryNeeded]);

  const removeImage = async (imageId: number) => {
    await deleteImage(imageId);
    const currentImages = currentImagesRef.current;
    const deletedIndex = currentImages.findIndex((item) => item.id === imageId);
    setGallerySelection((current) => {
      if (current?.photo.id !== imageId) return current;
      const index =
        deletedIndex < 0
          ? Math.min(current.index, currentImages.length - 1)
          : deletedIndex === currentImages.length - 1
            ? deletedIndex - 1
            : deletedIndex + 1;
      const photo = currentImages[index];
      return photo ? { photo, index } : null;
    });
    onImageDeleted(imageId);
  };

  const showFileActionMessage = useCallback((message: string) => {
    setFileActionMessage(message);
    if (fileActionTimerRef.current !== null) {
      window.clearTimeout(fileActionTimerRef.current);
    }
    fileActionTimerRef.current = window.setTimeout(() => setFileActionMessage(null), 2400);
  }, []);

  const copyImagePath = useCallback(
    async (event: React.MouseEvent<HTMLButtonElement>, image: FaceImage) => {
      event.preventDefault();
      event.stopPropagation();
      try {
        await copyTextToClipboard(image.image_path);
        showFileActionMessage("Dateipfad kopiert");
      } catch (error) {
        showFileActionMessage(
          error instanceof Error ? error.message : "Dateipfad konnte nicht kopiert werden",
        );
      }
    },
    [showFileActionMessage],
  );

  const revealImage = useCallback(
    async (event: React.MouseEvent<HTMLButtonElement>, image: FaceImage) => {
      event.preventDefault();
      event.stopPropagation();
      try {
        await openImageLocation(image.id, image.image_path);
        showFileActionMessage("Dateispeicherort geöffnet");
      } catch (error) {
        showFileActionMessage(
          error instanceof Error ? error.message : "Dateispeicherort konnte nicht geöffnet werden",
        );
      }
    },
    [showFileActionMessage],
  );

  const changeFavorites = useCallback(
    async (ids: number[], favorite: boolean) => {
      try {
        const count = new Set(ids).size;
        const result = await updateFavoritesChunked(ids, favorite);
        if (result.changedLibrary) return;
        if (result.confirmed !== count) {
          showFileActionMessage(favoriteResultMessage(result, count));
          return;
        }
        showFileActionMessage(
          count === 1
            ? favorite
              ? "Als Favorit markiert"
              : "Aus Favoriten entfernt"
            : `${count.toLocaleString("de-DE")} Fotos ${favorite ? "zu Favoriten hinzugefügt" : "aus Favoriten entfernt"}`,
        );
      } catch (error) {
        showFileActionMessage(
          error instanceof Error
            ? error.message
            : "Die Favoriten konnten nicht gespeichert werden.",
        );
      }
    },
    [showFileActionMessage],
  );

  if (isLoading) {
    return (
      <div
        ref={gridRef}
        className="image-grid-placeholder"
        aria-hidden="true"
        style={{
          gridTemplateColumns: `repeat(${viewport.columns}, minmax(0, 1fr))`,
          gap: CARD_GAP,
        }}
      >
        {Array.from({ length: viewport.columns * 3 }, (_, index) => (
          <div key={index} className="loading-placeholder" />
        ))}
      </div>
    );
  }

  if (images.length === 0) {
    return (
      <div className="empty-image-state">
        <span className="folder-icon" aria-hidden="true" />
        <h3>{emptyState?.title ?? "Keine Bilder in dieser Auswahl"}</h3>
        {(!emptyState || emptyState.text) && (
          <p>{emptyState?.text ?? "Ändere die aktiven Filter, um andere Bilder zu sehen."}</p>
        )}
      </div>
    );
  }

  const renderCard = (img: FaceImage) => {
    const previewUrl = imageThumbnailUrl(img);
    return (
      <ImageCard
        key={previewUrl}
        img={img}
        previewUrl={previewUrl}
        active={active}
        interactionsDisabled={interactionsDisabled}
        faceOverlayMode={faceOverlayMode}
        onNavigateToCluster={onNavigateToCluster}
        onImageGeometryNeeded={onImageGeometryNeeded}
        onOpen={openGallery}
        onTogglePhoto={onToggleSelection}
        selecting={photoSelection !== undefined}
        selected={photoSelection?.has(img.id) ?? false}
        copyImagePath={copyImagePath}
        revealImage={revealImage}
        previews={previews.current}
        onPreviewRatioChanged={onPreviewRatioChanged}
      />
    );
  };

  return (
    <>
      <div
        ref={gridRef}
        className={`image-grid-viewport${isStale ? " image-grid-viewport--stale" : ""}`}
        aria-busy={isUpdating || isLoadingMore || isStale}
        onContextMenu={(event) => {
          if (openPhotoMenu(event.target, event.clientX, event.clientY)) event.preventDefault();
        }}
        onKeyDown={(event) => {
          if (event.defaultPrevented || interactionsDisabled) return;
          if (
            (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) &&
            openPhotoMenu(event.target)
          ) {
            event.preventDefault();
          } else if (
            (event.ctrlKey || event.metaKey) &&
            !event.altKey &&
            event.key.toLowerCase() === "a" &&
            event.target instanceof Element &&
            event.target.closest("[data-image-id]")
          ) {
            event.preventDefault();
            onSelectShown();
          } else if (photoSelection && event.key === "Escape") {
            event.preventDefault();
            onEndSelection();
          }
        }}
        onFocusCapture={(event) => {
          const photo = (event.target as HTMLElement).closest<HTMLElement>("[data-image-id]");
          if (!photo) return;
          setFocusedPhotoId(Number(photo.dataset.imageId));
          if (
            !photoSelection ||
            !(event.target instanceof HTMLElement) ||
            !event.target.matches(":focus-visible")
          )
            return;
          const viewport = event.currentTarget.closest<HTMLElement>(".page-content");
          const toolbar = viewport?.querySelector<HTMLElement>(".photo-selection-toolbar");
          if (!viewport || !toolbar || getComputedStyle(toolbar).position !== "sticky") return;
          const panelTop = viewport.getBoundingClientRect().top;
          const toolbarBounds = toolbar.getBoundingClientRect();
          if (
            toolbarBounds.top <= panelTop + 1 &&
            event.target.getBoundingClientRect().top < toolbarBounds.bottom
          ) {
            event.target.scrollIntoView({ block: "nearest" });
          }
        }}
        onBlurCapture={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setFocusedPhotoId(null);
        }}
      >
        <div className="image-window" style={{ height: positioned?.height }}>
          {positioned &&
            windowPhotos.map(({ image, column, top, heading }) => (
              <React.Fragment key={image.id}>
                {heading && (
                  <h2
                    className="image-window__heading"
                    style={{ top: top - GROUP_HEADER_HEIGHT, height: GROUP_HEADER_HEIGHT }}
                    title={heading}
                  >
                    <span>{heading}</span>
                  </h2>
                )}
                <div
                  className="image-window__card"
                  style={{
                    top,
                    left: column * (positioned.columnWidth + CARD_GAP),
                    width: positioned.columnWidth,
                  }}
                >
                  {renderCard(image)}
                </div>
              </React.Fragment>
            ))}
        </div>
        {photoMenu && menuImage && active && !interactionsDisabled && (
          <div
            ref={photoMenuRef}
            className="photo-context-menu"
            role="menu"
            aria-label="Fotoaktionen"
            style={{ left: photoMenu.x, top: photoMenu.y }}
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget)) dismissPhotoMenu();
            }}
            onKeyDown={(event) => {
              const items = [
                ...event.currentTarget.querySelectorAll<HTMLButtonElement>("button:not(:disabled)"),
              ];
              const index = items.indexOf(document.activeElement as HTMLButtonElement);
              switch (event.key) {
                case "Escape":
                  dismissPhotoMenu(true);
                  break;
                case "ArrowDown":
                  items[(index + 1) % items.length]?.focus();
                  break;
                case "ArrowUp":
                  items[(index - 1 + items.length) % items.length]?.focus();
                  break;
                case "Home":
                  items[0]?.focus();
                  break;
                case "End":
                  items[items.length - 1]?.focus();
                  break;
                default:
                  return;
              }
              event.preventDefault();
              event.stopPropagation();
            }}
          >
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              onClick={() => {
                dismissPhotoMenu(true);
                openGallery(menuImage.id);
              }}
            >
              In Galerie öffnen
            </button>
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              disabled={menuSelectionBlocked}
              onClick={() => {
                dismissPhotoMenu(true);
                onAddToAlbum(menuSelection ? [...menuSelection] : [menuImage.id]);
              }}
            >
              {menuSelection && menuSelection.size > 1
                ? `${menuSelection.size.toLocaleString("de-DE")} Fotos zum Album hinzufügen`
                : "Zum Album hinzufügen"}
            </button>
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              onClick={(event) => {
                dismissPhotoMenu(true);
                void revealImage(event, menuImage);
              }}
            >
              Im Ordner anzeigen
            </button>
            {menuSelection && menuSelection.size > 1 ? (
              <>
                <button
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  disabled={menuSelectionBlocked}
                  onClick={() => {
                    dismissPhotoMenu(true);
                    void changeFavorites([...menuSelection], true);
                  }}
                >{`Auswahl zu Favoriten hinzufügen (${menuSelection.size.toLocaleString("de-DE")})`}</button>
                <button
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  disabled={menuSelectionBlocked}
                  onClick={() => {
                    dismissPhotoMenu(true);
                    void changeFavorites([...menuSelection], false);
                  }}
                >{`Auswahl aus Favoriten entfernen (${menuSelection.size.toLocaleString("de-DE")})`}</button>
              </>
            ) : (
              <SingleFavoriteMenuItem
                image={menuImage}
                onSelect={(favorite) => {
                  dismissPhotoMenu(true);
                  void changeFavorites([menuImage.id], favorite);
                }}
              />
            )}
            {onRemoveFromAlbum && (
              <button
                type="button"
                role="menuitem"
                tabIndex={-1}
                disabled={menuSelectionBlocked}
                onClick={() => {
                  dismissPhotoMenu(true);
                  onRemoveFromAlbum(menuSelection ? [...menuSelection] : [menuImage.id]);
                }}
              >
                {menuSelection && menuSelection.size > 1
                  ? `${menuSelection.size.toLocaleString("de-DE")} Fotos aus Album entfernen`
                  : "Aus Album entfernen"}
              </button>
            )}
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              onClick={(event) => {
                dismissPhotoMenu(true);
                void copyImagePath(event, menuImage);
              }}
            >
              Dateipfad kopieren
            </button>
          </div>
        )}
      </div>

      {fileActionMessage && (
        <div className="image-grid-file-toast" role="status">
          {fileActionMessage}
        </div>
      )}

      {hasMore && (
        <div className="image-grid-status">
          <button
            type="button"
            className="secondary-button"
            aria-disabled={isLoadingMore || interactionsDisabled}
            onClick={() => {
              if (!isLoadingMore && !interactionsDisabled) onLoadMore();
            }}
          >
            {isLoadingMore ? "Weitere Bilder werden geladen …" : "Weitere Bilder laden"}
          </button>
        </div>
      )}

      {galleryOpen && (
        <FullscreenImageGallery
          images={galleryImages}
          activeIndex={galleryIndex}
          hasMorePhotos={hasUnloadedPhotos}
          totalPhotos={totalPhotos}
          onNavigateToCluster={(clusterId, personName, groupKey, assignmentFaceId) => {
            const photoId = galleryImageId ?? undefined;
            galleryReturnPhoto.current = photoId;
            onNavigateToCluster(clusterId, personName, groupKey, assignmentFaceId, photoId);
          }}
          onOpenPhotoMap={onOpenPhotoMap ? openPhotoMap : undefined}
          visualSearchScope={visualSearchScope}
          onChange={(index) => {
            const photo = galleryImages[index];
            if (photo) setGallerySelection({ photo, index });
          }}
          onClose={closeGallery}
          returnFocusRef={galleryReturnFocusRef}
          onDelete={(image) => removeImage(image.id)}
          onManualFaceSaved={onManualFaceSaved}
        />
      )}
    </>
  );
};

export default ImageGrid;
