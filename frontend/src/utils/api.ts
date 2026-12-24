import type { ThemeMode } from "./theme";
import type { GeoPhotoSelection } from "./geoPhotoSelection";
import type { ApiPerson } from "./personNameCore";
import {
  busyRetryDelay,
  createSharedRequests,
  isBusyRetryable,
  MAX_BUSY_ATTEMPTS,
  parseRetryAfter,
  waitFor,
} from "./requestPolicy";

declare global {
  interface Window {
    FACE_MANAGER_API_BASE?: string;
  }
}

function resolveApiBase() {
  const configuredBase = window.FACE_MANAGER_API_BASE || import.meta.env.VITE_API_BASE;
  if (configuredBase) {
    return configuredBase.replace(/\/$/, "");
  }
  if (import.meta.env.DEV) {
    // Vite proxies the same-origin /api path to the backend. This keeps API and
    // event-stream connections stable in WSL, containers and remote browsers.
    return "/api";
  }
  return `${window.location.origin}/api`;
}

export const API_BASE = resolveApiBase();

function resolveDisplayPlatform() {
  const userAgentPlatform =
    (
      navigator as Navigator & {
        userAgentData?: { platform?: string };
      }
    ).userAgentData?.platform ||
    navigator.platform ||
    "";
  return /win/i.test(userAgentPlatform) ? "windows" : "linux";
}

const DISPLAY_PLATFORM = resolveDisplayPlatform();

export const OPERATION_BLOCKED_EVENT = "face-manager:operation-blocked";
const PERSON_SUGGESTION_PHOTO_CONFLICT = "person_suggestion_photo_conflict";

/** Fired while a write is repeated because the library is briefly busy. */
export const LIBRARY_BUSY_RETRY_EVENT = "face-manager:library-busy-retry";
export interface LibraryBusyRetryDetail {
  /** Retry number that is about to be sent; 0 once the write is finished. */
  attempt: number;
  delayMs: number;
  /** Set when the repeated write has finished, successfully or not. */
  settled?: { ok: boolean };
}

function announceBusyRetry(detail: LibraryBusyRetryDetail) {
  window.dispatchEvent(
    new CustomEvent<LibraryBusyRetryDetail>(LIBRARY_BUSY_RETRY_EVENT, { detail }),
  );
}

function requestPath(input: string) {
  try {
    return new URL(input, window.location.origin).pathname.replace(/\/+$/, "");
  } catch {
    return input;
  }
}

/**
 * Identical reads in flight are shared. A write or a change event starts a new
 * data generation, so later reads never join a request that may be outdated.
 */
const sharedReads = createSharedRequests();

export function invalidateSharedReads() {
  sharedReads.invalidate();
}

/**
 * GET `${API_BASE}/${path}` shared with callers that ask for the same path and
 * query at the same time. Only requests in flight are shared, results are never
 * cached; every caller gets the same parsed object, so callers must not mutate it.
 */
function sharedRead<T>(
  path: string,
  signal: AbortSignal | undefined,
  read: (res: Response) => Promise<T>,
): Promise<T> {
  return sharedReads.run(path, signal, async (shared) =>
    read(await apiFetch(`${API_BASE}/${path}`, { signal: shared })),
  );
}

export async function apiFetch(input: string, init: RequestInit = {}) {
  const mediaEpoch = mediaTokenEpoch;
  const headers = new Headers(init.headers);
  headers.set("x-face-manager-display-platform", DISPLAY_PLATFORM);
  const method = (init.method ?? "GET").toUpperCase();
  const retryable = isBusyRetryable(method, requestPath(input), init.body);
  let attempt = 1;
  let response: Response;
  let ok = false;
  try {
    for (;;) {
      response = await fetch(input, { ...init, headers });
      if (!retryable || response.status !== 503 || attempt >= MAX_BUSY_ATTEMPTS) break;
      const retryAfter = parseRetryAfter(response.headers.get("Retry-After"), Date.now());
      if (retryAfter === null || (await requiresLibraryRecovery(response))) break;
      const delayMs = busyRetryDelay(attempt, retryAfter);
      announceBusyRetry({ attempt, delayMs });
      attempt += 1;
      await waitFor(delayMs, init.signal);
    }
    ok = response.ok;
  } finally {
    if (attempt > 1) announceBusyRetry({ attempt: 0, delayMs: 0, settled: { ok } });
  }
  learnMediaToken(response.headers?.get(MEDIA_REVISION_HEADER), mediaEpoch);
  if (method !== "GET" && method !== "HEAD" && response.ok) sharedReads.invalidate();
  if (response.status === 409) {
    const payload = await response
      .clone()
      .json()
      .catch(() => null);
    const nameConflict =
      typeof payload?.detail === "object" &&
      payload.detail !== null &&
      "conflict" in payload.detail;
    if (payload?.code !== PERSON_SUGGESTION_PHOTO_CONFLICT && !nameConflict) {
      const detail =
        typeof payload?.detail === "string"
          ? payload.detail
          : "Diese Aktion ist während der laufenden Hintergrundarbeit vorübergehend gesperrt.";
      window.dispatchEvent(new CustomEvent(OPERATION_BLOCKED_EVENT, { detail }));
    }
  }
  return response;
}

export async function readApiError(res: Response, fallback: string) {
  try {
    const payload = await res.json();
    if (
      payload &&
      typeof payload === "object" &&
      "detail" in payload &&
      typeof payload.detail === "string"
    ) {
      return payload.detail;
    }
    if (
      payload &&
      typeof payload === "object" &&
      payload.detail &&
      typeof payload.detail === "object" &&
      typeof payload.detail.message === "string"
    ) {
      return payload.detail.message;
    }
  } catch {
    // Ignore non-JSON error bodies.
  }
  return fallback;
}

/** `apiFetch` + JSON body; non-2xx responses throw `Error(readApiError(...))`. */
export async function requestJson<T>(
  input: string,
  init: RequestInit | undefined,
  fallback: string,
): Promise<T> {
  const response = await apiFetch(input, init);
  if (!response.ok) throw new Error(await readApiError(response, fallback));
  return response.json();
}

/** `apiFetch` without a response body; non-2xx responses throw like `requestJson`. */
export async function requestOk(
  input: string,
  init: RequestInit | undefined,
  fallback: string,
): Promise<void> {
  const response = await apiFetch(input, init);
  if (!response.ok) throw new Error(await readApiError(response, fallback));
}

export function eventsUrl() {
  return `${API_BASE}/events`;
}

export class LibraryRecoveryRequired extends Error {}

export async function requiresLibraryRecovery(response: Response) {
  if (response.status !== 503) return false;
  const body = await response
    .clone()
    .json()
    .catch(() => null);
  return body?.code === "library_recovery_required";
}

let libraryMediaRevision = 0;
const correctedCrops = new Map<number, number>();

export function invalidateFaceCrop(faceId: number) {
  correctedCrops.set(faceId, Date.now());
}

export function invalidateLibraryMediaUrls() {
  libraryMediaRevision += 1;
  correctedCrops.clear();
}

/**
 * Library media token from the `X-Media-Revision` header of API responses.
 * Face crop URLs carry it as `m`; the server lets the browser keep a crop only
 * while the token is current and changes it whenever any crop could change
 * (box, photo content, deleted faces, restored or switched library).
 */
const MEDIA_REVISION_HEADER = "X-Media-Revision";
let mediaToken: string | null = null;
let mediaTokenEpoch = 0;

/** Apply a token unless the library changed after the request started. */
function learnMediaToken(token: string | null | undefined, requestEpoch: number) {
  if (token && requestEpoch === mediaTokenEpoch) mediaToken = token;
}

/** Forget the token when another library becomes active; crops revalidate until a new one arrives. */
export function resetMediaToken() {
  mediaToken = null;
  mediaTokenEpoch += 1;
}

export function currentMediaToken() {
  return mediaToken;
}

function imageMediaUrl(
  imageId: number,
  endpoint: "file" | "thumbnail",
  retryToken?: number,
  version?: string | null,
  browser = false,
) {
  const url = `${API_BASE}/images/${imageId}/${endpoint}`;
  if (!version && !libraryMediaRevision && retryToken === undefined && !browser) return url;
  const query = new URLSearchParams();
  if (browser) query.set("browser", "true");
  if (version) query.set("v", version);
  if (libraryMediaRevision) query.set("library", String(libraryMediaRevision));
  if (retryToken !== undefined) query.set("retry", String(retryToken));
  return `${url}?${query}`;
}

export function imageFileUrl(imageId: number, retryToken?: number) {
  return imageMediaUrl(imageId, "file", retryToken);
}

export function imageDisplayUrl(imageId: number, retryToken?: number) {
  return imageMediaUrl(imageId, "file", retryToken, undefined, true);
}

export function imageFrameUrl(imageId: number, timeMs: number, step?: -1 | 1) {
  const query = new URLSearchParams({ time_ms: String(Math.max(0, Math.round(timeMs))) });
  if (step) query.set("step", String(step));
  if (libraryMediaRevision) query.set("library", String(libraryMediaRevision));
  return `${API_BASE}/images/${imageId}/frame?${query}`;
}

export interface ImageMotionDetails {
  media_type: MediaType;
  duration_ms?: number | null;
  fps?: number | null;
  frame_count?: number | null;
  loop_count?: number | null;
  frame_times_ms?: number[];
}

export function fetchImageMotionDetails(imageId: number, signal: AbortSignal) {
  return requestJson<ImageMotionDetails>(
    `${API_BASE}/images/${imageId}/media`,
    { signal },
    "Die Wiedergabedaten konnten nicht geladen werden.",
  );
}

/** A photo from a payload that names its thumbnail version. */
export interface VersionedThumbnail {
  id: number;
  thumbnail_version?: string | null;
}

/**
 * Thumbnail URL of a photo. Passing the photo payload (not just its id) adds
 * the server's `thumbnail_version`, which lets the browser keep the preview
 * until the photo's content changes; plain ids keep revalidating every visit.
 */
export function imageThumbnailUrl(image: number | VersionedThumbnail, retryToken?: number) {
  if (typeof image === "number") return imageMediaUrl(image, "thumbnail", retryToken);
  return imageMediaUrl(image.id, "thumbnail", retryToken, image.thumbnail_version);
}

/** Crop URL of a face; `retry` forces a new request after a failed load. */
export function faceCropUrl(faceId: number, retry?: number) {
  const query = mediaToken
    ? `m=${encodeURIComponent(mediaToken)}`
    : `v=2&library=${libraryMediaRevision}`;
  const revision = correctedCrops.get(faceId);
  return `${API_BASE}/faces/${faceId}/crop?${query}${revision ? `&crop=${revision}` : ""}${retry ? `&retry=${retry}` : ""}`;
}

export interface FolderNode {
  path: string;
  name: string;
  direct_image_count: number;
  image_count: number;
  children: FolderNode[];
}

export interface FolderTree {
  roots: FolderNode[];
  image_count: number;
  folder_count: number;
}

export interface RuntimeInfo {
  compute_mode: "gpu" | "cpu";
  execution_provider: string;
  provider_initialized?: boolean;
  host_platform: "windows" | "linux";
  display_platform?: "windows" | "linux";
  hardware?: {
    cpu_name: string | null;
    architecture: string;
    graphics: { vendor: string; pci_id: string }[];
    graphics_complete: boolean;
  } | null;
}

export interface ReleaseNotesSection {
  title: "Neu" | "Verbessert" | "Behoben";
  items: string[];
}

export interface ReleaseNotes {
  version: string;
  date: string | null;
  sections: ReleaseNotesSection[];
}

export interface UnseenReleaseNotes {
  versions: ReleaseNotes[];
  seen: boolean;
  fresh_install?: boolean;
}

export interface AvailableUpdate {
  enabled: boolean;
  current_version: string;
  latest_version?: string;
  update_available: boolean;
  download_available?: boolean;
  release_url?: string;
  published_at?: string | null;
  sections?: ReleaseNotesSection[];
  build_variant?: "cpu" | "gpu" | "windows" | "linux";
  installer_name?: string | null;
  skipped?: boolean;
  can_install?: boolean;
  check_interval_seconds: number;
}

