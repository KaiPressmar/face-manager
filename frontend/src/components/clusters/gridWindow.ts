/** Pure window math for the windowed face grid, kept free of React and the DOM. */

export interface GridRange {
  start: number;
  end: number;
}

/** Quiet time after the last scroll event before crops of a new viewport are requested. */
export const CROP_SETTLE_MS = 140;

/**
 * Rows to keep in the DOM: the viewport plus `overscanPx` on both sides.
 * `scrolledPast` is how far the grid top sits above the viewport top.
 */
export function rowWindow(
  scrolledPast: number,
  viewportHeight: number,
  rowHeight: number,
  overscanPx: number,
  totalRows: number,
) {
  let startRow = Math.floor((scrolledPast - overscanPx) / rowHeight);
  let endRow = Math.ceil((scrolledPast + viewportHeight + overscanPx) / rowHeight);
  startRow = Math.min(Math.max(startRow, 0), totalRows);
  endRow = Math.min(Math.max(endRow, startRow), totalRows);
  return { startRow, endRow };
}

/** Item range of the rows around the viewport, widened by `extraRows` rows on both sides. */
export function loadRange(
  scrolledPast: number,
  viewportHeight: number,
  rowHeight: number,
  extraRows: number,
  columns: number,
  itemCount: number,
): GridRange {
  const totalRows = Math.ceil(itemCount / columns);
  const { startRow, endRow } = rowWindow(
    scrolledPast,
    viewportHeight,
    rowHeight,
    extraRows * rowHeight,
    totalRows,
  );
  return { start: startRow * columns, end: Math.min(itemCount, endRow * columns) };
}

export function sameRange(a: GridRange, b: GridRange) {
  return a.start === b.start && a.end === b.end;
}

/** Whether the tile at `index` may request its crop. Tiles that already did keep it. */
export function mayLoad(index: number, settled: GridRange, alreadyLoaded: boolean) {
  return alreadyLoaded || (index >= settled.start && index < settled.end);
}
