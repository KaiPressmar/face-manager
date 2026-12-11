import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  fetchFaceActionHistory, replayFaceAction, type FaceActionHistory as History, type FaceHistoryAction,
} from "../../utils/api";
import { useModalFocus } from "../../hooks/useModalFocus";
import { subscribeToTopic } from "../../utils/events";
import { countWithLabel } from "../../utils/germanFormatting";
import { personLabel, usePersonStore } from "../../utils/personNames";
import "./face-action-history.css";

const dateLabel = new Intl.DateTimeFormat("de-DE", { dateStyle: "short", timeStyle: "short" });

export function describeFaceAction(action: FaceHistoryAction): string {
  // Full names: after an undo the person store may not know the other name any more.
  const previous = `„${action.previous_name ?? "Person"}“`;
  const current = `„${action.person_name ?? "Person"}“`;
  if (action.action === "merge_persons") return `Personen zusammengeführt: ${previous} → ${current}`;
  if (action.action === "rename_person") {
    return action.previous_name === action.person_name
      ? `Namen von ${current} bearbeitet`
      : `Person umbenannt: ${previous} → ${current}`;
  }
  const count = countWithLabel(action.face_count, "Gesicht", "Gesichter");
  if (action.action === "assign_person") return `${count} „${action.person_name ? personLabel(action.person_name) : "Person"}“ zugeordnet`;
  if (action.action === "accept_person_suggestions") return `${count} aus bestätigten Vorschlägen zugeordnet`;
  if (action.action === "accept_review_suggestions") return `${count} aus bestätigten Vorschlägen aussortiert`;
  if (action.action === "move_to_unnamed") return `${count} zu „Ohne Namen“ verschoben`;
  if (action.action === "restore_to_review") return `${count} erneut zur Prüfung gegeben`;
  if (action.action === "split_weak_pair") return `${count} aus einer unbenannten Gruppe getrennt`;
  if (action.action === "confirm_weak_pair") return `${count} als gemeinsame Gruppe bestätigt`;
  if (action.action === "trust_example") return `${count} als Referenz bestätigt`;
  if (action.action === "untrust_example") return `${count} als Referenz entfernt`;
  if (action.action === "reject_person") return `${count} von Vorschlägen für diese Person ausgeschlossen`;
  return action.action === "mark_unknown_person"
    ? `${count} als unbekannt aussortiert`
    : `${count} als „Kein Gesicht“ aussortiert`;
}

/** Success notices go stale quickly; they should not outlive the moment they describe. */
const FEEDBACK_LIFETIME_MS = 60_000;

