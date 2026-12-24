import React, {
  Suspense,
  lazy,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import { useUiPreferences } from "../../hooks/useUiPreferences";
import {
  fetchImageMotionDetails,
  faceCropUrl,
  fetchImageDetail,
  imageDisplayUrl,
  imageThumbnailUrl,
  openImageLocation,
  type FaceImage,
  type ImageMotionDetails,
  type MediaType,
} from "../../utils/api";
import { photoMediaRequestEpoch, subscribeToPhotoSourceRecovery } from "../../utils/events";
import { pathBasename } from "../../utils/pathDisplay";
import FaceOverlay, { type NavigateToFaceGroup } from "./FaceOverlay";
import { imageAspectRatiosMatch } from "../../utils/imageGeometry";
import { faceLabelText } from "../../utils/faceLabels";
import GalleryFaceEditor from "./GalleryFaceEditor";
import { FaceVisibility, useFaceVisibility } from "./FaceVisibility";
import { personAccessibleName } from "../../utils/personNameCore";
import { usePersonLabeler, usePersonStoreReady } from "../../utils/personNames";
import { copyTextToClipboard } from "../../utils/clipboard";
import { lanApi } from "../layout/LanAccessButton";
import type { NormalizedFaceRectangle, SavedManualFace } from "../../utils/manualFaces";
import { ActionButton } from "../shared/ActionButton";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import AlbumPickerDialog from "../shared/AlbumPickerDialog";
import ManualFaceEditor, { type ManualFaceEditorSource } from "./ManualFaceEditor";
import { fetchMapSelection, hasMapCoordinates } from "../map/mapData";
import type { VisualSearchScope } from "../visual-search/VisualSearchDialog";
import { VisualSearchNavigationContext } from "../visual-search/VisualSearchNavigation";
import FavoriteToggle from "../shared/FavoriteToggle";
import { isFavorite, toggleFavorite } from "../../utils/favorites";
import GalleryMotion, { formatMediaTime } from "./GalleryMotion";
import "./FullscreenImageGallery.css";

// React 18.2 warns about the camelCase `fetchPriority` prop; the lowercase attribute is passed to the DOM unchanged.
const HIGH_FETCH_PRIORITY = { fetchpriority: "high" } as React.ImgHTMLAttributes<HTMLImageElement>;

const VisualSearchDialog = lazy(() => import("../visual-search/VisualSearchDialog"));

interface GalleryFace {
  id: number;
  bbox_x: number;
  bbox_y: number;
  bbox_w: number;
  bbox_h: number;
  cluster_id: number | null;
  person_name: string | null;
  review_status: "active" | "unknown_person" | "not_face";
  video_time_ms?: number | null;
}

interface GalleryLocation {
  path: string;
  filename: string;
  directory: string;
}

interface GalleryMediaSize {
  width: number;
  height: number;
}

interface GalleryMediaState {
  url: string;
  originalSize?: GalleryMediaSize;
  originalUnavailable?: boolean;
  retryingOriginal?: boolean;
  originalRetry?: number;
  originalFailureEpoch?: number;
  preview?: GalleryMediaSize | "error";
  previewRetry?: number;
}

interface GalleryManualFace {
  mediaUrl: string;
  id: number;
  clusterId: number;
  name: string;
  rectangle: NormalizedFaceRectangle;
}

export interface GalleryImage {
  id: number;
  content_hash?: string | null;
  thumbnail_version?: string | null;
  image_path: string;
  filename?: string;
  directory?: string;
  image_width?: number | null;
  image_height?: number | null;
  media_type?: MediaType;
  duration_ms?: number | null;
  /** Capture date as stored in the library. */
  created_at?: string | null;
  location_count: number;
  locations: GalleryLocation[];
  faces: GalleryFace[];
  face_analysis_pending?: boolean;
  /** Loaded favorite state; live changes come from the favorites store. */
  is_favorite?: boolean;
}

export type FaceGalleryArchiveReason = "mark_unknown_person" | "mark_not_face";

interface FullscreenImageGalleryProps {
  images: GalleryImage[];
  activeIndex: number;
  hasMorePhotos?: boolean;
  /** Total number of photos in the result when known (may exceed the loaded images). */
  totalPhotos?: number;
  onNavigateToCluster: NavigateToFaceGroup;
  onChange: (index: number) => void;
  onClose: () => void;
  closeLabel?: string;
  returnFocusRef?: RefObject<HTMLElement>;
  onDelete?: (image: GalleryImage) => Promise<void>;
  onManualFaceSaved?: (detail: FaceImage, faceId: number) => void;
  onOpenPhotoMap?: (id: number) => void;
  visualSearchScope?: VisualSearchScope;
  preferredPersonName?: string;
  /** Optional external sequence, e.g. all face crops in one group. */
  sequence?: {
    activeIndex: number;
    length: number;
    onChange: (index: number) => void;
    wrap?: boolean;
    highlightedFaceId?: number;
    itemLabel?: string;
    contextLabel?: string;
    groupLabel?: string;
    loading?: boolean;
    error?: string | null;
    onRetry?: () => void;
    /** Opens the caller's guarded picker for the highlighted face, never for the whole photo. */
    onAssignFace?: () => void;
    assignmentDialogOpen?: boolean;
    assignmentBusy?: boolean;
    assignmentNotice?: string;
    onArchiveFace?: (reason: FaceGalleryArchiveReason) => void;
    archiveBusy?: boolean;
  };
}

async function imageBlobAsPng(source: Blob) {
  const bitmap = await createImageBitmap(source);
  const canvas = document.createElement("canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const context = canvas.getContext("2d");
  if (!context) {
    bitmap.close();
    throw new Error("Canvas wird nicht unterstützt.");
  }
  context.drawImage(bitmap, 0, 0);
  bitmap.close();

  return await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error("PNG-Konvertierung fehlgeschlagen."))),
      "image/png",
    );
  });
}

function formatCoordinates(latitude: number, longitude: number) {
  const part = (value: number, positive: string, negative: string) =>
    `${Math.abs(value).toLocaleString("de-DE", { maximumFractionDigits: 4 })}° ${value >= 0 ? positive : negative}`;
  return `${part(latitude, "N", "S")}, ${part(longitude, "O", "W")}`;
}