export interface UpdateDownloadState {
  status: "idle" | "downloading" | "ready" | "error";
  version?: string;
  installer_name?: string;
  downloaded_bytes?: number;
  total_bytes?: number | null;
  sha256?: string;
  error?: string;
  ubuntu_installation?: UbuntuInstallResult | null;
}

export interface UbuntuInstallResult {
  version: string;
  status: "pending" | "installed" | "shutdown_timeout" | "checksum_failed" | "apt_failed";
  exit_code: number;
}

export type FilenamePersonNameForm = "full" | "first" | "nickname";

export interface AppSettings {
  library_id?: string;
  cluster_distance_threshold: number;
  cluster_distance_threshold_default: number;
  clustering_strictness: number;
  clustering_strictness_default: number;
  clustering_profile: ClusteringProfile;
  filename_person_suffix_format: string;
  filename_person_suffix_format_default: string;
  filename_person_block_separator: string;
  filename_person_block_separator_default: string;
  filename_person_joiner: string;
  filename_person_joiner_default: string;
  filename_person_name_form: FilenamePersonNameForm;
  filename_person_name_form_default: FilenamePersonNameForm;
  file_log_level: "DEBUG" | "INFO" | "WARNING" | "ERROR";
  file_log_level_default: "DEBUG" | "INFO" | "WARNING" | "ERROR";
  ui_theme: ThemeMode;
  ui_accent_color?: string | null;
  ui_theme_default: ThemeMode;
  automatic_update_checks: boolean;
  automatic_update_checks_default: boolean;
  preview_cache_limit_mib?: number | null;
  preview_cache_limit_mib_default?: number;
  preview_cache_limit_error?: boolean;
  database_path: string;
  error_log_path: string;
}

export interface ImagePathCleanupStatus {
  status: "idle" | "queued" | "running" | "completed" | "failed";
  reason: string | null;
  scanned_paths: number;
  unavailable_paths: number;
  removed_paths: number;
  removed_images: number;
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
  scope?: ImagePathCleanupScope | null;
}

export interface ImagePathCleanupScope {
  source_id: string;
  library_id: string;
  relative_path: string;
}

export interface UpdateSettingsPayload {
  cluster_distance_threshold?: number;
  clustering_strictness?: number;
  filename_person_suffix_format?: string;
  filename_person_block_separator?: string;
  filename_person_joiner?: string;
  filename_person_name_form?: FilenamePersonNameForm;
  file_log_level?: "DEBUG" | "INFO" | "WARNING" | "ERROR";
  ui_theme?: ThemeMode;
  ui_accent_color?: string | null;
  automatic_update_checks?: boolean;
  preview_cache_limit_mib?: number | null;
}

export interface ClusteringProfile {
  strictness: number;
  neighbor_threshold: number;
  cohesion_threshold: number;
  person_anchor_threshold: number;
  ambiguity_margin: number;
  cluster_support_ratio: number;
  outlier_threshold: number;
}

export interface ThresholdAutoTuneResult {
  threshold: number;
  strictness: number;
  profile: ClusteringProfile;
  precision_priority: boolean;
  sample_size: number;
  person_count: number;
  same_person_accuracy: number;
  different_person_accuracy: number;
  balanced_accuracy: number;
  cohesion_aware: boolean;
}

export type MediaType = "photo" | "video" | "animated_gif";
export type MediaFilter = "photo" | "video";

export interface FaceImage {
  id: number;
  image_path: string;
  filename?: string;
  directory?: string;
  created_at: string | null;
  content_hash: string | null;
  /** Version for a browser-cacheable thumbnail URL; absent without a content hash. */
  thumbnail_version?: string | null;
  image_width?: number | null;
  image_height?: number | null;
  media_type?: MediaType;
  duration_ms?: number | null;
  face_analysis_pending?: boolean;
  /** Personal favorite marker; read through utils/favorites for the live state. */
  is_favorite?: boolean;
  location_count: number;
  locations: {
    path: string;
    filename: string;
    directory: string;
  }[];
  faces: {
    id: number;
    bbox_x: number;
    bbox_y: number;
    bbox_w: number;
    bbox_h: number;
    cluster_id: number | null;
    person_name: string | null;
    review_status: FaceReviewStatus;
    video_time_ms?: number | null;
    is_manual?: true;
  }[];
}

export interface ImagePage {
  items: FaceImage[];
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
  available_persons: string[];
}

export interface ClusterSummary {
  cluster_id: number;
  /** The group was just formed and is being placed among existing groups in the background. */
  placement_pending?: boolean;
  cluster_label?: string | null;
  person_name: string | null;
  face_count: number;
  representative_face_id?: number | null;
}

export interface ClusterFace {
  id: number;
  image_id: number;
  bbox_x: number;
  bbox_y: number;
  bbox_w: number;
  bbox_h: number;
  cluster_id: number | null;
  person_name: string | null;
  review_status: FaceReviewStatus;
  assignment_library_id?: string;
}

export interface ClusterDetails extends ClusterSummary {
  faces: ClusterFace[];
}

export interface PersonSuggestion {
  cluster_id: number;
  person_id: number;
  person_name: string;
  confidence: number;
  best_distance: number;
  runner_up_margin: number;
  support_count: number;
  face_count: number;
  support_ratio: number;
  proposal_kind?: "group" | "hint";
  independent_capture_count?: number;
  recommended: boolean;
  preview_face_ids: number[];
  proposal_token: string;
  face_ids: number[];
  reference_face_ids: number[];
}

export interface PersonSuggestionDecision {
  cluster_id: number;
  person_id: number;
  proposal_token: string;
  face_ids: number[];
  scope: "preview" | "detail";
}

export class PersonSuggestionPhotoConflict extends Error {
  constructor(
    message: string,
    readonly conflicts: number[][],
  ) {
    super(message);
  }
}

export interface ReviewSuggestion {
  cluster_id: number;
  review_status: "unknown_person" | "not_face";
  confidence: number;
  best_distance: number;
  support_count: number;
  face_count: number;
  support_ratio: number;
  recommended: boolean;
  preview_face_ids: number[];
  library_id?: string;
}

export type FaceReviewStatus = "active" | "unknown_person" | "not_face";
export type FaceReviewGroupKey = "unassigned" | "unknown_person" | "not_face";

export interface FaceReviewGroupSummary {
  group_key: FaceReviewGroupKey;
  label: string;
  face_count: number;
  cluster_count: number;
}

export interface FaceReviewGroupDetails extends FaceReviewGroupSummary {
  faces: ClusterFace[];
  /** Faces of the whole queue when `faces` is one page of it. */
  total?: number;
}

/** Most faces one archive page holds; the server serves no more. */
export const FACE_REVIEW_GROUP_PAGE_SIZE = 500;

export interface FetchImagesParams {
  folders?: string[];
  persons?: string[];
  search?: string;
  /** Archived review statuses to include, e.g. "unknown_person"/"not_face". */
  faceStatuses?: string[];
  mediaType?: MediaFilter;
  selection?: GeoPhotoSelection;
  sortBy?: "date" | "folder";
  sortDirection?: "desc" | "asc";
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
  prefetch?: boolean;
}

export type ImportJobStatus =
  | "queued"
  | "waiting_for_source"
  | "running"
  | "paused"
  | "cancelling"
  | "completed"
  | "failed"
  | "cancelled";

export type ImportJobStage =
  | "scanning"
  | "hashing"
  | "loading_model"
  | "loading_index"
  | "processing"
  | "finalizing"
  | "completed";

export type ImportIssueKind =
  | "directory_unavailable"
  | "image_unavailable"
  | "image_unreadable"
  | "analysis_interrupted"
  | "image_changed"
  | "image_failed";

export interface ImportIssue {
  path: string;
  kind: ImportIssueKind;
}

export interface ImportJob {
  id: string;
  folder_path: string;
  status: ImportJobStatus;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  total_images: number;
  processed_images: number;
  unavailable_images?: number;
  unreadable_images?: number;
  added_images?: number | null;
  known_images?: number | null;
  photos_available?: number;
  review_ready?: boolean;
  review_face_count?: number;
  pending_face_analysis?: number;
  face_analysis_only?: boolean;
  has_earlier_run?: boolean;
  earlier_runs_added_images?: number;
  earlier_runs_processed_faces?: number;
  issue_counts?: Partial<Record<ImportIssueKind, number>>;
  issues?: ImportIssue[];
  unsupported_format_scan?: {
    counts: Record<string, number>;
    scope: "folder" | "retry";
    complete: boolean;
  } | null;
  can_retry_issues?: boolean;
  total_faces: number;
  processed_faces: number;
  stage: ImportJobStage | null;
  stage_started_at: string | null;
  stage_current: number;
  stage_total: number;
  current_file: string | null;
  last_error: string | null;
  queue_position: number | null;
  elapsed_seconds: number | null;
  eta_seconds: number | null;
  stations?: ImportStation[];
}

export interface ImportStation {
  job_id: string;
  key: string;
  label: string;
  state: "queued" | "active" | "done" | "failed" | "cancelled";
  progress_current: number;
  progress_total: number;
  eta_seconds: number | null;
  current_file: string | null;
  detail: string | null;
}

export interface ImportQueueState {
  jobs: ImportJob[];
  active_job_id: string | null;
  active_job_ids?: string[];
  running_count?: number;
  queued_count: number;
  waiting_for_source_count?: number;
  paused_count?: number;
  max_concurrent_jobs?: number;
  overall_eta_seconds: number | null;
}

export interface AutoClusterTask {
  id: string;
  kind: "auto_cluster_repair" | "unassigned_recluster" | "full_recluster";
  reason: string;
  status: "queued" | "running" | "paused" | "cancelling" | "completed" | "failed" | "cancelled";
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  total_faces: number;
  processed_faces: number;
  repaired_faces: number;
  stage:
    | "preparing"
    | "processing"
    | "refining"
    | "saving"
    | "finalizing"
    | "completed"
    | "failed"
    | "cancelled"
    | null;
  last_error: string | null;
  elapsed_seconds: number | null;
  /** Why a cancelled task stopped: replaced by a newer pass, stopped by the user, or the app shut down. */
  cancel_reason?: "superseded" | "user" | "shutdown" | null;
}

export interface AutoClusterTaskState {
  task: AutoClusterTask | null;
}

export interface ThumbnailWarmupTask {
  status: "stopped" | "idle" | "paused" | "running" | "failed" | "cancelled";
  started_at: string | null;
  last_run_at: string | null;
  next_face_id: number;
  total_faces: number;
  cycle_scanned_faces: number;
  scanned_faces: number;
  created_thumbnails: number;
  skipped_existing: number;
  skipped_missing_source: number;
  failed_faces: number;
  eta_seconds: number | null;
  last_error: string | null;
  cache_complete: boolean;
  user_paused?: boolean;
}

export interface ThumbnailWarmupState {
  task: ThumbnailWarmupTask | null;
}

export interface PhotoSourceAvailability {
  unavailable: { path: string; folders: string[]; reasons?: string[] }[];
  rechecking?: boolean;
}

export async function fetchPhotoSourceAvailability(
  signal: AbortSignal,
): Promise<PhotoSourceAvailability> {
  const response = await apiFetch(`${API_BASE}/photo-sources/availability`, { signal });
  if (!response.ok) throw new Error("Die Foto-Speicherorte konnten nicht geprüft werden.");
  return await response.json();
}

export async function recheckPhotoSources(signal?: AbortSignal): Promise<void> {
  await requestOk(
    `${API_BASE}/photo-sources/recheck`,
    { method: "POST", signal },
    "Die Prüfung konnte nicht gestartet werden.",
  );
}

export async function fetchRuntimeInfo(signal?: AbortSignal): Promise<RuntimeInfo> {
  const res = await apiFetch(`${API_BASE}/runtime`, { signal });
  if (!res.ok) {
    throw new Error("Informationen zur Bilderkennung sind nicht verfügbar.");
  }
  return await res.json();
}

