import type { MapBounds, MapStyle } from "./WorldMap";
import rasterSources from "./raster-detail-sources.json";

export { rasterSources };

export const RASTER_DETAIL_MIN_MAP_ZOOM = 4;
const TILE_SIZE = 256;
const PRINT_TILE_SIZE = 1024;
const MAX_PRINT_TILES = 24;
const MAX_TILES = 16;
const MAX_CONCURRENT_TILES = 4;
const ATLAS_WIDTH = 1000;
const ATLAS_HEIGHT = 500;

export interface RasterTile {
  url: string;
  x: number;
  y: number;
  side: number;
}

export interface RasterTilePlan {
  key: string;
  level: number;
  tiles: RasterTile[];
}

type RasterSize = { width: number; height: number };
export type RasterStyle = Exclude<MapStyle, "standard">;
export type PrintRasterPlan = RasterTilePlan & { desiredLevel: number };

export function planRasterTiles(
  style: MapStyle,
  bounds: MapBounds,
  size: RasterSize,
  apiBase = "/api",
): RasterTilePlan | undefined {
  if (
    style === "standard" ||
    ![bounds.west, bounds.east].every(Number.isFinite) ||
    bounds.east - bounds.west > 360 / RASTER_DETAIL_MIN_MAP_ZOOM
  )
    return undefined;
  return planTiles(
    style,
    { ...bounds, west: Math.max(-180, bounds.west), east: Math.min(180, bounds.east) },
    size,
    MAX_TILES,
    apiBase,
  );
}

export function planPrintRasterTiles(
  style: "satellite",
  bounds: MapBounds,
  size: RasterSize,
  apiBase = "/api",
): PrintRasterPlan | undefined {
  return planTiles(style, bounds, size, MAX_PRINT_TILES, apiBase, PRINT_TILE_SIZE, 2);
}

export function planPrintReliefTiles(
  bounds: MapBounds,
  size: RasterSize,
  assetBase: string,
  nativeLevel: number,
): PrintRasterPlan | undefined {
  return planTiles(
    "landscape",
    bounds,
    size,
    MAX_PRINT_TILES,
    assetBase,
    PRINT_TILE_SIZE,
    2,
    nativeLevel + 2,
    (level, column, row) => `${assetBase}${level}/${column}/${row}.webp`,
  );
}

function planTiles(
  style: RasterStyle,
  bounds: MapBounds,
  size: RasterSize,
  maxTiles: number,
  apiBase: string,
  tilePixels = TILE_SIZE,
  tileLevelOffset = 0,
  maxLevel = rasterSources[style].maxLevel,
  tileUrl = (level: number, column: number, row: number) =>
    `${apiBase}/map/detail-tiles/${style}/${level}/${column}/${row}${tilePixels === TILE_SIZE ? "" : `?pixels=${tilePixels}`}`,
): PrintRasterPlan | undefined {
  const { west, east } = bounds;
  const south = Math.max(-90, bounds.south);
  const north = Math.min(90, bounds.north);
  const longitudeSpan = east - west;
  const latitudeSpan = north - south;
  if (
    ![west, east, bounds.south, bounds.north, size.width, size.height].every(Number.isFinite) ||
    west < -540 ||
    east > 540 ||
    longitudeSpan <= 0 ||
    latitudeSpan <= 0 ||
    longitudeSpan > 360 ||
    size.width <= 0 ||
    size.height <= 0
  )
    return undefined;

  const pixelsPerDegree = Math.max(size.width / longitudeSpan, size.height / latitudeSpan);
  const desiredLevel = Math.max(0, Math.ceil(Math.log2((180 * pixelsPerDegree) / TILE_SIZE)));
  let level = Math.max(0, Math.min(maxLevel, desiredLevel) - tileLevelOffset);
  const coverageAt = (tileLevel: number) => {
    const degrees = 180 / 2 ** tileLevel;
    return {
      degrees,
      firstColumn: Math.floor((west + 180) / degrees),
      lastColumn: Math.ceil((east + 180) / degrees) - 1,
      firstRow: Math.floor((90 - north) / degrees),
      lastRow: Math.ceil((90 - south) / degrees) - 1,
    };
  };
  let coverage = coverageAt(level);
  while (
    level > 0 &&
    (coverage.lastColumn - coverage.firstColumn + 1) * (coverage.lastRow - coverage.firstRow + 1) >
      maxTiles
  ) {
    coverage = coverageAt(--level);
  }

  const { degrees, firstColumn, lastColumn, firstRow, lastRow } = coverage;
  const tiles: RasterTile[] = [];
  const columns = 2 ** (level + 1);
  const side = (degrees / 360) * ATLAS_WIDTH;
  for (let row = firstRow; row <= lastRow; row += 1) {
    for (let column = firstColumn; column <= lastColumn; column += 1) {
      const wrapped = ((column % columns) + columns) % columns;
      tiles.push({
        url: tileUrl(level, wrapped, row),
        x: column * side,
        y: ((row * degrees) / 180) * ATLAS_HEIGHT,
        side,
      });
    }
  }
  if (!tiles.length) return undefined;
  return {
    key: [apiBase, style, level, firstColumn, lastColumn, firstRow, lastRow].join(":"),
    level: level + tileLevelOffset,
    desiredLevel,
    tiles,
  };
}

export async function fetchRasterTiles(
  tiles: readonly RasterTile[],
  signal: AbortSignal,
  request = fetch,
  maxBytes = Infinity,
) {
  const loaded: ({ tile: RasterTile; image: Blob } | undefined)[] = new Array(tiles.length);
  let next = 0;
  const load = async () => {
    while (!signal.aborted && next < tiles.length) {
      const index = next++;
      const tile = tiles[index];
      try {
        const response = await request(tile.url, {
          signal,
          credentials: "same-origin",
          referrerPolicy: "no-referrer",
          redirect: "error",
        });
        if (
          !response.ok ||
          !/^image\/(jpeg|png|webp)(;|$)/i.test(response.headers.get("content-type") ?? "")
        )
          continue;
        if (Number(response.headers.get("content-length")) > maxBytes) continue;
        const image = await response.blob();
        if (!signal.aborted && image.size > 0 && image.size <= maxBytes)
          loaded[index] = { tile, image };
      } catch {
        // The bundled map remains underneath when a tile fails.
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(MAX_CONCURRENT_TILES, tiles.length) }, load));
  return loaded.filter((entry): entry is { tile: RasterTile; image: Blob } => entry !== undefined);
}
