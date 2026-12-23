import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

import {
  AutoClusterTask,
  AutoClusterTaskState,
  cancelAutoClusterTask,
  cancelImportJob,
  cancelThumbnailWarmup,
  clearImportHistory,
  deleteAutoClusterHistoryEntry,
  deleteImportHistoryEntry,
  deleteThumbnailWarmupHistory,
  fetchImagePathCleanup,
  fetchImportQueue,
  fetchPhotoSourceAvailability,
  fetchUpdateDownloadState,
  ImagePathCleanupStatus,
  ImportJob,
  ImportQueueState,
  pauseAutoClusterTask,
  pauseImportJob,
  pauseThumbnailWarmup,
  PhotoSourceAvailability,
  processFolder,
  recheckPhotoSources,
  retryImportIssues,
  resumeAutoClusterTask,
  resumeImportJob,
  resumeThumbnailWarmup,
  sharedLibraryFolders,
  SharedLibraryState,
  ThumbnailWarmupState,
  ThumbnailWarmupTask,
  UpdateDownloadState,
} from "../../utils/api";
import {
  getVerifiedWorkspaceLibraryId,
  subscribeToConnectionStatus,
  subscribeToTopic,
  subscribeToVerifiedLibraryIdentity,
  updatePhotoSourceScopes,
} from "../../utils/events";
import { fetchImportSources } from "../../utils/importSources";
import { isSharedFolderRouteId, navigationHash } from "../../utils/navigation";
import { countWithLabel } from "../../utils/germanFormatting";
import { useApiResource } from "../../hooks/useApiResource";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import { useBoundedPanel } from "../layout/useBoundedPanel";
import PhotoIndexActivity, { usePhotoIndexActivities } from "./PhotoIndexActivity";
import { useModelPackageActivities } from "../setup/modelPackageActivity";
import { useSemanticModelActivity } from "../visual-search/useSemanticSearchStatus";
import { IMAGE_PATH_CLEANUP_ACTIVITY_ID, SHOW_ACTIVITY_EVENT } from "./activityNavigation";
import {
  SUGGESTION_ACTIVITY_ID,
  suggestionBlockerActivityId,
  suggestionWorkLabel,
  useSuggestionActivity,
} from "../clusters/SuggestionActivity";
import {
  ASSIGNMENT_REVIEW_ACTIVITY_ID,
  assignmentReviewActivityLabel,
  useAssignmentReviewActivity,
} from "../clusters/AssignmentReviewActivity";
import { semanticModelTask } from "./semanticModelTask";
import { useOperationActivities } from "./operationActivity";
import type { BackgroundTaskView, TaskTone } from "./activityTaskView";
import { Icon } from "../shared/Icon";
import { ActivityDisclosure } from "./ActivityDisclosure";
import ActivityTaskRow, { formatFriendlyDuration } from "./ActivityTaskRow";
import TaskActionIcon from "./TaskActionIcon";
import { importSkippedImages } from "./importSkippedImages";
import "./activities.css";

/** Why the server ended a cancelled group task; older servers do not send it. */
type ClusterCancelReason = "superseded" | "user" | "shutdown";
type ClusterTask = AutoClusterTask & { cancel_reason?: ClusterCancelReason | null };

interface LibraryActivity {
  id: string;
  kind: "photo-metadata" | "import_source_scan" | "embedding-refresh";
  status: "running" | "completed" | "failed" | "cancelled";
  processed: number;
  total: number;
  unavailable: number;
  finished_at: string | null;
}

const TERMINAL_IMPORT_STATUSES = new Set<ImportJob["status"]>(["completed", "failed", "cancelled"]);

function finiteDuration(value: number | null | undefined): number | null {
  return value != null && Number.isFinite(value) ? Math.max(0, value) : null;
}

function folderName(path: string) {
  const parts = path.replace(/\\/g, "/").split("/").filter(Boolean);
  return parts[parts.length - 1] ?? path;
}

function boundedProgress(current: number, total: number): number | null {
  if (total <= 0) return null;
  return Math.max(0, Math.min(100, (current / total) * 100));
}

const activityNumber = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });
const activityList = new Intl.ListFormat("de-DE");