export async function fetchLibraryIdentity(signal: AbortSignal): Promise<string> {
  const res = await apiFetch(`${API_BASE}/library-identity`, { signal });
  if (!res.ok) throw new Error("Die Bibliothek konnte noch nicht geprüft werden.");
  const payload = (await res.json()) as { library_id?: string };
  if (typeof payload.library_id !== "string" || !payload.library_id)
    throw new Error("Die Bibliothek konnte noch nicht geprüft werden.");
  return payload.library_id;
}

export function fetchUnseenReleaseNotes(signal?: AbortSignal): Promise<UnseenReleaseNotes> {
  return sharedRead("changelog/current", signal, async (res) => {
    if (!res.ok) {
      throw new Error("Die Versionshinweise sind nicht verfügbar.");
    }
    return await res.json();
  });
}

export function fetchFullChangelog(signal?: AbortSignal): Promise<ReleaseNotes[]> {
  return sharedRead("changelog", signal, async (res) => {
    if (!res.ok) {
      throw new Error("Das Änderungsprotokoll ist nicht verfügbar.");
    }
    const payload = await res.json();
    return Array.isArray(payload?.versions) ? payload.versions : [];
  });
}

export async function acknowledgeCurrentReleaseNotes(): Promise<void> {
  await requestOk(
    `${API_BASE}/changelog/current/acknowledge`,
    {
      method: "POST",
    },
    "Die Versionshinweise konnten nicht bestätigt werden.",
  );
}

export function checkForUpdates(force = false): Promise<AvailableUpdate> {
  const fallback = "Die Update-Prüfung ist fehlgeschlagen.";
  // A check the person asked for always asks the server itself.
  if (force) return requestJson(`${API_BASE}/updates/check?force=true`, undefined, fallback);
  return sharedRead("updates/check?force=false", undefined, async (res) => {
    if (!res.ok) throw new Error(await readApiError(res, fallback));
    return await res.json();
  });
}

export async function skipUpdate(version: string): Promise<void> {
  await requestOk(
    `${API_BASE}/updates/skip`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version }),
    },
    "Die Version konnte nicht übersprungen werden.",
  );
}

export async function startUpdateDownload(version: string): Promise<UpdateDownloadState> {
  return requestJson(
    `${API_BASE}/updates/download`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version }),
    },
    "Die Installationsdatei konnte nicht geladen werden.",
  );
}

export function fetchUpdateDownloadState(signal?: AbortSignal): Promise<UpdateDownloadState> {
  return sharedRead("updates/download", signal, async (res) => {
    if (!res.ok) {
      throw new Error("Der Downloadstatus ist nicht verfügbar.");
    }
    return await res.json();
  });
}

export async function openUpdateRelease(version: string): Promise<void> {
  await requestOk(
    `${API_BASE}/updates/open-release`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version }),
    },
    "Die Release-Seite konnte nicht geöffnet werden.",
  );
}

export async function installDownloadedUpdate(version: string): Promise<void> {
  await requestOk(
    `${API_BASE}/updates/install`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version }),
    },
    "Das Update konnte nicht gestartet werden.",
  );
}

export function fetchSettings(signal?: AbortSignal): Promise<AppSettings> {
  return sharedRead("settings", signal, async (res) => {
    if (!res.ok) {
      const recoveryRequired = await requiresLibraryRecovery(res);
      const message = await readApiError(res, "Die Einstellungen sind nicht verfügbar.");
      if (recoveryRequired) throw new LibraryRecoveryRequired(message);
      throw new Error(message);
    }
    return await res.json();
  });
}

export interface SharedLibraryDecision {
  device: string;
  kind: "person" | "unknown_person" | "not_face" | "unassigned" | "detected" | "missing";
  person_name?: string | null;
}

export interface SharedLibraryConflict {
  id: string;
  revision: string;
  photo_id?: number | null;
  local_face_id?: number | null;
  shared_face_id?: number | null;
  evidence_available?: boolean;
  relative_path: string;
  folder_id?: string;
  source_path?: string | null;
  can_resolve: boolean;
  can_keep_local?: boolean;
  can_use_shared?: boolean;
  reason: string;
  local: SharedLibraryDecision;
  shared: SharedLibraryDecision;
}

export interface SharedLibraryConfig {
  source_path: string | null;
  sync_path: string | null;
  paused: boolean;
  share_embeddings: boolean;
  write_enabled?: boolean;
  initialize_share?: boolean;
  assist_paused?: boolean;
}

export interface SharedLibraryFolder extends SharedLibraryConfig {
  folder_id?: string;
  linked_paths?: string[];
  blocked_paths?: string[];
  parent_source_path?: string | null;
  available?: boolean;
  write_available?: boolean;
  analysis_available?: boolean;
  preview?: boolean;
  proposed_count?: number;
  status: "off" | "checking" | "online" | "offline" | "read_only" | "paused" | "attention";
  device_name?: string;
  active_devices?: string[];
  peer_names?: string[];
  resolution_pending?: boolean;
  concurrent_choices?: boolean;
  choice_error?: string | null;
  imported_decisions?: number;
  conflict_count?: number;
  conflicts?: SharedLibraryConflict[];
  error?: string | null;
}

export interface SharedLibraryState extends SharedLibraryFolder {
  folders?: Array<SharedLibraryFolder & { folder_id: string }>;
}

export function sharedLibraryFolders(
  state: SharedLibraryState | null | undefined,
): SharedLibraryFolder[] {
  if (!state || state.available === false) return [];
  return state.folders ?? (state.source_path ? [state] : []);
}

export function sharedLibraryConflictFolder(
  state: SharedLibraryState | null,
  conflict: SharedLibraryConflict,
) {
  if (!conflict.folder_id) return state;
  return state?.folders?.find(({ folder_id }) => folder_id === conflict.folder_id);
}

async function sharedLibraryRequest(
  path: string,
  options: RequestInit,
  fallback: string,
): Promise<SharedLibraryState> {
  const headers = new Headers(options.headers);
  headers.set("x-face-manager-display-platform", DISPLAY_PLATFORM);
  const response = await fetch(`${API_BASE}/shared-library${path}`, { ...options, headers });
  if (!response.ok) {
    throw Object.assign(new Error(await readApiError(response, fallback)), {
      status: response.status,
    });
  }
  return response.json();
}

export function fetchSharedLibrary(signal?: AbortSignal): Promise<SharedLibraryState> {
  return sharedLibraryRequest("", { signal }, "Der gemeinsame Ordner konnte nicht geprüft werden.");
}

export type SharedLibraryUpdate =
  | (SharedLibraryConfig & { folder_id?: string })
  | { folder_id: string; remove_linked_path: string };

export function updateSharedLibrary(config: SharedLibraryUpdate): Promise<SharedLibraryState> {
  return sharedLibraryRequest(
    "",
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(config),
    },
    "Der gemeinsame Ordner konnte nicht gespeichert werden.",
  );
}

export function resolveSharedLibrary(
  conflict: SharedLibraryConflict,
  choice: "local" | "shared",
): Promise<SharedLibraryState> {
  return sharedLibraryRequest(
    "/resolve",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: conflict.id, revision: conflict.revision, choice }),
    },
    "Die Zuordnung konnte nicht übernommen werden.",
  );
}

export async function fetchSharedConflictEvidence(
  conflict: SharedLibraryConflict,
  signal: AbortSignal,
): Promise<{
  local?: string;
  shared?: string;
  photo?: string;
}> {
  const query = new URLSearchParams({ revision: conflict.revision });
  const response = await apiFetch(
    `${API_BASE}/shared-library/conflicts/${encodeURIComponent(conflict.id)}/evidence?${query}`,
    { signal },
  );
  if (!response.ok) throw new Error("Das geprüfte Foto ist gerade nicht verfügbar.");
  return response.json();
}

export async function updateSettings(
  payload: UpdateSettingsPayload,
  expectedLibraryId?: string,
): Promise<AppSettings> {
  return requestJson(
    `${API_BASE}/settings`,
    {
      method: "PUT",
      headers: {
        "Content-Type": "application/json",
        ...(expectedLibraryId && { "X-Library-ID": expectedLibraryId }),
      },
      body: JSON.stringify(payload),
    },
    "Die Einstellungen konnten nicht gespeichert werden.",
  );
}

export function fetchImagePathCleanup(signal?: AbortSignal): Promise<ImagePathCleanupStatus> {
  return sharedRead("maintenance/image-paths", signal, async (res) => {
    if (!res.ok) {
      throw new Error("Die Pfadprüfung ist nicht verfügbar.");
    }
    return await res.json();
  });
}

export async function startImagePathCleanup(
  removeMissing: boolean,
): Promise<ImagePathCleanupStatus> {
  return requestJson(
    `${API_BASE}/maintenance/image-paths?remove_missing=${removeMissing}`,
    {
      method: "POST",
    },
    "Die Pfadprüfung konnte nicht gestartet werden.",
  );
}

export async function autoTuneClusterThreshold(
  expectedLibraryId?: string,
): Promise<ThresholdAutoTuneResult> {
  return requestJson(
    `${API_BASE}/settings/cluster-threshold/auto-tune`,
    {
      method: "POST",
      headers: expectedLibraryId ? { "X-Library-ID": expectedLibraryId } : undefined,
    },
    "Die Gruppierung konnte nicht automatisch optimiert werden.",
  );
}

export interface ReclusterResult {
  scheduled: boolean;
  status: "queued" | "running" | "noop" | string;
}

export async function reclusterAllFaces(): Promise<ReclusterResult> {
  const payload = await requestJson<any>(
    `${API_BASE}/clusters/recluster`,
    {
      method: "POST",
    },
    "Die Gesichtsgruppen konnten nicht neu geordnet werden.",
  );
  return {
    scheduled: Boolean(payload?.scheduled),
    status: typeof payload?.status === "string" ? payload.status : "noop",
  };
}

export async function exportDatabase(): Promise<Blob> {
  const res = await apiFetch(`${API_BASE}/database/export`);
  if (!res.ok) {
    throw new Error(await readApiError(res, "Die Sicherung konnte nicht erstellt werden."));
  }
  return await res.blob();
}

export async function fetchAutoClusterTaskState(): Promise<AutoClusterTaskState> {
  const res = await apiFetch(`${API_BASE}/autocluster-tasks`);
  if (!res.ok) {
    throw new Error("Der Status der automatischen Gruppierung ist nicht verfügbar.");
  }
  return await res.json();
}

export async function fetchThumbnailWarmupState(): Promise<ThumbnailWarmupState> {
  const res = await apiFetch(`${API_BASE}/thumbnail-warmup`);
  if (!res.ok) {
    throw new Error("Der Status der Gesichtsvorschauen ist nicht verfügbar.");
  }
  return await res.json();
}

export async function importDatabase(
  file: File,
  checksum?: string,
): Promise<{ status?: string; rename_quarantined_count?: number }> {
  const headers: Record<string, string> = { "Content-Type": "application/octet-stream" };
  if (checksum) headers["X-Restore-SHA256"] = checksum;
  const res = await apiFetch(`${API_BASE}/database/import`, {
    method: "POST",
    headers,
    body: file,
  });
  if (!res.ok) {
    throw new Error(
      await readApiError(res, "Die Sicherung konnte nicht wiederhergestellt werden."),
    );
  }
  if (res.status === 204) return {};
  return res.json();
}

/** Load one image with its faces, to show a face crop in its full context. */
export async function fetchImageDetail(
  imageId: number,
  signal?: AbortSignal,
  { resolveGeometry = false } = {},
): Promise<FaceImage> {
  const query = resolveGeometry ? "?resolve_geometry=true" : "";
  return requestJson(
    `${API_BASE}/images/${imageId}/detail${query}`,
    { signal },
    "Das Bild konnte nicht geladen werden.",
  );
}

