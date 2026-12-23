import type { FC, MouseEvent } from "react";
import type { ImportIssueKind } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import { navigationHash } from "../../utils/navigation";
import { pathBasename } from "../../utils/pathDisplay";
import LoadingStatus from "../shared/LoadingStatus";
import { showActivity } from "./activityNavigation";
import type { BackgroundTaskView } from "./activityTaskView";
import { ActivityProgress } from "./ActivityProgress";
import TaskActionIcon from "./TaskActionIcon";

const issueLabels: Record<ImportIssueKind, string> = {
  directory_unavailable: "Ordner nicht erreichbar",
  image_unavailable: "Datei nicht erreichbar",
  image_unreadable: "Datei kann nicht als Bild gelesen werden",
  analysis_interrupted: "Analyse wurde wiederholt abgebrochen",
  image_changed: "Datei wurde geändert",
  image_failed: "Datei konnte nicht verarbeitet werden",
};

export function formatFriendlyDuration(seconds: number | null): string | null {
  if (seconds == null || !Number.isFinite(seconds)) return null;
  const rounded = Math.max(0, Math.round(seconds));
  if (rounded < 45) return "weniger als 1 Min.";
  if (rounded < 3600) return `${Math.max(1, Math.ceil(rounded / 60))} Min.`;
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.ceil((rounded % 3600) / 300) * 5;
  if (minutes >= 60) return `${hours + 1} Std.`;
  return minutes > 0 ? `${hours} Std. ${minutes} Min.` : `${hours} Std.`;
}

function finishedLabel(timestamp: string | null): string {
  if (!timestamp) return "Kürzlich";
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return "Kürzlich";
  const today = new Date();
  const sameDay = date.toDateString() === today.toDateString();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const time = date.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  if (sameDay) return `Heute, ${time}`;
  if (date.toDateString() === yesterday.toDateString()) return `Gestern, ${time}`;
  return date.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" });
}