function pathCleanupTask(task: ImagePathCleanupStatus | null): BackgroundTaskView | null {
  if (!task || task.status === "idle") return null;
  const {
    status,
    scanned_paths: scanned,
    unavailable_paths: unavailable,
    removed_paths: removed,
  } = task;
  if (status === "completed" && task.reason !== "manual" && !task.scope && removed === 0)
    return null;
  const counts = [
    `${activityNumber.format(scanned)} ${scanned === 1 ? "Dateipfad" : "Dateipfade"} geprüft`,
    unavailable > 0 ? `${activityNumber.format(unavailable)} nicht erreichbar` : "",
    removed > 0 ? `${activityNumber.format(removed)} entfernt` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const labels = {
    queued: "Wartet",
    running: "In Arbeit",
    completed: "Abgeschlossen",
    failed: "Nicht abgeschlossen",
  };
  return {
    id: IMAGE_PATH_CLEANUP_ACTIVITY_ID,
    sourceId: "path-cleanup",
    kind: "library",
    controlState: status === "queued" || status === "running" ? status : "terminal",
    title: task.scope ? "Speicherorte im Ordner prüfen" : "Dateipfade prüfen",
    status: labels[status],
    animateUnknownProgress: scanned === 0,
    summary:
      status === "queued"
        ? "Beginnt, sobald andere wichtige Aufgaben fertig sind."
        : status === "failed"
          ? "Die Pfadprüfung konnte nicht abgeschlossen werden."
          : status === "running" && scanned === 0
            ? "Dateipfade werden geprüft."
            : counts,
    tone: status === "queued" ? "waiting" : status === "running" ? "active" : status,
    progress: null,
    etaSeconds: null,
    elapsedSeconds: null,
    finishedAt: task.completed_at,
    details: task.scope
      ? {
          href: navigationHash({
            page: "people",
            manageFolders: true,
            importSourceId: task.scope.source_id,
          }),
          label: "Ordner und Ergebnis ansehen",
        }
      : {
          href: navigationHash({ page: "settings", settingsSection: "speicherorte" }),
          label: "Pfadprüfung ansehen",
        },
  };
}

function updateDownloadTask(task: UpdateDownloadState | null): BackgroundTaskView | null {
  if (!task || task.status === "idle") return null;
  const downloaded = task.downloaded_bytes ?? 0;
  const total = task.total_bytes ?? 0;
  const percent = boundedProgress(downloaded, total);
  const megabytes = (bytes: number) => activityNumber.format(bytes / 1_000_000);
  const running = task.status === "downloading";
  const verifying = running && percent === 100;
  const title = task.version ? `Update ${task.version}` : "Update";
  return {
    id: "library:update-download",
    sourceId: "update-download",
    kind: "library",
    controlState: running ? "running" : "terminal",
    title,
    status: verifying
      ? "Wird geprüft"
      : running
        ? "Wird heruntergeladen"
        : task.status === "ready"
          ? "Bereit"
          : "Nicht abgeschlossen",
    summary: verifying
      ? "Die heruntergeladene Datei wird überprüft."
      : running && total > 0
        ? `${megabytes(downloaded)} von ${megabytes(total)} MB geladen`
        : running && downloaded > 0
          ? `${megabytes(downloaded)} MB geladen`
          : running
            ? "Der Download wird vorbereitet."
            : task.status === "ready"
              ? "Der Download ist geprüft und steht zur Installation bereit."
              : "Der Download konnte nicht abgeschlossen werden.",
    tone: running ? "active" : task.status === "ready" ? "completed" : "failed",
    progress: running && !verifying ? percent : null,
    etaSeconds: null,
    elapsedSeconds: null,
    finishedAt: null,
    details: {
      href: navigationHash({ page: "settings", settingsSection: "updates" }),
      label: "Update-Einstellungen öffnen",
    },
  };
}

function suggestionTask(
  activity: ReturnType<typeof useSuggestionActivity>,
  jobs: readonly ImportJob[],
): BackgroundTaskView | null {
  if (!activity) return null;
  const phase = activity.face_work;
  const running =
    activity.state === "running" || phase?.batch === "running" || phase?.outliers === "running";
  const work =
    phase?.batch === "running"
      ? "batch"
      : phase?.outliers === "running"
        ? "outliers"
        : activity.state !== "idle"
          ? "groups"
          : phase?.batch === "waiting"
            ? "batch"
            : "outliers";
  const blocker = suggestionBlockerActivityId(activity, work);
  return {
    id: SUGGESTION_ACTIVITY_ID,
    sourceId: "person-suggestions",
    kind: "library",
    title: "Gesichtsvorschläge",
    status: running ? "In Arbeit" : "Wartet",
    summary: suggestionWorkLabel(activity, work) ?? "",
    animateUnknownProgress: true,
    tone: running ? "active" : "waiting",
    controlState: running ? "running" : "queued",
    progress: null,
    etaSeconds: null,
    elapsedSeconds: null,
    finishedAt: null,
    blockingImportActivityId: jobs.some(
      (job) => job.status === "running" && `import:${job.id}` === blocker,
    )
      ? blocker
      : undefined,
    details: {
      href: navigationHash({ page: "review", reviewView: "suggestions" }),
      label: "Vorschläge ansehen",
    },
  };
}

function assignmentReviewTask(
  activity: ReturnType<typeof useAssignmentReviewActivity>,
): BackgroundTaskView | null {
  if (!activity) return null;
  const running = activity.phase === "running";
  return {
    id: ASSIGNMENT_REVIEW_ACTIVITY_ID,
    sourceId: "assignment-review",
    kind: "library",
    title: "Mögliche Fehler",
    status: running ? "In Arbeit" : "Wartet",
    summary: assignmentReviewActivityLabel(activity),
    tone: running ? "active" : "waiting",
    controlState: running ? "running" : "queued",
    progress: null,
    etaSeconds: null,
    elapsedSeconds: null,
    finishedAt: null,
    details: {
      href: navigationHash({ page: "review", reviewView: "assignments" }),
      label: "Mögliche Fehler ansehen",
    },
  };
}

function activityPriority(task: BackgroundTaskView) {
  if (task.tone === "attention") return 0;
  if (task.tone === "active") return 1;
  return task.controlState === "paused" ? 3 : 2;
}

function importProgress(job: ImportJob): number | null {
  if (job.status === "completed") return 100;
  if (job.stage === "processing" || job.stage === "finalizing") {
    return boundedProgress(job.processed_images, job.total_images);
  }
  if (job.stage === "hashing") {
    return boundedProgress(job.stage_current, job.stage_total);
  }
  return null;
}

function importSummary(job: ImportJob): string {
  if (job.status === "queued") return "";
  if (job.status === "waiting_for_source")
    return "Der Import wird fortgesetzt, sobald der Ordner wieder erreichbar ist.";
  if (job.status === "paused") return "Der gespeicherte Stand bleibt erhalten.";
  if (job.status === "cancelling") return "Wird sicher beendet";
  if (job.status === "completed") {
    if (job.total_images === 0) return "Keine Dateien in unterstützten Bildformaten gefunden.";
    if (job.added_images != null && job.known_images != null) {
      return [
        job.added_images > 0 && countWithLabel(job.added_images, "neues Foto", "neue Fotos"),
        job.known_images > 0 && `${activityNumber.format(job.known_images)} bereits vorhanden`,
      ]
        .filter(Boolean)
        .join(" · ");
    }
    return `${countWithLabel(job.processed_images, "Bilddatei", "Bilddateien")} geprüft`;
  }
  if (job.status === "failed") {
    return "Konnte nicht vollständig abgeschlossen werden";
  }
  if (job.status === "cancelled") return "Wurde vorzeitig beendet";
  switch (job.stage) {
    case "scanning":
      return "Bilder im Ordner werden gesucht";
    case "hashing":
      return "Neue und bereits bekannte Bilder werden unterschieden";
    case "processing":
      return job.total_images > 0
        ? `${job.processed_images} von ${job.total_images} Bilddateien geprüft`
        : "Gesichter in den Bildern werden erkannt";
    case "finalizing":
      return job.photos_available && !job.review_ready
        ? "Gesichter werden verarbeitet"
        : "Ergebnisse werden für die Ansichten vorbereitet";
    default:
      return "Die Bilderkennung wird vorbereitet";
  }
}

function unsupportedFormatSummary(scan: ImportJob["unsupported_format_scan"]): string | undefined {
  if (!scan) return;
  const formats = Object.entries(scan.counts).sort(([a], [b]) => a.localeCompare(b));
  if (formats.length === 0) return;
  const files = formats.map(([format, count]) => {
    const label = format === "webp" ? "WebP" : format.toUpperCase();
    return countWithLabel(count, `${label}-Datei`, `${label}-Dateien`);
  });
  const list = activityList.format(files);
  const scope = !scan.complete
    ? " in den bisher geprüften Pfaden"
    : scan.scope === "retry"
      ? " in den erneut geprüften Pfaden"
      : "";
  const verb = formats.length === 1 && formats[0][1] === 1 ? "wurde" : "wurden";
  const reason =
    formats.length === 1 ? "des nicht unterstützten Formats" : "nicht unterstützter Formate";
  return `${list} ${verb}${scope} wegen ${reason} übersprungen.`;
}

function importWaitsForFaceAnalysis(job: ImportJob): boolean {
  return (
    (job.pending_face_analysis ?? 0) > 0 &&
    ((job.status === "paused" && job.face_analysis_only === true) ||
      job.status === "failed" ||
      job.status === "cancelled")
  );
}

function importTask(job: ImportJob): BackgroundTaskView {
  const { status: jobStatus } = job;
  const skipped = importSkippedImages(job);
  const formatSummary = unsupportedFormatSummary(job.unsupported_format_scan);
  const pendingFaceAnalysis = job.pending_face_analysis ?? 0;
  const waitingForFaceAnalysis = importWaitsForFaceAnalysis(job);
  const isTerminal =
    jobStatus === "completed" || jobStatus === "failed" || jobStatus === "cancelled";
  const lastRunSummary = [importSummary(job), skipped].filter(Boolean).join(" · ");
  const isCompleted = job.status === "completed";
  const earlierAdded = job.earlier_runs_added_images ?? 0;
  const hasFacesToReview = job.processed_faces > 0 || (job.earlier_runs_processed_faces ?? 0) > 0;
  const issueCount = Object.values(job.issue_counts ?? {}).reduce((sum, count) => sum + count, 0);
  const hasRetryableWarning = Boolean(issueCount || skipped || job.last_error);
  const hasWarnings = hasRetryableWarning || Boolean(formatSummary);
  const status: Record<ImportJob["status"], string> = {
    queued: "Wartet",
    waiting_for_source: "Ordner nicht erreichbar",
    running: "In Arbeit",
    paused: "Pausiert",
    cancelling: "Wird beendet",
    completed: hasWarnings ? "Abgeschlossen mit Hinweisen" : "Abgeschlossen",
    failed: "Nicht abgeschlossen",
    cancelled: "Abgebrochen",
  };
  const tone: Record<ImportJob["status"], TaskTone> = {
    queued: "waiting",
    waiting_for_source: "attention",
    running: "active",
    paused: "waiting",
    cancelling: "waiting",
    completed: hasWarnings ? "attention" : "completed",
    failed: "failed",
    cancelled: "cancelled",
  };
  return {
    id: `import:${job.id}`,
    sourceId: job.id,
    kind: "import",
    controlState: waitingForFaceAnalysis ? "paused" : isTerminal ? "terminal" : jobStatus,
    title: `Bilder aus „${folderName(job.folder_path)}“ hinzufügen`,
    status: waitingForFaceAnalysis ? "Gesichtsanalyse ausstehend" : status[job.status],
    waitingForFaceAnalysis,
    summary: waitingForFaceAnalysis
      ? "Die Fotos sind verfügbar. Richte das Gesichtsmodell ein, falls es noch fehlt, und starte anschließend die Analyse."
      : isCompleted && job.has_earlier_run
        ? `Letzter Durchlauf · ${lastRunSummary}`
        : lastRunSummary,
    unsupportedFormatSummary: formatSummary,
    earlierResult:
      isTerminal && earlierAdded > 0
        ? `${countWithLabel(earlierAdded, "Foto", "Fotos")} in früheren Durchläufen hinzugefügt.`
        : undefined,
    error:
      issueCount && job.status !== "failed" && job.status !== "paused"
        ? null
        : readableImportError(job.last_error),
    retryFolder:
      !waitingForFaceAnalysis &&
      (job.status === "failed" ||
        job.status === "cancelled" ||
        (isCompleted && hasRetryableWarning))
        ? job.folder_path
        : undefined,
    retryScope: job.can_retry_issues ? "issues" : "folder",
    issues: job.issues,
    issueCount,
    tone: waitingForFaceAnalysis ? "attention" : tone[job.status],
    progress: waitingForFaceAnalysis ? null : importProgress(job),
    etaSeconds: finiteDuration(job.eta_seconds),
    elapsedSeconds: finiteDuration(job.elapsed_seconds),
    finishedAt: job.finished_at,
    importResults:
      job.photos_available === undefined && !pendingFaceAnalysis
        ? undefined
        : {
            photos: job.photos_available ?? pendingFaceAnalysis,
            faces: job.review_face_count ?? 0,
            ready: job.review_ready === true,
            pendingFaceAnalysis,
          },
    details: waitingForFaceAnalysis
      ? {
          href: navigationHash({ page: "settings", settingsSection: "modelle" }),
          label: "Modelleinstellungen öffnen",
        }
      : job.photos_available !== undefined || !isCompleted
        ? undefined
        : hasFacesToReview
          ? {
              href: navigationHash({ page: "review", reviewView: "open" }),
              label: "Neue Gesichter prüfen",
            }
          : (job.added_images ?? 0) > 0 || earlierAdded > 0
            ? { href: navigationHash({ page: "people" }), label: "Fotos ansehen" }
            : undefined,
  };
}

function readableImportError(error: string | null | undefined) {
  const fileError = error?.match(/(?:^|[\\/])([^\\/:\n]+\.(?:jpe?g|png)):\s*(.*)$/i);
  if (
    fileError &&
    /cannot identify image|image file is truncated|broken data stream/i.test(fileError[2])
  ) {
    return `„${fileError[1]}“ konnte nicht als Bild gelesen werden und wurde übersprungen.`;
  }
  return error;
}

function estimateAutoClusterEta(task: AutoClusterTask | null): number | null {
  if (
    !task ||
    task.status !== "running" ||
    task.stage !== "processing" ||
    task.processed_faces <= 0 ||
    task.total_faces <= 0 ||
    task.processed_faces >= task.total_faces ||
    task.elapsed_seconds == null ||
    !Number.isFinite(task.elapsed_seconds)
  ) {
    return null;
  }
  const rate = task.processed_faces / Math.max(task.elapsed_seconds, 1);
  return rate > 0 ? (task.total_faces - task.processed_faces) / rate : null;
}

function autoClusterProgressSummary(task: AutoClusterTask): string {
  switch (task.stage) {
    case "preparing":
      return "Die Gruppierung wird vorbereitet";
    case "refining":
      return "Gesichtsgruppen werden zusammengeführt und getrennt";
    case "saving":
      return "Gesichtsgruppen werden gespeichert";
    case "finalizing":
      return "Gruppen und Vorschläge werden für die Ansichten vorbereitet";
    default:
      return task.total_faces > 0
        ? `${activityNumber.format(task.processed_faces)} von ${activityNumber.format(task.total_faces)} Gesichtern geprüft`
        : "Gesichter werden neu geordnet";
  }
}

/**
 * A task cancelled by the user's own change. Only scoped regrouping continues on its own (the touched groups stay
 * marked and are picked up again after a quiet period); an interrupted full recluster is not scheduled again.
 */
function supersededResumes(task: ClusterTask): boolean {
  return (
    task.status === "cancelled" &&
    task.cancel_reason === "superseded" &&
    task.kind !== "full_recluster"
  );
}

function autoClusterTask(task: ClusterTask): BackgroundTaskView {
  const isTerminal =
    task.status === "completed" || task.status === "failed" || task.status === "cancelled";
  const isFinishing =
    task.stage === "refining" || task.stage === "saving" || task.stage === "finalizing";
  const resumes = supersededResumes(task);
  const interrupted =
    task.status === "cancelled" &&
    !resumes &&
    (task.cancel_reason === "shutdown" || task.cancel_reason === "superseded");
  const title =
    task.kind === "full_recluster"
      ? "Gesichtsgruppen aktualisieren"
      : task.kind === "unassigned_recluster"
        ? "Neue Gesichtsgruppen ordnen"
        : "Gesichtsgruppen aufräumen";
  const tone: TaskTone =
    task.status === "failed"
      ? "failed"
      : resumes || interrupted
        ? "waiting"
        : task.status === "cancelled"
          ? "cancelled"
          : task.status === "completed"
            ? "completed"
            : task.status === "queued" || task.status === "paused" || task.status === "cancelling"
              ? "waiting"
              : "active";
  const interruptedSummary =
    task.cancel_reason === "shutdown"
      ? "Wurde beim Beenden von Face Manager angehalten"
      : "Durch deine Änderung unterbrochen. Starte die Neuordnung bei Bedarf in den Einstellungen neu";
  return {
    id: `groups:${task.id}`,
    sourceId: task.id,
    kind: "groups",
    controlState: resumes
      ? "restarting"
      : isTerminal
        ? "terminal"
        : (task.status as "queued" | "running" | "paused" | "cancelling"),
    title,
    status:
      task.status === "failed"
        ? "Nicht abgeschlossen"
        : resumes
          ? "Wartet"
          : interrupted
            ? "Unterbrochen"
            : task.status === "cancelled"
              ? "Abgebrochen"
              : task.status === "completed"
                ? "Abgeschlossen"
                : task.status === "queued"
                  ? "Wartet"
                  : task.status === "paused"
                    ? "Pausiert"
                    : task.status === "cancelling"
                      ? "Wird beendet"
                      : "In Arbeit",
    summary:
      task.status === "failed"
        ? "Die bisherigen Zuordnungen bleiben erhalten"
        : resumes
          ? "Nach deiner Änderung geht es automatisch weiter."
          : interrupted
            ? interruptedSummary
            : task.status === "cancelled"
              ? "Wurde beendet und kann später fortgesetzt werden"
              : task.status === "completed"
                ? "Die Gesichtsgruppen sind wieder auf dem aktuellen Stand"
                : task.status === "queued"
                  ? "Beginnt, sobald andere wichtige Aufgaben fertig sind"
                  : task.status === "paused"
                    ? "Du kannst die Aufgabe jederzeit fortsetzen."
                    : task.status === "cancelling"
                      ? "Wird an einer sicheren Stelle beendet"
                      : autoClusterProgressSummary(task),
    tone,
    progress:
      task.status === "completed"
        ? 100
        : resumes
          ? null
          : isFinishing
            ? null
            : boundedProgress(task.processed_faces, task.total_faces),
    etaSeconds: isTerminal ? null : estimateAutoClusterEta(task),
    elapsedSeconds: finiteDuration(task.elapsed_seconds),
    finishedAt: task.finished_at,
    details:
      task.status === "completed"
        ? {
            href: navigationHash({ page: "review", reviewView: "open" }),
            label: "Gesichter prüfen",
          }
        : undefined,
  };
}

function thumbnailTask(task: ThumbnailWarmupTask): BackgroundTaskView {
  const failed = task.status === "failed";
  const cancelled = task.status === "cancelled";
  const completed = task.cache_complete;
  return {
    id: `previews:${task.started_at ?? task.last_run_at ?? "current"}`,
    sourceId: "thumbnail-warmup",
    kind: "previews",
    controlState:
      failed || cancelled || completed
        ? "terminal"
        : task.user_paused
          ? "paused"
          : task.status === "paused"
            ? "queued"
            : "running",
    title: "Bildvorschauen vorbereiten",
    status: failed
      ? "Nicht abgeschlossen"
      : cancelled
        ? "Abgebrochen"
        : completed
          ? "Abgeschlossen"
          : task.status === "paused"
            ? task.user_paused
              ? "Pausiert"
              : "Wartet"
            : "In Arbeit",
    summary: failed
      ? "Vorschauen werden bei Bedarf weiterhin direkt erstellt"
      : cancelled
        ? "Die Vorbereitung wurde beendet"
        : completed
          ? "Alle Gesichtsansichten können schneller angezeigt werden"
          : task.status === "paused"
            ? task.user_paused
              ? "Du kannst die Aufgabe jederzeit fortsetzen."
              : "Nach den übrigen Aufgaben geht es automatisch weiter."
            : task.total_faces > 0
              ? `${task.cycle_scanned_faces} von ${task.total_faces} Vorschauen geprüft`
              : "Bildvorschauen werden vorbereitet",
    tone: failed
      ? "failed"
      : cancelled
        ? "cancelled"
        : completed
          ? "completed"
          : task.status === "paused"
            ? "waiting"
            : "active",
    progress: completed ? 100 : boundedProgress(task.cycle_scanned_faces, task.total_faces),
    etaSeconds:
      completed || failed || cancelled || task.status === "paused"
        ? null
        : finiteDuration(task.eta_seconds),
    elapsedSeconds: null,
    finishedAt: completed || failed || cancelled ? task.last_run_at : null,
  };
}

const activityCount = new Intl.NumberFormat("de-DE");

function libraryActivityTask(activity: LibraryActivity): BackgroundTaskView {
  const running = activity.status === "running";
  const sourceScan = activity.kind === "import_source_scan";
  const faceVectors = activity.kind === "embedding-refresh";
  const tone: TaskTone = activity.status === "running" ? "active" : activity.status;
  const status = {
    running: "In Arbeit",
    completed: "Abgeschlossen",
    failed: "Nicht abgeschlossen",
    cancelled: "Unterbrochen",
  };
  const checked = activityCount.format(activity.processed);
  const summary = sourceScan
    ? `${checked} ${activity.processed === 1 ? "Datei geprüft" : "Dateien geprüft"}`
    : faceVectors
      ? running
        ? `${checked} von ${activityCount.format(activity.total)} Gesichtern aktualisiert`
        : `${checked} ${activity.processed === 1 ? "Gesicht aktualisiert" : "Gesichter aktualisiert"}`
      : running
        ? `${checked} von ${activityCount.format(activity.total)} Fotos geprüft`
        : `${checked} geprüfte Fotos`;
  const title = sourceScan
    ? "Bilderordner prüfen"
    : faceVectors
      ? "Gesichtsmerkmale werden für das aktuelle Modell neu berechnet"
      : "Fotostandorte und Aufnahmezeiten prüfen";
  return {
    id: `library:${activity.id}`,
    sourceId: activity.id,
    kind: "library",
    controlState: running ? "running" : "terminal",
    title,
    status: status[activity.status],
    tone,
    summary: activity.unavailable
      ? `${summary} · ${activityCount.format(activity.unavailable)} Dateien nicht erreichbar`
      : summary,
    error:
      activity.status !== "failed"
        ? null
        : faceVectors
          ? "Die Neuberechnung wird später fortgesetzt."
          : "Die Prüfung konnte nicht abgeschlossen werden.",
    progress: running ? boundedProgress(activity.processed, activity.total) : null,
    etaSeconds: null,
    elapsedSeconds: null,
    finishedAt: activity.finished_at,
    details: sourceScan
      ? {
          href: navigationHash({
            page: "people",
            manageFolders: true,
            importSourceId: activity.id,
          }),
          label: "Bilderordner ansehen",
        }
      : undefined,
  };
}

/**
 * Calculate time until all coordinated work is done.
 *
 * Import request ETAs must never be added: the backend's overall ETA is the
 * critical path across all parallel import workers. Other task families yield
 * to one another, so their remaining durations are added after that makespan.
 */
export function calculateOverallEta(
  queue: ImportQueueState | null,
  clustering: AutoClusterTask | null,
  thumbnails: ThumbnailWarmupTask | null,
): number | null {
  if (queue?.waiting_for_source_count) return null;
  const durations: number[] = [];
  const importsPending = Boolean(
    queue &&
    ((queue.running_count ?? queue.active_job_ids?.length ?? 0) > 0 ||
      queue.queued_count > 0 ||
      (queue.paused_count ?? 0) > 0),
  );
  if (importsPending) {
    const eta = finiteDuration(queue?.overall_eta_seconds);
    if (eta == null) return null;
    durations.push(eta);
  }

  if (clustering && ["queued", "running", "paused", "cancelling"].includes(clustering.status)) {
    const eta = estimateAutoClusterEta(clustering);
    if (eta == null) return null;
    durations.push(eta);
  }

  if (
    thumbnails &&
    !thumbnails.cache_complete &&
    (thumbnails.status === "running" || thumbnails.status === "paused")
  ) {
    const eta = finiteDuration(thumbnails.eta_seconds);
    if (eta == null) return null;
    durations.push(eta);
  }

  return durations.length > 0 ? durations.reduce((sum, duration) => sum + duration, 0) : null;
}

const SHARED_ACTIVITY_STATUS = {
  off: "Nicht eingerichtet",
  checking: "Verbindung wird geprüft",
  read_only: "Schreibgeschützt verbunden",
  online: "Freigabe verbunden",
  paused: "Abgleich pausiert",
  offline: "Ordner gerade nicht erreichbar",
  attention: "Abgleich benötigt Aufmerksamkeit",
};

const BackgroundTasksStatus: React.FC<{
  diagnostics?: React.ReactNode;
  open: boolean;
  focusRequest: number;
  onOpenChange: (open: boolean) => void;
  sharedLibrary?: SharedLibraryState | null;
  sharedLibraryReadError?: string | null;
}> = ({ diagnostics, sharedLibrary, sharedLibraryReadError, open, focusRequest, onOpenChange }) => {
  const modelActivity = useSemanticModelActivity();
  const photoIndexes = usePhotoIndexActivities(open);
  const suggestionActivity = useSuggestionActivity();
  const assignmentReviewActivity = useAssignmentReviewActivity();
  const operationActivities = useOperationActivities();
  const [queue, setQueue] = useState<ImportQueueState | null>(null);
  const queueRevision = useRef(0);
  const [clustering, setClustering] = useState<ClusterTask | null>(null);
  const [thumbnails, setThumbnails] = useState<ThumbnailWarmupTask | null>(null);
  const [{ status: photoSourceStatus, hiddenPaths }, setPhotoSourceView] = useState<{
    status: PhotoSourceAvailability;
    hiddenPaths: Set<string>;
  }>(() => ({ status: { unavailable: [] }, hiddenPaths: new Set() }));
  const sourceStatusRevision = useRef(0);
  const sourceCheckRequest = useRef<AbortController | null>(null);
  const [checkingPhotoSources, setCheckingPhotoSources] = useState(false);
  const [libraryTasks, setLibraryTasks] = useState<BackgroundTaskView[]>([]);
  const [pathCleanup, setPathCleanup] = useState<ImagePathCleanupStatus | null>(null);
  const [updateDownload, setUpdateDownload] = useState<UpdateDownloadState | null>(null);
  const [sessionHistory, setSessionHistory] = useState<BackgroundTaskView[]>([]);
  const [connectionError, setConnectionError] = useState(false);
  const [unseenFinished, setUnseenFinished] = useState(0);
  const [retriedImports, setRetriedImports] = useState<Set<string>>(() => new Set());
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const [focusTask, setFocusTask] = useState<string>();
  const focusedRow = useRef<{ id: string; element: HTMLElement }>();
  const previousTaskOrder = useRef<readonly string[]>([]);
  const [expandedQueue, setExpandedQueue] = useState(false);
  const [expandedHistory, setExpandedHistory] = useState<boolean>();
  const focusPanelOnOpen = useRef(false);
  useEffect(() => {
    if (!open) {
      focusPanelOnOpen.current = false;
      return;
    }
    if (!focusPanelOnOpen.current) return;
    focusPanelOnOpen.current = false;
    closeRef.current?.focus({ preventScroll: true });
  }, [open]);
  useBoundedPanel(open, triggerRef, panelRef);
  const knownImportTerminalIds = useRef<Set<string> | null>(null);
  const previousClusterState = useRef<string | null>(null);
  const previousThumbnailState = useRef<string | null>(null);
  const activeLibraryIds = useRef<Set<string>>(new Set());
  const dismissedLibraryIds = useRef<Set<string>>(new Set());
  const photoSourcesOffline = photoSourceStatus.unavailable.length > 0;
  const visibleSourceWarnings = photoSourceStatus.unavailable.filter(
    (source) => !hiddenPaths.has(source.path),
  );
  const showSourceWarning = visibleSourceWarnings.length > 0;
  const libraryId = useSyncExternalStore(
    subscribeToVerifiedLibraryIdentity,
    getVerifiedWorkspaceLibraryId,
  );
  const managedSources = useApiResource(libraryId ?? "", fetchImportSources, {
    active: open && showSourceWarning && Boolean(libraryId),
  });
  const currentSources =
    !managedSources.loading &&
    !managedSources.error &&
    managedSources.data?.library_id === libraryId
      ? managedSources.data?.sources
      : undefined;
  const offlineSourceLinks = visibleSourceWarnings.map(({ folders }) => {
    if (folders.length !== 1) return undefined;
    // The warning's top-level path can be a mount point, not the managed folder.
    // Only use a unique exact match from the current library; never guess across aliases.
    const matches = currentSources?.filter(
      ({ id, folder_path }) => /^[a-f0-9]{32}$/.test(id) && folder_path === folders[0],
    );
    return matches?.length === 1
      ? navigationHash({ page: "people", manageFolders: true, importSourceId: matches[0].id })
      : undefined;
  });
  // Only a missing folder (drive itself is mounted) must not blame the drive.
  const onlyFoldersMissing =
    showSourceWarning &&
    visibleSourceWarnings.every(
      (source) =>
        source.reasons?.length &&
        source.reasons.every((reason) => /^Der Bilderordner ist nicht erreichbar\.?$/.test(reason)),
    );
  const photoSourcesRechecking = checkingPhotoSources || Boolean(photoSourceStatus.rechecking);

  const applyPhotoSourceStatus = useCallback((status: PhotoSourceAvailability) => {
    setPhotoSourceView((current) => ({
      status,
      hiddenPaths: new Set(
        status.unavailable
          .map((source) => source.path)
          .filter((path) => current.hiddenPaths.has(path)),
      ),
    }));
  }, []);

  const refreshPhotoSources = useCallback(
    async (signal: AbortSignal) => {
      const revision = ++sourceStatusRevision.current;
      try {
        const state = await fetchPhotoSourceAvailability(signal);
        if (!signal.aborted && revision === sourceStatusRevision.current) {
          updatePhotoSourceScopes(state);
          applyPhotoSourceStatus(state);
        }
      } catch {
        /* Keep the last known state during a connection interruption. */
      }
    },
    [applyPhotoSourceStatus],
  );

  useEffect(() => {
    if (!photoSourcesOffline) return;
    const request = new AbortController();
    const poll = async () => {
      await refreshPhotoSources(request.signal);
      if (!request.signal.aborted) timer = window.setTimeout(poll, 3000);
    };
    let timer = window.setTimeout(poll, 3000);
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [photoSourcesOffline, refreshPhotoSources]);

  useEffect(() => {
    let mounted = true;
    const sourceRequest = new AbortController();
    const unsubscribePhotoSources = subscribeToTopic<PhotoSourceAvailability>(
      "photo-sources",
      (state) => {
        sourceStatusRevision.current += 1;
        applyPhotoSourceStatus(state);
      },
    );
    void refreshPhotoSources(sourceRequest.signal);
    let receivedPathEvent = false;
    let receivedUpdateEvent = false;
    let lastPathState: ImagePathCleanupStatus | null = null;
    let discardedPathId: string | null = null;
    let pathTimer: number | undefined;
    const unsubscribeImports = subscribeToTopic<ImportQueueState>("imports", (next) => {
      queueRevision.current += 1;
      const terminalIds = new Set(
        next.jobs
          .filter(
            (job) => TERMINAL_IMPORT_STATUSES.has(job.status) && !importWaitsForFaceAnalysis(job),
          )
          .map((job) => job.id),
      );
      if (knownImportTerminalIds.current) {
        const newlyFinished = [...terminalIds].filter(
          (id) => !knownImportTerminalIds.current?.has(id),
        );
        if (newlyFinished.length > 0) setUnseenFinished((count) => count + newlyFinished.length);
      }
      knownImportTerminalIds.current = terminalIds;
      setQueue(next);
      setConnectionError(false);
    });
    const unsubscribeClustering = subscribeToTopic<AutoClusterTaskState>("autocluster", (next) => {
      const task: ClusterTask | null = next.task;
      const stateKey = task ? `${task.id}:${task.status}` : "none";
      // A scoped regroup paused by the user's own change is not a result; it is shown as waiting instead.
      const terminal =
        task &&
        ["completed", "failed", "cancelled"].includes(task.status) &&
        !supersededResumes(task);
      if (terminal) {
        const view = autoClusterTask(task);
        setSessionHistory((current) =>
          [view, ...current.filter((entry) => entry.id !== view.id)].slice(0, 8),
        );
        if (previousClusterState.current && previousClusterState.current !== stateKey) {
          setUnseenFinished((count) => count + 1);
        }
      }
      previousClusterState.current = stateKey;
      setClustering(task);
      setConnectionError(false);
    });
    const unsubscribeThumbnails = subscribeToTopic<ThumbnailWarmupState>(
      "thumbnail-warmup",
      (next) => {
        const task = next.task;
        if (task?.cache_complete || task?.status === "failed" || task?.status === "cancelled") {
          const view = thumbnailTask(task);
          setSessionHistory((current) =>
            [view, ...current.filter((entry) => entry.id !== view.id)].slice(0, 8),
          );
        }
        const stateKey = task ? `${task.status}:${task.cache_complete}` : "none";
        const justFinished = Boolean(
          previousThumbnailState.current &&
          previousThumbnailState.current !== stateKey &&
          (task?.cache_complete || task?.status === "failed" || task?.status === "cancelled"),
        );
        if (justFinished) {
          setUnseenFinished((count) => count + 1);
        }
        previousThumbnailState.current = stateKey;
        setThumbnails(task);
        setConnectionError(false);
      },
    );
    const unsubscribeStatus = subscribeToConnectionStatus((status) => {
      setConnectionError(status === "closed");
    });
    const unsubscribeLibrary = subscribeToTopic<{ activities: LibraryActivity[] }>(
      "background-activities",
      ({ activities }) => {
        const views = activities
          .filter((activity) =>
            ["photo-metadata", "import_source_scan", "embedding-refresh"].includes(activity.kind),
          )
          .map(libraryActivityTask);
        const active = views.filter((task) => task.controlState !== "terminal");
        const finished = views.filter(
          (task) => task.controlState === "terminal" && !dismissedLibraryIds.current.has(task.id),
        );
        const newlyFinished = finished.filter((task) =>
          activeLibraryIds.current.has(task.id),
        ).length;
        activeLibraryIds.current = new Set(active.map((task) => task.id));
        setLibraryTasks(active);
        setSessionHistory((current) =>
          [...finished, ...current.filter((entry) => entry.kind !== "library")]
            .sort((left, right) => (right.finishedAt ?? "").localeCompare(left.finishedAt ?? ""))
            .slice(0, 8),
        );
        if (newlyFinished) setUnseenFinished((count) => count + newlyFinished);
      },
    );
    const showPathCleanup = (state: ImagePathCleanupStatus) => {
      if (discardedPathId !== null && state.started_at === discardedPathId) return;
      const transition =
        lastPathState?.status !== state.status || lastPathState.started_at !== state.started_at;
      lastPathState = state;
      if (transition) {
        window.clearTimeout(pathTimer);
        pathTimer = undefined;
        setPathCleanup(state);
      } else {
        pathTimer ??= window.setTimeout(() => {
          pathTimer = undefined;
          setPathCleanup(lastPathState);
        }, 400);
      }
    };
    const unsubscribePaths = subscribeToTopic<ImagePathCleanupStatus>(
      "image-path-cleanup",
      (state) => {
        receivedPathEvent = true;
        showPathCleanup(state);
      },
    );
    const unsubscribeUpdates = subscribeToTopic<UpdateDownloadState>("update-download", (state) => {
      receivedUpdateEvent = true;
      setUpdateDownload(state);
    });
    const unsubscribeRestore = subscribeToTopic<{ reason?: string }>("clusters", (update) => {
      if (update.reason !== "database_import") return;
      sourceCheckRequest.current?.abort();
      sourceCheckRequest.current = null;
      setCheckingPhotoSources(false);
      void refreshPhotoSources(sourceRequest.signal);
      receivedPathEvent = true;
      discardedPathId = lastPathState?.started_at ?? discardedPathId;
      lastPathState = null;
      window.clearTimeout(pathTimer);
      pathTimer = undefined;
      setPathCleanup(null);
    });
    void fetchImagePathCleanup()
      .then((state) => {
        if (mounted && !receivedPathEvent) showPathCleanup(state);
      })
      .catch(() => {});
    void fetchUpdateDownloadState()
      .then((state) => {
        if (mounted && !receivedUpdateEvent) setUpdateDownload(state);
      })
      .catch(() => {});
    return () => {
      mounted = false;
      sourceRequest.abort();
      sourceCheckRequest.current?.abort();
      sourceCheckRequest.current = null;
      unsubscribePhotoSources();
      window.clearTimeout(pathTimer);
      unsubscribeImports();
      unsubscribeClustering();
      unsubscribeThumbnails();
      unsubscribeStatus();
      unsubscribeLibrary();
      unsubscribePaths();
      unsubscribeUpdates();
      unsubscribeRestore();
    };
  }, [applyPhotoSourceStatus, refreshPhotoSources]);

  const modelPackages = useModelPackageActivities(open);
  const localActivities = useMemo(
    () =>
      [
        pathCleanupTask(pathCleanup),
        updateDownloadTask(updateDownload),
        semanticModelTask(modelActivity),
        suggestionTask(suggestionActivity, queue?.jobs ?? []),
        assignmentReviewTask(assignmentReviewActivity),
        ...operationActivities,
        ...modelPackages,
      ].filter((task): task is BackgroundTaskView => task !== null),
    [
      pathCleanup,
      updateDownload,
      modelActivity,
      suggestionActivity,
      queue,
      assignmentReviewActivity,
      operationActivities,
      modelPackages,
    ],
  );
  const attentionNotes = localActivities.filter(
    (task) => task.controlState === "terminal" && task.tone === "attention",
  );
  const passiveNotes = localActivities.filter(
    (task) => task.controlState === "terminal" && task.tone !== "attention",
  );

  const importTasks = useMemo(() => queue?.jobs.map(importTask) ?? [], [queue]);
  const activeTasks = useMemo(() => {
    const tasks = importTasks.filter((task) => task.controlState !== "terminal");
    if (clustering && ["queued", "running", "paused", "cancelling"].includes(clustering.status)) {
      tasks.push(autoClusterTask(clustering));
    }
    if (
      thumbnails &&
      !thumbnails.cache_complete &&
      (thumbnails.status === "running" || thumbnails.status === "paused")
    ) {
      tasks.push(thumbnailTask(thumbnails));
    }
    return tasks.concat(
      libraryTasks,
      localActivities.filter((task) => task.controlState !== "terminal"),
    );
  }, [clustering, importTasks, thumbnails, libraryTasks, localActivities]);

  const history = useMemo(() => {
    if (!open) return [];
    const imported = importTasks.filter((task) => task.controlState === "terminal");
    const byId = new Map<string, BackgroundTaskView>();
    [...imported, ...sessionHistory].forEach((entry) => byId.set(entry.id, entry));
    return [...byId.values()]
      .sort((left, right) => (right.finishedAt ?? "").localeCompare(left.finishedAt ?? ""))
      .slice(0, 8);
  }, [open, importTasks, sessionHistory]);

  // Waiting for the automatic restart is shown, but does not count as running work (trigger, announcements).
  const restartingTask = useMemo(
    () => (clustering && supersededResumes(clustering) ? autoClusterTask(clustering) : null),
    [clustering],
  );
  const previousOrder =
    focusedRow.current && document.activeElement === focusedRow.current.element
      ? new Map(previousTaskOrder.current.map((id, index) => [id, index]))
      : undefined;
  const listedTasks = [...activeTasks, ...(restartingTask ? [restartingTask] : [])].sort(
    (left, right) => {
      const index = (task: BackgroundTaskView) => previousOrder?.get(task.id) ?? Infinity;
      return index(left) - index(right) || activityPriority(left) - activityPriority(right);
    },
  );
  useLayoutEffect(() => {
    previousTaskOrder.current = listedTasks.map(({ id }) => id);
  });

  // Automatic waits need no decision. Manual pauses, missing sources and errors stay visible.
  const queuedTasks = listedTasks.filter(
    (task) =>
      task.tone === "waiting" &&
      !task.error &&
      (task.controlState === "queued" || task.controlState === "restarting"),
  );
  const currentTasks = listedTasks.filter((task) => !queuedTasks.includes(task));
  const historyWarnings = history.filter(
    (task) => task.tone === "failed" || task.tone === "attention" || task.error || task.retryFolder,
  );
  const recentTasks = history.filter((task) => !historyWarnings.includes(task));
  const activeId = focusTask ?? (previousOrder ? focusedRow.current?.id : undefined);
  const revealQueue = queuedTasks.some((task) => task.id === activeId);
  const revealHistory = recentTasks.some((task) => task.id === activeId);
  useLayoutEffect(() => {
    if (revealQueue) setExpandedQueue(true);
    if (revealHistory) setExpandedHistory(true);
  }, [revealQueue, revealHistory]);
  const currentIndexes = open ? photoIndexes.filter((index) => !index.stale) : [];
  const runningIndexes = currentIndexes.filter((index) => index.state === "running").length;
  const waitingIndexes = currentIndexes.filter((index) => index.state === "waiting").length;
  const pausedIndexes = currentIndexes.filter((index) => index.state === "paused").length;
  const staleIndexStatus = open && photoIndexes.some(({ stale }) => stale);
  const indexTaskCount = runningIndexes + waitingIndexes + pausedIndexes;
  const showQueue = expandedQueue || revealQueue;
  const showHistory =
    revealHistory || (expandedHistory ?? (!listedTasks.length && !indexTaskCount));
  const displayedTaskCount = activeTasks.length + indexTaskCount;
  const totalEta =
    indexTaskCount || activeTasks.some((task) => task.kind === "library")
      ? null
      : calculateOverallEta(queue, clustering, thumbnails);
  const runningCount = listedTasks.filter((task) => task.tone === "active").length + runningIndexes;
  const waitingCount =
    listedTasks.filter((task) => task.controlState !== "paused" && task.tone !== "active").length +
    waitingIndexes;
  const pausedCount =
    listedTasks.filter((task) => task.controlState === "paused").length + pausedIndexes;
  const sharedConflicts = sharedLibraryReadError
    ? 0
    : (sharedLibrary?.conflict_count ?? sharedLibrary?.conflicts?.length ?? 0);
  const activityOverview = [
    showSourceWarning ? "Speicherort prüfen" : "",
    attentionNotes.length === 1
      ? "1 Bestätigung nötig"
      : attentionNotes.length > 1
        ? attentionNotes.length + " Bestätigungen nötig"
        : "",
    sharedConflicts > 0
      ? `${countWithLabel(sharedConflicts, "Fall", "Fälle")} beim Abgleich prüfen`
      : "",
    runningCount ? runningCount + (runningCount === 1 ? " läuft" : " laufen") : "",
    waitingCount ? waitingCount + (waitingCount === 1 ? " wartet" : " warten") : "",
    pausedCount ? pausedCount + " pausiert" : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const hasReadyImport = queue?.jobs.some((job) => job.review_ready === true);
  useEffect(() => {
    if (!open || !hasReadyImport) return;
    let active = true;
    const revision = queueRevision.current;
    void fetchImportQueue()
      .then((next) => {
        if (active && queueRevision.current === revision) setQueue(next);
      })
      .catch(() => {
        /* Keep the last event snapshot when the service is unreachable. */
      });
    return () => {
      active = false;
    };
  }, [open, hasReadyImport]);
  useEffect(() => {
    if (focusRequest) triggerRef.current?.focus();
  }, [focusRequest]);
  // Screen readers hear when background work starts or finishes, not every progress tick (#320).
  const busy = activeTasks.length > 0;
  const busyCount = useRef(activeTasks.length);
  busyCount.current = activeTasks.length;
  const previousBusy = useRef(busy);
  const [liveAnnouncement, setLiveAnnouncement] = useState("");
  useEffect(() => {
    if (previousBusy.current === busy) return undefined;
    previousBusy.current = busy;
    if (busy) {
      setLiveAnnouncement(`Hintergrundaufgaben laufen: ${busyCount.current}`);
      return undefined;
    }
    if (indexTaskCount || staleIndexStatus) {
      setLiveAnnouncement("");
      return undefined;
    }
    const timer = window.setTimeout(
      () => setLiveAnnouncement("Alle Hintergrundaufgaben abgeschlossen"),
      2000,
    );
    return () => window.clearTimeout(timer);
  }, [busy, indexTaskCount, staleIndexStatus]);
  const [busyTaskId, setBusyTaskId] = useState<string | null>(null);
  const retryInFlight = useRef(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [historyConfirmation, setHistoryConfirmation] = useState<BackgroundTaskView | "all" | null>(
    null,
  );
  const focusAfterHistoryDelete = useRef(false);
  useEffect(() => {
    if (historyConfirmation || !focusAfterHistoryDelete.current) return;
    // The dialog has released focus. Its opener may disappear on a later queue snapshot.
    focusAfterHistoryDelete.current = false;
    (closeRef.current ?? triggerRef.current)?.focus({ preventScroll: true });
  }, [historyConfirmation]);

  const checkPhotoSources = async () => {
    if (sourceCheckRequest.current) return;
    const request = new AbortController();
    sourceCheckRequest.current = request;
    setCheckingPhotoSources(true);
    setActionError(null);
    setActionNotice(null);
    try {
      await recheckPhotoSources(request.signal);
      await refreshPhotoSources(request.signal);
    } catch (error) {
      if (!request.signal.aborted)
        setActionError(
          error instanceof Error ? error.message : "Die Prüfung konnte nicht gestartet werden.",
        );
    } finally {
      if (sourceCheckRequest.current === request) {
        sourceCheckRequest.current = null;
        setCheckingPhotoSources(false);
      }
    }
  };

  const retryImport = async (task: BackgroundTaskView) => {
    if (!task.retryFolder || busyTaskId !== null || retryInFlight.current) return;
    retryInFlight.current = true;
    setBusyTaskId(task.id);
    setActionError(null);
    setActionNotice(null);
    try {
      if (task.retryScope === "issues") {
        await retryImportIssues(task.sourceId);
      } else {
        await processFolder(task.retryFolder);
      }
      setRetriedImports((current) => new Set(current).add(task.id));
      setActionNotice(
        task.retryScope === "issues"
          ? "Ausgelassene Pfade erneut zur Prüfung eingereiht."
          : "Ordner erneut zur Prüfung eingereiht.",
      );
    } catch (error) {
      setActionError(
        error instanceof Error
          ? error.message
          : "Der Ordner konnte nicht erneut eingereiht werden.",
      );
    } finally {
      retryInFlight.current = false;
      setBusyTaskId(null);
    }
  };

  const controlTask = async (task: BackgroundTaskView, action: "pause" | "resume" | "cancel") => {
    setBusyTaskId(task.id);
    setActionError(null);
    setActionNotice(null);
    try {
      if (task.kind === "import") {
        await (action === "pause"
          ? pauseImportJob(task.sourceId)
          : action === "resume"
            ? resumeImportJob(task.sourceId)
            : cancelImportJob(task.sourceId));
      } else if (task.kind === "groups") {
        await (action === "pause"
          ? pauseAutoClusterTask(task.sourceId)
          : action === "resume"
            ? resumeAutoClusterTask(task.sourceId)
            : cancelAutoClusterTask(task.sourceId));
      } else if (task.kind === "previews") {
        await (action === "pause"
          ? pauseThumbnailWarmup()
          : action === "resume"
            ? resumeThumbnailWarmup()
            : cancelThumbnailWarmup());
      }
    } catch (error) {
      setActionError(
        error instanceof Error ? error.message : "Die Aufgabe konnte nicht geändert werden.",
      );
    } finally {
      setBusyTaskId(null);
    }
  };

  const deleteHistoryTask = async (task: BackgroundTaskView) => {
    setBusyTaskId(task.id);
    setActionError(null);
    setActionNotice(null);
    try {
      if (task.kind === "import") {
        await deleteImportHistoryEntry(task.sourceId);
        setRetriedImports((current) => {
          const next = new Set(current);
          next.delete(task.id);
          return next;
        });
      } else if (task.kind === "groups") {
        if (clustering?.id === task.sourceId) {
          await deleteAutoClusterHistoryEntry(task.sourceId);
        }
        setSessionHistory((current) => current.filter((entry) => entry.id !== task.id));
      } else if (task.kind === "previews") {
        await deleteThumbnailWarmupHistory();
        setSessionHistory((current) => current.filter((entry) => entry.id !== task.id));
      } else {
        dismissedLibraryIds.current.add(task.id);
        setSessionHistory((current) => current.filter((entry) => entry.id !== task.id));
      }
    } finally {
      setBusyTaskId(null);
    }
  };

  const clearHistory = async () => {
    setBusyTaskId("history");
    setActionError(null);
    setActionNotice(null);
    try {
      await clearImportHistory();
      setRetriedImports(new Set());
      const requestedIds = new Set(sessionHistory.map(({ id }) => id));
      const cleanup: { id: string; request: Promise<unknown> }[] = [];
      if (clustering && ["completed", "failed", "cancelled"].includes(clustering.status)) {
        const id = autoClusterTask(clustering).id;
        if (requestedIds.has(id))
          cleanup.push({ id, request: deleteAutoClusterHistoryEntry(clustering.id) });
      }
      if (
        thumbnails &&
        (thumbnails.cache_complete || ["failed", "cancelled"].includes(thumbnails.status))
      ) {
        const id = thumbnailTask(thumbnails).id;
        if (requestedIds.has(id)) cleanup.push({ id, request: deleteThumbnailWarmupHistory() });
      }
      const results = await Promise.allSettled(cleanup.map(({ request }) => request));
      const failedIds = new Set(
        cleanup.filter((_, index) => results[index].status === "rejected").map(({ id }) => id),
      );
      sessionHistory
        .filter((task) => task.kind === "library")
        .forEach((task) => dismissedLibraryIds.current.add(task.id));
      setSessionHistory((current) =>
        current.filter(({ id }) => !requestedIds.has(id) || failedIds.has(id)),
      );
      if (failedIds.size)
        throw new Error("Einige Einträge konnten nicht gelöscht werden. Versuche es erneut.");
    } finally {
      setBusyTaskId(null);
    }
  };

  useEffect(() => {
    const handleShowTask = (event: Event) => {
      setFocusTask((event as CustomEvent<string>).detail);
      onOpenChange(true);
    };
    window.addEventListener(SHOW_ACTIVITY_EVENT, handleShowTask);
    return () => window.removeEventListener(SHOW_ACTIVITY_EVENT, handleShowTask);
  }, [onOpenChange]);

  useEffect(() => {
    if (!open || !focusTask) return;
    const frame = window.requestAnimationFrame(() => {
      const rows = panelRef.current?.querySelectorAll<HTMLElement>("[data-activity-task]");
      const task = Array.from(rows ?? []).find((row) => row.dataset.activityTask === focusTask);
      (task ?? closeRef.current)?.focus();
      setFocusTask(undefined);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [open, focusTask]);

  useLayoutEffect(() => {
    const previous = focusedRow.current;
    if (
      !open ||
      historyConfirmation ||
      !previous ||
      previous.element.isConnected ||
      document.activeElement !== document.body
    )
      return;
    const rows = panelRef.current?.querySelectorAll<HTMLElement>("[data-activity-task]");
    const task = Array.from(rows ?? []).find((row) => row.dataset.activityTask === previous.id);
    (task ?? closeRef.current)?.focus({ preventScroll: true });
  });

  useEffect(() => {
    if (open) setUnseenFinished(0);
    else {
      setExpandedQueue(false);
      setExpandedHistory(undefined);
      focusedRow.current = undefined;
    }
  }, [history.length, open]);

  useEffect(() => {
    if (!open) return undefined;
    const closeOnOutsideClick = (event: PointerEvent) => {
      if (historyConfirmation) return;
      if (!rootRef.current?.contains(event.target as Node | null)) onOpenChange(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || historyConfirmation || event.defaultPrevented) return;
      onOpenChange(false);
      if (rootRef.current?.contains(document.activeElement)) triggerRef.current?.focus();
    };
    document.addEventListener("pointerdown", closeOnOutsideClick);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsideClick);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [historyConfirmation, onOpenChange, open]);

  const sharedFolders = sharedLibraryFolders(sharedLibrary);
  const sharedCount = sharedFolders.length;
  const sharedStatus = sharedLibraryReadError
    ? "Letzter bekannter Stand"
    : sharedCount === 1
      ? SHARED_ACTIVITY_STATUS[sharedFolders[0].status]
      : `${sharedCount} gemeinsame Ordner`;
  const compactLabel = showSourceWarning
    ? onlyFoldersMissing
      ? "Ordner nicht erreichbar"
      : "Speicher nicht erreichbar"
    : displayedTaskCount > 0
      ? `${displayedTaskCount} ${displayedTaskCount === 1 ? "Aufgabe" : "Aufgaben"}`
      : "Aktivitäten";
  const compactEta =
    displayedTaskCount > 0
      ? !runningCount && !waitingCount
        ? "Pausiert"
        : (formatFriendlyDuration(totalEta) ?? "Im Hintergrund")
      : sharedCount
        ? sharedStatus
        : "Bereit";

  const openTaskDetails = (event: React.MouseEvent<HTMLAnchorElement>) => {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      event.altKey
    )
      return;
    if (event.currentTarget.getAttribute("href") === window.location.hash) {
      event.preventDefault();
      triggerRef.current?.focus();
    }
    onOpenChange(false);
  };

  const renderCurrentTask = (task: BackgroundTaskView) => (
    <ActivityTaskRow
      key={task.id}
      task={task}
      busy={busyTaskId === task.id}
      onPause={task.kind === "library" ? undefined : () => void controlTask(task, "pause")}
      onResume={task.kind === "library" ? undefined : () => void controlTask(task, "resume")}
      onCancel={task.kind === "library" ? undefined : () => void controlTask(task, "cancel")}
      onOpenDetails={openTaskDetails}
    />
  );
  const renderHistoryTask = (task: BackgroundTaskView) => (
    <ActivityTaskRow
      key={task.id}
      task={task}
      history
      busy={busyTaskId === task.id}
      onRetry={
        task.retryFolder &&
        !retriedImports.has(task.id) &&
        !queue?.jobs.some(
          (job) =>
            job.folder_path === task.retryFolder && !TERMINAL_IMPORT_STATUSES.has(job.status),
        )
          ? () => void retryImport(task)
          : undefined
      }
      onDelete={() => setHistoryConfirmation(task)}
      onOpenDetails={openTaskDetails}
    />
  );

  return (
    <div ref={rootRef} className={`activity-center${open ? " activity-center--open" : ""}`}>
      <button
        ref={triggerRef}
        data-help-anchor="activities"
        type="button"
        className={`activity-center__trigger${runningCount > 0 ? " activity-center__trigger--busy" : ""}${showSourceWarning ? " activity-center__trigger--source-offline" : ""}`}
        aria-expanded={open}
        aria-controls="activity-center-popover"
        aria-keyshortcuts="Alt+A"
        aria-description={unseenFinished ? `${unseenFinished} neu abgeschlossen` : undefined}
        aria-label={
          displayedTaskCount || showSourceWarning ? `Aktivitäten (${compactLabel})` : "Aktivitäten"
        }
        onClick={() => {
          if (!open) focusPanelOnOpen.current = true;
          onOpenChange(!open);
        }}
        title={
          unseenFinished > 0
            ? `Aktivitäten öffnen (Alt+A) · ${unseenFinished} neu abgeschlossen`
            : compactLabel === "Aktivitäten"
              ? "Aktivitäten öffnen (Alt+A)"
              : `Aktivitäten öffnen (Alt+A) · ${compactLabel}`
        }
      >
        <span className="activity-center__trigger-icon" aria-hidden="true">
          {showSourceWarning ? "!" : <Icon name="activity" />}
        </span>
        <span className="activity-center__indicator" aria-hidden="true" />
        <span className="activity-center__trigger-copy">
          <strong className="activity-center__status-label">{compactLabel}</strong>
          <strong className="activity-center__compact-label" aria-hidden="true">
            Aktivitäten
          </strong>
          <small>{showSourceWarning ? "Wiederverbindung wird geprüft" : compactEta}</small>
        </span>
        {unseenFinished > 0 && (
          <b aria-label={`${unseenFinished} neue Abschlüsse`}>{unseenFinished}</b>
        )}
      </button>

      <span className="activity-center__live" role="status" aria-live="polite" aria-atomic="true">
        {liveAnnouncement}
      </span>

      {open && (
        <section
          ref={panelRef}
          id="activity-center-popover"
          className="activity-center__popover"
          aria-label="Aktivitäten"
          onFocusCapture={(event) => {
            const element = event.target as HTMLElement;
            const id = element.closest<HTMLElement>("[data-activity-task]")?.dataset.activityTask;
            focusedRow.current = id ? { id, element } : undefined;
          }}
        >
          <header className="activity-center__header">
            <div>
              <h2>
                <Icon name="activity" />
                Aktivitäten
              </h2>
              <p className="activity-center__summary">
                {activityOverview ||
                  (!connectionError
                    ? queue
                      ? "Keine laufenden Aufgaben"
                      : "Warte auf den Aufgabenstatus."
                    : "")}
              </p>
            </div>
            {activeTasks.length > 1 && totalEta !== null && (
              <span className="activity-center__eta">
                Noch ca. {formatFriendlyDuration(totalEta)}
              </span>
            )}
            <button
              ref={closeRef}
              type="button"
              className="activity-center__close"
              aria-label="Aktivitäten schließen"
              onClick={() => {
                onOpenChange(false);
                triggerRef.current?.focus();
              }}
            >
              <Icon name="close" />
            </button>
          </header>

          {connectionError && (
            <p className="activity-center__connection" role="status">
              Der Aufgabenstatus wird gerade neu verbunden.
            </p>
          )}
          {actionError && (
            <p className="activity-center__connection" role="alert">
              {actionError}
            </p>
          )}
          {actionNotice && (
            <p className="activity-center__connection" role="status">
              {actionNotice}
            </p>
          )}

          {currentTasks.length > 0 && (
            <div className="activity-center__tasks activity-center__current">
              {currentTasks.map(renderCurrentTask)}
            </div>
          )}
          {queuedTasks.length > 0 && (
            <>
              <ActivityDisclosure
                label="Warteschlange"
                count={queuedTasks.length}
                expanded={showQueue}
                controls="activity-queue"
                onToggle={() => setExpandedQueue(!showQueue)}
              />
              <div id="activity-queue" className="activity-center__tasks" hidden={!showQueue}>
                {showQueue && queuedTasks.map(renderCurrentTask)}
              </div>
            </>
          )}
          {historyWarnings.length > 0 && (
            <div className="activity-center__history">{historyWarnings.map(renderHistoryTask)}</div>
          )}

          {showSourceWarning && (
            <section
              className="activity-center__section activity-center__sources"
              aria-labelledby="activity-photo-sources"
            >
              <header className="activity-center__source-heading">
                <h3 id="activity-photo-sources">
                  {onlyFoldersMissing
                    ? "Bilderordner nicht erreichbar"
                    : "Foto-Speicherorte nicht erreichbar"}
                </h3>
                <button
                  type="button"
                  className="activity-center__close activity-center__hide-warning"
                  aria-label="Warnung ausblenden"
                  title="Warnung ausblenden"
                  onClick={() => {
                    closeRef.current?.focus();
                    setPhotoSourceView((current) => ({
                      ...current,
                      hiddenPaths: new Set([
                        ...current.hiddenPaths,
                        ...visibleSourceWarnings.map((source) => source.path),
                      ]),
                    }));
                  }}
                >
                  <Icon name="close" />
                </button>
              </header>
              <ul>
                {visibleSourceWarnings.map((source, index) => (
                  <li key={source.path}>
                    <strong>{source.path}</strong>
                    {source.folders.length > 1 && (
                      <small>
                        {countWithLabel(source.folders.length, "Bilderordner", "Bilderordner")}
                      </small>
                    )}
                    {source.folders.length === 1 && source.folders[0] !== source.path && (
                      <p>{source.folders[0]}</p>
                    )}
                    {source.reasons?.map((reason) => (
                      <p key={reason}>{reason}</p>
                    ))}
                    {offlineSourceLinks[index] && (
                      <a
                        href={offlineSourceLinks[index]}
                        onClick={openTaskDetails}
                        aria-label={`Bilderordner ansehen: ${source.folders[0]}`}
                      >
                        Bilderordner ansehen
                      </a>
                    )}
                  </li>
                ))}
              </ul>
              <div className="activity-task__actions">
                <button
                  type="button"
                  className="primary-button"
                  aria-label={photoSourcesRechecking ? "Wird geprüft …" : "Jetzt erneut prüfen"}
                  disabled={photoSourcesRechecking}
                  onClick={() => void checkPhotoSources()}
                >
                  {photoSourcesRechecking ? "Wird geprüft …" : "Erneut prüfen"}
                </button>
                {offlineSourceLinks.some((link) => !link) && (
                  <a href="#/bilder/ordner" onClick={openTaskDetails}>
                    Ordner verwalten
                  </a>
                )}
              </div>
            </section>
          )}
          {attentionNotes.length > 0 && (
            <section className="activity-center__section" aria-label="Handlung nötig">
              <h3 className="activity-center__section-title">Handlung nötig</h3>
              {attentionNotes.map((task) => (
                <ActivityTaskRow key={task.id} task={task} onOpenDetails={openTaskDetails} />
              ))}
            </section>
          )}

          <PhotoIndexActivity indexes={photoIndexes} />

          {passiveNotes.length > 0 && (
            <section className="activity-center__section" aria-label="Wartung und Updates">
              <div className="activity-center__section-title">Wartung und Updates</div>
              <div className="activity-center__tasks">
                {passiveNotes.map((task) => (
                  <ActivityTaskRow key={task.id} task={task} onOpenDetails={openTaskDetails} />
                ))}
              </div>
            </section>
          )}

          {sharedCount > 0 && (
            <div
              className="activity-center__section activity-center__section--shared"
              aria-label="Gemeinsame Ordner"
            >
              <div className="activity-center__section-title">Gemeinsame Ordner</div>
              {sharedLibraryReadError && (
                <p role="status">Der aktuelle Stand konnte nicht geladen werden.</p>
              )}
              {sharedFolders.map((folder) => {
                const folderId = folder.folder_id;
                const folderNameLabel = folderName(folder.source_path ?? "");
                const canOpenFolder =
                  !sharedLibraryReadError &&
                  Boolean(folder.source_path) &&
                  isSharedFolderRouteId(folderId) &&
                  folder.conflicts?.some(({ folder_id }) => folder_id === folderId);
                const conflicts = folder.conflict_count ?? folder.conflicts?.length ?? 0;
                return (
                  <div className="activity-shared-library" key={folderId ?? "legacy"}>
                    <strong>{folderNameLabel}</strong>
                    {sharedCount > 1 && <small>{folder.source_path}</small>}
                    {!sharedLibraryReadError && folder.assist_paused && !folder.paused && (
                      <small>Eigene Rechenhilfe pausiert</small>
                    )}
                    <span>
                      {sharedLibraryReadError
                        ? "Letzter bekannter Stand"
                        : SHARED_ACTIVITY_STATUS[folder.status]}
                    </span>
                    {Boolean(folder.peer_names?.length) && (
                      <small>Bekannte Geräte: {folder.peer_names?.join(", ")}</small>
                    )}
                    {!sharedLibraryReadError && folder.resolution_pending && (
                      <small>Entscheidung zur Prüfung vorgemerkt</small>
                    )}
                    {canOpenFolder && (
                      <a
                        href={navigationHash({
                          page: "review",
                          reviewView: "shared",
                          sharedFolderId: folderId,
                        })}
                        aria-label={`Fälle für „${folderNameLabel}“ prüfen`}
                        onClick={openTaskDetails}
                      >
                        {countWithLabel(conflicts, "Fall prüfen", "Fälle prüfen")}
                      </a>
                    )}
                    {!canOpenFolder && !sharedLibraryReadError && conflicts > 0 && (
                      <small>{conflicts} zu prüfen</small>
                    )}
                  </div>
                );
              })}
              <a href="#/gesichter-pruefen/abgleich" onClick={openTaskDetails}>
                {sharedConflicts > 0
                  ? `${sharedConflicts} beim Abgleich prüfen`
                  : "Abgleich ansehen"}
              </a>
            </div>
          )}

          {history.length > 0 && (
            <div className="activity-center__section--history">
              <div className="activity-center__history-heading">
                {recentTasks.length > 0 ? (
                  <ActivityDisclosure
                    label="Zuletzt beendet"
                    count={recentTasks.length}
                    expanded={showHistory}
                    controls="activity-history"
                    onToggle={() => setExpandedHistory(!showHistory)}
                  />
                ) : (
                  <span>Historie</span>
                )}
                {(showHistory || !recentTasks.length) && (
                  <div className="activity-center__section-title">
                    <button
                      type="button"
                      className="task-icon-button task-icon-button--danger"
                      disabled={busyTaskId !== null}
                      onClick={() => setHistoryConfirmation("all")}
                      aria-label="Gesamte Aktivitäten-Historie löschen"
                      title="Gesamte Historie löschen"
                    >
                      <TaskActionIcon name="delete" />
                    </button>
                  </div>
                )}
              </div>
              <div id="activity-history" className="activity-center__history" hidden={!showHistory}>
                {showHistory && recentTasks.map(renderHistoryTask)}
              </div>
            </div>
          )}
          {hiddenPaths.size > 0 && (
            <div className="activity-center__section activity-task__actions">
              <button
                type="button"
                onClick={() => {
                  closeRef.current?.focus();
                  setPhotoSourceView((current) => ({ ...current, hiddenPaths: new Set() }));
                }}
              >
                Speicherwarnungen wieder anzeigen
              </button>
            </div>
          )}
          {diagnostics && <footer className="activity-center__diagnostics">{diagnostics}</footer>}
        </section>
      )}
      {open && historyConfirmation && (
        <ConfirmActionDialog
          title={
            historyConfirmation === "all"
              ? "Aktivitäten-Historie löschen?"
              : "Eintrag aus der Historie löschen?"
          }
          confirmLabel={historyConfirmation === "all" ? "Historie löschen" : "Eintrag löschen"}
          onClose={() => setHistoryConfirmation(null)}
          onConfirm={async () => {
            if (historyConfirmation === "all") await clearHistory();
            else await deleteHistoryTask(historyConfirmation);
            focusAfterHistoryDelete.current = true;
          }}
          returnFocusRef={closeRef}
          errorMessage={
            historyConfirmation === "all"
              ? "Die Historie konnte nicht gelöscht werden."
              : "Der Eintrag konnte nicht gelöscht werden."
          }
        >
          {historyConfirmation === "all" ? (
            "Alle abgeschlossenen Aufgaben werden dauerhaft aus der Historie gelöscht."
          ) : (
            <>„{historyConfirmation.title}“ wird dauerhaft aus der Historie gelöscht.</>
          )}
        </ConfirmActionDialog>
      )}
    </div>
  );
};

export default BackgroundTasksStatus;
