import type { MapBounds } from "./WorldMap";
import { fetchRasterTiles, planPrintRasterTiles, type RasterTile } from "./rasterTiles";

const REQUEST_TIMEOUT_MS = 15_000;
const MAX_TILE_BYTES = 2 * 1024 * 1024;
const MAX_PRINT_BYTES = 16 * 1024 * 1024;

export interface PrintRasterTile extends Omit<RasterTile, "url"> {
  dataUrl: string;
}

export interface PrintRasterResult {
  tiles: PrintRasterTile[];
  status: "ready" | "partial" | "unavailable";
  level?: number;
  desiredLevel?: number;
  limited: boolean;
}

async function embedTile(image: Blob) {
  if (typeof createImageBitmap === "function") {
    const bitmap = await createImageBitmap(image);
    const fullSize = bitmap.width === 1024 && bitmap.height === 1024;
    bitmap.close();
    if (!fullSize) throw new Error("Die Satellitenkachel hat nicht die erwartete Auflösung.");
  }
  const data = new Uint8Array(await image.arrayBuffer());
  let binary = "";
  for (let offset = 0; offset < data.length; offset += 32768) {
    binary += String.fromCharCode(...data.subarray(offset, offset + 32768));
  }
  const mimeType = image.type.toLowerCase().split(";", 1)[0].trim();
  return `data:${mimeType};base64,${btoa(binary)}`;
}

export async function loadPrintRaster(style: "satellite", bounds: MapBounds, size: { width: number; height: number },
  signal: AbortSignal, apiBase = "/api"): Promise<PrintRasterResult> {
  const unavailable: PrintRasterResult = { tiles: [], status: "unavailable", limited: false };
  if (style !== "satellite") return unavailable;
  const plan = planPrintRasterTiles(style, bounds, size, apiBase);
  if (!plan || signal.aborted) return unavailable;

  const controller = new AbortController();
  const cancel = () => controller.abort();
  signal.addEventListener("abort", cancel, { once: true });
  const timeout = setTimeout(cancel, REQUEST_TIMEOUT_MS);
  try {
    const loaded = await fetchRasterTiles(plan.tiles, controller.signal, fetch, MAX_TILE_BYTES);
    const tiles: PrintRasterTile[] = [];
    let remainingBytes = MAX_PRINT_BYTES;
    for (const { tile: { x, y, side }, image } of loaded) {
      if (signal.aborted) return unavailable;
      if (image.size > remainingBytes) continue;
      try {
        const dataUrl = await embedTile(image);
        if (signal.aborted) return unavailable;
        tiles.push({ x, y, side, dataUrl });
        remainingBytes -= image.size;
      } catch {
        // Leave the bundled map visible at unreadable tiles.
      }
    }
    const status = !tiles.length ? "unavailable" : tiles.length === plan.tiles.length ? "ready" : "partial";
    return { tiles, status, level: plan.level, desiredLevel: plan.desiredLevel, limited: plan.level < plan.desiredLevel };
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort", cancel);
  }
}