export async function fetchFaceImage(
  faceId: number,
  proposalToken: string,
  signal: AbortSignal,
): Promise<FaceImage> {
  const query = new URLSearchParams({ proposal_token: proposalToken });
  return requestJson(
    `${API_BASE}/faces/${faceId}/image?${query}`,
    { signal },
    "Das Foto konnte nicht geöffnet werden.",
  );
}

function appendImageSelectionParams(params: URLSearchParams, selection?: GeoPhotoSelection) {
  if (selection?.bounds) {
    Object.entries(selection.bounds).forEach(([key, value]) => params.set(key, String(value)));
  }
  if (selection?.from_date) params.set("from_date", selection.from_date);
  if (selection?.to_date) params.set("to_date", selection.to_date);
  if (selection?.album_id) params.set("album_id", selection.album_id);
  if (selection?.favorites_only) params.set("favorites_only", "true");
}

/**
 * Photos per month of their file date ("Dateidatum"), in the order of the photo list.
 * `offset` is the list offset of a bucket's first photo; `month` is null for photos without a file date.
 */
export interface ImageTimeline {
  sort_by: "date" | "folder";
  sort_direction: "desc" | "asc";
  total: number;
  buckets: { month: string | null; count: number; offset: number }[];
  /** Changes when the library or the buckets change, so remembered offsets can be refetched. */
  generation: string;
}

/** Month buckets for the same filters as `fetchImages`. Explicit photo lists have no timeline. */
export async function fetchImageTimeline({
  folders = [],
  persons = [],
  search,
  faceStatuses = [],
  mediaType,
  selection,
  sortBy = "date",
  sortDirection = "desc",
  signal,
}: Omit<FetchImagesParams, "limit" | "offset" | "prefetch"> = {}): Promise<ImageTimeline> {
  if (selection?.image_ids !== undefined)
    throw new Error("Für diese Auswahl gibt es keine Zeitleiste.");
  const params = new URLSearchParams();
  folders.forEach((folder) => params.append("folders", folder));
  persons.forEach((person) => params.append("persons", person));
  if (search) params.set("search", search);
  faceStatuses.forEach((status) => params.append("face_statuses", status));
  if (mediaType) params.set("media_type", mediaType);
  params.set("sort_by", sortBy);
  params.set("sort_direction", sortDirection);
  params.set("all_photos", "true");
  if (selection?.import_job_id) params.set("import_job_id", selection.import_job_id);
  appendImageSelectionParams(params, selection);
  const res = await apiFetch(`${API_BASE}/images/timeline?${params}`, { signal });
  if (!res.ok)
    throw new Error(await readApiError(res, "Die Zeitleiste konnte nicht geladen werden."));
  return await res.json();
}

