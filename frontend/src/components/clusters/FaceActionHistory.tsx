import { Icon } from "../shared/Icon";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  faceCropUrl,
  replayFaceAction,
  type FaceActionHistory as History,
  type FaceHistoryAction,
} from "../../utils/api";
import { fetchFaceActionHistoryEntries } from "../../utils/faceHistoryApi";
import {
  canShowMoreHistory,
  describeFaceHistoryAction,
  describeHistorySource,
  HISTORY_PAGE_SIZE,
  HISTORY_THUMBNAILS,
  nextHistoryLimit,
  type FaceHistoryLabelEntry,
} from "../../utils/faceHistoryLabel";
import { useModalFocus } from "../../hooks/useModalFocus";
import { subscribeToTopic } from "../../utils/events";
import { personLabel, usePersonStore } from "../../utils/personNames";
import "./face-action-history.css";

const dateLabel = new Intl.DateTimeFormat("de-DE", { dateStyle: "short", timeStyle: "short" });

export function describeFaceAction(action: FaceHistoryAction): string {
  return describeFaceHistoryAction(action, personLabel);
}

/** Success notices go stale quickly; they should not outlive the moment they describe. */
const FEEDBACK_LIFETIME_MS = 60_000;

export default function FaceActionHistory({
  active,
  busy,
  compact = false,
  revision,
  scope,
  recentActionId,
  recentActionDescription,
  onRecentUndo,
  onBusy,
  onChanged,
}: {
  active: boolean;
  /** A change of scope (for example the review view) dismisses the notice of the previous one. */
  scope?: string;
  busy: boolean;
  compact?: boolean;
  revision: number;
  recentActionId?: string;
  recentActionDescription?: string;
  /**
   * Receives a function that undoes `recentActionId` while it is the latest undoable change, or undefined.
   * Lets a success notice offer the same undo as this history (with its revision check).
   */
  onRecentUndo?: (undo: (() => void) | undefined) => void;
  onBusy: (busy: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  usePersonStore(); // re-render with the short names once they are loaded
  const [open, setOpen] = useState(false);
  const titleId = useId();
  const dialog = useRef<HTMLElement>(null);
  useModalFocus(dialog, () => setOpen(false), !busy, open && active);
  useEffect(() => {
    if (!active) setOpen(false);
  }, [active]);
  useEffect(() => {
    if (!open) setEntryLimit(HISTORY_PAGE_SIZE);
  }, [open]);
  const [history, setHistory] = useState<History>();
  const [loadError, setLoadError] = useState("");
  const [entryLimit, setEntryLimit] = useState(HISTORY_PAGE_SIZE);
  const limitRef = useRef(HISTORY_PAGE_SIZE);
  limitRef.current = entryLimit;
  const [feedback, setFeedback] = useState<{ message: string; error?: boolean }>();
  useEffect(() => {
    if (!active) setFeedback(undefined);
  }, [active]);
  useEffect(() => {
    setFeedback(undefined);
  }, [scope]);
  useEffect(() => {
    if (!feedback || feedback.error) return;
    const timer = window.setTimeout(() => setFeedback(undefined), FEEDBACK_LIFETIME_MS);
    return () => window.clearTimeout(timer);
  }, [feedback]);
  const requestRef = useRef<AbortController>();
  const replaying = useRef(false);
  const undoButton = useRef<HTMLButtonElement>(null);
  const redoButton = useRef<HTMLButtonElement>(null);
  const historyButton = useRef<HTMLButtonElement>(null);
  const reload = useCallback(async () => {
    const request = new AbortController();
    requestRef.current?.abort();
    requestRef.current = request;
    try {
      const current = await fetchFaceActionHistoryEntries(limitRef.current, request.signal);
      if (request.signal.aborted) return;
      setHistory(current);
      setLoadError("");
    } catch (error) {
      if (!request.signal.aborted) {
        setHistory(undefined);
        setLoadError(
          error instanceof Error ? error.message : "Änderungen konnten nicht geladen werden.",
        );
      }
    }
  }, []);

  useEffect(() => {
    if (!active) return;
    void reload();
    const unsubscribe = subscribeToTopic<{ reason?: string }>("clusters", (event) => {
      if (event?.reason === "database_import") {
        setHistory(undefined);
        setFeedback(undefined);
      }
      if (
        event?.reason === "database_import" ||
        event?.reason?.startsWith("faces_batch:") ||
        event?.reason === "split_weak_pair" ||
        event?.reason === "undo_face_action" ||
        event?.reason === "redo_face_action" ||
        event?.reason === "rename_person" ||
        event?.reason === "person_names"
      ) {
        void reload();
      }
    });
    return () => {
      unsubscribe();
      requestRef.current?.abort();
    };
  }, [active, reload, revision, entryLimit]);

  const replay = async (mode: "undo" | "redo", expectedId?: string) => {
    const action = history?.[mode];
    if (
      !history ||
      !action ||
      busy ||
      replaying.current ||
      (expectedId !== undefined && action.id !== expectedId)
    )
      return;
    replaying.current = true;
    const triggeredBy = mode === "undo" ? undoButton.current : redoButton.current;
    // An undo from elsewhere (the success notice) loses its button with the notice; focus continues here.
    const hadFocus = expectedId !== undefined || document.activeElement === triggeredBy;
    onBusy(true);
    setFeedback(undefined);
    try {
      const result = await replayFaceAction(mode, history, action);
      requestRef.current?.abort();
      setHistory(result.history);
      // The replay answers with the default ten entries; fetch the longer list again.
      if (limitRef.current > HISTORY_PAGE_SIZE) void reload();
      await onChanged();
      setFeedback({
        message: `${mode === "undo" ? "Rückgängig gemacht" : "Wiederholt"}: ${describeFaceAction(result.action)}.`,
      });
      if (hadFocus)
        window.requestAnimationFrame(() => {
          if (
            !document.activeElement ||
            document.activeElement === triggeredBy ||
            document.activeElement === document.body
          ) {
            (
              (mode === "undo" ? redoButton.current : undoButton.current) ?? historyButton.current
            )?.focus({ preventScroll: true });
          }
        });
    } catch (error) {
      setFeedback({
        message:
          error instanceof Error ? error.message : "Die Änderung konnte nicht übernommen werden.",
        error: true,
      });
      await reload();
    } finally {
      replaying.current = false;
      onBusy(false);
    }
  };

  const replayRef = useRef(replay);
  replayRef.current = replay;
  const recentUndoId =
    history?.undo && history.undo.id === recentActionId ? recentActionId : undefined;
  useEffect(() => {
    if (!onRecentUndo) return;
    onRecentUndo(
      recentUndoId && active ? () => void replayRef.current("undo", recentUndoId) : undefined,
    );
    return () => onRecentUndo(undefined);
  }, [active, onRecentUndo, recentUndoId]);

  if (!history && !loadError && !feedback) return null;
  const recentUndo = history?.undo && history.undo.id === recentActionId ? history.undo : null;
  const renderUndo = (described: boolean) => (
    <button
      ref={undoButton}
      type="button"
      className="secondary-button face-action-history__replay"
      data-face-action="undo"
      disabled={busy || !history?.undo}
      aria-label="Rückgängig"
      aria-describedby={described ? recentActionDescription : undefined}
      title={history?.undo ? `Rückgängig: ${describeFaceAction(history.undo)}` : "Rückgängig"}
      onClick={() => void replay("undo")}
    >
      <span aria-hidden="true">↶</span>
    </button>
  );
  const controls = (history?.undo || history?.redo) && (
    <>
      {renderUndo(!open && Boolean(recentUndo))}
      <button
        ref={redoButton}
        type="button"
        className="secondary-button face-action-history__replay"
        data-face-action="redo"
        disabled={busy || !history.redo}
        aria-label="Wiederholen"
        title={history.redo ? `Wiederholen: ${describeFaceAction(history.redo)}` : "Wiederholen"}
        onClick={() => void replay("redo")}
      >
        <span aria-hidden="true">↷</span>
      </button>
    </>
  );
  return (
    <section className="face-action-history" aria-label="Änderungsverlauf">
      <div className="face-action-history__tools">
        {compact && !open && recentUndo && renderUndo(true)}
        {!compact && controls}
        {history && (
          <button
            ref={historyButton}
            type="button"
            className="secondary-button face-action-history__open"
            aria-label="Änderungsverlauf"
            onClick={() => setOpen(true)}
          >
            <Icon name="history" /> Verlauf
          </button>
        )}
      </div>
      {history && open && (
        <div
          className="modal-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget && !busy) setOpen(false);
          }}
        >
          <section
            className="face-action-history__dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby={titleId}
            ref={dialog}
          >
            <header>
              <h2 id={titleId}>Änderungsverlauf</h2>
              <button
                className="secondary-button"
                type="button"
                onClick={() => setOpen(false)}
                disabled={busy}
              >
                Schließen
              </button>
            </header>
            {compact && controls && <div className="face-action-history__tools">{controls}</div>}
            {history.blocked_reason ? (
              <p>{history.blocked_reason}</p>
            ) : history.entries.length > 0 ? (
              <>
                <ol>
                  {history.entries.map((entry) => {
                    // The server may add the affected faces and the source people to an entry; show them when present.
                    const detail: FaceHistoryLabelEntry = entry;
                    const source = describeHistorySource(detail.source_person_names, personLabel);
                    return (
                      <li key={entry.id}>
                        {!!detail.face_ids?.length && (
                          <span className="face-action-history__faces" aria-hidden="true">
                            {detail.face_ids.slice(0, HISTORY_THUMBNAILS).map((id) => (
                              <img
                                key={id}
                                alt=""
                                loading="lazy"
                                src={faceCropUrl(id)}
                                onError={(event) => {
                                  event.currentTarget.hidden = true;
                                }}
                              />
                            ))}
                          </span>
                        )}
                        <span className="face-action-history__text">
                          <span>
                            {describeFaceAction(entry)}
                            {entry.undone ? " · rückgängig gemacht" : ""}
                          </span>
                          {source && (
                            <small className="face-action-history__source">{source}</small>
                          )}
                        </span>
                        <small>{dateLabel.format(new Date(entry.created_at))}</small>
                      </li>
                    );
                  })}
                </ol>
                {canShowMoreHistory(history.entries.length, entryLimit) && (
                  <button
                    type="button"
                    className="secondary-button face-action-history__more"
                    onClick={() => setEntryLimit(nextHistoryLimit(entryLimit))}
                  >
                    Mehr anzeigen
                  </button>
                )}
              </>
            ) : (
              <p>Noch keine umkehrbaren Änderungen.</p>
            )}
            {feedback && <p role={feedback.error ? "alert" : "status"}>{feedback.message}</p>}
          </section>
        </div>
      )}
      {loadError && (
        <div className="review-workflow-feedback" role="alert">
          {loadError}{" "}
          <button type="button" className="secondary-button" onClick={() => void reload()}>
            Erneut laden
          </button>
        </div>
      )}
      {feedback && !open && (
        <p
          className={`review-workflow-feedback${feedback.error ? " review-workflow-feedback--error" : ""}`}
          role={feedback.error ? "alert" : "status"}
        >
          {feedback.message}
        </p>
      )}
    </section>
  );
}
