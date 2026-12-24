import { useEffect } from "react";
import { API_BASE, apiFetch, readApiError, requestJson } from "./api";
import { useApiResource } from "../hooks/useApiResource";
import type { GeoPhotoSelection } from "./geoPhotoSelection";

export const albumKindLabels = { event: "Ereignis", trip: "Reise", vacation: "Urlaub" } as const;
export type AlbumKind = keyof typeof albumKindLabels;

export interface PhotoAlbum {
  id: string;
  name: string;
  photo_count: number;
  cover_image_id: number | null;
  /** Thumbnail URL version of the cover photo; null without a content hash. */
  cover_thumbnail_version?: string | null;
  created_at: string;
  updated_at: string;
  journey: AlbumJourney | null;
  kind?: AlbumKind | null;
  suggestion_id?: string | null;
  layout_draft?: object | null;
}

export interface AlbumJourney {
  from_date?: string | null;
  to_date?: string | null;
  detail: "trip" | "city";
  title?: string | null;
  arrival_included?: boolean;
  departure_included?: boolean;
}

export type AlbumPhotos = { image_ids: readonly number[]; expected_library_id?: string };

export interface AlbumSuggestion {
  id: string;
  kind: "event" | "trip";
  possible_vacation: boolean;
  start_time?: string;
  title: string;
  from_date: string;
  to_date: string;
  photo_count: number;
  cover_image_id: number;
  location_hints?: { latitude: number; longitude: number }[];
  reason: string;
}

interface AlbumSuggestionList {
  year: number | null;
  years: number[];
  suggestions: AlbumSuggestion[];
  truncated?: boolean;
}

export interface AlbumSuggestionDetail extends AlbumSuggestion {
  image_ids: number[];
  optional_images: { id: number; reason: string }[];
  inferred_ids: number[];
  expected_library_id: string;
}

export const fetchAlbumSuggestions = (year: number | undefined, signal: AbortSignal) =>
  requestJson<AlbumSuggestionList>(
    `${API_BASE}/album-suggestions${year === undefined ? "" : `?year=${year}`}`,
    { signal },
    "Die Albumvorschläge konnten nicht geladen werden.",
  );

export const fetchAlbumSuggestion = (id: string, year: number, signal: AbortSignal) =>
  requestJson<AlbumSuggestionDetail>(
    `${API_BASE}/album-suggestions/${encodeURIComponent(id)}?year=${year}`,
    { signal },
    "Der Albumvorschlag konnte nicht geladen werden.",
  );

const albumsEvent = "face-manager:albums-changed";

async function albumRequest<Result>(
  path: string,
  message: string,
  { signal, method, body }: { signal?: AbortSignal; method?: string; body?: object } = {},
) {
  const response = await apiFetch(`${API_BASE}/albums${path}`, {
    method,
    signal,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw new Error(await readApiError(response, message));
  const result: Result = await response.json();
  if (method) window.dispatchEvent(new CustomEvent(albumsEvent, { detail: result }));
  return result;
}

export const fetchPhotoAlbums = (signal?: AbortSignal) =>
  albumRequest<{ albums: PhotoAlbum[] }>("", "Die Alben konnten nicht geladen werden.", { signal });

export const snapshotAlbumPhotos = (selection: GeoPhotoSelection, signal: AbortSignal) =>
  requestJson<Required<AlbumPhotos>>(
    `${API_BASE}/albums/photo-selection`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(selection),
      signal,
    },
    "Die Fotoauswahl konnte nicht geladen werden.",
  );

export const createPhotoAlbum = (
  name: string,
  photos?: AlbumPhotos,
  journey?: AlbumJourney,
  classification?: { kind: AlbumKind; suggestion_id?: string },
) =>
  albumRequest<PhotoAlbum>("", "Das Album konnte nicht erstellt werden.", {
    method: "POST",
    body: { name, ...photos, journey, ...classification },
  });

export const updatePhotoAlbum = (
  id: string,
  changes: {
    name?: string;
    cover_image_id?: number | null;
    journey?: AlbumJourney | null;
    kind?: AlbumKind | null;
    layout_draft?: object | null;
  },
) =>
  albumRequest<PhotoAlbum>(
    `/${encodeURIComponent(id)}`,
    "Das Album konnte nicht bearbeitet werden.",
    { method: "PATCH", body: changes },
  );

export const deletePhotoAlbum = (id: string) =>
  albumRequest<{ status: "deleted" }>(
    `/${encodeURIComponent(id)}`,
    "Das Album konnte nicht gelöscht werden.",
    { method: "DELETE" },
  );

export const addPhotoAlbumImages = (id: string, photos: AlbumPhotos) =>
  albumRequest<PhotoAlbum>(
    `/${encodeURIComponent(id)}/photos`,
    "Die Fotos konnten nicht hinzugefügt werden.",
    { method: "POST", body: photos },
  );

export const removePhotoAlbumImages = (id: string, imageIds: readonly number[]) =>
  albumRequest<PhotoAlbum>(
    `/${encodeURIComponent(id)}/photos`,
    "Die Fotos konnten nicht aus dem Album entfernt werden.",
    { method: "DELETE", body: { image_ids: imageIds } },
  );

export function usePhotoAlbums(active = true) {
  const { data, loading, error, reload } = useApiResource(
    "albums",
    (signal) => fetchPhotoAlbums(signal),
    {
      active,
      topics: ["clusters"],
      // Album changes reload at once, as they did before; the events are already rare.
      debounceMs: 0,
      // A library swap invalidates every album, so none may stay visible meanwhile.
      shouldReload: (_topic, update: { reason?: string } | null) =>
        update?.reason === "database_import" ? "reset" : update?.reason === "albums_changed",
      fallbackError: "Alben konnten nicht geladen werden.",
    },
  );

  useEffect(() => {
    if (!active) return;
    window.addEventListener(albumsEvent, reload);
    return () => window.removeEventListener(albumsEvent, reload);
  }, [active, reload]);

  return { albums: data?.albums ?? EMPTY_ALBUMS, loading, error, reload };
}

const EMPTY_ALBUMS: PhotoAlbum[] = [];