function closeActionMenu(menu: HTMLDetailsElement | null, restoreFocus = false) {
  if (!menu?.open) return false;
  menu.open = false;
  if (restoreFocus) menu.querySelector("summary")?.focus({ preventScroll: true });
  return true;
}

const FullscreenImageGallery: React.FC<FullscreenImageGalleryProps> = ({
  images,
  activeIndex,
  hasMorePhotos = false,
  totalPhotos,
  onNavigateToCluster,
  onChange,
  onClose,
  closeLabel = "Galerie schließen",
  returnFocusRef,
  onDelete,
  onManualFaceSaved,
  onOpenPhotoMap,
  visualSearchScope,
  preferredPersonName,
  sequence,
}) => {
  const [message, setMessage] = useState("");
  const faceOverlayMode = useFaceVisibility();
  const [media, setMedia] = useState<GalleryMediaState | null>(null);
  const [motionFrame, setMotionFrame] = useState<{
    key: string;
    timeMs: number;
    width: number;
    height: number;
  }>();
  const [stageSize, setStageSize] = useState({ width: 0, height: 0 });
  const [isDeleting, setIsDeleting] = useState(false);
  const [photoToDelete, setPhotoToDelete] = useState<GalleryImage>();
  const [albumPhotoId, setAlbumPhotoId] = useState<number>();
  const [showVisualSearch, setShowVisualSearch] = useState(false);
  const openVisualPhotos = useContext(VisualSearchNavigationContext);
  const [faceEditor, setFaceEditor] = useState<ManualFaceEditorSource & { mediaUrl: string }>();
  const [manualFaces, setManualFaces] = useState<GalleryManualFace[]>([]);
  const stageRef = useRef<HTMLDivElement>(null);
  const originalRef = useRef<HTMLImageElement>(null);
  const previewRef = useRef<HTMLImageElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const detailsToggle = useRef<HTMLButtonElement>(null);
  const photoActions = useRef<HTMLDetailsElement>(null);
  const faceArchiveActions = useRef<HTMLDetailsElement>(null);
  const visualSearchToggle = useRef<HTMLButtonElement>(null);
  const restoreVisualSearchFocus = useRef(false);
  const assignFaceButton = useRef<HTMLButtonElement>(null);
  const assignmentWasOpen = useRef(false);
  const detailsId = useId();
  const {
    values: {
      photo_gallery_details_open: rememberDetails,
      photo_gallery_details_width: detailsWidth,
    },
    setPreference,
  } = useUiPreferences();
  const [detailsOpen, setDetailsOpen] = useState(rememberDetails);
  useModalFocus(
    dialogRef,
    onClose,
    !isDeleting,
    true,
    undefined,
    () => {
      if (closeActionMenu(faceArchiveActions.current, true)) return true;
      if (closeActionMenu(photoActions.current, true)) return true;
      if (!detailsOpen) return false;
      setDetailsOpen(false);
      detailsToggle.current?.focus();
      return true;
    },
    returnFocusRef,
  );
  useLayoutEffect(() => {
    // The lazy dialog mounts after the gallery becomes inert, so it cannot capture its opener.
    if (showVisualSearch || !restoreVisualSearchFocus.current) return;
    restoreVisualSearchFocus.current = false;
    visualSearchToggle.current?.focus({ preventScroll: true });
  }, [showVisualSearch]);
  const assignmentDialogOpen = sequence?.assignmentDialogOpen;
  useLayoutEffect(() => {
    if (assignmentWasOpen.current && !assignmentDialogOpen) {
      const opener = assignFaceButton.current;
      (opener && !opener.disabled ? opener : dialogRef.current)?.focus({ preventScroll: true });
    }
    assignmentWasOpen.current = Boolean(assignmentDialogOpen);
  }, [assignmentDialogOpen]);
  const [previewFaceId, setPreviewFaceId] = useState<number>();
  const [editing, setEditing] = useState<{ image: GalleryImage; face: GalleryFace }>();
  const [correction, setCorrection] = useState<{ source: GalleryImage; detail: FaceImage }>();
  const source = images[activeIndex];
  const image = correction?.source === source ? correction.detail : source;
  const [legacyMotion, setLegacyMotion] = useState<{ id: number; details: ImageMotionDetails }>();
  const isVideo = image.media_type === "video";
  const probeLegacyGif =
    image.media_type !== "animated_gif" && /\.gif$/i.test(image.filename ?? image.image_path);
  useEffect(() => {
    if (!probeLegacyGif) return;
    const request = new AbortController();
    void fetchImageMotionDetails(image.id, request.signal)
      .then((details) => {
        if (!request.signal.aborted) setLegacyMotion({ id: image.id, details });
      })
      .catch(() => undefined);
    return () => request.abort();
  }, [image.id, probeLegacyGif]);
  const legacyDetails = legacyMotion?.id === image.id ? legacyMotion.details : undefined;
  const isGif = image.media_type === "animated_gif" || (legacyDetails?.frame_count ?? 0) > 1;
  const motion = isVideo || isGif;
  const motionKey = `${image.id}:${sequence?.highlightedFaceId ?? ""}`;
  // Returning to a clip mounts a new player, initially showing only its poster.
  if (motionFrame && (!motion || motionFrame.key !== motionKey)) setMotionFrame(undefined);
  const pausedMotionFrame = motionFrame?.key === motionKey ? motionFrame : undefined;
  const reportMotionFrame = useCallback(
    (frame: Omit<NonNullable<typeof motionFrame>, "key"> | null) => {
      setMotionFrame(frame ? { ...frame, key: motionKey } : undefined);
    },
    [motionKey],
  );
  const initialMotionFace = image.faces.find(
    (face) =>
      face.video_time_ms != null &&
      (sequence?.highlightedFaceId !== undefined
        ? face.id === sequence.highlightedFaceId
        : preferredPersonName && face.person_name === preferredPersonName),
  );
  // Coordinates per photo, looked up once per gallery visit. `null` marks a photo without GPS data.
  const knownLocations = useRef(new Map<number, { latitude: number; longitude: number } | null>());
  const [, setLocationsKnown] = useState(0);
  useEffect(() => {
    if (!onOpenPhotoMap || knownLocations.current.has(image.id)) return;
    const controller = new AbortController();
    const id = image.id;
    // Debounced so that holding an arrow key does not send one request per photo.
    const timer = window.setTimeout(() => {
      void fetchMapSelection({ image_ids: [id] }, 1, null, controller.signal)
        .then(({ items }) => {
          if (controller.signal.aborted) return;
          const found = items.find((item) => item.id === id && hasMapCoordinates(item));
          knownLocations.current.set(
            id,
            found ? { latitude: found.latitude, longitude: found.longitude } : null,
          );
          setLocationsKnown((version) => version + 1);
        })
        .catch(() => {});
    }, 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [image.id, onOpenPhotoMap]);
  const photoLocation = onOpenPhotoMap
    ? (knownLocations.current.get(image.id) ?? undefined)
    : undefined;
  const [hintsOpen, setHintsOpen] = useState(false);
  const locationPaths =
    image.locations.length > 0
      ? image.locations.map((location) => location.path)
      : [image.image_path].filter(Boolean);
  const { image_width: imageWidth, image_height: imageHeight } = image;
  const capturedAt = image.created_at ? new Date(image.created_at) : undefined;
  const capturedLabel =
    capturedAt && Number.isFinite(capturedAt.getTime())
      ? capturedAt.toLocaleString("de-DE", { dateStyle: "medium", timeStyle: "short" })
      : undefined;
  const originalUrl = imageDisplayUrl(image.id);
  // A return to a photo starts a new visit even if the intervening photo
  // had not finished loading before the user navigated back.
  if (media && media.url !== originalUrl) setMedia(null);
  const activeMedia = media?.url === originalUrl ? media : null;
  const originalUnavailable = activeMedia?.originalUnavailable ?? false;
  const originalSrc = imageDisplayUrl(image.id, activeMedia?.originalRetry);
  const previewSrc = imageThumbnailUrl(image, activeMedia?.previewRetry);
  const originalRequestEpoch = useMemo(() => photoMediaRequestEpoch(), [originalSrc]);
  const originalSize = originalUnavailable ? undefined : activeMedia?.originalSize;
  const previewSize = activeMedia?.preview === "error" ? undefined : activeMedia?.preview;
  const activeSize = motion
    ? pausedMotionFrame
    : (originalSize ?? (originalUnavailable ? previewSize : undefined));
  const matchingGeometry = Boolean(
    imageWidth &&
    imageHeight &&
    activeSize &&
    imageAspectRatiosMatch(imageWidth, imageHeight, activeSize.width, activeSize.height),
  );
  const canUsePreview =
    originalUnavailable && Boolean(previewSize && image.content_hash && matchingGeometry);
  const canMarkFace =
    !motion &&
    !isDeleting &&
    !sequence?.loading &&
    !activeMedia?.retryingOriginal &&
    (Boolean(originalSize) || canUsePreview);
  const nestedDialogOpen =
    editing !== undefined ||
    photoToDelete !== undefined ||
    albumPhotoId !== undefined ||
    faceEditor !== undefined ||
    showVisualSearch ||
    Boolean(assignmentDialogOpen);
  const updateMedia = useCallback(
    (change: Omit<GalleryMediaState, "url">) => {
      setMedia((current) => ({
        ...(current?.url === originalUrl ? current : { url: originalUrl }),
        ...change,
      }));
    },
    [originalUrl],
  );
  useEffect(() => {
    if (
      !activeMedia?.originalUnavailable ||
      activeMedia.retryingOriginal ||
      activeMedia.originalFailureEpoch === undefined
    )
      return;
    return subscribeToPhotoSourceRecovery(
      [image.image_path, ...image.locations.map((location) => location.path)],
      activeMedia.originalFailureEpoch,
      () => {
        updateMedia({
          originalRetry: Math.max(Date.now(), (activeMedia.originalRetry ?? 0) + 1),
          retryingOriginal: true,
          ...(activeMedia.preview === "error"
            ? {
                previewRetry: Math.max(Date.now(), (activeMedia.previewRetry ?? 0) + 1),
                preview: undefined,
              }
            : {}),
        });
      },
    );
  }, [activeMedia, image, updateMedia]);
  const originalFailed = (element: HTMLImageElement) => {
    if (element === originalRef.current)
      updateMedia({
        originalSize: undefined,
        originalUnavailable: true,
        retryingOriginal: false,
        originalFailureEpoch: originalRequestEpoch,
      });
  };
  const navigationIndex = sequence?.activeIndex ?? activeIndex;
  const navigationLength = sequence?.length ?? images.length;

  const move = useCallback(
    (direction: number) => {
      if (
        isDeleting ||
        nestedDialogOpen ||
        navigationLength < 2 ||
        sequence?.loading ||
        sequence?.archiveBusy
      )
        return;
      const target = navigationIndex + direction;
      if (sequence?.wrap === false && (target < 0 || target >= navigationLength)) return;
      closeActionMenu(
        faceArchiveActions.current,
        faceArchiveActions.current?.contains(document.activeElement),
      );
      closeActionMenu(photoActions.current, photoActions.current?.contains(document.activeElement));
      const nextIndex = (target + navigationLength) % navigationLength;
      if (sequence) {
        sequence.onChange(nextIndex);
      } else {
        onChange(nextIndex);
      }
      setMessage("");
    },
    [isDeleting, navigationIndex, navigationLength, nestedDialogOpen, onChange, sequence],
  );

  useLayoutEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;

    const updateStageSize = (width: number, height: number) => {
      setStageSize((current) =>
        current.width === width && current.height === height ? current : { width, height },
      );
    };
    const styles = window.getComputedStyle(stage);
    updateStageSize(
      Math.max(
        0,
        stage.clientWidth - parseFloat(styles.paddingLeft) - parseFloat(styles.paddingRight),
      ),
      Math.max(
        0,
        stage.clientHeight - parseFloat(styles.paddingTop) - parseFloat(styles.paddingBottom),
      ),
    );
    const observer = new ResizeObserver(([entry]) =>
      updateStageSize(entry.contentRect.width, entry.contentRect.height),
    );
    observer.observe(stage);
    return () => observer.disconnect();
  }, []);

  // The pending preview is visual feedback only. Its dimensions do not
  // authorize interaction with face coordinates while the original is loading.
  const displaySize = originalSize ?? previewSize ?? { width: 0, height: 0 };
  const scale =
    displaySize.width && displaySize.height
      ? Math.min(stageSize.width / displaySize.width, stageSize.height / displaySize.height)
      : 0;
  const renderedSize = {
    width: displaySize.width * scale,
    height: displaySize.height * scale,
  };
  const photoLabel = image.filename || pathBasename(image.image_path) || "Foto";

  const copyImage = async () => {
    try {
      if (!navigator.clipboard || typeof ClipboardItem === "undefined") {
        throw new Error("Die Bild-Zwischenablage wird von diesem Browser nicht unterstützt.");
      }
      const response = await fetch(imageDisplayUrl(image.id));
      if (!response.ok) throw new Error("Das Bild konnte nicht geladen werden.");
      const png = await imageBlobAsPng(await response.blob());
      await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
      setMessage("Bild kopiert");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Kopieren fehlgeschlagen");
    }
  };

  const revealImage = async (path: string) => {
    try {
      await openImageLocation(image.id, path);
      setMessage("Dateispeicherort geöffnet");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Öffnen fehlgeschlagen");
    }
  };

  const copyImagePath = async (path: string) => {
    try {
      await copyTextToClipboard(path);
      setMessage("Dateipfad kopiert");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Dateipfad konnte nicht kopiert werden");
    }
  };

  const removeCurrentImage = async () => {
    if (!onDelete || !photoToDelete || isDeleting) return;
    setIsDeleting(true);
    try {
      await onDelete(photoToDelete);
      setDetailsOpen(false);
      setMessage("Foto aus der Bibliothek entfernt.");
    } finally {
      setIsDeleting(false);
    }
  };

  const markFace = () => {
    if (!canMarkFace) return;
    const existing =
      imageWidth && imageHeight && matchingGeometry
        ? image.faces
            .filter((face) => face.review_status !== "not_face")
            .map((face) => ({
              assigned: Boolean(face.person_name),
              x: face.bbox_x / imageWidth,
              y: face.bbox_y / imageHeight,
              width: face.bbox_w / imageWidth,
              height: face.bbox_h / imageHeight,
            }))
        : [];
    const represented = matchingGeometry
      ? new Set(image.faces.map((face) => face.id))
      : new Set<number>();
    for (const face of manualFaces) {
      if (face.mediaUrl === originalUrl && !represented.has(face.id))
        existing.push({ ...face.rectangle, assigned: true });
    }
    setFaceEditor({
      imageId: image.id,
      contentHash: image.content_hash,
      mediaUrl: originalUrl,
      allowSuggestions: !canUsePreview,
      label: image.filename || pathBasename(image.image_path) || "Foto",
      existing,
    });
  };

  const manualFaceSaved = (
    editor: NonNullable<typeof faceEditor>,
    face: SavedManualFace,
    name: string,
    rectangle: NormalizedFaceRectangle,
  ) => {
    setManualFaces((previous) => [
      ...previous,
      {
        mediaUrl: editor.mediaUrl,
        id: face.face_id,
        clusterId: face.cluster_id,
        name,
        rectangle,
      },
    ]);
    setFaceEditor(undefined);
    setMessage("Gesicht gespeichert");
    void fetchImageDetail(editor.imageId, undefined, { resolveGeometry: true })
      .then((detail) => {
        if (
          detail.id === editor.imageId &&
          detail.content_hash === editor.contentHash &&
          imageDisplayUrl(detail.id) === editor.mediaUrl
        ) {
          setCorrection({ source, detail });
          onManualFaceSaved?.(detail, face.face_id);
        }
      })
      .catch(() => {});
  };

  const labelOf = usePersonLabeler();
  const personLabelsReady = usePersonStoreReady();
  const renderedFaces: GalleryFace[] = [];
  if (matchingGeometry && imageWidth && imageHeight) {
    for (const face of image.faces) {
      if (
        motion &&
        ((face.video_time_ms == null && !isGif) ||
          !pausedMotionFrame ||
          pausedMotionFrame.timeMs !== (face.video_time_ms ?? 0))
      )
        continue;
      renderedFaces.push({
        ...face,
        bbox_x: face.bbox_x / imageWidth,
        bbox_y: face.bbox_y / imageHeight,
        bbox_w: face.bbox_w / imageWidth,
        bbox_h: face.bbox_h / imageHeight,
      });
    }
  }
  for (const face of manualFaces) {
    if (face.mediaUrl !== originalUrl || image.faces.some((visible) => visible.id === face.id))
      continue;
    renderedFaces.push({
      id: face.id,
      cluster_id: face.clusterId,
      person_name: face.name,
      review_status: "active",
      bbox_x: face.rectangle.x,
      bbox_y: face.rectangle.y,
      bbox_w: face.rectangle.width,
      bbox_h: face.rectangle.height,
    });
  }
  const assignHighlightedFace = sequence?.onAssignFace;
  const visibleFaces =
    faceOverlayMode === "assigned"
      ? renderedFaces.filter((face) => face.person_name)
      : renderedFaces;
  const faceEditBusy =
    isDeleting ||
    nestedDialogOpen ||
    sequence?.loading ||
    sequence?.assignmentBusy ||
    sequence?.archiveBusy;
  const faceOverlays = faceOverlayMode !== "none" &&
    personLabelsReady &&
    !isDeleting &&
    (motion ? pausedMotionFrame : originalSize || canUsePreview) && (
      <FaceOverlay
        faces={visibleFaces}
        naturalWidth={1}
        naturalHeight={1}
        highlightedFaceId={sequence?.highlightedFaceId}
        previewFaceId={detailsOpen ? previewFaceId : undefined}
        disabled={faceEditBusy}
        onEdit={(id) => {
          const face = image.faces.find((item) => item.id === id);
          if (face) setEditing({ image, face });
          else setMessage("Öffne das Foto erneut, um die neue Zuordnung zu bearbeiten.");
        }}
      />
    );
  const highlightReady =
    faceOverlayMode !== "none" &&
    personLabelsReady &&
    (originalSize || canUsePreview || pausedMotionFrame) &&
    visibleFaces.some((face) => face.id === sequence?.highlightedFaceId);
  const archiveUnavailable =
    isDeleting || nestedDialogOpen || sequence?.loading || sequence?.archiveBusy || !highlightReady;
  const archiveHighlightedFace = (reason: FaceGalleryArchiveReason) => {
    if (archiveUnavailable) return;
    closeActionMenu(faceArchiveActions.current, true);
    sequence?.onArchiveFace?.(reason);
  };

  const wholePhotoTools = (
    <>
      {!motion && (
        <button
          type="button"
          disabled={!canMarkFace || nestedDialogOpen}
          onClick={markFace}
          title="Ein Gesicht auf diesem Foto markieren"
        >
          Gesicht markieren
        </button>
      )}
      <FavoriteToggle
        imageId={image.id}
        loaded={image.is_favorite}
        variant="toolbar"
        disabled={isDeleting || nestedDialogOpen || sequence?.loading}
      />
      <button
        type="button"
        disabled={isDeleting || nestedDialogOpen || sequence?.loading}
        onClick={() => setAlbumPhotoId(image.id)}
      >
        Zum Album
      </button>
      {!isVideo && (
        <button
          ref={visualSearchToggle}
          type="button"
          disabled={isDeleting || nestedDialogOpen || sequence?.loading}
          onClick={() => setShowVisualSearch(true)}
        >
          Ähnliche Fotos
        </button>
      )}
      {onOpenPhotoMap && photoLocation && !detailsOpen && (
        <button
          type="button"
          disabled={isDeleting || nestedDialogOpen || sequence?.loading}
          onClick={() => onOpenPhotoMap(image.id)}
        >
          Auf Karte zeigen
        </button>
      )}
    </>
  );

  return (
    <>
      <div
        ref={dialogRef}
        tabIndex={-1}
        className={`fullscreen-gallery${detailsOpen ? " fullscreen-gallery--with-details" : ""}`}
        data-details-width={detailsWidth}
        role="dialog"
        aria-modal="true"
        aria-label="Bildansicht"
        aria-hidden={nestedDialogOpen || undefined}
        aria-busy={isDeleting}
        {...(nestedDialogOpen ? { inert: "" } : {})}
        onKeyDown={(event) => {
          if (event.defaultPrevented) return;
          const target = event.target as HTMLElement;
          if (event.key.toLowerCase() === "f") {
            // Plain F toggles the favorite, but never while typing, in the
            // details panel, or inside another dialog above the gallery.
            if (
              event.ctrlKey ||
              event.altKey ||
              event.metaKey ||
              event.shiftKey ||
              event.nativeEvent.isComposing ||
              event.repeat ||
              isDeleting ||
              nestedDialogOpen ||
              sequence?.loading ||
              target.closest(
                'input, textarea, select, [contenteditable]:not([contenteditable="false"]), .gallery-details, .gallery-motion',
              ) ||
              target.closest('[aria-modal="true"]') !== event.currentTarget
            )
              return;
            event.preventDefault();
            const wasFavorite = isFavorite(image.id, image.is_favorite);
            toggleFavorite(image.id, image.is_favorite);
            setMessage(wasFavorite ? "Aus Favoriten entfernt" : "Zu Favoriten hinzugefügt");
            return;
          }
          if (
            (event.key !== "ArrowLeft" && event.key !== "ArrowRight") ||
            target.closest("select, .gallery-details, .gallery-motion")
          )
            return;
          event.preventDefault();
          move(event.key === "ArrowLeft" ? -1 : 1);
        }}
        onMouseDown={(event) => {
          if (!isDeleting && !nestedDialogOpen && event.target === event.currentTarget) onClose();
        }}
      >
        <header className="gallery-header">
          <div className="gallery-title">
            <strong>{image.filename || pathBasename(image.image_path)}</strong>
            {sequence?.contextLabel && sequence?.groupLabel && (
              <div className="gallery-sequence-context">
                <b>{sequence.contextLabel}</b>
                <span>Gesichtsgruppe: {sequence.groupLabel}</span>
              </div>
            )}
            <span>
              {sequence
                ? `${sequence.itemLabel || "Eintrag"} ${navigationIndex + 1} von ${navigationLength}`
                : isVideo
                  ? `Video · ${(navigationIndex + 1).toLocaleString("de-DE")} von ${(totalPhotos || navigationLength).toLocaleString("de-DE")}`
                  : hasMorePhotos
                    ? totalPhotos && totalPhotos > navigationLength
                      ? `Foto ${(navigationIndex + 1).toLocaleString("de-DE")} von ${totalPhotos.toLocaleString("de-DE")}`
                      : `Foto ${(navigationIndex + 1).toLocaleString("de-DE")} von mehr als ${navigationLength.toLocaleString("de-DE")}`
                    : `Foto ${navigationIndex + 1} von ${navigationLength}`}
              {image.location_count > 1 && ` · ${image.location_count} Speicherorte`}
            </span>
            {image.face_analysis_pending && <span>Gesichtsanalyse ausstehend</span>}
          </div>
          <div className="gallery-actions">
            <FaceVisibility />
            {assignHighlightedFace && sequence?.highlightedFaceId !== undefined && (
              <button
                ref={assignFaceButton}
                className="gallery-action--assign-face"
                type="button"
                aria-haspopup="dialog"
                title={
                  highlightReady
                    ? "Nur das markierte Gesicht zuweisen"
                    : "Das markierte Gesicht ist noch nicht sichtbar"
                }
                disabled={
                  isDeleting ||
                  nestedDialogOpen ||
                  sequence.loading ||
                  sequence.assignmentBusy ||
                  !highlightReady
                }
                onClick={() => {
                  setMessage("");
                  assignHighlightedFace();
                }}
              >
                Person zuweisen
              </button>
            )}
            {sequence?.onArchiveFace && (
              <details
                ref={faceArchiveActions}
                className="gallery-photo-actions gallery-face-archive"
                onBlur={(event) => {
                  if (!event.currentTarget.contains(event.relatedTarget))
                    closeActionMenu(event.currentTarget);
                }}
                onToggle={(event) => {
                  if (!event.currentTarget.open) return;
                  closeActionMenu(photoActions.current);
                  event.currentTarget.querySelector("button")?.focus({ preventScroll: true });
                }}
              >
                <summary
                  aria-label="Dieses Gesicht aussortieren"
                  aria-disabled={archiveUnavailable || undefined}
                  title={
                    highlightReady ? undefined : "Das markierte Gesicht ist noch nicht sichtbar"
                  }
                  onClick={(event) => {
                    if (archiveUnavailable) event.preventDefault();
                  }}
                >
                  Aussortieren
                </summary>
                <div role="group" aria-label="Dieses Gesicht aussortieren">
                  <button
                    type="button"
                    disabled={archiveUnavailable}
                    onClick={() => archiveHighlightedFace("mark_unknown_person")}
                  >
                    Als unbekannte Person aussortieren
                  </button>
                  <button
                    type="button"
                    disabled={archiveUnavailable}
                    onClick={() => archiveHighlightedFace("mark_not_face")}
                  >
                    Als Fehlerkennung aussortieren
                  </button>
                </div>
              </details>
            )}
            {sequence?.highlightedFaceId !== undefined ? (
              <details ref={photoActions} className="gallery-photo-actions">
                <summary>{isVideo ? "Weitere Videoaktionen" : "Weitere Fotoaktionen"}</summary>
                <div>{wholePhotoTools}</div>
              </details>
            ) : (
              wholePhotoTools
            )}
            <button
              ref={detailsToggle}
              type="button"
              aria-expanded={detailsOpen}
              aria-controls={detailsId}
              aria-keyshortcuts="Escape"
              onClick={() => {
                closeActionMenu(faceArchiveActions.current);
                closeActionMenu(photoActions.current);
                setDetailsOpen((open) => !open);
              }}
            >
              {isVideo ? "Videodetails" : "Bilddetails"}
            </button>
            <button
              type="button"
              className="gallery-close"
              onClick={onClose}
              disabled={isDeleting || nestedDialogOpen}
              aria-label={closeLabel}
              data-initial-focus
              autoFocus
            >
              ×
            </button>
          </div>
        </header>

        <section
          id={detailsId}
          className="gallery-details"
          aria-label={isVideo ? "Videodetails" : "Bilddetails"}
          hidden={!detailsOpen}
        >
          {(capturedLabel || (imageWidth && imageHeight) || photoLocation || image.duration_ms) && (
            <dl className="gallery-facts">
              {capturedLabel && (
                <div>
                  <dt>Aufnahmedatum</dt>
                  <dd>{capturedLabel}</dd>
                </div>
              )}
              {imageWidth && imageHeight && (
                <div>
                  <dt>Bildgröße</dt>
                  <dd>
                    {imageWidth.toLocaleString("de-DE")} × {imageHeight.toLocaleString("de-DE")}{" "}
                    Pixel
                  </dd>
                </div>
              )}
              {image.duration_ms != null && image.duration_ms > 0 && (
                <div>
                  <dt>Dauer</dt>
                  <dd>{formatMediaTime(image.duration_ms)}</dd>
                </div>
              )}
              {photoLocation && (
                <div>
                  <dt>Ort</dt>
                  <dd>
                    {formatCoordinates(photoLocation.latitude, photoLocation.longitude)}
                    {onOpenPhotoMap && (
                      <>
                        {" "}
                        <button
                          type="button"
                          className="gallery-facts__map"
                          disabled={isDeleting || nestedDialogOpen}
                          onClick={() => onOpenPhotoMap(image.id)}
                        >
                          Auf Karte zeigen
                        </button>
                      </>
                    )}
                  </dd>
                </div>
              )}
            </dl>
          )}
          <div className="gallery-actions">
            {!motion && (
              <button type="button" onClick={copyImage} disabled={!originalSize}>
                Bild kopieren
              </button>
            )}
            {lanApi() && (
              <button
                type="button"
                disabled={isDeleting || nestedDialogOpen}
                onClick={() => {
                  const area = window.location.hash.startsWith("#/weltkarte")
                    ? "weltkarte"
                    : "bilder";
                  window.dispatchEvent(
                    new CustomEvent("face-manager:open-lan-access", {
                      detail: `#/${area}/foto/${image.id}`,
                    }),
                  );
                }}
              >
                Auf anderem Gerät öffnen
              </button>
            )}
          </div>
          {image.faces.length > 0 && (
            <div className="gallery-face-list">
              <strong>Gesichter im Foto · {image.faces.length}</strong>
              {detailsOpen &&
                image.faces.map((face, index) => {
                  const name = faceLabelText(face, labelOf);
                  const fullName = personAccessibleName(name, faceLabelText(face));
                  const duplicate = image.faces.some(
                    (other) => other.id !== face.id && faceLabelText(other, labelOf) === name,
                  );
                  const suffix = duplicate ? ` (Gesicht ${index + 1})` : "";
                  return (
                    <div
                      key={face.id}
                      className="gallery-face-row"
                      onMouseEnter={() => setPreviewFaceId(face.id)}
                      onMouseLeave={() => setPreviewFaceId(undefined)}
                      onFocus={() => setPreviewFaceId(face.id)}
                      onBlur={() => setPreviewFaceId(undefined)}
                    >
                      <button
                        type="button"
                        className="gallery-face-summary"
                        disabled={faceEditBusy}
                        aria-label={`${fullName}${suffix}: Dieses Gesicht bearbeiten`}
                        onClick={() => setEditing({ image, face })}
                      >
                        <img src={faceCropUrl(face.id)} alt="" loading="lazy" />
                        <span>
                          <strong>
                            {name}
                            {suffix}
                          </strong>
                          <small>Dieses Gesicht bearbeiten</small>
                        </span>
                      </button>
                      {face.cluster_id !== null &&
                        face.review_status === "active" &&
                        face.person_name && (
                          <ActionButton
                            variant="quiet"
                            icon="inspect"
                            disabled={faceEditBusy}
                            aria-label={`${fullName}${suffix}: Zuordnung prüfen`}
                            onClick={() =>
                              onNavigateToCluster(
                                face.cluster_id!,
                                face.person_name,
                                undefined,
                                face.id,
                                image.id,
                              )
                            }
                          >
                            Zuordnung prüfen
                          </ActionButton>
                        )}
                      {face.cluster_id !== null && (
                        <ActionButton
                          variant="quiet"
                          icon="people"
                          disabled={faceEditBusy}
                          aria-label={`${fullName}${suffix}: Gesichtsgruppe öffnen`}
                          onClick={() =>
                            onNavigateToCluster(
                              face.cluster_id!,
                              face.person_name,
                              face.review_status === "active" ? undefined : face.review_status,
                              undefined,
                              image.id,
                            )
                          }
                        >
                          Gesichtsgruppe öffnen
                        </ActionButton>
                      )}
                    </div>
                  );
                })}
            </div>
          )}
          {locationPaths.length > 0 && (
            <div className="gallery-locations">
              <strong>Speicherorte</strong>
              {locationPaths.map((path) => (
                <div className="gallery-location-row" key={path}>
                  <code>{path}</code>
                  <div>
                    <button
                      type="button"
                      aria-label={`Pfad kopieren: ${path}`}
                      onClick={() => void copyImagePath(path)}
                    >
                      Pfad kopieren
                    </button>
                    <button
                      type="button"
                      aria-label={`Speicherort öffnen: ${path}`}
                      onClick={() => void revealImage(path)}
                    >
                      Speicherort öffnen
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
          <details className="gallery-details__view">
            <summary>Darstellung</summary>
            <label className="gallery-details__preference">
              <input
                type="checkbox"
                checked={rememberDetails}
                onChange={(event) =>
                  setPreference("photo_gallery_details_open", event.target.checked)
                }
              />
              Details beim Öffnen anzeigen
            </label>
            <label className="gallery-details__preference gallery-details__width">
              Breite der Bilddetails
              <select
                value={detailsWidth}
                onChange={(event) => {
                  const width = event.currentTarget.value;
                  if (width === "narrow" || width === "medium" || width === "wide") {
                    setPreference("photo_gallery_details_width", width);
                  }
                }}
              >
                <option value="narrow">Schmal</option>
                <option value="medium">Mittel</option>
                <option value="wide">Breit</option>
              </select>
            </label>
          </details>
          {onDelete && !sequence && (
            <div className="gallery-danger-zone">
              <button
                type="button"
                className="gallery-delete-action"
                onClick={() => setPhotoToDelete(image)}
                disabled={isDeleting}
                aria-describedby={`${detailsId}-danger`}
              >
                {isDeleting ? "Wird entfernt …" : "Aus Bibliothek entfernen"}
              </button>
              <p id={`${detailsId}-danger`}>Die Originaldatei bleibt am Speicherort.</p>
              <a href="#/einstellungen/speicherorte" onClick={onClose}>
                Bibliotheksweite Speicherortprüfung öffnen
              </a>
            </div>
          )}
        </section>

        <div
          ref={stageRef}
          className="gallery-stage"
          data-navigation={navigationLength > 1 || undefined}
          onMouseDown={(event) => {
            if (!isDeleting && !nestedDialogOpen && event.target === event.currentTarget) onClose();
          }}
        >
          {navigationLength > 1 && (
            <button
              type="button"
              className="gallery-nav gallery-nav--previous"
              onClick={() => move(-1)}
              disabled={
                isDeleting ||
                nestedDialogOpen ||
                sequence?.loading ||
                (sequence?.wrap === false && navigationIndex === 0)
              }
              aria-label={
                sequence?.itemLabel === "Foto"
                  ? "Vorheriges Bild"
                  : sequence
                    ? "Vorheriges Gesicht der Gruppe"
                    : "Vorheriges Bild"
              }
            >
              ‹
            </button>
          )}
          {motion ? (
            <GalleryMotion
              key={motionKey}
              id={image.id}
              filename={photoLabel}
              gif={isGif}
              durationMs={image.duration_ms}
              initialDetails={legacyDetails}
              width={imageWidth ?? 0}
              height={imageHeight ?? 0}
              poster={previewSrc}
              suspended={nestedDialogOpen || isDeleting || Boolean(sequence?.loading)}
              startTimeMs={initialMotionFace?.video_time_ms ?? 0}
              faces={image.faces
                .flatMap((face) =>
                  face.video_time_ms == null || face.review_status === "not_face"
                    ? []
                    : [
                        {
                          id: face.id,
                          timeMs: face.video_time_ms,
                          label: face.person_name ? labelOf(face.person_name) : "Ohne Namen",
                        },
                      ],
                )
                .sort((left, right) => left.timeMs - right.timeMs || left.id - right.id)}
              onFrame={reportMotionFrame}
              onMessage={setMessage}
              onOpenLocation={() => void revealImage(locationPaths[0] ?? image.image_path)}
            >
              {faceOverlays}
            </GalleryMotion>
          ) : (
            <div
              key={image.id}
              className="gallery-image-frame"
              style={{
                width: renderedSize.width,
                height: renderedSize.height,
              }}
            >
              <img
                key={originalSrc}
                ref={originalRef}
                className="gallery-image"
                src={originalSrc}
                hidden={!originalSize}
                alt={photoLabel}
                draggable={false}
                onLoad={(event) => {
                  const element = event.currentTarget;
                  const showOriginal = () => {
                    if (element !== originalRef.current) return;
                    if (!element.naturalWidth || !element.naturalHeight) {
                      originalFailed(element);
                      return;
                    }
                    updateMedia({
                      originalSize: { width: element.naturalWidth, height: element.naturalHeight },
                      originalUnavailable: false,
                      retryingOriginal: false,
                    });
                  };
                  if (typeof element.decode === "function") {
                    void element.decode().then(showOriginal, () => originalFailed(element));
                  } else showOriginal();
                }}
                onError={(event) => originalFailed(event.currentTarget)}
              />
              {!originalSize && activeMedia?.preview !== "error" && (
                <img
                  key={previewSrc}
                  ref={previewRef}
                  className="gallery-image gallery-image--preview"
                  src={previewSrc}
                  hidden={!previewSize}
                  alt={`Vorschau von ${photoLabel}`}
                  draggable={false}
                  {...HIGH_FETCH_PRIORITY}
                  onLoad={(event) => {
                    const element = event.currentTarget;
                    if (element !== previewRef.current) return;
                    const { naturalWidth, naturalHeight } = element;
                    updateMedia({
                      preview:
                        naturalWidth && naturalHeight
                          ? { width: naturalWidth, height: naturalHeight }
                          : "error",
                    });
                  }}
                  onError={(event) => {
                    if (event.currentTarget === previewRef.current)
                      updateMedia({ preview: "error" });
                  }}
                />
              )}
              {faceOverlays}
            </div>
          )}
          {!motion && !originalSize && !originalUnavailable && !sequence?.loading && (
            <p
              className={`gallery-original-loading${previewSize ? "" : " gallery-original-loading--center"}`}
              role="status"
            >
              Original wird geladen …
            </p>
          )}
          {sequence?.loading && (
            <p
              className={`gallery-original-loading${scale ? "" : " gallery-original-loading--center"}`}
              role="status"
            >
              Nächstes Bild wird geladen …
            </p>
          )}
          {navigationLength > 1 && (
            <button
              type="button"
              className="gallery-nav gallery-nav--next"
              onClick={() => move(1)}
              disabled={
                isDeleting ||
                nestedDialogOpen ||
                sequence?.loading ||
                (sequence?.wrap === false && navigationIndex >= navigationLength - 1)
              }
              aria-label={
                sequence?.itemLabel === "Foto"
                  ? "Nächstes Bild"
                  : sequence
                    ? "Nächstes Gesicht der Gruppe"
                    : "Nächstes Bild"
              }
            >
              ›
            </button>
          )}
        </div>

        <footer
          className={`gallery-footer${originalUnavailable ? " gallery-footer--source-error" : ""}`}
        >
          {originalUnavailable && (
            <div className="gallery-source-feedback">
              <p role={activeMedia?.retryingOriginal ? "status" : "alert"}>
                {activeMedia?.retryingOriginal
                  ? "Original wird erneut geladen …"
                  : "Die Bilddatei konnte nicht geöffnet werden."}{" "}
                {previewSize
                  ? "Die lokale Vorschau wird angezeigt. Verbinde den Bilderordner, um das Original zu öffnen."
                  : activeMedia?.preview === "error"
                    ? "Auch die Vorschau ist nicht verfügbar."
                    : "Vorschau wird geladen …"}
                {previewSize &&
                  !canUsePreview &&
                  " Zum Markieren wird das Original benötigt, weil sich die Bildmaße der Vorschau nicht bestätigen lassen."}
              </p>
              <button
                type="button"
                className="secondary-button"
                aria-disabled={activeMedia?.retryingOriginal}
                onClick={() => {
                  if (activeMedia?.retryingOriginal) return;
                  updateMedia({
                    originalRetry: Math.max(Date.now(), (activeMedia?.originalRetry ?? 0) + 1),
                    retryingOriginal: true,
                  });
                }}
              >
                Original erneut laden
              </button>
              {activeMedia?.preview === "error" && (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    updateMedia({
                      previewRetry: Math.max(Date.now(), (activeMedia?.previewRetry ?? 0) + 1),
                      preview: undefined,
                    });
                  }}
                >
                  Vorschau erneut laden
                </button>
              )}
            </div>
          )}
          <button
            type="button"
            className="gallery-hints-toggle"
            aria-expanded={hintsOpen}
            aria-label="Tastenkürzel"
            onClick={() => setHintsOpen((open) => !open)}
          >
            ?
          </button>
          <small className={hintsOpen ? "gallery-hints--open" : undefined}>
            ← →{" "}
            {sequence && sequence.itemLabel !== "Foto"
              ? "durch die Gruppe navigieren"
              : "navigieren"}{" "}
            · F Favorit · Esc {detailsOpen ? "Details schließen" : "Galerie schließen"}
          </small>
        </footer>

        {!sequence?.error && (message || sequence?.assignmentNotice) && (
          <div className="gallery-toast" role="status">
            {message || sequence?.assignmentNotice}
          </div>
        )}
        {sequence?.error && (
          <div className="gallery-toast gallery-toast--error" role="alert">
            {sequence.error}{" "}
            {sequence.onRetry && (
              <button type="button" className="gallery-action" onClick={sequence.onRetry}>
                Erneut versuchen
              </button>
            )}
          </div>
        )}
      </div>
      {photoToDelete && (
        <ConfirmActionDialog
          title="Foto aus der Bibliothek entfernen?"
          confirmLabel="Foto entfernen"
          onConfirm={removeCurrentImage}
          onClose={() => setPhotoToDelete(undefined)}
          returnFocusRef={detailsToggle}
          errorMessage="Das Foto konnte nicht entfernt werden."
        >
          <p>
            „{photoToDelete.filename || pathBasename(photoToDelete.image_path) || "Foto"}“ und seine
            Personenzuordnungen werden aus Face Manager entfernt.
          </p>
          <p>Deine Originaldatei bleibt am Speicherort.</p>
        </ConfirmActionDialog>
      )}
      {albumPhotoId !== undefined && (
        <AlbumPickerDialog
          imageIds={[albumPhotoId]}
          onClose={() => setAlbumPhotoId(undefined)}
          onSaved={(album) => setMessage(`Im Album „${album.name}“ gespeichert`)}
        />
      )}
      {(faceEditor || editing) && (
        <div className="gallery-face-theme">
          {editing && (
            <GalleryFaceEditor
              {...editing}
              canAdjust={!motion}
              onClose={() => setEditing(undefined)}
              onNavigateToCluster={onNavigateToCluster}
              onSaved={(message) => {
                setEditing(undefined);
                setMessage(message);
                void fetchImageDetail(editing.image.id, undefined, { resolveGeometry: true })
                  .then((detail) => {
                    if (detail.id === source.id && detail.content_hash === source.content_hash)
                      setCorrection({ source, detail });
                  })
                  .catch(() =>
                    setMessage("Gespeichert. Öffne das Foto erneut, um die Änderung zu sehen."),
                  );
              }}
            />
          )}
          {faceEditor && (
            <ManualFaceEditor
              source={faceEditor}
              onClose={() => setFaceEditor(undefined)}
              onSaved={(face, name, rectangle) =>
                manualFaceSaved(faceEditor, face, name, rectangle)
              }
            />
          )}
        </div>
      )}
      {showVisualSearch && (
        <Suspense fallback={null}>
          <VisualSearchDialog
            initialPhoto={{
              id: image.id,
              filename: image.filename || pathBasename(image.image_path),
            }}
            scope={visualSearchScope}
            onClose={() => {
              restoreVisualSearchFocus.current = true;
              setShowVisualSearch(false);
            }}
            onOpenPhotos={
              openVisualPhotos
                ? (ids, options) => {
                    onClose();
                    openVisualPhotos(ids, undefined, options);
                  }
                : undefined
            }
          />
        </Suspense>
      )}
    </>
  );
};

export default FullscreenImageGallery;
