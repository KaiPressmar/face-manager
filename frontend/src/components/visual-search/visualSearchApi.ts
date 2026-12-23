import { API_BASE, readApiError } from "../../utils/api";

export const MAX_VISUAL_EXAMPLE_BYTES = 16 * 1024 * 1024;
/** Ranked matches a search response carries at most; mirrors the backend limit. */
export const MAX_SEARCH_MATCHES = 200;

export interface VisualSearchStatus {
  enabled: boolean;
  paused: boolean;
  state: "disabled" | "pending" | "paused" | "indexing" | "ready" | "partial" | "unavailable";
  indexed: number;
  total: number;
  unavailable: number;
  storage_limited?: boolean;
  phase?: string;
  blocked_reason?: string | null;
  waiting_seconds?: number | null;
  last_commit_at?: number | null;
  limit: number;
  encoder_version: string | null;
}

export const visualSearchStateLabels: Record<VisualSearchStatus["state"], string> = {
  disabled: "Die visuelle Suche ist ausgeschaltet.",
  pending:
    "Die Vorbereitung startet, sobald die Bibliothek nicht mit anderen Aufgaben beschäftigt ist.",
  paused: "Die Vorbereitung ist pausiert. Bereits vorbereitete Fotos bleiben durchsuchbar.",
  indexing: "Fotos werden im Hintergrund für die Suche vorbereitet.",
  ready: "Die Vorbereitung ist abgeschlossen.",
  partial: "Der vorbereitete Teil der Bibliothek ist durchsuchbar.",
  unavailable: "Das Modell ist gerade nicht verfügbar. Prüfe den Status erneut.",
};

const indexPhases: Readonly<Record<string, string>> = {
  waiting: "Wartet",
  reconciling: "Gleicht Bibliothek ab",
  preparing: "Lädt Suchmodell",
  indexing: "Bereitet Fotos vor",
  fingerprints: "Prüft auf Bildvarianten",
  ready: "Vorbereitung abgeschlossen",
};

const indexBlockers: Readonly<Record<string, string>> = {
  storage: "Wartet auf freien Speicherplatz.",
  memory: "Wartet auf freien Arbeitsspeicher.",
  model_memory: "Wartet auf Arbeitsspeicher für das Suchmodell.",
  model: "Das Suchmodell ist noch nicht einsatzbereit.",
  waiting_for_capacity: "Wartet auf freie Rechenkapazität.",
  waiting_for_library: "Wartet auf die Bibliothek.",
  sources: "Wartet auf erreichbare Bilderordner.",
  library_restore: "Die Bibliothek wird wiederhergestellt.",
  library_recovery: "Die Bibliothek wird überprüft.",
  import_finalizing: "Ein Import wird abgeschlossen.",
  application_stopping: "Face Manager wird beendet.",
  update_install: "Ein Update wird installiert.",
  foreground_write: "Eine Änderung an der Bibliothek hat Vorrang.",
  interactive_read: "Angeforderte Fotos und Ansichten haben Vorrang.",
  concurrent_import: "Ein Import hat gerade Vorrang.",
};

export function photoIndexBlockedReasonLabel(reason?: string | null) {
  return reason && Object.prototype.hasOwnProperty.call(indexBlockers, reason)
    ? indexBlockers[reason]
    : undefined;
}

export function photoIndexPhaseLabel(status: VisualSearchStatus) {
  if (status.paused) return "Pausiert";
  const phase = status.phase;
  return phase && Object.prototype.hasOwnProperty.call(indexPhases, phase)
    ? indexPhases[phase]
    : undefined;
}

export function visualSearchStatusLabel(status: VisualSearchStatus) {
  if (status.storage_limited) {
    return "Die Vorbereitung wartet auf freien Speicherplatz. Bereits erfasste Fotos bleiben durchsuchbar.";
  }
  if (status.enabled && !status.paused) {
    const blocker = photoIndexBlockedReasonLabel(status.blocked_reason);
    if (blocker) return blocker;
    if (status.phase === "reconciling")
      return "Vorhandene Suchdaten werden mit der Bibliothek abgeglichen.";
    if (status.phase === "preparing") return "Das Suchmodell wird geladen.";
    if (status.phase === "fingerprints")
      return "Bildvarianten bereits erfasster Fotos werden geprüft.";
  }
  return visualSearchStateLabels[status.state];
}

export interface VisualSearchMatch {
  id: number;
  filename: string;
  score: number;
  is_variant?: boolean;
  is_favorite?: boolean;
  /** Version for a browser-cacheable thumbnail URL; absent without a content hash. */
  thumbnail_version?: string | null;
}

export interface VisualSearchResult {
  items: VisualSearchMatch[];
  status: VisualSearchStatus;
  /** More than MAX_SEARCH_MATCHES candidates existed; only the best are listed. */
  truncated?: boolean;
  candidates?: number;
}

type SettingsChange = { enabled: boolean } | { paused: boolean };
type SearchSource = { imageId: number } | { file: File };
export type VisualSearchFilter = {
  albumId?: string;
  personId?: number;
  personNames?: readonly string[];
  fromDate?: string;
  toDate?: string;
  favoritesOnly?: true;
};

export class VisualReferencePendingError extends Error {}

// Visual search has recoverable conflicts of its own. Keep their feedback
// inside this workflow rather than opening a global background-task notice.
async function visualRequest<T>(path: string, fallback: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}/visual-search${path}`, init);
  if (!response.ok) {
    const message = await readApiError(response, fallback);
    if (
      response.status === 409 &&
      response.headers.get("X-Face-Manager-Reference-Pending") === "1"
    ) {
      throw new VisualReferencePendingError(message);
    }
    throw new Error(message);
  }
  return (await response.json()) as T;
}

export const fetchVisualSearchStatus = (signal?: AbortSignal) =>
  visualRequest<VisualSearchStatus>(
    "/status",
    "Der Stand der visuellen Suche konnte nicht geladen werden.",
    { signal },
  );

export const updateVisualSearchSettings = (change: SettingsChange, signal?: AbortSignal) =>
  visualRequest<VisualSearchStatus>("/status", "Die Einstellung konnte nicht gespeichert werden.", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(change),
    signal,
  });

export const clearVisualSearchIndex = (signal?: AbortSignal) =>
  visualRequest<VisualSearchStatus>("/index", "Der Suchindex konnte nicht gelöscht werden.", {
    method: "DELETE",
    signal,
  });

export function searchSimilarPhotos(
  source: SearchSource,
  scope?: VisualSearchFilter,
  signal?: AbortSignal,
) {
  const fallback = "Ähnliche Fotos konnten nicht gesucht werden.";
  const albumId = scope?.albumId;
  const personId = scope?.personId;
  const personNames = scope?.personNames;
  const fromDate = scope?.fromDate;
  const toDate = scope?.toDate;
  const favoritesOnly = scope?.favoritesOnly ? true : undefined;
  if ("file" in source) {
    const params = new URLSearchParams();
    if (albumId) params.set("album_id", albumId);
    if (personId !== undefined) params.set("person_id", String(personId));
    for (const person of personNames ?? []) params.append("person_names", person);
    if (fromDate) params.set("from_date", fromDate);
    if (toDate) params.set("to_date", toDate);
    if (favoritesOnly) params.set("favorites_only", "true");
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
    body: JSON.stringify({
      image_id: source.imageId,
      album_id: albumId,
      person_id: personId,
      person_names: personNames,
      from_date: fromDate,
      to_date: toDate,
      favorites_only: favoritesOnly,
    }),
    signal,
  });
}
