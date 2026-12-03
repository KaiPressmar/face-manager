import { API_BASE, readApiError } from "../../utils/api";

export const MAX_VISUAL_EXAMPLE_BYTES = 16 * 1024 * 1024;

export interface VisualSearchStatus {
  enabled: boolean;
  paused: boolean;
  state: "disabled" | "pending" | "paused" | "indexing" | "ready" | "partial" | "unavailable";
  indexed: number;
  total: number;
  unavailable: number;
  storage_limited?: boolean;
  limit: number;
  encoder_version: string | null;
}

export const visualSearchStateLabels: Record<VisualSearchStatus["state"], string> = {
  disabled: "Die visuelle Suche ist ausgeschaltet.",
  pending: "Die Vorbereitung startet, sobald die Bibliothek nicht mit anderen Aufgaben beschäftigt ist.",
  paused: "Die Vorbereitung ist pausiert. Bereits vorbereitete Fotos bleiben durchsuchbar.",
  indexing: "Fotos werden im Hintergrund für die Suche vorbereitet.",
  ready: "Die Vorbereitung ist abgeschlossen.",
  partial: "Der vorbereitete Teil der Bibliothek ist durchsuchbar.",
  unavailable: "Das Modell ist gerade nicht verfügbar. Prüfe den Status erneut.",
};

export function visualSearchStatusLabel(status: VisualSearchStatus) {
  return status.storage_limited
    ? "Die Vorbereitung wartet auf freien Speicherplatz. Bereits erfasste Fotos bleiben durchsuchbar."
    : visualSearchStateLabels[status.state];
}

export interface VisualSearchMatch {
  id: number;
  filename: string;
  score: number;
  is_variant?: boolean;
}

export interface VisualSearchResult {
  items: VisualSearchMatch[];
  status: VisualSearchStatus;
}

type SettingsChange = { enabled: boolean } | { paused: boolean };
type SearchSource = { imageId: number } | { file: File };
type SearchScope = { albumId: string } | { personId: number };

// Visual search has recoverable conflicts of its own. Keep their feedback
// inside this workflow rather than opening a global background-task notice.
async function visualRequest<T>(path: string, fallback: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}/visual-search${path}`, init);
  if (!response.ok) throw new Error(await readApiError(response, fallback));
  return await response.json() as T;
}

export const fetchVisualSearchStatus = (signal?: AbortSignal) =>
  visualRequest<VisualSearchStatus>("/status", "Der Stand der visuellen Suche konnte nicht geladen werden.", { signal });

export const updateVisualSearchSettings = (change: SettingsChange, signal?: AbortSignal) =>
  visualRequest<VisualSearchStatus>("/status", "Die Einstellung konnte nicht gespeichert werden.", {
    method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(change), signal,
  });

export const clearVisualSearchIndex = (signal?: AbortSignal) =>
  visualRequest<VisualSearchStatus>("/index", "Der Suchindex konnte nicht gelöscht werden.", { method: "DELETE", signal });

export function searchSimilarPhotos(source: SearchSource, scope?: SearchScope, signal?: AbortSignal) {
  const fallback = "Ähnliche Fotos konnten nicht gesucht werden.";
  const albumId = scope && "albumId" in scope ? scope.albumId : undefined;
  const personId = scope && "personId" in scope ? scope.personId : undefined;
  if ("file" in source) {
    const params = new URLSearchParams();
    if (albumId) params.set("album_id", albumId);
    if (personId !== undefined) params.set("person_id", String(personId));
    const query = params.size ? `?${params}` : "";
    return visualRequest<VisualSearchResult>(`/example${query}`, fallback, {
      method: "POST",
      headers: { "Content-Type": source.file.type || "application/octet-stream" },
      body: source.file,
      signal,
    });
  }
  return visualRequest<VisualSearchResult>("/query", fallback, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image_id: source.imageId, album_id: albumId, person_id: personId }),
    signal,
  });
}
