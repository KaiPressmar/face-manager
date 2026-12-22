import { API_BASE, apiFetch, readApiError, requestJson } from "./api";

export interface ImportSourceConflict {
  original_path: string;
  candidate_paths: string[];
}

export interface ImportSource {
  id: string;
  folder_path: string;
  auto_scan: boolean;
  auto_import: boolean;
  status: "idle" | "queued" | "running" | "completed" | "offline" | "failed" | "preview_ready";
  last_scan_at: string | null;
  last_success_at: string | null;
  scanned_files: number;
  new_files: number;
  new_folders: number;
  relinked_files: number;
  unavailable_files: number;
  conflicts: number;
  error: string | null;
  pending_path: string | null;
  auto_import_blocked: boolean;
  conflict_candidates?: ImportSourceConflict[];
  excluded_folders?: string[];
  catalog_hidden_folders?: string[];
  known_folders?: string[];
}

export interface CatalogVisibilityPreview {
  source_revision: number;
  relative_path: string;
  hidden: boolean;
  locations: number;
  photos: number;
  photos_with_other_locations: number;
}

export interface ImportSourcesSnapshot {
  library_id: string;
  sources: ImportSource[];
}

const base = `${API_BASE}/import-sources`;
const sourcePath = (id: string) => `${base}/${encodeURIComponent(id)}`;

export async function fetchImportSources(
  signal: AbortSignal,
  includeFolders = false,
): Promise<ImportSourcesSnapshot> {
  const url = includeFolders ? `${base}?include_folders=true` : base;
  return requestJson(url, { signal }, "Die Bilderordner konnten nicht geladen werden.");
}

async function updateSource(
  url: string,
  method: "POST" | "PATCH",
  libraryId: string,
  data: object,
): Promise<ImportSource> {
  return requestJson(
    url,
    {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...data, library_id: libraryId }),
    },
    "Der Bilderordner konnte nicht geändert werden.",
  );
}

export const registerImportSource = (path: string, libraryId: string) =>
  updateSource(base, "POST", libraryId, { folder_path: path });

export const configureImportSource = (
  id: string,
  libraryId: string,
  settings: { auto_scan?: boolean; auto_import?: boolean },
) => updateSource(sourcePath(id), "PATCH", libraryId, settings);

export const setImportSourceExclusion = (
  id: string,
  libraryId: string,
  relativePath: string,
  excluded: boolean,
) =>
  updateSource(`${sourcePath(id)}/exclusions`, "PATCH", libraryId, {
    relative_path: relativePath,
    excluded,
  });

export function previewImportSourceCatalogVisibility(
  id: string,
  libraryId: string,
  relativePath: string,
  hidden: boolean,
  signal: AbortSignal,
) {
  return requestJson<CatalogVisibilityPreview>(
    `${sourcePath(id)}/catalog-visibility/preview`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ library_id: libraryId, relative_path: relativePath, hidden }),
      signal,
    },
    "Die Auswirkungen auf die Bibliothek konnten nicht geprüft werden.",
  );
}

export const confirmImportSourceCatalogVisibility = (
  id: string,
  libraryId: string,
  expected: CatalogVisibilityPreview,
) => updateSource(`${sourcePath(id)}/catalog-visibility`, "PATCH", libraryId, { expected });

export const scanImportSource = (id: string, libraryId: string, importNew: boolean) =>
  updateSource(`${sourcePath(id)}/scan`, "POST", libraryId, importNew ? { import_new: true } : {});

export const relinkImportSource = (id: string, libraryId: string, path: string, confirm = false) =>
  updateSource(`${sourcePath(id)}/relink`, "POST", libraryId, {
    folder_path: path,
    ...(confirm ? { confirm } : {}),
  });

export const resolveImportSourceConflict = (
  id: string,
  libraryId: string,
  originalPath: string,
  newPath: string,
) =>
  updateSource(`${sourcePath(id)}/resolve`, "POST", libraryId, {
    original_path: originalPath,
    new_path: newPath,
  });

async function deleteSource(url: string, libraryId: string, fallback: string): Promise<Response> {
  const query = new URLSearchParams({ library_id: libraryId });
  const response = await apiFetch(`${url}?${query}`, { method: "DELETE" });
  if (!response.ok) throw new Error(await readApiError(response, fallback));
  return response;
}

export async function cancelImportSourceRelink(
  id: string,
  libraryId: string,
): Promise<ImportSource> {
  const response = await deleteSource(
    `${sourcePath(id)}/relink`,
    libraryId,
    "Die Vorschau konnte nicht verworfen werden.",
  );
  return response.json();
}

export async function removeImportSource(id: string, libraryId: string): Promise<void> {
  await deleteSource(sourcePath(id), libraryId, "Der Bilderordner konnte nicht entfernt werden.");
}