export async function fetchImages({
  folders = [],
  persons = [],
  search,
  faceStatuses = [],
  mediaType,
  selection,
  sortBy = "date",
  sortDirection = "desc",
  limit = 40,
  offset = 0,
  signal,
  prefetch = false,
}: FetchImagesParams = {}): Promise<ImagePage> {
  const params = new URLSearchParams();
  folders.forEach((folder) => params.append("folders", folder));
  persons.forEach((person) => params.append("persons", person));
  if (search) params.set("search", search);
  faceStatuses.forEach((status) => params.append("face_statuses", status));
  if (mediaType) params.set("media_type", mediaType);
  params.set("sort_by", sortBy);
  params.set("sort_direction", sortDirection);
  params.set("limit", String(limit));
  params.set("offset", String(offset));
  params.set("all_photos", "true");
  if (selection?.import_job_id) params.set("import_job_id", selection.import_job_id);
  let res: Response;
  if (selection?.image_ids !== undefined) {
    res = await apiFetch(`${API_BASE}/images/search?${params}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        selection: {
          ...selection,
          import_job_id: undefined,
          visual_search: undefined,
          album_suggestion_label: undefined,
        },
      }),
      signal,
    });
  } else {
    appendImageSelectionParams(params, selection);
    res = await apiFetch(`${API_BASE}/images?${params}`, {
      signal,
      headers: prefetch ? { Purpose: "prefetch" } : undefined,
    });
  }
  if (!res.ok) {
    throw new Error(await readApiError(res, "Die Bilder konnten nicht geladen werden."));
  }
  return await res.json();
}

export async function fetchFolders(): Promise<FolderTree> {
  return requestJson(`${API_BASE}/folders`, undefined, "Die Ordner konnten nicht geladen werden.");
}

const personsInvalidationListeners = new Set<() => void>();

/** Lets the person store reload after a mutation; it lives in `personNames.ts`. */
export function onPersonsInvalidated(listener: () => void): () => void {
  personsInvalidationListeners.add(listener);
  return () => {
    personsInvalidationListeners.delete(listener);
  };
}

export function invalidatePersonsCache() {
  for (const listener of personsInvalidationListeners) listener();
}

/** Raw `GET /api/persons` with its content revision; use `listPersons` from `personNames.ts` instead. */
export async function fetchPersonsRaw(): Promise<{
  items: ApiPerson[];
  revision: string | undefined;
}> {
  return sharedReads.run("persons", undefined, async (signal) => {
    const res = await apiFetch(`${API_BASE}/persons`, { signal });
    if (!res.ok)
      throw new Error(await readApiError(res, "Die Personenliste konnte nicht geladen werden."));
    const data = await res.json();
    return {
      items: Array.isArray(data) ? data : [],
      revision: res.headers.get("X-Persons-Revision") ?? undefined,
    };
  });
}

/** Background refreshes send `prefetch`, so they do not pause the library's background work. */
const prefetchHeaders = (prefetch?: boolean) => (prefetch ? { Purpose: "prefetch" } : undefined);

export function fetchClusters(
  signal?: AbortSignal,
  { prefetch = false } = {},
): Promise<ClusterSummary[]> {
  return sharedReads.run("clusters", signal, (shared) => loadClusters(shared, prefetch));
}

async function loadClusters(signal: AbortSignal, prefetch = false): Promise<ClusterSummary[]> {
  const res = await apiFetch(`${API_BASE}/clusters`, {
    signal,
    headers: prefetchHeaders(prefetch),
  });
  if (!res.ok) throw new Error("Die Gesichtsgruppen konnten nicht geladen werden.");
  const payload = await res.json();
  if (!Array.isArray(payload)) {
    throw new Error("Die Liste der Gesichtsgruppen ist ungültig.");
  }
  return payload.map(normalizeClusterSummaryItem).filter((item) => item.cluster_id > 0);
}

function normalizeClusterSummaryItem(item: any): ClusterSummary {
  const portraitId = item?.representative_face_id;
  return {
    cluster_id: Number(item?.cluster_id ?? item?.id ?? 0),
    cluster_label:
      typeof item?.cluster_label === "string" || item?.cluster_label === null
        ? item.cluster_label
        : null,
    person_name:
      typeof item?.person_name === "string" || item?.person_name === null ? item.person_name : null,
    face_count: Number(item?.face_count ?? (Array.isArray(item?.faces) ? item.faces.length : 0)),
    representative_face_id: Number.isSafeInteger(portraitId) && portraitId > 0 ? portraitId : null,
    ...(item?.placement_pending === true && { placement_pending: true }),
  };
}

function normalizeReviewGroupItem(item: any): FaceReviewGroupSummary {
  return {
    group_key:
      item?.group_key === "unknown_person" || item?.group_key === "not_face"
        ? item.group_key
        : "unassigned",
    label: typeof item?.label === "string" ? item.label : "Noch zu prüfen",
    face_count: Number(item?.face_count ?? 0),
    cluster_count: Number(item?.cluster_count ?? item?.face_count ?? 0),
  };
}

function normalizeClusterFaceItems(faces: unknown, assignmentLibraryId?: unknown): ClusterFace[] {
  return Array.isArray(faces)
    ? (faces as ClusterFace[]).map((face) => ({
        ...face,
        assignment_library_id:
          typeof assignmentLibraryId === "string" && assignmentLibraryId
            ? assignmentLibraryId
            : undefined,
        person_name:
          typeof face?.person_name === "string" || face?.person_name === null
            ? face.person_name
            : null,
        review_status:
          face?.review_status === "unknown_person" || face?.review_status === "not_face"
            ? face.review_status
            : "active",
      }))
    : [];
}

export interface ClusterOverview {
  clusters: ClusterSummary[];
  review_groups: FaceReviewGroupSummary[];
  first_cluster: ClusterDetails | null;
}

export async function fetchClusterOverview(signal?: AbortSignal): Promise<ClusterOverview> {
  const res = await apiFetch(`${API_BASE}/clusters-overview`, { signal });
  if (!res.ok) {
    throw new Error("Die Übersicht der Gesichtsgruppen ist nicht verfügbar.");
  }
  const payload = await res.json();
  if (!Array.isArray(payload?.clusters)) {
    throw new Error("Die Liste der Gesichtsgruppen ist ungültig.");
  }
  const clusters = payload.clusters
    .map(normalizeClusterSummaryItem)
    .filter((cluster: ClusterSummary) => cluster.cluster_id > 0);
  const reviewGroups = Array.isArray(payload?.review_groups)
    ? payload.review_groups.map(normalizeReviewGroupItem)
    : [];
  const rawFirst = payload?.first_cluster;
  const firstCluster: ClusterDetails | null =
    rawFirst && typeof rawFirst === "object"
      ? {
          ...normalizeClusterSummaryItem(rawFirst),
          faces: normalizeClusterFaceItems(rawFirst.faces, payload.assignment_library_id),
        }
      : null;
  return { clusters, review_groups: reviewGroups, first_cluster: firstCluster };
}

export function fetchClusterFaces(
  id: number,
  signal?: AbortSignal,
): Promise<ClusterDetails | null> {
  return sharedReads.run(`clusters/${id}/faces`, signal, (shared) => loadClusterFaces(id, shared));
}

async function loadClusterFaces(id: number, signal: AbortSignal): Promise<ClusterDetails | null> {
  const res = await apiFetch(`${API_BASE}/clusters/${id}/faces`, { signal });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error("Die Gesichter dieser Gruppe konnten nicht geladen werden.");
  const payload = await res.json();
  if (!Array.isArray(payload?.faces)) {
    throw new Error("Die Gesichtsgruppe konnte nicht gelesen werden.");
  }
  return {
    cluster_id: Number((payload as { cluster_id?: number }).cluster_id ?? id),
    cluster_label:
      typeof (payload as { cluster_label?: unknown }).cluster_label === "string" ||
      (payload as { cluster_label?: unknown }).cluster_label === null
        ? ((payload as { cluster_label: string | null }).cluster_label ?? null)
        : null,
    person_name:
      typeof (payload as { person_name?: unknown }).person_name === "string" ||
      (payload as { person_name?: unknown }).person_name === null
        ? ((payload as { person_name: string | null }).person_name ?? null)
        : null,
    face_count: Number(
      (payload as { face_count?: number }).face_count ??
        (Array.isArray((payload as { faces?: unknown[] }).faces)
          ? (payload as { faces: unknown[] }).faces.length
          : 0),
    ),
    faces: normalizeClusterFaceItems(payload.faces, payload.assignment_library_id),
  };
}

export function fetchFaceReviewGroups(
  signal?: AbortSignal,
  { prefetch = false } = {},
): Promise<FaceReviewGroupSummary[]> {
  return sharedReads.run("face-review-groups", signal, (shared) =>
    loadFaceReviewGroups(shared, prefetch),
  );
}

async function loadFaceReviewGroups(
  signal: AbortSignal,
  prefetch = false,
): Promise<FaceReviewGroupSummary[]> {
  const res = await apiFetch(`${API_BASE}/face-review-groups`, {
    signal,
    headers: prefetchHeaders(prefetch),
  });
  if (!res.ok) throw new Error("Die Archivübersicht konnte nicht geladen werden.");
  const payload = await res.json();
  if (!Array.isArray(payload)) {
    throw new Error("Die Archivübersicht konnte nicht gelesen werden.");
  }
  return payload.map(normalizeReviewGroupItem).filter((item) => item.face_count >= 0);
}

/** Faces of an archive queue; with `page` only that slice (in a fixed photo order) and the queue's `total`. */
export async function fetchFaceReviewGroupFaces(
  groupKey: FaceReviewGroupKey,
  signal?: AbortSignal,
  page?: { offset: number; limit: number },
): Promise<FaceReviewGroupDetails | null> {
  const query = page
    ? `?${new URLSearchParams({ limit: String(page.limit), offset: String(page.offset) })}`
    : "";
  const res = await apiFetch(`${API_BASE}/face-review-groups/${groupKey}/faces${query}`, {
    signal,
  });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error("Die Gesichter im Archiv konnten nicht geladen werden.");
  const payload = await res.json();
  if (!Array.isArray(payload?.faces)) {
    throw new Error("Die Gesichter im Archiv konnten nicht gelesen werden.");
  }
  return {
    group_key: (payload as { group_key?: FaceReviewGroupKey }).group_key ?? groupKey,
    label:
      typeof (payload as { label?: unknown }).label === "string"
        ? (payload as { label: string }).label
        : "Noch zu prüfen",
    face_count: Number((payload as { face_count?: number }).face_count ?? 0),
    cluster_count: Number(
      (payload as { cluster_count?: number; face_count?: number }).cluster_count ??
        (payload as { face_count?: number }).face_count ??
        0,
    ),
    faces: normalizeClusterFaceItems(payload.faces, payload.assignment_library_id),
    ...(Number.isSafeInteger(payload.total) && payload.total >= 0
      ? { total: payload.total as number }
      : {}),
  };
}

export async function removeFaceFromCluster(clusterId: number, faceId: number) {
  const res = await apiFetch(`${API_BASE}/clusters/${clusterId}/remove-face/${faceId}`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error("Das Gesicht konnte nicht aus der Gesichtsgruppe entfernt werden.");
  }
}

export async function assignClusterToPerson(clusterId: number, personName: string) {
  const res = await apiFetch(`${API_BASE}/clusters/${clusterId}/assign-person`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ person_name: personName }),
  });
  if (!res.ok) {
    throw new Error("Die Person konnte der Gesichtsgruppe nicht zugewiesen werden.");
  }
  invalidatePersonsCache();
}

export function fetchPersonSuggestions(
  signal?: AbortSignal,
  scope?: { personId: number; limit?: number },
) {
  const params = new URLSearchParams();
  if (scope) {
    params.set("person_id", String(scope.personId));
    if (scope.limit !== undefined) params.set("limit", String(scope.limit));
  }
  const query = scope ? "?" + params : "";
  return sharedReads.run(`person-suggestions${query}`, signal, (shared) =>
    loadPersonSuggestions(query, shared),
  );
}

async function loadPersonSuggestions(query: string, signal: AbortSignal) {
  const res = await apiFetch(`${API_BASE}/person-suggestions${query}`, { signal });
  if (!res.ok) {
    throw new Error("Die Personenvorschläge konnten nicht geladen werden.");
  }
  const payload = await res.json();
  const items: PersonSuggestion[] = Array.isArray(payload)
    ? payload.filter(
        (item) => typeof item?.proposal_token === "string" && Array.isArray(item.face_ids),
      )
    : [];
  const reviewable = res.headers.get("X-Person-Suggestions-Reviewable");
  return {
    items,
    pending: res.headers.get("X-Person-Suggestions-Pending") === "1",
    reviewable: reviewable === null ? undefined : reviewable === "1",
    libraryId: res.headers.get("X-Assignment-Library-Id"),
  };
}

/** A listed suggestion: list pages leave `face_ids` out; `fetchPersonSuggestion` has them. */
export type PersonSuggestionSummary = Omit<PersonSuggestion, "face_ids"> & { face_ids?: number[] };

export interface PersonSuggestionPage {
  items: PersonSuggestionSummary[];
  /** Every listed suggestion (of the person, when scoped), independent of paging. */
  total: number;
  /** Published generation of the list; when it changes between pages, paging starts over. */
  generation: string | null;
  /** Pass back as `cursor` for the next page; null on the last page. */
  nextCursor: string | null;
  pending: boolean;
  reviewable?: boolean;
  libraryId: string | null;
}

/** Most suggestions one list request may ask for. */
export const PERSON_SUGGESTION_PAGE_MAX = 200;

/**
 * One page of the suggestion list without the faces of each proposal
 * (`fields=summary`). Ordered by person name, then confidence; follow
 * `nextCursor` for more.
 */
export function fetchPersonSuggestionPage(
  {
    personId,
    limit = 50,
    cursor,
  }: { personId?: number; limit?: number; cursor?: string | null } = {},
  signal?: AbortSignal,
): Promise<PersonSuggestionPage> {
  const params = new URLSearchParams({
    fields: "summary",
    limit: String(Math.max(1, Math.min(PERSON_SUGGESTION_PAGE_MAX, limit))),
  });
  if (personId !== undefined) params.set("person_id", String(personId));
  if (cursor) params.set("cursor", cursor);
  return sharedRead(`person-suggestions?${params}`, signal, async (res) => {
    if (!res.ok) throw new Error("Die Personenvorschläge konnten nicht geladen werden.");
    return parsePersonSuggestionPage(res.headers, await res.json());
  });
}

export function parsePersonSuggestionPage(
  headers: Headers,
  payload: unknown,
): PersonSuggestionPage {
  const items: PersonSuggestionSummary[] = Array.isArray(payload)
    ? payload.filter(
        (item) =>
          typeof item?.proposal_token === "string" &&
          Array.isArray(item.preview_face_ids) &&
          (item.face_ids === undefined || Array.isArray(item.face_ids)),
      )
    : [];
  const total = Number(headers.get("X-Person-Suggestions-Total"));
  const reviewable = headers.get("X-Person-Suggestions-Reviewable");
  return {
    items,
    // Without the header (an older server) the answer is the whole list.
    total:
      headers.has("X-Person-Suggestions-Total") && Number.isSafeInteger(total) && total >= 0
        ? total
        : items.length,
    generation: headers.get("X-Person-Suggestions-Generation"),
    nextCursor: headers.get("X-Person-Suggestions-Next-Cursor") || null,
    pending: headers.get("X-Person-Suggestions-Pending") === "1",
    reviewable: reviewable === null ? undefined : reviewable === "1",
    libraryId: headers.get("X-Assignment-Library-Id"),
  };
}

/** One listed suggestion with all its faces; null when it is no longer listed. */
export function fetchPersonSuggestion(
  clusterId: number,
  signal?: AbortSignal,
  expectedLibraryId?: string,
): Promise<PersonSuggestion | null> {
  const path = `person-suggestions/${clusterId}`;
  return sharedReads.run(
    expectedLibraryId ? `${path}@${expectedLibraryId}` : path,
    signal,
    async (shared) => {
      const res = await apiFetch(`${API_BASE}/${path}`, { signal: shared });
      if (res.status === 404) return null;
      if (!res.ok) throw new Error("Der Personenvorschlag konnte nicht geladen werden.");
      if (
        expectedLibraryId &&
        (res.headers.get("X-Assignment-Library-Id") !== expectedLibraryId ||
          res.headers.get("X-Person-Suggestions-Reviewable") !== "1")
      )
        return null;
      const item = await res.json();
      return typeof item?.proposal_token === "string" &&
        Array.isArray(item.face_ids) &&
        item.cluster_id === clusterId
        ? (item as PersonSuggestion)
        : null;
    },
  );
}

export async function acceptPersonSuggestions(
  assignments: PersonSuggestionDecision[],
): Promise<number> {
  return (await acceptPersonSuggestionsWithHistory(assignments)).accepted_count;
}

interface AcceptedSuggestions {
  accepted_count: number;
  history_action?: FaceHistoryAction | null;
}

export async function acceptPersonSuggestionsWithHistory(
  assignments: PersonSuggestionDecision[],
): Promise<AcceptedSuggestions> {
  const res = await apiFetch(`${API_BASE}/person-suggestions/accept`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ assignments, record_history: true }),
  });
  if (!res.ok) {
    const fallback = "Die Vorschläge konnten nicht übernommen werden.";
    if (res.status === 409) {
      const payload = await res
        .clone()
        .json()
        .catch(() => null);
      if (payload?.code === PERSON_SUGGESTION_PHOTO_CONFLICT && Array.isArray(payload.conflicts)) {
        const conflicts = payload.conflicts.filter(
          (ids: unknown): ids is number[] =>
            Array.isArray(ids) && ids.length > 0 && ids.every((id) => typeof id === "number"),
        );
        if (conflicts.length) {
          throw new PersonSuggestionPhotoConflict(
            typeof payload.detail === "string" ? payload.detail : fallback,
            conflicts,
          );
        }
      }
    }
    throw new Error(await readApiError(res, fallback));
  }
  const payload = await res.json();
  return {
    accepted_count: Number(payload?.accepted_count || 0),
    history_action: payload?.history_action,
  };
}

export async function dismissPersonSuggestion(
  item: Pick<PersonSuggestion, "cluster_id" | "proposal_token">,
): Promise<void> {
  await requestOk(
    `${API_BASE}/person-suggestions/${item.cluster_id}/dismiss`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proposal_token: item.proposal_token }),
    },
    "Der Vorschlag konnte nicht verworfen werden.",
  );
}

export function fetchReviewSuggestions(signal?: AbortSignal): Promise<ReviewSuggestion[]> {
  return sharedReads.run("review-suggestions", signal, loadReviewSuggestions);
}

async function loadReviewSuggestions(signal: AbortSignal): Promise<ReviewSuggestion[]> {
  const res = await apiFetch(`${API_BASE}/review-suggestions`, { signal });
  if (!res.ok) {
    throw new Error("Die Vorschläge für aussortierte Gesichter konnten nicht geladen werden.");
  }
  const payload = await res.json();
  return Array.isArray(payload) ? payload : [];
}

export async function acceptReviewSuggestions(suggestions: ReviewSuggestion[]): Promise<number> {
  return (await acceptReviewSuggestionsWithHistory(suggestions)).accepted_count;
}

export async function acceptReviewSuggestionsWithHistory(
  suggestions: ReviewSuggestion[],
): Promise<AcceptedSuggestions> {
  const libraryId = suggestions[0]?.library_id;
  if (!libraryId || suggestions.some((item) => item.library_id !== libraryId)) {
    throw new Error("Lade die Aussortiervorschläge neu und prüfe die Gesichter erneut.");
  }
  const payload = await requestJson<any>(
    `${API_BASE}/review-suggestions/accept`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        record_history: true,
        library_id: libraryId,
        cluster_ids: suggestions.map((item) => item.cluster_id),
        expected_review_statuses: Object.fromEntries(
          suggestions.map((item) => [item.cluster_id, item.review_status]),
        ),
        expected_face_ids: Object.fromEntries(
          suggestions.map((item) => [item.cluster_id, item.preview_face_ids]),
        ),
      }),
    },
    "Die Vorschläge konnten nicht übernommen werden.",
  );
  invalidatePersonsCache();
  return {
    accepted_count: Number(payload?.accepted_count || 0),
    history_action: payload?.history_action,
  };
}

export async function dismissReviewSuggestion(item: ReviewSuggestion): Promise<void> {
  await requestOk(
    `${API_BASE}/review-suggestions/${item.cluster_id}/dismiss`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ library_id: item.library_id, review_status: item.review_status }),
    },
    "Der Vorschlag konnte nicht verworfen werden.",
  );
}

export interface PersonBatchGroup {
  cluster_id: number | null;
  face_ids: number[];
  face_confidences: number[];
  preview_face_ids: number[];
  face_count: number;
  confidence: number;
  min_confidence: number;
  best_distance: number;
  min_votes: number;
  min_margin: number;
}

export interface PersonBatchEntry {
  person_id: number;
  person_name: string;
  /** All proposed faces of this person, independent of paging. */
  face_count: number;
  group_count: number;
  token: string;
  group_offset: number;
  groups: PersonBatchGroup[];
}

/** How many independent captures of the person can vote for single-face proposals (person-scoped requests). */
export interface PersonBatchReferences {
  person_id: number;
  captures: number;
  needed: number;
}

export interface PersonBatchSuggestions {
  library_id: string | null;
  generation: number | null;
  pending: boolean;
  reviewable: boolean;
  total: number;
  offset: number;
  limit: number;
  items: PersonBatchEntry[];
  references?: PersonBatchReferences;
}

function normalizeBatchReferences(raw: any): PersonBatchReferences | undefined {
  const count = (value: unknown) =>
    typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
  const captures = count(raw?.captures);
  const needed = count(raw?.needed);
  if (
    !Number.isSafeInteger(raw?.person_id) ||
    raw.person_id <= 0 ||
    captures === null ||
    needed === null ||
    !needed
  )
    return undefined;
  return { person_id: raw.person_id, captures, needed };
}

export interface PersonBatchQuery {
  personId?: number;
  limit?: number;
  offset?: number;
  groupLimit?: number;
  groupOffset?: number;
}

function normalizeBatchGroup(raw: any): PersonBatchGroup | null {
  const faceIds = Array.isArray(raw?.face_ids)
    ? raw.face_ids.filter((id: unknown) => Number.isSafeInteger(id) && (id as number) > 0)
    : [];
  if (!faceIds.length) return null;
  const number = (value: unknown) =>
    typeof value === "number" && Number.isFinite(value) ? value : 0;
  return {
    cluster_id: Number.isSafeInteger(raw?.cluster_id) && raw.cluster_id > 0 ? raw.cluster_id : null,
    face_ids: faceIds,
    face_confidences: Array.isArray(raw?.face_confidences) ? raw.face_confidences.map(number) : [],
    preview_face_ids: Array.isArray(raw?.preview_face_ids)
      ? raw.preview_face_ids
      : faceIds.slice(0, 6),
    face_count: Number(raw?.face_count ?? faceIds.length) || faceIds.length,
    confidence: number(raw?.confidence),
    min_confidence: number(raw?.min_confidence),
    best_distance: number(raw?.best_distance),
    min_votes: number(raw?.min_votes),
    min_margin: number(raw?.min_margin),
  };
}

function normalizeBatchEntry(raw: any): PersonBatchEntry | null {
  if (!Number.isSafeInteger(raw?.person_id) || typeof raw?.token !== "string" || !raw.token)
    return null;
  const groups = (Array.isArray(raw.groups) ? raw.groups : [])
    .map(normalizeBatchGroup)
    .filter((group: PersonBatchGroup | null): group is PersonBatchGroup => group !== null);
  return {
    person_id: raw.person_id,
    person_name: typeof raw.person_name === "string" ? raw.person_name : "",
    face_count: Number(raw.face_count) || 0,
    group_count: Number(raw.group_count) || groups.length,
    token: raw.token,
    group_offset: Number(raw.group_offset) || 0,
    groups,
  };
}

/** Proposed unnamed faces per person, grouped by their current group. */
export function fetchPersonBatchSuggestions(
  query: PersonBatchQuery = {},
  signal?: AbortSignal,
): Promise<PersonBatchSuggestions> {
  const params = new URLSearchParams();
  if (query.personId !== undefined) params.set("person_id", String(query.personId));
  if (query.limit !== undefined) params.set("limit", String(query.limit));
  if (query.offset) params.set("offset", String(query.offset));
  if (query.groupLimit !== undefined) params.set("group_limit", String(query.groupLimit));
  if (query.groupOffset) params.set("group_offset", String(query.groupOffset));
  const search = params.toString() ? `?${params}` : "";
  return sharedReads.run(`person-batch-suggestions${search}`, signal, async (shared) => {
    const res = await apiFetch(`${API_BASE}/person-batch-suggestions${search}`, { signal: shared });
    if (!res.ok)
      throw new Error(
        await readApiError(res, "Die Sammelvorschläge konnten nicht geladen werden."),
      );
    const payload = await res.json();
    const items = (Array.isArray(payload?.items) ? payload.items : [])
      .map(normalizeBatchEntry)
      .filter((item: PersonBatchEntry | null): item is PersonBatchEntry => item !== null);
    const references = normalizeBatchReferences(payload?.references);
    return {
      ...(references && { references }),
      library_id:
        typeof payload?.library_id === "string"
          ? payload.library_id
          : res.headers.get("X-Assignment-Library-Id"),
      generation: Number.isSafeInteger(payload?.generation) ? payload.generation : null,
      pending:
        payload?.pending === true || res.headers.get("X-Person-Batch-Suggestions-Pending") === "1",
      reviewable: payload?.reviewable === true,
      total: Number(payload?.total) || 0,
      offset: Number(payload?.offset) || 0,
      limit: Number(payload?.limit) || items.length,
      items,
    };
  });
}

/** The batch no longer matches the published proposals; reload it and review again. */
export class StalePersonBatch extends Error {}

export interface AcceptedPersonBatch {
  accepted_count: number;
  cluster_ids: number[];
  history_action: FaceHistoryAction | null;
  /** The accept was merged into the history step named by `continue_history`. */
  history_continued?: boolean;
}

export async function acceptPersonBatchSuggestions(
  /** `continue_history`: id of the history step a follow-up part of the same accept joins. */
  decision: { person_id: number; token: string; face_ids: number[]; continue_history?: string },
): Promise<AcceptedPersonBatch> {
  const res = await apiFetch(`${API_BASE}/person-batch-suggestions/accept`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...decision, record_history: true }),
  });
  if (!res.ok) {
    const fallback = "Die Gesichter konnten nicht zugeordnet werden.";
    if (res.status === 409) {
      const payload = await res
        .clone()
        .json()
        .catch(() => null);
      if (payload?.code === PERSON_SUGGESTION_PHOTO_CONFLICT && Array.isArray(payload.conflicts)) {
        const conflicts = payload.conflicts.filter(
          (ids: unknown): ids is number[] =>
            Array.isArray(ids) && ids.length > 0 && ids.every((id) => typeof id === "number"),
        );
        if (conflicts.length) {
          throw new PersonSuggestionPhotoConflict(
            typeof payload.detail === "string" ? payload.detail : fallback,
            conflicts,
          );
        }
      }
      throw new StalePersonBatch(
        await readApiError(
          res,
          "Die Vorschläge haben sich geändert. Prüfe die aktualisierte Auswahl.",
        ),
      );
    }
    throw Object.assign(new Error(await readApiError(res, fallback)), { status: res.status });
  }
  const payload = await res.json();
  return {
    accepted_count: Number(payload?.accepted_count) || decision.face_ids.length,
    cluster_ids: Array.isArray(payload?.cluster_ids) ? payload.cluster_ids : [],
    history_action: payload?.history_action ?? null,
  };
}

/** Stop proposing these faces for the person, also after regrouping. Not undoable. */
export async function dismissPersonBatchSuggestions(
  personId: number,
  faceIds: number[],
): Promise<number> {
  const payload = await requestJson<{ dismissed_count?: number }>(
    `${API_BASE}/person-batch-suggestions/dismiss`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ person_id: personId, face_ids: faceIds }),
    },
    "Die Gesichter konnten nicht abgelehnt werden.",
  );
  return Number(payload?.dismissed_count) || 0;
}

/** Current group of one face; null when the face is gone or not in a group. */
export async function lookupFaceGroup(
  faceId: number,
  signal?: AbortSignal,
): Promise<number | null> {
  const res = await apiFetch(`${API_BASE}/faces/${faceId}/image`, { signal });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error("Die Gesichtsgruppe konnte nicht ermittelt werden.");
  const image = (await res.json()) as FaceImage;
  return image.faces?.find((face) => face.id === faceId)?.cluster_id ?? null;
}

export interface FaceHistoryAction {
  id: string;
  action:
    | "assign_person"
    | "mark_unknown_person"
    | "mark_not_face"
    | "move_to_unnamed"
    | "restore_to_review"
    | "trust_example"
    | "untrust_example"
    | "reject_person"
    | "accept_person_suggestions"
    | "accept_review_suggestions"
    | "split_weak_pair"
    | "confirm_weak_pair"
    | "rename_person"
    | "merge_persons"
    | "accept_person_batch";
  face_count: number;
  person_name: string | null;
  /** The earlier full name of a renamed person or of the person merged into `person_name`. */
  previous_name?: string | null;
  created_at: string;
  undone: boolean;
}

export interface FaceActionHistory {
  library_id: string;
  revision: number;
  undo: FaceHistoryAction | null;
  redo: FaceHistoryAction | null;
  entries: FaceHistoryAction[];
  blocked_reason?: string;
}

export function fetchFaceActionHistory(signal?: AbortSignal): Promise<FaceActionHistory> {
  return sharedReads.run("faces/action-history", signal, (shared) =>
    requestJson(
      `${API_BASE}/faces/action-history`,
      { signal: shared },
      "Änderungen konnten nicht geladen werden.",
    ),
  );
}

export async function replayFaceAction(
  mode: "undo" | "redo",
  history: FaceActionHistory,
  action: FaceHistoryAction,
): Promise<{ action: FaceHistoryAction; history: FaceActionHistory }> {
  const response = await apiFetch(`${API_BASE}/faces/action-history/${mode}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      library_id: history.library_id,
      revision: history.revision,
      action_id: action.id,
    }),
  });
  if (!response.ok) {
    throw Object.assign(
      new Error(await readApiError(response, "Die Änderung konnte nicht übernommen werden.")),
      { status: response.status },
    );
  }
  invalidatePersonsCache();
  return response.json();
}

