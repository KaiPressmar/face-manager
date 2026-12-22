import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { ClusterFace, faceCropUrl } from "../../utils/api";
import { workspaceLayoutScale } from "../../utils/workspaceZoom";
import { CROP_SETTLE_MS, GridRange, loadRange, mayLoad, rowWindow, sameRange } from "./gridWindow";

interface ClusterFacesGridProps {
  faces: ClusterFace[];
  newFaceIds?: ReadonlySet<number>;
  selectedFaceIds: number[];
  onToggleFace: (faceId: number) => void;
  /** Open the full picture a crop was cut from, to judge it in context. */
  onOpenImage?: (face: ClusterFace, groupFaces: ClusterFace[], opener: HTMLButtonElement) => void;
  onArchiveFace?: (face: ClusterFace) => void;
  archiveBusy?: boolean;
  active?: boolean;
  /** When false, render skeleton cells reserving `reservedCount` rows. */
  loaded?: boolean;
  /** Item count used to reserve height while faces are not yet loaded. */
  reservedCount?: number;
  getScrollContainer: () => HTMLElement | null;
}

const TILE_SIZE = 120;
const GAP = 16;
const WIDE_COLUMN_GAP = 12;
const WIDE_GRID_WIDTH = 768;
const ARCHIVE_FINE_POINTER_HEIGHT = 32;
const ARCHIVE_COARSE_POINTER_HEIGHT = 44;
const ARCHIVE_ACTION_GAP = 3;
const OVERSCAN_PX = 400;

export function canArchiveUnnamedFace(face: ClusterFace) {
  return (
    Boolean(face.assignment_library_id) &&
    !face.person_name?.trim() &&
    (!face.review_status || face.review_status === "active")
  );
}

const FaceTile: React.FC<{
  face: ClusterFace;
  isSelected: boolean;
  isNew: boolean;
  onToggle: (faceId: number) => void;
  onOpenImage?: (face: ClusterFace, opener: HTMLButtonElement) => void;
  onArchiveFace?: (face: ClusterFace) => void;
  archiveBusy: boolean;
  archiveActionHeight: number;
  /** False while the tile is only in the DOM window, not in the settled viewport. */
  loadImage: boolean;
  onFocusTile: () => void;
}> = ({
  face,
  isSelected,
  isNew,
  onToggle,
  onOpenImage,
  onArchiveFace,
  archiveBusy,
  archiveActionHeight,
  loadImage,
  onFocusTile,
}) => {
  // Once a crop was requested the tile keeps it, so scrolling back does not flash.
  const requested = useRef(false);
  if (loadImage) requested.current = true;
  const imageRef = useRef<HTMLImageElement | null>(null);
  const source = requested.current ? faceCropUrl(face.id) : undefined;
  const sourceRef = useRef(source);
  sourceRef.current = source;
  // Dropping the source on unmount cancels a load that is still in flight. A remount of the
  // same element (React StrictMode in development) restores it, since React keeps the prop.
  useEffect(() => {
    const image = imageRef.current;
    if (image && sourceRef.current && !image.hasAttribute("src"))
      image.setAttribute("src", sourceRef.current);
    return () => image?.removeAttribute("src");
  }, []);
  return (
    <div className="face-grid-entry" onFocus={onFocusTile}>
      <div
        className={isSelected ? "face-grid-tile face-grid-tile--selected" : "face-grid-tile"}
        style={{ width: TILE_SIZE, height: TILE_SIZE }}
      >
        <label className="face-grid-tile__select" onClick={(event) => event.stopPropagation()}>
          <img
            ref={imageRef}
            src={source}
            decoding="async"
            className="face-grid-tile__image"
            alt=""
          />
          {isNew && (
            <span className="face-grid-tile__new" aria-hidden="true">
              Neu
            </span>
          )}
          <span className="face-grid-tile__selector">
            <input
              type="checkbox"
              checked={isSelected}
              onChange={() => onToggle(face.id)}
              className="face-grid-tile__checkbox"
              aria-label={`${isNew ? "Neues Gesicht" : "Gesicht"} ${face.id} auswählen`}
            />
          </span>
        </label>
        {onOpenImage && (
          <button
            type="button"
            className="face-grid-tile__expand"
            title="Originalfoto öffnen"
            aria-label={`Originalfoto zu Gesicht ${face.id} öffnen`}
            onClick={(event) => {
              event.stopPropagation();
              onOpenImage(face, event.currentTarget);
            }}
          >
            ⤢
          </button>
        )}
      </div>
      {onArchiveFace && (
        <button
          type="button"
          className="face-grid-tile__archive"
          title="Dieses Gesicht als unbekannt aussortieren"
          aria-label={`Dieses Gesicht als unbekannt aussortieren (Gesicht ${face.id})`}
          disabled={archiveBusy}
          style={{ blockSize: archiveActionHeight, marginBlockStart: ARCHIVE_ACTION_GAP }}
          onClick={() => onArchiveFace(face)}
        >
          <span aria-hidden="true" className="face-grid-tile__archive-icon" />
        </button>
      )}
    </div>
  );
};

