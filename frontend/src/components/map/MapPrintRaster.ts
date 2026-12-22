import type { MapBounds } from "./WorldMap";
import {
  fetchRasterTiles,
  planPrintRasterTiles,
  planPrintReliefTiles,
  type PrintRasterPlan,
  type RasterTile,
} from "./rasterTiles";

const REQUEST_TIMEOUT_MS = 15_000;
const MAX_TILE_BYTES = 2 * 1024 * 1024;
const MAX_PRINT_BYTES = 16 * 1024 * 1024;
const MAX_RELIEF_PACK_BYTES = 4 * 1024 * 1024;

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
    if (!fullSize) throw new Error("Die Rasterkachel hat nicht die erwartete Auflösung.");
  }
  const data = new Uint8Array(await image.arrayBuffer());
  let binary = "";
  for (let offset = 0; offset < data.length; offset += 32768) {
    binary += String.fromCharCode(...data.subarray(offset, offset + 32768));
  }
  const mimeType = image.type.toLowerCase().split(";", 1)[0].trim();
  return `data:${mimeType};base64,${btoa(binary)}`;
}

const unavailable: PrintRasterResult = { tiles: [], status: "unavailable", limited: false };

export function loadPrintRaster(
  style: "satellite",
  bounds: MapBounds,
  size: { width: number; height: number },
  signal: AbortSignal,
  apiBase = "/api",
): Promise<PrintRasterResult> {
  const plan =
    style === "satellite" ? planPrintRasterTiles(style, bounds, size, apiBase) : undefined;
  return loadPrintTiles(plan, signal);
}

export async function loadPrintRelief(
  bounds: MapBounds,
  size: { width: number; height: number },
  signal: AbortSignal,
): Promise<PrintRasterResult> {
  const assetBase = new URL("map/print-relief/", document.baseURI).href;
  try {
    const response = await fetch(`${assetBase}manifest.json`, {
      signal,
      credentials: "same-origin",
      redirect: "error",
    });
    if (!response.ok || !response.headers.get("content-type")?.includes("application/json"))
      return unavailable;
    const manifest = await response.json();
    if (
      manifest.source !== "natural-earth-sr-2.0.0" ||
      manifest.nativeLevel !== 3 ||
      typeof manifest.tiles !== "object" ||
      !manifest.tiles
    )
      return unavailable;
    const packs = new Map<string, Promise<ArrayBuffer>>();
    const request: typeof fetch = async (input, options) => {
      const key = String(input).slice(assetBase.length, -".webp".length);
      const entry = manifest.tiles[key];
      if (!Array.isArray(entry) || entry.length !== 3) return new Response(null, { status: 404 });
      const [pack, start, length] = entry;
      if (
        typeof pack !== "string" ||
        !/^[0-3]-[0-3]-[0-1]\.bin$/.test(pack) ||
        !Number.isSafeInteger(start) ||
        !Number.isSafeInteger(length) ||
        start < 0 ||
        length <= 0 ||
        length > MAX_TILE_BYTES ||
        start + length > MAX_RELIEF_PACK_BYTES
      ) {
        return new Response(null, { status: 404 });
      }
      let pending = packs.get(pack);
      if (!pending) {
        pending = fetch(`${assetBase}${pack}`, options).then(async (packed) => {
          if (!packed.ok || Number(packed.headers.get("content-length")) > MAX_RELIEF_PACK_BYTES) {
            throw new Error("Reliefdaten sind nicht verfügbar.");
          }
          const data = await packed.arrayBuffer();
          if (data.byteLength > MAX_RELIEF_PACK_BYTES) throw new Error("Reliefdaten sind zu groß.");
          return data;
        });
        packs.set(pack, pending);
      }
      const data = await pending;
      return start + length <= data.byteLength
        ? new Response(data.slice(start, start + length), {
            headers: { "content-type": "image/webp" },
          })
        : new Response(null, { status: 404 });
    };
    return loadPrintTiles(
      planPrintReliefTiles(bounds, size, assetBase, manifest.nativeLevel),
      signal,
      request,
    );
  } catch {
    return unavailable;
  }
}

async function loadPrintTiles(
  plan: PrintRasterPlan | undefined,
  signal: AbortSignal,
  request = fetch,
): Promise<PrintRasterResult> {
  if (!plan || signal.aborted) return unavailable;

  const controller = new AbortController();
  const cancel = () => controller.abort();
  signal.addEventListener("abort", cancel, { once: true });
  const timeout = setTimeout(cancel, REQUEST_TIMEOUT_MS);
  try {
    const loaded = await fetchRasterTiles(plan.tiles, controller.signal, request, MAX_TILE_BYTES);
    const tiles: PrintRasterTile[] = [];
    let remainingBytes = MAX_PRINT_BYTES;
    for (const {
      tile: { x, y, side },
      image,
    } of loaded) {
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
    const status = !tiles.length
      ? "unavailable"
      : tiles.length === plan.tiles.length
        ? "ready"
        : "partial";
    return {
      tiles,
      status,
      level: plan.level,
      desiredLevel: plan.desiredLevel,
      limited: plan.level < plan.desiredLevel,
    };
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort", cancel);
  }
}