export async function batchUpdateFaces(payload: {
  action:
    | "remove_from_cluster"
    | "create_cluster"
    | "assign_person"
    | "mark_unknown_person"
    | "mark_not_face"
    | "move_to_unnamed"
    | "restore_to_manual_review";
  face_ids: number[];
  cluster_id?: number;
  person_name?: string;
  expected_faces?: Pick<ClusterFace, "id" | "cluster_id" | "review_status" | "person_name">[];
  expected_library_id?: string;
  review_source_person_id?: number;
  expected_target_person_id?: number | null;
}): Promise<{
  cluster_id?: number;
  updated_count?: number;
  history_action?: FaceHistoryAction | null;
}> {
  const res = await apiFetch(`${API_BASE}/faces/batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw Object.assign(
      new Error(
        await readApiError(res, "Die ausgewählten Gesichter konnten nicht aktualisiert werden."),
      ),
      { status: res.status },
    );
  }
  invalidatePersonsCache();
  return await res.json();
}

export interface AssignmentReviewFace {
  face_id: number;
  image_id: number;
  cluster_id: number | null;
  person_id: number | null;
  person_name: string | null;
  review_status: ClusterFace["review_status"];
  assignment_origin: "unknown" | "manual" | "confirmed" | "automatic";
  filename?: string | null;
  is_trusted?: boolean;
}

interface AssignmentReviewEvidence {
  id: string;
  faces: AssignmentReviewFace[];
  reference_face_ids: number[];
  comparison_face_ids?: number[];
  target_person_id?: number;
  target_person_name?: string;
  support_count?: number;
  reason_code?: string;
  archive_token?: string;
  source_name?: string;
  source_date?: string;
  restore_status?: "unknown_person" | "not_face";
}

export type AssignmentReviewCase = AssignmentReviewEvidence &
  (
    | {
        kind: "archive" | "same_photo" | "similar_name" | "outlier" | "recurrence";
        person_id: number;
        person_name: string;
      }
    | { kind: "weak_pair" | "unnamed_copy_conflict"; person_id: null; person_name: null }
    | {
        kind: "profile_comparison";
        person_id: number;
        person_name: string;
        comparison_faces: AssignmentReviewFace[];
        cohort_face_count: number;
        comparison_face_count: number;
        has_limited_quality?: boolean;
      }
  );

interface AssignmentReviewScope {
  personId?: number;
  faceId?: number;
}

export interface AssignmentReviewArchiveBatch {
  batch_id: string;
  count: number;
}

export interface AssignmentReviewStatus {
  pending: boolean;
  checked_faces: number;
  suggestions: number;
  complete: boolean;
}

export interface AssignmentReviewSnapshot {
  library_id: string;
  items: AssignmentReviewCase[];
  total: number;
  has_more: boolean;
  scanned_count: number;
  complete: boolean;
  comparison_limited?: boolean;
  next_scan_after?: number | null;
  background_status?: AssignmentReviewStatus;
  page_source?: "window" | "cache";
  page_generation?: number;
  person: { id: number; name: string } | null;
  face: AssignmentReviewFace | null;
  history_available: boolean;
  history_blocked_reason: string | null;
  archive: {
    items: AssignmentReviewCase[];
    total: number;
    has_more: boolean;
    checked_backups: number;
    skipped_conflicts: number;
    dismissed_count: number;
    latest_batch: AssignmentReviewArchiveBatch | null;
    diagnostics?: {
      available_backups: number;
      skipped_backups: number;
      scan_limited: boolean;
      backup_sources: {
        name: string;
        date: string;
        state: "checked" | "foreign" | "changed" | "unavailable";
      }[];
    };
  };
}

async function assignmentReviewRequest<Result>(
  path: string,
  signal?: AbortSignal,
  body?: object,
): Promise<Result> {
  const response = await apiFetch(
    `${API_BASE}/assignment-review${path}`,
    body
      ? {
          method: "POST",
          signal,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : { signal },
  );
  if (!response.ok) {
    throw Object.assign(
      new Error(
        await readApiError(response, "Die Zuordnungsprüfung konnte nicht abgeschlossen werden."),
      ),
      { status: response.status },
    );
  }
  return response.json();
}

export function fetchAssignmentReviewStatus(signal?: AbortSignal) {
  return assignmentReviewRequest<AssignmentReviewStatus>("/status", signal);
}

export function fetchAssignmentReview({
  personId,
  faceId,
  offset = 0,
  archiveOffset = 0,
  scanAfter,
  includeWeakPairs,
  includeProfileComparisons,
  includeArchive,
  limit,
  personSort,
  pageSource,
  pageGeneration,
  signal,
}: AssignmentReviewScope & {
  offset?: number;
  archiveOffset?: number;
  scanAfter?: number;
  includeWeakPairs?: boolean;
  includeProfileComparisons?: boolean;
  includeArchive?: boolean;
  limit?: number;
  personSort?: "asc" | "desc";
  pageSource?: AssignmentReviewSnapshot["page_source"];
  pageGeneration?: number;
  signal?: AbortSignal;
} = {}) {
  const params = new URLSearchParams({
    offset: String(offset),
    archive_offset: String(archiveOffset),
  });
  if (personId !== undefined) params.set("person_id", String(personId));
  if (faceId !== undefined) params.set("face_id", String(faceId));
  if (scanAfter !== undefined) params.set("scan_after", String(scanAfter));
  if (includeWeakPairs) params.set("include_weak_pairs", "true");
  if (includeProfileComparisons) params.set("include_profile_comparisons", "true");
  if (includeArchive === false) params.set("include_archive", "false");
  if (limit !== undefined) params.set("limit", String(limit));
  if (personSort) params.set("person_sort", personSort);
  if (pageSource !== undefined && pageGeneration !== undefined) {
    params.set("page_source", pageSource);
    params.set("page_generation", String(pageGeneration));
  }
  return assignmentReviewRequest<AssignmentReviewSnapshot>(`?${params}`, signal);
}

export function fetchAssignmentReviewReferences(
  personId: number,
  { offset = 0, signal }: { offset?: number; signal?: AbortSignal } = {},
) {
  return assignmentReviewRequest<{
    items: AssignmentReviewFace[];
    total: number;
    has_more: boolean;
  }>(`/references/${personId}?offset=${offset}`, signal);
}

const expectedAssignmentFaces = (faces: AssignmentReviewFace[]) =>
  faces.map((face) => ({
    id: face.face_id,
    cluster_id: face.cluster_id,
    review_status: face.review_status,
    person_name: face.person_name,
    assignment_origin: face.assignment_origin,
    is_trusted: face.is_trusted === true,
  }));

export async function resolveAssignmentReview(
  item: AssignmentReviewCase,
  action:
    | "confirm_references"
    | "confirm_group"
    | "move_to_unnamed"
    | "mark_unknown_person"
    | "assign_person",
  faces: AssignmentReviewFace[],
  libraryId: string,
  scope: AssignmentReviewScope,
  target?: { id?: number; name: string },
) {
  const result = await assignmentReviewRequest<{
    updated_count: number;
    history_action?: FaceHistoryAction | null;
  }>("/resolve", undefined, {
    library_id: libraryId,
    case_id: item.id,
    kind: item.kind,
    action,
    person_id: item.person_id ?? undefined,
    case_anchor_id: item.person_id === null ? undefined : item.faces[0]?.face_id,
    face_id: scope.faceId,
    face_ids: faces.map((face) => face.face_id),
    expected_faces: expectedAssignmentFaces(faces),
    target_person_id: target ? (target.id ?? null) : undefined,
    target_person_name: target?.name,
  });
  invalidatePersonsCache();
  return result;
}

export function confirmAssignmentReviewReferences(
  faces: AssignmentReviewFace[],
  libraryId: string,
  trusted = true,
) {
  return assignmentReviewRequest<{
    updated_count: number;
    history_action: FaceHistoryAction | null;
  }>("/references", undefined, {
    library_id: libraryId,
    person_id: faces[0]?.person_id,
    face_ids: faces.map(({ face_id }) => face_id),
    expected_faces: expectedAssignmentFaces(faces),
    trusted,
  });
}

export function dismissAssignmentReview(item: AssignmentReviewCase, libraryId: string) {
  return assignmentReviewRequest<{ count: number }>("/dismiss", undefined, {
    library_id: libraryId,
    case_id: item.id,
    archive_token: item.archive_token,
    person_id: item.person_id ?? undefined,
    face_id: item.archive_token ? item.faces[0]?.face_id : undefined,
  });
}

export function splitAssignmentReviewWeakPair(
  caseId: string,
  faceIds: number[],
  libraryId: string,
) {
  return assignmentReviewRequest<{
    updated_count: number;
    history_action?: FaceHistoryAction | null;
  }>("/weak-pair/split", undefined, { library_id: libraryId, case_id: caseId, face_ids: faceIds });
}

export async function repairAssignmentReviewArchive(
  tokens: string[],
  libraryId: string,
  scope?: AssignmentReviewScope,
) {
  const batch = await assignmentReviewRequest<AssignmentReviewArchiveBatch>(
    "/archive/apply",
    undefined,
    {
      tokens,
      library_id: libraryId,
      person_id: scope?.personId,
      face_id: scope?.faceId,
    },
  );
  invalidatePersonsCache();
  return batch;
}

export async function undoAssignmentReviewArchive(batchId: string, libraryId: string) {
  const batch = await assignmentReviewRequest<AssignmentReviewArchiveBatch>(
    "/archive/undo",
    undefined,
    {
      batch_id: batchId,
      library_id: libraryId,
    },
  );
  invalidatePersonsCache();
  return batch;
}

export function applyAssignmentReviewFaces(
  action: "move_to_unnamed" | "mark_unknown_person" | "assign_person",
  faces: AssignmentReviewFace[],
  libraryId: string,
  target?: { id?: number; name: string },
) {
  const personId = faces[0]?.person_id;
  if (personId == null || faces.some((face) => face.person_id !== personId)) {
    throw new Error("Wähle Gesichter aus dem Profil einer Person aus.");
  }
  return batchUpdateFaces({
    action,
    face_ids: faces.map(({ face_id }) => face_id),
    review_source_person_id: personId,
    expected_faces: expectedAssignmentFaces(faces),
    expected_library_id: libraryId,
    person_name: target?.name,
    expected_target_person_id: target ? (target.id ?? null) : undefined,
  });
}

export async function renameCluster(clusterId: number, label: string) {
  await requestOk(
    `${API_BASE}/clusters/${clusterId}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label }),
    },
    "Die Gesichtsgruppe konnte nicht umbenannt werden.",
  );
}

