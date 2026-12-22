import { API_BASE, readApiError } from "../../utils/api";
import type { VisualSearchResult, VisualSearchStatus } from "./visualSearchApi";

export interface SemanticModelOperation {
  id: string;
  method: "download" | "file";
  phase: "connecting" | "transferring" | "installing";
  received_bytes: number;
  total_bytes: number;
}

export interface SemanticSearchStatus extends VisualSearchStatus {
  model_installed: boolean;
  model_health?: "missing" | "damaged" | "ready";
  model_bytes: number;
  model_download_url: string;
  model_operation?: SemanticModelOperation;
}

export interface SemanticSearchResult extends VisualSearchResult {
  coverage?: { total: number; indexed?: number };
}

export interface SemanticSearchScope {
  album_id?: string;
  person_names?: readonly string[];
  from_date?: string;
  to_date?: string;
  /** Search only favorites. `favoritesOnly` is accepted as an alias. */
  favorites_only?: true;
  favoritesOnly?: true;
}

export interface PhotoWorkStatus {
  boosted: boolean;
  automatic_boost?: boolean;
  workers: number;
  effective_workers?: number;
  active_workers?: number;
  admission_paused?: boolean;
  index_lane_limit?: number;
  index_mode?: "idle" | "foreground" | "import";
  index_blocked_reason?: string | null;
  expires_at: number | null;
}

async function request<T>(path: string, fallback: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  if (!response.ok) throw new Error(await readApiError(response, fallback));
  return response.json();
}

const base = "/semantic-search";
const json = (body: object) => ({
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
export const fetchSemanticSearchStatus = (signal?: AbortSignal) =>
  request<SemanticSearchStatus>(`${base}/status`, "Inhaltssuche konnte nicht geladen werden.", {
    signal,
  });

export const updateSemanticSearch = (change: { enabled: boolean } | { paused: boolean }) =>
  request<SemanticSearchStatus>(
    `${base}/status`,
    "Die Einstellung konnte nicht gespeichert werden.",
    { method: "PATCH", ...json(change) },
  );

export const clearSemanticSearchIndex = () =>
  request<SemanticSearchStatus>(`${base}/index`, "Der Inhaltsindex konnte nicht gelöscht werden.", {
    method: "DELETE",
  });

export const installSemanticSearchModel = (file: File) =>
  request<SemanticSearchStatus>(
    `${base}/model`,
    "Das Modellpaket konnte nicht installiert werden.",
    {
      method: "POST",
      headers: { "Content-Type": "application/zip" },
      body: file,
    },
  );

export const downloadSemanticSearchModel = () =>
  request<SemanticSearchStatus>(
    `${base}/model/download`,
    "Das Modellpaket konnte nicht heruntergeladen werden.",
    {
      method: "POST",
    },
  );

export const searchPhotoContent = (
  text: string,
  scope: SemanticSearchScope,
  signal: AbortSignal,
) => {
  const { favoritesOnly, favorites_only, ...rest } = scope;
  return request<SemanticSearchResult>(
    `${base}/query`,
    "Fotos konnten nicht nach Inhalt durchsucht werden.",
    {
      method: "POST",
      ...json({
        text,
        ...rest,
        favorites_only: favorites_only || favoritesOnly ? true : undefined,
      }),
      signal,
    },
  );
};

/** Fire-and-forget: load the search model and photo vectors in the background so the first search is quick. */
export const warmSemanticSearch = () =>
  request<{ state: "warm" | "warming" | "skipped" }>(
    `${base}/warm`,
    "Die Suche konnte nicht vorbereitet werden.",
    { method: "POST" },
  ).catch(() => undefined);

export const fetchPhotoWorkStatus = (signal?: AbortSignal) =>
  request<PhotoWorkStatus>("/photo-work/status", "Der Arbeitsstatus konnte nicht geladen werden.", {
    signal,
  });

export const setPhotoWorkBoost = (active: boolean) =>
  request<PhotoWorkStatus>(
    active ? "/photo-work/boost?until_complete=true" : "/photo-work/boost",
    "Die Beschleunigung konnte nicht geändert werden.",
    {
      method: active ? "POST" : "DELETE",
    },
  );
