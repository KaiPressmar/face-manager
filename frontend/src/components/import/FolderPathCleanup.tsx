import { useEffect, useRef, useState } from "react";
import {
  fetchImagePathCleanup,
  type ImagePathCleanupScope,
  type ImagePathCleanupStatus,
} from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import {
  requestFolderImagePathCleanup,
  type ReviewedImagePathCleanupStatus,
} from "../../utils/libraryMaintenance";
import { IMAGE_PATH_CLEANUP_ACTIVITY_ID, showActivity } from "./activityNavigation";
import ImagePathCleanupPreviewDialog from "../settings/ImagePathCleanupPreviewDialog";

function isWorking(snapshot?: ImagePathCleanupStatus) {
  return snapshot?.status === "queued" || snapshot?.status === "running";
}

export default function FolderPathCleanup({
  sourceId,
  libraryId,
  folder,
  relativePath = "",
  disabled,
  followLatest,
}: {
  sourceId: string;
  libraryId: string;
  folder: string;
  relativePath?: string;
  disabled?: boolean;
  followLatest?: boolean;
}) {
  const [snapshot, setSnapshot] = useState<ReviewedImagePathCleanupStatus>();
  const [submitting, setSubmitting] = useState<"preparing" | "applying">();
  const [previewOpen, setPreviewOpen] = useState(false);
  const [error, setError] = useState("");
  const [statusError, setStatusError] = useState("");
  const request = useRef<AbortController>();
  const running = isWorking(snapshot);
  const startedAt = snapshot?.started_at;

  useEffect(() => () => request.current?.abort(), []);

  useEffect(() => {
    if (submitting || (!running && !followLatest)) return;
    const controller = new AbortController();
    let timer: number;
    const refresh = async () => {
      try {
        const next = await fetchImagePathCleanup(controller.signal);
        if (controller.signal.aborted) return;
        setStatusError("");
        if (
          next.scope?.source_id === sourceId &&
          next.scope.library_id === libraryId &&
          (!running || next.started_at === startedAt)
        ) {
          setSnapshot(next);
          if (isWorking(next)) timer = window.setTimeout(refresh, 1000);
        } else if (running) {
          setSnapshot(undefined);
          setError("Diese Prüfung ist nicht mehr aktuell. Prüfe den Ordner erneut.");
        }
      } catch {
        if (!controller.signal.aborted) {
          setStatusError(
            "Der Stand der Prüfung konnte nicht geladen werden. Face Manager versucht es erneut.",
          );
          timer = window.setTimeout(refresh, 3000);
        }
      }
    };
    timer = window.setTimeout(refresh, running ? 1000 : 0);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [followLatest, libraryId, running, sourceId, startedAt, submitting]);

  const start = async (scope: ImagePathCleanupScope, token?: string) => {
    if (request.current || running) return;
    const controller = new AbortController();
    request.current = controller;
    setSubmitting(token ? "applying" : "preparing");
    setError("");
    setStatusError("");
    if (!token) {
      setSnapshot(undefined);
      setPreviewOpen(true);
    }
    try {
      const next = await requestFolderImagePathCleanup(scope, controller.signal, token);
      if (controller.signal.aborted) return;
      if (next.scope?.source_id !== sourceId || next.scope.library_id !== libraryId) {
        setError("Die Bibliothek hat sich geändert. Prüfe den Ordner erneut.");
        return;
      }
      setSnapshot(next);
      if (token) setPreviewOpen(false);
    } catch (requestError) {
      if (!controller.signal.aborted) {
        setError(
          requestError instanceof Error
            ? requestError.message
            : "Die Speicherortprüfung konnte nicht gestartet werden.",
        );
      }
    } finally {
      request.current = undefined;
      if (!controller.signal.aborted) setSubmitting(undefined);
    }
  };

  const currentPath = snapshot?.scope?.relative_path ?? relativePath;
  const folderLabel = currentPath ? `${folder} / ${currentPath}` : folder;
  const review = snapshot?.reason === "manual_review" ? snapshot.review : null;
  const detail =
    error ||
    (snapshot?.status === "failed"
      ? snapshot.error || "Die Speicherortprüfung ist fehlgeschlagen."
      : "") ||
    statusError;
  const result =
    snapshot?.status === "completed"
      ? snapshot.reason === "manual"
        ? `${countWithLabel(snapshot.removed_paths, "fehlender Speicherort", "fehlende Speicherorte")} und ${countWithLabel(
            snapshot.removed_images,
            "Foto",
            "Fotos",
          )} aus der Bibliothek entfernt.`
        : review?.paths
          ? "Die Vorschau zur Bereinigung ist bereit."
          : "Keine sicher entfernbaren Einträge gefunden."
      : "";
  const progress =
    submitting === "applying"
      ? "Die Bereinigung wird eingereiht …"
      : snapshot?.status === "queued"
        ? "Die Prüfung wartet auf andere Hintergrundaufgaben."
        : running && snapshot.scanned_paths > 0
          ? `${countWithLabel(snapshot.scanned_paths, "Speicherort", "Speicherorte")} geprüft…`
          : "Die Auswirkungen werden geprüft …";
  const unavailable = disabled || Boolean(submitting) || running;

  const openActivities = () => {
    setPreviewOpen(false);
    showActivity(IMAGE_PATH_CLEANUP_ACTIVITY_ID);
  };

  return (
    <div className="managed-sources__actions">
      <button
        type="button"
        className="secondary-button"
        aria-disabled={unavailable}
        onClick={() => {
          if (!unavailable)
            void start({ source_id: sourceId, library_id: libraryId, relative_path: relativePath });
        }}
      >
        {relativePath
          ? "Speicherorte im Unterordner prüfen …"
          : "Speicherorte in diesem Ordner prüfen …"}
      </button>
      {!previewOpen && review?.paths > 0 && !detail && (
        <button type="button" className="secondary-button" onClick={() => setPreviewOpen(true)}>
          Vorschau ansehen
        </button>
      )}
      {!previewOpen && detail && <p role="alert">{detail}</p>}
      {!previewOpen && running && (
        <>
          <p role="status">{progress}</p>
          <button type="button" className="secondary-button" onClick={openActivities}>
            In Aktivitäten ansehen
          </button>
        </>
      )}
      {!previewOpen && result && (
        <p role="status">
          {!relativePath && currentPath && `„${currentPath}“: `}
          {result}
        </p>
      )}
      {previewOpen && (
        <ImagePathCleanupPreviewDialog
          busy={Boolean(submitting) || running}
          canClose={submitting !== "applying"}
          error={detail}
          progress={progress}
          animateProgress={Boolean(submitting) || snapshot?.status === "running"}
          onOpenActivities={running && !submitting ? openActivities : undefined}
          folder={folderLabel}
          review={review}
          onClose={() => setPreviewOpen(false)}
          onConfirm={(token) => snapshot?.scope && void start(snapshot.scope, token)}
        />
      )}
    </div>
  );
}