export async function renamePerson(
  personId: number,
  name: string,
  expectedTargetPersonId?: number | null,
  expectedLibraryId?: string,
  expectedSourceName?: string,
) {
  const res = await apiFetch(`${API_BASE}/persons/${personId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name,
      expected_target_person_id: expectedTargetPersonId,
      expected_library_id: expectedLibraryId,
      expected_source_name: expectedSourceName,
    }),
  });
  if (!res.ok) {
    throw Object.assign(
      new Error(await readApiError(res, "Die Person konnte nicht umbenannt werden.")),
      { status: res.status },
    );
  }
  invalidatePersonsCache();
  return await res.json();
}

export interface PersonNamePartsInput {
  first_name: string | null;
  last_name: string | null;
  nickname: string | null;
}

export interface PersonNameConflict {
  id: number;
  name: string;
}

/** Saves name parts. `name` is only sent when the full name really changes. */
export async function updatePersonNames(
  personId: number,
  parts: PersonNamePartsInput & {
    expectedName: string;
    name?: string;
    confirmReview?: boolean;
    expectedTargetPersonId?: number | null;
    expectedLibraryId?: string;
    expectedSourceName?: string;
  },
): Promise<{ status: string; person_id: number }> {
  const body: Record<string, unknown> = {
    first_name: parts.first_name,
    last_name: parts.last_name,
    nickname: parts.nickname,
    expected_name: parts.expectedName,
  };
  if (parts.name !== undefined) {
    body.name = parts.name;
    body.expected_target_person_id = parts.expectedTargetPersonId ?? null;
    body.expected_source_name = parts.expectedSourceName ?? parts.expectedName;
  }
  if (parts.confirmReview) body.name_needs_review = false;
  if (parts.expectedLibraryId !== undefined) body.expected_library_id = parts.expectedLibraryId;
  const res = await apiFetch(`${API_BASE}/persons/${personId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const payload = await res
      .clone()
      .json()
      .catch(() => null);
    const conflict = payload?.detail?.conflict as PersonNameConflict | undefined;
    const message =
      res.status === 409 && !conflict
        ? await readApiError(
            res,
            "Die Person wurde inzwischen geändert. Lade die Person neu und versuche es noch einmal.",
          )
        : await readApiError(res, "Der Name konnte nicht gespeichert werden.");
    throw Object.assign(new Error(message), { status: res.status, conflict });
  }
  invalidatePersonsCache();
  return await res.json();
}

export interface PersonNamePreview {
  label: string;
  name_conflict: PersonNameConflict | null;
  affected: Array<{ id: number; name: string; label_before: string; label_after: string }>;
}

function isNamePreviewPerson(value: unknown): value is PersonNameConflict {
  return (
    typeof value === "object" &&
    value !== null &&
    "id" in value &&
    typeof value.id === "number" &&
    Number.isSafeInteger(value.id) &&
    value.id > 0 &&
    "name" in value &&
    typeof value.name === "string"
  );
}

function isNamePreviewAffected(value: unknown): value is PersonNamePreview["affected"][number] {
  return (
    isNamePreviewPerson(value) &&
    "label_before" in value &&
    typeof value.label_before === "string" &&
    "label_after" in value &&
    typeof value.label_after === "string"
  );
}

export async function previewPersonName(
  input: {
    personId?: number | null;
    first_name?: string | null;
    last_name?: string | null;
    nickname?: string | null;
    name?: string;
  },
  signal?: AbortSignal,
): Promise<PersonNamePreview> {
  const { personId, ...rest } = input;
  const data = await requestJson<unknown>(
    `${API_BASE}/persons/name-preview`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ person_id: personId ?? undefined, ...rest }),
      signal,
    },
    "Die Vorschau des Namens konnte nicht geladen werden.",
  );
  const preview = data !== null && typeof data === "object" ? data : {};
  return {
    label: "label" in preview && typeof preview.label === "string" ? preview.label : "",
    name_conflict:
      "name_conflict" in preview && isNamePreviewPerson(preview.name_conflict)
        ? preview.name_conflict
        : null,
    affected:
      "affected" in preview && Array.isArray(preview.affected)
        ? preview.affected.filter(isNamePreviewAffected)
        : [],
  };
}