export default function FaceActionHistory({ active, busy, compact = false, revision, scope, recentActionId, recentActionDescription, onBusy, onChanged }: {
  active: boolean;
  /** A change of scope (for example the review view) dismisses the notice of the previous one. */
  scope?: string;
  busy: boolean;
  compact?: boolean;
  revision: number;
  recentActionId?: string;
  recentActionDescription?: string;
  onBusy: (busy: boolean) => void;
  onChanged: () => Promise<void>;
}) {
  usePersonStore(); // re-render with the short names once they are loaded
  const [open, setOpen] = useState(false);
  const titleId = useId();
  const dialog = useRef<HTMLElement>(null);
  useModalFocus(dialog, () => setOpen(false), !busy, open && active);
  useEffect(() => { if (!active) setOpen(false); }, [active]);
  const [history, setHistory] = useState<History>();
  const [loadError, setLoadError] = useState("");
  const [feedback, setFeedback] = useState<{ message: string; error?: boolean }>();
  useEffect(() => { if (!active) setFeedback(undefined); }, [active]);
  useEffect(() => { setFeedback(undefined); }, [scope]);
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
      const current = await fetchFaceActionHistory(request.signal);
      if (request.signal.aborted) return;
      setHistory(current);
      setLoadError("");
    } catch (error) {
      if (!request.signal.aborted) {
        setHistory(undefined);
        setLoadError(error instanceof Error ? error.message : "Änderungen konnten nicht geladen werden.");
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
      if (event?.reason === "database_import" || event?.reason?.startsWith("faces_batch:") || event?.reason === "split_weak_pair" ||
          event?.reason === "undo_face_action" || event?.reason === "redo_face_action" ||
          event?.reason === "rename_person" || event?.reason === "person_names") {
        void reload();
      }
    });
    return () => {
      unsubscribe();
      requestRef.current?.abort();
    };
  }, [active, reload, revision]);

  const replay = async (mode: "undo" | "redo") => {
    const action = history?.[mode];
    if (!history || !action || busy || replaying.current) return;
    replaying.current = true;
    const triggeredBy = mode === "undo" ? undoButton.current : redoButton.current;
    const hadFocus = document.activeElement === triggeredBy;
    onBusy(true);
    setFeedback(undefined);
    try {
      const result = await replayFaceAction(mode, history, action);
      requestRef.current?.abort();
      setHistory(result.history);
      await onChanged();
      setFeedback({ message: `${mode === "undo" ? "Rückgängig gemacht" : "Wiederholt"}: ${describeFaceAction(result.action)}.` });
      if (hadFocus) window.requestAnimationFrame(() => {
        if (!document.activeElement || document.activeElement === triggeredBy || document.activeElement === document.body) {
          ((mode === "undo" ? redoButton.current : undoButton.current) ?? historyButton.current)?.focus({ preventScroll: true });
        }
      });
    } catch (error) {
      setFeedback({ message: error instanceof Error ? error.message : "Die Änderung konnte nicht übernommen werden.", error: true });
      await reload();
    } finally {
      replaying.current = false;
      onBusy(false);
    }
  };

  if (!history && !loadError && !feedback) return null;
  const recentUndo = history?.undo && history.undo.id === recentActionId ? history.undo : null;
  const renderUndo = (described: boolean) => <button ref={undoButton} type="button" className="secondary-button"
    disabled={busy || !history?.undo} aria-describedby={described ? recentActionDescription : undefined}
    title={history?.undo ? describeFaceAction(history.undo) : undefined}
    onClick={() => void replay("undo")}>Rückgängig</button>;
  const controls = (history?.undo || history?.redo) && <>
    {renderUndo(!open && Boolean(recentUndo))}
    <button ref={redoButton} type="button" className="secondary-button" disabled={busy || !history.redo}
      title={history.redo ? describeFaceAction(history.redo) : undefined} onClick={() => void replay("redo")}>Wiederholen</button>
  </>;
  return <section className="face-action-history" aria-label="Änderungsverlauf">
    <div className="face-action-history__tools">
      {compact && !open && recentUndo && renderUndo(true)}
      {!compact && controls}
      {history && <button ref={historyButton} type="button" className="secondary-button face-action-history__open"
        aria-label="Änderungsverlauf" onClick={() => setOpen(true)}>
        {compact ? "Verlauf" : "Änderungsverlauf"}
      </button>}
    </div>
    {history && open && <div className="modal-backdrop" onMouseDown={(event) => {
      if (event.target === event.currentTarget && !busy) setOpen(false);
    }}>
      <section className="face-action-history__dialog" role="dialog" aria-modal="true" aria-labelledby={titleId} ref={dialog}>
        <header>
          <h2 id={titleId}>Änderungsverlauf</h2>
          <button className="secondary-button" type="button" onClick={() => setOpen(false)} disabled={busy}>Schließen</button>
        </header>
        {compact && controls && <div className="face-action-history__tools">{controls}</div>}
        {history.blocked_reason ? <p>{history.blocked_reason}</p> : history.entries.length > 0 ? <ol>
          {history.entries.map((entry) => <li key={entry.id}>
            <span>{describeFaceAction(entry)}{entry.undone ? " · rückgängig gemacht" : ""}</span>
            <small>{dateLabel.format(new Date(entry.created_at))}</small>
          </li>)}
        </ol> : <p>Noch keine umkehrbaren Änderungen.</p>}
        {feedback && <p role={feedback.error ? "alert" : "status"}>{feedback.message}</p>}
      </section>
    </div>}
    {loadError && <div className="review-workflow-feedback" role="alert">{loadError}{" "}
      <button type="button" className="secondary-button" onClick={() => void reload()}>Erneut laden</button>
    </div>}
    {feedback && !open && <p className={`review-workflow-feedback${feedback.error ? " review-workflow-feedback--error" : ""}`}
      role={feedback.error ? "alert" : "status"}>{feedback.message}</p>}
  </section>;
}