const ActivityTaskRow: FC<{
  task: BackgroundTaskView;
  history?: boolean;
  busy?: boolean;
  onPause?: () => void;
  onResume?: () => void;
  onCancel?: () => void;
  onRetry?: () => void;
  onDelete?: () => void;
  onOpenDetails?: (event: MouseEvent<HTMLAnchorElement>) => void;
}> = ({
  task,
  history = false,
  busy = false,
  onPause,
  onResume,
  onCancel,
  onRetry,
  onDelete,
  onOpenDetails,
}) => {
  const duration = formatFriendlyDuration(history ? task.elapsedSeconds : task.etaSeconds);
  const { blockingImportActivityId } = task;
  const pause =
    !history && ["queued", "waiting_for_source", "running"].includes(task.controlState)
      ? onPause
      : undefined;
  const cancel =
    !history &&
    !task.waitingForFaceAnalysis &&
    task.controlState !== "cancelling" &&
    task.controlState !== "restarting"
      ? onCancel
      : undefined;
  const resumeLabel = task.waitingForFaceAnalysis
    ? "Gesichter analysieren"
    : task.controlState === "waiting_for_source"
      ? "Jetzt erneut versuchen"
      : "Fortsetzen";
  const pendingFaceAnalysis = task.importResults?.pendingFaceAnalysis ?? 0;
  const canReviewProcessedFaces =
    task.kind === "import" &&
    task.controlState === "running" &&
    Boolean(task.importResults && !task.importResults.ready && task.importResults.photos > 0);
  // Background upkeep is stopped, not "cancelled": only imports are the user's own work to abort.
  const systemTask = task.kind === "groups" || task.kind === "previews";
  return (
    <article
      className={`activity-task activity-task--${task.tone}`}
      tabIndex={-1}
      data-activity-task={task.id}
    >
      <div className="activity-task__topline">
        <strong>{task.title}</strong>
        {task.status !== "In Arbeit" && <span>{task.status}</span>}
      </div>
      {task.summary &&
        (task.animateUnknownProgress &&
        task.controlState === "running" &&
        task.progress === null ? (
          <LoadingStatus>{task.summary}</LoadingStatus>
        ) : (
          <p>{task.summary}</p>
        ))}
      {task.progressDetail && <p>{task.progressDetail}</p>}
      {!history &&
        task.progress != null &&
        (task.controlState !== "queued" || task.progress > 0) && (
          <ActivityProgress value={task.progress} label={task.title} />
        )}
      {task.unsupportedFormatSummary && (
        <p data-import-format-summary>{task.unsupportedFormatSummary}</p>
      )}
      {task.earlierResult && <p>{task.earlierResult}</p>}
      {task.error && <p className="import-job__error">{task.error}</p>}
      {!!task.issues?.length && (
        <details className="activity-task__issues">
          <summary>Betroffene Pfade ansehen</summary>
          <ul>
            {task.issues.map((issue, index) => (
              <li key={`${issue.kind}:${issue.path}:${index}`}>
                <strong>{pathBasename(issue.path)}</strong>
                <span>{issueLabels[issue.kind]}</span>
                <small>{issue.path}</small>
              </li>
            ))}
          </ul>
          {(task.issueCount ?? 0) > task.issues.length && (
            <p>
              {task.issues.length} von {task.issueCount} betroffenen Pfaden werden angezeigt.
            </p>
          )}
        </details>
      )}
      <div className="activity-task__actions">
        {(history || (duration && task.controlState === "running")) && (
          <div className="activity-task__meta">
            <span>{history ? finishedLabel(task.finishedAt) : `Noch ca. ${duration}`}</span>
            {history && duration && <span>Dauer: {duration}</span>}
          </div>
        )}
        {task.details && (
          <a href={task.details.href} onClick={onOpenDetails}>
            {task.details.label}
          </a>
        )}
        {blockingImportActivityId && (
          <button type="button" onClick={() => showActivity(blockingImportActivityId)}>
            Import ansehen
          </button>
        )}
        {history && onRetry && (
          <button type="button" disabled={busy} onClick={onRetry}>
            {task.retryScope === "issues"
              ? "Ausgelassene Pfade erneut prüfen"
              : "Ordner erneut prüfen"}
          </button>
        )}
        {!history &&
          (task.controlState === "paused" || task.controlState === "waiting_for_source") &&
          onResume && (
            <button
              type="button"
              className="activity-task__action activity-task__action--resume"
              disabled={busy}
              onClick={onResume}
              aria-label={`${task.title} ${resumeLabel.toLocaleLowerCase("de-DE")}`}
            >
              <TaskActionIcon name="resume" />
              {resumeLabel}
            </button>
          )}
        {(pause || cancel) && (
          <div className="activity-task__controls">
            {pause && (
              <button
                type="button"
                className="activity-task__action"
                disabled={busy}
                onClick={pause}
                aria-label={`${task.title} pausieren`}
              >
                <TaskActionIcon name="pause" />
                Pausieren
              </button>
            )}
            {cancel && (
              <button
                type="button"
                className={`activity-task__action${systemTask ? "" : " activity-task__action--stop"}`}
                disabled={busy}
                onClick={cancel}
                aria-label={`${task.title} ${systemTask ? "anhalten" : "abbrechen"}`}
                title={systemTask ? "Hält diese Aufgabe der Hintergrundpflege an" : undefined}
              >
                <TaskActionIcon name="cancel" />
                {systemTask ? "Anhalten" : "Abbrechen"}
              </button>
            )}
          </div>
        )}
        {history && onDelete && (
          <button
            type="button"
            className="task-icon-button task-icon-button--danger"
            disabled={busy}
            onClick={onDelete}
            aria-label={`${task.title} aus der Historie löschen`}
            title="Aus Historie löschen"
          >
            <TaskActionIcon name="delete" />
          </button>
        )}
      </div>
      {canReviewProcessedFaces && !pendingFaceAnalysis ? (
        <div className="activity-task__quick-results">
          <a
            href={navigationHash({ page: "people", importJobId: task.sourceId })}
            onClick={onOpenDetails}
          >
            Fotos ansehen
          </a>
          <a
            href={navigationHash({
              page: "review",
              reviewView: "open",
              importJobId: task.sourceId,
            })}
            onClick={onOpenDetails}
          >
            Verarbeitete Gesichter prüfen
          </a>
        </div>
      ) : (
        task.importResults &&
        (task.importResults.photos > 0 || task.importResults.ready || pendingFaceAnalysis > 0) && (
          <div className="activity-task__results">
            {task.importResults.photos > 0 && (
              <div>
                <span>
                  {countWithLabel(task.importResults.photos, "Foto verfügbar", "Fotos verfügbar")}
                </span>
                <a
                  href={navigationHash({ page: "people", importJobId: task.sourceId })}
                  onClick={onOpenDetails}
                >
                  Fotos ansehen
                </a>
              </div>
            )}
            {pendingFaceAnalysis > 0 && (
              <div>
                <span>
                  Gesichtsanalyse ausstehend: {countWithLabel(pendingFaceAnalysis, "Foto", "Fotos")}
                </span>
              </div>
            )}
            {(canReviewProcessedFaces ||
              !pendingFaceAnalysis ||
              (task.importResults.ready && task.importResults.faces > 0)) && (
              <div>
                <span>
                  {!task.importResults.ready
                    ? task.controlState === "running"
                      ? "Gesichter werden verarbeitet"
                      : "Gesichtsanalyse ausstehend"
                    : task.importResults.faces > 0
                      ? countWithLabel(
                          task.importResults.faces,
                          "Gesicht zu prüfen",
                          "Gesichter zu prüfen",
                        )
                      : "Keine Prüfung nötig"}
                </span>
                {(canReviewProcessedFaces ||
                  (task.importResults.ready && task.importResults.faces > 0)) && (
                  <a
                    href={navigationHash({
                      page: "review",
                      reviewView: "open",
                      importJobId: task.sourceId,
                    })}
                    onClick={onOpenDetails}
                  >
                    {canReviewProcessedFaces
                      ? "Verarbeitete Gesichter prüfen"
                      : "Neue Gesichter prüfen"}
                  </a>
                )}
              </div>
            )}
          </div>
        )
      )}
    </article>
  );
};

export default ActivityTaskRow;