export async function deletePerson(
  personId: number,
  reassignmentGroup: "unassigned" | "unknown_person" | "not_face",
  expectedLibraryId?: string,
) {
  const params = new URLSearchParams({ reassignment_group: reassignmentGroup });
  if (expectedLibraryId !== undefined) params.set("expected_library_id", expectedLibraryId);
  await requestOk(
    `${API_BASE}/persons/${personId}?${params.toString()}`,
    {
      method: "DELETE",
    },
    "Die Person konnte nicht gelöscht werden.",
  );
  invalidatePersonsCache();
}

export async function processFolder(folderPath: string): Promise<ImportJob> {
  const job = await requestJson<any>(
    `${API_BASE}/imports`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder_path: folderPath }),
    },
    "Der Bilderordner konnte nicht hinzugefügt werden.",
  );
  window.dispatchEvent(new Event("face-manager:imports-changed"));
  return job;
}

export async function selectImportFolder(): Promise<string | null> {
  const payload = await requestJson<{ folder_path: string | null }>(
    `${API_BASE}/system/select-folder`,
    {
      method: "POST",
    },
    "Der Ordnerdialog konnte nicht geöffnet werden.",
  );
  return payload.folder_path;
}

export function fetchImportQueue(signal?: AbortSignal): Promise<ImportQueueState> {
  return sharedRead("imports", signal, async (res) => {
    if (!res.ok) {
      throw new Error("Der Status der laufenden Bildimporte ist nicht erreichbar.");
    }
    return await res.json();
  });
}

export async function removeImportJob(jobId: string) {
  return requestJson(
    `${API_BASE}/imports/${jobId}`,
    {
      method: "DELETE",
    },
    "Die Aufgabe konnte nicht entfernt werden.",
  );
}

async function runBackgroundTaskAction(url: string, method: "POST" | "DELETE" = "POST") {
  return requestJson(`${API_BASE}${url}`, { method }, "Die Aufgabe konnte nicht geändert werden.");
}

export const pauseImportJob = (jobId: string) => runBackgroundTaskAction(`/imports/${jobId}/pause`);
export const resumeImportJob = (jobId: string) =>
  runBackgroundTaskAction(`/imports/${jobId}/resume`);
export const cancelImportJob = (jobId: string) =>
  runBackgroundTaskAction(`/imports/${jobId}/cancel`);
export const retryImportIssues = (jobId: string) =>
  runBackgroundTaskAction(`/imports/${encodeURIComponent(jobId)}/retry`);
export const deleteImportHistoryEntry = (jobId: string) =>
  runBackgroundTaskAction(`/imports/${jobId}/history`, "DELETE");
export const clearImportHistory = () => runBackgroundTaskAction("/imports/history", "DELETE");

export const pauseAutoClusterTask = (taskId: string) =>
  runBackgroundTaskAction(`/autocluster-tasks/${taskId}/pause`);
export const resumeAutoClusterTask = (taskId: string) =>
  runBackgroundTaskAction(`/autocluster-tasks/${taskId}/resume`);
export const cancelAutoClusterTask = (taskId: string) =>
  runBackgroundTaskAction(`/autocluster-tasks/${taskId}/cancel`);
export const deleteAutoClusterHistoryEntry = (taskId: string) =>
  runBackgroundTaskAction(`/autocluster-tasks/${taskId}`, "DELETE");

export const pauseThumbnailWarmup = () => runBackgroundTaskAction("/thumbnail-warmup/pause");
export const resumeThumbnailWarmup = () => runBackgroundTaskAction("/thumbnail-warmup/resume");
export const cancelThumbnailWarmup = () => runBackgroundTaskAction("/thumbnail-warmup/cancel");
export const deleteThumbnailWarmupHistory = () =>
  runBackgroundTaskAction("/thumbnail-warmup/history", "DELETE");

export async function openImageLocation(imageId: number, imagePath: string) {
  await requestOk(
    `${API_BASE}/images/${imageId}/open-location`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ image_path: imagePath }),
    },
    "Der Dateispeicherort konnte nicht geöffnet werden.",
  );
}

/** Mark or unmark one photo as a favorite. */
export async function setImageFavorite(
  imageId: number,
  favorite: boolean,
): Promise<ImageFavoriteUpdate> {
  return requestJson(
    `${API_BASE}/images/${imageId}/favorite`,
    { method: favorite ? "PUT" : "DELETE" },
    "Der Favorit konnte nicht gespeichert werden.",
  );
}

export interface ImageFavoriteUpdate {
  image_id: number;
  favorite: boolean;
  /** Revision of the matching live `favorites` event. */
  revision: number;
}

export interface FavoritesUpdate {
  favorite: boolean;
  image_ids: number[];
  changed: number;
  revision: number;
}

/** Mark or unmark several selected photos as favorites. */
export async function setFavorites(
  imageIds: number[],
  favorite: boolean,
  libraryId?: string,
): Promise<FavoritesUpdate> {
  return requestJson(
    `${API_BASE}/favorites`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ favorite, image_ids: imageIds, library_id: libraryId }),
    },
    "Die Favoriten konnten nicht gespeichert werden.",
  );
}

export async function deleteImage(imageId: number) {
  await requestOk(
    `${API_BASE}/images/${imageId}`,
    {
      method: "DELETE",
    },
    "Das Bild konnte nicht aus Face Manager entfernt werden.",
  );
}

export interface ImageRenameCandidate {
  location_id: number;
  image_id: number;
  path: string;
  directory: string;
  current_filename: string;
  proposed_filename: string;
  validation_error?: "filename_too_long" | "invalid_filename" | null;
  omitted_person_count?: number;
  proposed_path: string;
  /** Names as written into the file name, in the chosen name form. */
  detected_person_names: string[];
  /** Full names aligned with `detected_person_names`. */
  detected_person_full_names?: string[];
  current_suffix_person_names: string[];
}

export interface ImageRenamePage {
  items: ImageRenameCandidate[];
  total: number | null;
  offset: number;
  limit: number;
  has_more: boolean;
  available_persons: string[];
}

export interface ApplyImageRenamePayload {
  selected_paths?: string[];
  rename_all?: boolean;
  excluded_paths?: string[];
  folders?: string[];
  persons?: string[];
  sort_by?: "date" | "folder";
  sort_direction?: "desc" | "asc";
  confirmed_targets?: Record<string, { target_path: string; source_token: string }>;
  expected_library_id?: string;
}

export interface ImageRenamePreviewItem {
  path: string;
  target_path: string | null;
  reason: string | null;
  source_token: string | null;
}

export interface ImageRenamePreview {
  items: ImageRenamePreviewItem[];
  ready_count: number;
  skipped_count: number;
  library_id?: string;
}

export interface ApplyImageRenameResult {
  renamed: {
    from_path: string;
    to_path: string;
    image_id: number;
  }[];
  skipped: {
    path: string;
    reason: string;
  }[];
  errors: {
    path: string;
    reason: string;
    recovery_path?: string;
  }[];
  renamed_count: number;
  skipped_count: number;
  error_count: number;
}

export function fetchImageRenameCandidates({
  folders = [],
  persons = [],
  sortBy = "date",
  sortDirection = "desc",
  limit = 100,
  offset = 0,
  signal,
}: FetchImagesParams = {}): Promise<ImageRenamePage> {
  const params = new URLSearchParams();
  folders.forEach((folder) => params.append("folders", folder));
  persons.forEach((person) => params.append("persons", person));
  params.set("sort_by", sortBy);
  params.set("sort_direction", sortDirection);
  params.set("limit", String(limit));
  params.set("offset", String(offset));
  params.set("include_total", "false");
  return sharedRead(`image-renames?${params.toString()}`, signal, async (res) => {
    if (!res.ok) {
      throw new Error("Die Umbenennungsvorschau konnte nicht geladen werden.");
    }
    return await res.json();
  });
}

export function fetchImageRenameCandidateCount({
  folders = [],
  persons = [],
  sortBy = "date",
  sortDirection = "desc",
  signal,
}: FetchImagesParams = {}): Promise<number> {
  const params = new URLSearchParams();
  folders.forEach((folder) => params.append("folders", folder));
  persons.forEach((person) => params.append("persons", person));
  params.set("sort_by", sortBy);
  params.set("sort_direction", sortDirection);
  return sharedRead(`image-renames/count?${params.toString()}`, signal, async (res) => {
    if (!res.ok) {
      throw new Error("Die Anzahl der Umbenennungsvorschläge konnte nicht geladen werden.");
    }
    const payload = (await res.json()) as { total: number };
    return payload.total;
  });
}

export async function applyImageRenames(
  payload: ApplyImageRenamePayload,
): Promise<ApplyImageRenameResult> {
  return requestJson(
    `${API_BASE}/image-renames/apply`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    "Die Dateinamen konnten nicht aktualisiert werden.",
  );
}

export async function previewImageRenames(
  payload: ApplyImageRenamePayload,
  signal: AbortSignal,
): Promise<ImageRenamePreview> {
  return requestJson(
    `${API_BASE}/image-renames/preview`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    },
    "Die Dateinamen konnten nicht geprüft werden.",
  );
}

/** Capture metadata stays local; only bounded map aggregates cross the API. */
export interface MapFilters {
  west?: number;
  east?: number;
  south?: number;
  north?: number;
  from_date?: string;
  to_date?: string;
  album_id?: string;
  favorites_only?: boolean;
}

export interface MapPoint {
  preview_id?: number;
  x: number;
  y: number;
  latitude: number;
  longitude: number;
  count: number;
  west: number;
  east: number;
  south: number;
  north: number;
}

export interface MapImage {
  id: number;
  image_path: string;
  filename: string;
  latitude: number;
  longitude: number;
  captured_at: string | null;
  created_at: string | null;
  is_favorite?: boolean;
  thumbnail_version?: string | null;
}

export interface MapPointsResponse {
  grid_columns: number;
  grid_rows: number;
  points: MapPoint[];
  total: number;
  library_total: number;
  located_total: number;
  pending_total: number;
  indexing: boolean;
}

export interface MapImageCursor {
  before_id: number;
  before_captured_at: string | null;
}

export interface MapImagesResponse {
  items: MapImage[];
  total: number;
  limit: number;
  offset: number;
  next_cursor: MapImageCursor | null;
}

type MapPointFilters = MapFilters & {
  zoom?: number;
  grid_columns?: number;
  grid_rows?: number;
};
type MapImageFilters = MapFilters & Partial<MapImageCursor> & { limit?: number; offset?: number };

async function fetchMapData<T>(
  endpoint: string,
  filters: MapPointFilters | MapImageFilters,
  signal?: AbortSignal,
  selection?: GeoPhotoSelection,
): Promise<T> {
  const params = new URLSearchParams();
  Object.entries(filters).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  });
  const request: RequestInit = { signal };
  if (selection) {
    request.method = "POST";
    request.headers = { "Content-Type": "application/json" };
    request.body = JSON.stringify({ selection });
  }
  return requestJson(
    `${API_BASE}/map/${endpoint}?${params}`,
    request,
    "Die Kartendaten konnten nicht geladen werden.",
  );
}

export function fetchMapPoints(
  filters: MapPointFilters = {},
  signal?: AbortSignal,
): Promise<MapPointsResponse> {
  return fetchMapData("points", filters, signal);
}

export function fetchSelectedMapPoints(
  {
    west,
    east,
    south,
    north,
    grid_columns,
    grid_rows,
  }: Pick<MapPointFilters, "west" | "east" | "south" | "north" | "grid_columns" | "grid_rows">,
  selection: GeoPhotoSelection,
  signal?: AbortSignal,
): Promise<MapPointsResponse> {
  return fetchMapData(
    "points/selection",
    { west, east, south, north, grid_columns, grid_rows },
    signal,
    selection,
  );
}

export function fetchMapImages(
  filters: MapImageFilters = {},
  signal?: AbortSignal,
): Promise<MapImagesResponse> {
  return fetchMapData("images", filters, signal);
}
