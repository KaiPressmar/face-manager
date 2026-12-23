import {
  API_BASE,
  apiFetch,
  readApiError,
  requestJson,
  requestOk,
  type ImagePathCleanupScope,
  type ImagePathCleanupStatus,
} from "./api";

export async function fetchLibraryExportStatus(): Promise<{ generated_at: string | null }> {
  const response = await apiFetch(`${API_BASE}/database/export-status`);
  if (!response.ok) throw new Error("Der letzte Sicherungsexport konnte nicht geladen werden.");
  return await response.json();
}

export type ReviewedImagePathCleanupStatus = ImagePathCleanupStatus & {
  review?: {
    token: string;
    paths: number;
    photos: number;
    faces: number;
    assignments: number;
    album_memberships: number;
    album_covers: number;
    favorites?: number;
  } | null;
  last_check?: {
    completed_at: string;
    scanned_paths: number;
    unavailable_paths: number;
  } | null;
};

async function requestCleanup(
  suffix: string,
  token?: string,
): Promise<ReviewedImagePathCleanupStatus> {
  return requestJson(
    `${API_BASE}/maintenance/image-paths/${suffix}`,
    {
      method: "POST",
      ...(token && {
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      }),
    },
    "Die Bereinigung konnte nicht vorbereitet oder gestartet werden.",
  );
}

export const reviewImagePathCleanup = () => requestCleanup("review");
export const applyImagePathCleanup = (token: string) => requestCleanup("removal", token);

export function requestFolderImagePathCleanup(
  scope: ImagePathCleanupScope,
  signal: AbortSignal,
  token?: string,
): Promise<ReviewedImagePathCleanupStatus> {
  return requestJson(
    `${API_BASE}/maintenance/image-paths/folder/${token ? "removal" : "review"}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...scope, ...(token && { token }) }),
      signal,
    },
    "Die Speicherortprüfung konnte nicht vorbereitet oder gestartet werden.",
  );
}

export interface RestorePreview {
  photos: number;
  people: number;
  albums: number;
  checksum: string;
}

export async function previewDatabaseRestore(file: File): Promise<RestorePreview> {
  return requestJson(
    `${API_BASE}/database/restore-preview`,
    {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    },
    "Die Sicherung konnte nicht geprüft werden.",
  );
}

export async function hasRestoreBackup(): Promise<boolean> {
  const response = await apiFetch(`${API_BASE}/database/restore-backup`);
  return response.ok && (await response.json()).available === true;
}

export async function downloadRestoreBackup(): Promise<Blob> {
  const response = await apiFetch(`${API_BASE}/database/restore-backup/file`);
  if (!response.ok) {
    throw new Error(
      await readApiError(response, "Die vorherige Bibliothek konnte nicht heruntergeladen werden."),
    );
  }
  return await response.blob();
}

export interface ArchiveRepairCandidate {
  face_id: number;
  image_id: number;
  person_name: string;
  restore_status: "unknown_person" | "not_face";
  source_name: string;
  source_date: string;
  photo_filename: string | null;
  token: string;
}

export interface ArchiveRepairBatch {
  batch_id: string;
  count: number;
}

export interface ArchiveRepairPreview {
  candidates: ArchiveRepairCandidate[];
  checked_backups: number;
  automatic_repaired: number;
  latest_batch: ArchiveRepairBatch | null;
  skipped_conflicts: number;
  truncated: boolean;
}

async function archiveRepairRequest<Result>(suffix = "", data?: object): Promise<Result> {
  return requestJson(
    `${API_BASE}/database/archive-repair${suffix}`,
    data && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    },
    "Die Zuordnungen konnten nicht geprüft oder geändert werden.",
  );
}

export const inspectArchiveRepair = () => archiveRepairRequest<ArchiveRepairPreview>();

export async function addArchiveRepairSnapshot(file: File): Promise<void> {
  await requestOk(
    `${API_BASE}/database/archive-repair/snapshots`,
    {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    },
    "Die Sicherung konnte nicht zum Vergleich gespeichert werden.",
  );
}

export const applyArchiveRepair = (tokens: string[]) =>
  archiveRepairRequest<ArchiveRepairBatch>("/apply", { tokens });
export const undoArchiveRepair = (batch_id: string) =>
  archiveRepairRequest<ArchiveRepairBatch>("/undo", { batch_id });
