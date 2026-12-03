import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { ClusterFace, faceCropUrl } from "../../utils/api";
import { workspaceLayoutScale } from "../../utils/workspaceZoom";

interface ClusterFacesGridProps {
  faces: ClusterFace[];
  newFaceIds?: ReadonlySet<number>;
  selectedFaceIds: number[];
  onToggleFace: (faceId: number) => void;
  /** Open the full picture a crop was cut from, to judge it in context. */
  onOpenImage?: (face: ClusterFace, groupFaces: ClusterFace[], opener: HTMLButtonElement) => void;
  /** When false, render skeleton cells reserving `reservedCount` rows. */
  loaded?: boolean;
  /** Item count used to reserve height while faces are not yet loaded. */
  reservedCount?: number;
  getScrollContainer: () => HTMLElement | null;
}

const TILE_SIZE = 120;
const GAP = 16;
const ROW_HEIGHT = TILE_SIZE + GAP;
const OVERSCAN_PX = 400;

function columnsForWidth(width: number): number {
  return Math.max(1, Math.floor((width + GAP) / (TILE_SIZE + GAP)));
}

const FaceTile: React.FC<{
  face: ClusterFace;
  isSelected: boolean;
  isNew: boolean;
  onToggle: (faceId: number) => void;
  onOpenImage?: (face: ClusterFace, opener: HTMLButtonElement) => void;
}> = ({ face, isSelected, isNew, onToggle, onOpenImage }) => (
  <div
    className={isSelected ? "face-grid-tile face-grid-tile--selected" : "face-grid-tile"}
    style={{ width: TILE_SIZE, height: TILE_SIZE }}
  >
    <label className="face-grid-tile__select" onClick={(event) => event.stopPropagation()}>
      <img src={faceCropUrl(face.id)} loading="lazy" className="face-grid-tile__image" alt="" />
      {isNew && <span className="face-grid-tile__new" aria-hidden="true">Neu</span>}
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
);

const ClusterFacesGrid: React.FC<ClusterFacesGridProps> = ({
  faces,
  newFaceIds,
  selectedFaceIds,
  onToggleFace,
  onOpenImage,
  loaded = true,
  reservedCount,
  getScrollContainer,
}) => {
  const safeFaces = Array.isArray(faces) ? faces : [];
  const selectedSet = new Set(selectedFaceIds);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const [columns, setColumns] = useState(1);
  const [range, setRange] = useState<{ start: number; end: number }>({
    start: 0,
    end: 0,
  });

  const itemCount = loaded
    ? safeFaces.length
    : Math.max(reservedCount ?? safeFaces.length, 0);
  const totalRows = Math.ceil(itemCount / columns);
  const totalHeight = totalRows * ROW_HEIGHT;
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
      const next = columnsForWidth(element.clientWidth);
      setColumns((prev) => (prev !== next ? next : prev));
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

      let startRow = Math.floor((scrolledPast - OVERSCAN_PX) / ROW_HEIGHT);
      let endRow = Math.ceil((scrolledPast + viewportHeight + OVERSCAN_PX) / ROW_HEIGHT);
      startRow = Math.min(Math.max(startRow, 0), totalRows);
      endRow = Math.min(Math.max(endRow, startRow), totalRows);

      const start = startRow * columns;
      const end = Math.min(itemCount, endRow * columns);
      setRange((prev) => (prev.start !== start || prev.end !== end ? { start, end } : prev));
    };

    let scheduled = false;
    const onScrollOrResize = () => {
      if (scheduled) return;
      scheduled = true;
      requestAnimationFrame(() => {
        scheduled = false;
        recompute();
      });
    };

    recompute();
    const scrollTarget = pageScroller ?? window;
    scrollTarget.addEventListener("scroll", onScrollOrResize, { capture: true, passive: true });
    window.addEventListener("resize", onScrollOrResize, { passive: true });
    return () => {
      scrollTarget.removeEventListener("scroll", onScrollOrResize, true);
      window.removeEventListener("resize", onScrollOrResize);
    };
  }, [columns, getScrollContainer, itemCount, totalRows]);

  const startRow = Math.floor(range.start / columns);
  const visibleFaces = loaded ? arrangedFaces.slice(range.start, range.end) : [];
  const skeletonCount = loaded ? 0 : range.end - range.start;

  return (
    <div
      ref={containerRef}
      style={{ position: "relative", width: "100%", height: totalHeight }}
    >
      <div
        style={{
          position: "absolute",
          top: startRow * ROW_HEIGHT,
          left: 0,
          right: 0,
          display: "grid",
          gridTemplateColumns: `repeat(${columns}, ${TILE_SIZE}px)`,
          columnGap: GAP,
          gridAutoRows: `${ROW_HEIGHT}px`,
          justifyContent: "start",
        }}
      >
        {loaded
          ? visibleFaces.map((face) => (
              <FaceTile
                key={face.id}
                face={face}
                isSelected={selectedSet.has(face.id)}
                isNew={newFaceIds?.has(face.id) ?? false}
                onToggle={onToggleFace}
                onOpenImage={
                  onOpenImage
                    ? (openedFace, opener) => onOpenImage(openedFace, arrangedFaces, opener)
                    : undefined
                }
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