const ClusterFacesGrid: React.FC<ClusterFacesGridProps> = ({
  faces,
  newFaceIds,
  selectedFaceIds,
  onToggleFace,
  onOpenImage,
  onArchiveFace,
  archiveBusy = false,
  active = false,
  loaded = true,
  reservedCount,
  getScrollContainer,
}) => {
  const safeFaces = Array.isArray(faces) ? faces : [];
  const selectedSet = new Set(selectedFaceIds);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const [{ columns, columnGap }, setColumns] = useState({ columns: 1, columnGap: GAP });
  const [range, setRange] = useState<GridRange>({ start: 0, end: 0 });
  // Rows near the viewport that may request crops; follows `range` only after scrolling settles.
  const [settled, setSettled] = useState<GridRange>({ start: 0, end: 0 });
  const [coarsePointer, setCoarsePointer] = useState(
    () => window.matchMedia("(pointer: coarse)").matches,
  );
  useEffect(() => {
    const pointer = window.matchMedia("(pointer: coarse)");
    const update = () => setCoarsePointer(pointer.matches);
    pointer.addEventListener("change", update);
    return () => pointer.removeEventListener("change", update);
  }, []);

  const itemCount = loaded ? safeFaces.length : Math.max(reservedCount ?? safeFaces.length, 0);
  const totalRows = Math.ceil(itemCount / columns);
  const archiveActionHeight = coarsePointer
    ? ARCHIVE_COARSE_POINTER_HEIGHT
    : ARCHIVE_FINE_POINTER_HEIGHT;
  const rowHeight =
    TILE_SIZE + GAP + (onArchiveFace ? archiveActionHeight + ARCHIVE_ACTION_GAP : 0);
  const totalHeight = totalRows * rowHeight;
  const arrangedFaces = useMemo(() => {
    if (columns <= 1) return safeFaces;
    const arranged: ClusterFace[] = [];
    for (let start = 0, row = 0; start < safeFaces.length; start += columns, row += 1) {
      const rowFaces = safeFaces.slice(start, start + columns);
      arranged.push(...(row % 2 === 0 ? rowFaces : rowFaces.reverse()));
    }
    return arranged;
  }, [safeFaces, columns]);

  // Track how many columns fit so tile slicing matches the visual wrapping.
  useLayoutEffect(() => {
    const element = containerRef.current;
    if (!element) return;
    const measure = () => {
      const width = element.clientWidth;
      const gap = width >= WIDE_GRID_WIDTH ? WIDE_COLUMN_GAP : GAP;
      const count = Math.max(1, Math.floor((width + gap) / (TILE_SIZE + gap)));
      setColumns((previous) =>
        previous.columns === count && previous.columnGap === gap
          ? previous
          : { columns: count, columnGap: gap },
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // Window the rendered rows to what is near the viewport of the page scroller.
  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;
    const pageScroller = element.closest<HTMLElement>(".page-content");
    const scrollContainer = getScrollContainer();

    const recompute = () => {
      const container = containerRef.current;
      if (!container) return;
      const scroller = getScrollContainer();
      const scale = workspaceLayoutScale();
      const containerRect = container.getBoundingClientRect();
      const viewportHeight = scroller ? scroller.clientHeight : window.innerHeight / scale;
      const scrollerTop = scroller ? scroller.getBoundingClientRect().top : 0;
      // How far the grid's top sits above the viewport top (positive = scrolled past).
      const scrolledPast = (scrollerTop - containerRect.top) / scale;

      const { startRow, endRow } = rowWindow(
        scrolledPast,
        viewportHeight,
        rowHeight,
        OVERSCAN_PX,
        totalRows,
      );
      const start = startRow * columns;
      const end = Math.min(itemCount, endRow * columns);
      setRange((prev) => (prev.start !== start || prev.end !== end ? { start, end } : prev));
      return loadRange(scrolledPast, viewportHeight, rowHeight, 1, columns, itemCount);
    };

    const settle = (next: GridRange | undefined) => {
      if (next) setSettled((prev) => (sameRange(prev, next) ? prev : next));
    };

    let scheduled = false;
    let latest: GridRange | undefined;
    let settleTimer: ReturnType<typeof setTimeout> | undefined;
    const onScrollOrResize = () => {
      if (settleTimer !== undefined) clearTimeout(settleTimer);
      settleTimer = setTimeout(() => settle(latest), CROP_SETTLE_MS);
      if (scheduled) return;
      scheduled = true;
      requestAnimationFrame(() => {
        scheduled = false;
        latest = recompute();
      });
    };

    // First mount and data changes do not wait for the scroll to settle.
    latest = recompute();
    settle(latest);
    const scrollTarget = pageScroller ?? window;
    scrollTarget.addEventListener("scroll", onScrollOrResize, { capture: true, passive: true });
    if (scrollContainer && scrollContainer !== scrollTarget)
      scrollContainer.addEventListener("scroll", onScrollOrResize, { passive: true });
    const observer = new ResizeObserver(onScrollOrResize);
    if (scrollContainer) observer.observe(scrollContainer);
    window.addEventListener("resize", onScrollOrResize, { passive: true });
    return () => {
      scrollTarget.removeEventListener("scroll", onScrollOrResize, true);
      if (scrollContainer && scrollContainer !== scrollTarget)
        scrollContainer.removeEventListener("scroll", onScrollOrResize);
      observer.disconnect();
      window.removeEventListener("resize", onScrollOrResize);
      if (settleTimer !== undefined) clearTimeout(settleTimer);
    };
  }, [active, columns, getScrollContainer, itemCount, rowHeight, totalRows]);

  // A tile focused by keyboard (or Shift-click) is loadable at once.
  const [focusedFaceId, setFocusedFaceId] = useState<number | null>(null);
  const startRow = Math.floor(range.start / columns);
  const visibleFaces = loaded ? arrangedFaces.slice(range.start, range.end) : [];
  const skeletonCount = loaded ? 0 : range.end - range.start;

  return (
    <div ref={containerRef} style={{ position: "relative", width: "100%", height: totalHeight }}>
      <div
        style={{
          position: "absolute",
          top: startRow * rowHeight,
          left: 0,
          right: 0,
          display: "grid",
          gridTemplateColumns: `repeat(${columns}, ${TILE_SIZE}px)`,
          columnGap,
          gridAutoRows: `${rowHeight}px`,
          justifyContent: "start",
        }}
      >
        {loaded
          ? visibleFaces.map((face, offset) => (
              <FaceTile
                key={face.id}
                loadImage={
                  mayLoad(range.start + offset, settled, false) || focusedFaceId === face.id
                }
                onFocusTile={() => setFocusedFaceId(face.id)}
                face={face}
                isSelected={selectedSet.has(face.id)}
                isNew={newFaceIds?.has(face.id) ?? false}
                onToggle={onToggleFace}
                onOpenImage={
                  onOpenImage
                    ? (openedFace, opener) => onOpenImage(openedFace, arrangedFaces, opener)
                    : undefined
                }
                onArchiveFace={canArchiveUnnamedFace(face) ? onArchiveFace : undefined}
                archiveBusy={archiveBusy}
                archiveActionHeight={archiveActionHeight}
              />
            ))
          : Array.from({ length: skeletonCount }).map((_, index) => (
              <div
                key={`skeleton-${range.start + index}`}
                className="cluster-face-placeholder"
                style={{ alignSelf: "start" }}
              />
            ))}
      </div>
    </div>
  );
};

export default React.memo(ClusterFacesGrid);
