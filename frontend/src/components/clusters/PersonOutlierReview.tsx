import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { ClusterNavigationTarget } from "../../App";
import { useApiResource } from "../../hooks/useApiResource";
import { useModalFocus } from "../../hooks/useModalFocus";
import { faceCropUrl, fetchImageDetail, type FaceImage } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import {
  actionTargets, countFlagged, flaggedSummary, focusAfterRemoval, groupBySuggestion, isFlagged, moveFocus,
  OUTLIER_PAGE_SIZE, outlierBadge, outlierFeedback, outlierKeyAction, keyBelongsToControl, protectedWarning,
  pruneSelection, selectableIds, toggleSelection, type OutlierMutation, type PersonOutlier,
} from "../../utils/personOutliers";
import {
  fetchPersonOutliersUpTo, markOutliersNotFace, moveOutliersToPerson, removeOutliersFromPerson,
} from "../../utils/personOutliersApi";
import { personLabel, refreshPersons, usePersonLabeler, usePersons, usePersonStoreReady } from "../../utils/personNames";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import type { NavigateToFaceGroup } from "../people/FaceOverlay";
import FullscreenImageGallery from "../people/FullscreenImageGallery";
import FaceActionHistory from "./FaceActionHistory";
import PersonAssignment from "./PersonAssignment";
import "./review-workflow.css";
import "./person-outlier-review.css";

interface Props {
  personId: number;
  onNavigateReview: (target: Omit<ClusterNavigationTarget, "token">) => void;
  onNavigateToCluster: NavigateToFaceGroup;
}

type Feedback = { text: string; error?: boolean; undoActionId?: string };
type Pending = { kind: OutlierMutation; targets: PersonOutlier[]; targetName?: string; targetId?: number };

const errorText = (error: unknown, fallback: string) => error instanceof Error && error.message ? error.message : fallback;
const isConflict = (error: unknown) => error instanceof Error && "status" in error && error.status === 409;
const faces = (count: number) => countWithLabel(count, "Gesicht", "Gesichter");

function refreshAfterChange(topic: string, event?: { reason?: string }) {
  if (event?.reason === "database_import") return "reset" as const;
  return topic !== "clusters" || (event?.reason !== "background_progress" && event?.reason !== "library_identity");
}

function isTextInput(target: EventTarget | null) {
  return target instanceof HTMLElement && (target.matches("input:not([type='checkbox']), textarea, select") || target.isContentEditable
    || target.closest("[role='combobox'], [role='listbox']") !== null);
}

export default function PersonOutlierReview({ personId, onNavigateReview, onNavigateToCluster }: Props) {
  const labelOf = usePersonLabeler();
  const people = usePersons();
  const peopleReady = usePersonStoreReady();
  const wanted = useRef(OUTLIER_PAGE_SIZE);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const gridRef = useRef<HTMLUListElement>(null);
  const feedbackId = useId();
  const mutating = useRef(false);
  const focusRequest = useRef(false);
  const photoRequest = useRef<AbortController>();
  const photoOpener = useRef<HTMLElement>();

  const resource = useApiResource(`person-outliers:${personId}`,
    (signal) => fetchPersonOutliersUpTo(personId, wanted.current, signal),
    { topics: ["person-suggestions", "clusters"], shouldReload: refreshAfterChange, debounceMs: 300 });
  const { data, reload } = resource;

  const [removed, setRemoved] = useState<ReadonlySet<number>>(new Set());
  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());
  const [focusedId, setFocusedId] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<Feedback>();
  const [historyRevision, setHistoryRevision] = useState(0);
  const [chooser, setChooser] = useState<PersonOutlier[]>();
  const [confirmation, setConfirmation] = useState<Pending>();
  const [gallery, setGallery] = useState<{ image: FaceImage; highlight: number }>();
  const [loadingPhoto, setLoadingPhoto] = useState(false);

  const person = useMemo(() => data ? { id: personId, name: data.person_name } : undefined, [data, personId]);
  const items = useMemo(() => (data?.items ?? []).filter((item) => !removed.has(item.face_id)), [data, removed]);
  const total = Math.max(0, (data?.total ?? 0) - removed.size);
  const hasMore = !!data && data.items.length > 0 && data.total > data.items.length;
  const flagged = countFlagged(items);
  const currentFocus = items.some((item) => item.face_id === focusedId) ? focusedId : items[0]?.face_id;
  const disabled = busy || !data;

  // A fresh server answer replaces the optimistic hiding, unless a change is still running.
  useEffect(() => {
    if (!mutating.current) setRemoved(new Set());
  }, [data]);
  useEffect(() => {
    setSelected((current) => pruneSelection(current, items));
  }, [items]);
  useEffect(() => {
    titleRef.current?.focus({ preventScroll: true });
  }, []);

  // The background pass runs for a while after a change; the SSE event normally ends the wait, the timer is a fallback.
  const pending = data?.pending === true;
  useEffect(() => {
    if (!pending) return;
    const timer = window.setInterval(reload, 8000);
    return () => window.clearInterval(timer);
  }, [pending, reload]);

  useLayoutEffect(() => {
    if (!focusRequest.current || currentFocus === undefined) return;
    const card = gridRef.current?.querySelector<HTMLElement>(`[data-face-id="${currentFocus}"]`);
    if (card) {
      focusRequest.current = false;
      card.focus({ preventScroll: false });
    }
  }, [currentFocus, items]);

  useEffect(() => () => photoRequest.current?.abort(), []);

  const hideFaces = (ids: ReadonlySet<number>, hidden: boolean) => {
    setRemoved((current) => {
      const next = new Set(current);
      ids.forEach((id) => (hidden ? next.add(id) : next.delete(id)));
      return next;
    });
  };

  /** Hides the faces at once and restores them if the server refuses the change. */
  const apply = async (request: Pending) => {
    if (!data || !person || mutating.current || request.targets.length === 0) return;
    mutating.current = true;
    setBusy(true);
    setFeedback(undefined);
    const targets = request.targets;
    const ids = new Set(targets.map((item) => item.face_id));
    const focusInGrid = !document.activeElement || document.activeElement === document.body
      || !!gridRef.current?.contains(document.activeElement);
    const next = focusAfterRemoval(items, ids, currentFocus);
    hideFaces(ids, true);
    setSelected((current) => pruneSelection(current, items.filter((item) => !ids.has(item.face_id))));
    if (focusInGrid) {
      focusRequest.current = true;
      setFocusedId(next);
    }
    let lastAction: string | undefined;
    let done = 0;
    let destinations = 0;
    try {
      // Moving to the suggestion may span several people: one change per person.
      const steps = request.kind === "move" && request.targetId === undefined
        ? groupBySuggestion(targets).map((group) => ({ items: group.faces, id: group.personId, name: group.personName }))
        : [{ items: targets, id: request.targetId, name: request.targetName ?? "" }];
      for (const step of steps) {
        try {
          const saved = request.kind === "remove" ? await removeOutliersFromPerson(step.items, person, data.library_id)
            : request.kind === "not_face" ? await markOutliersNotFace(step.items, person, data.library_id)
            : await moveOutliersToPerson(step.items, person, { id: step.id, name: step.name }, data.library_id);
          lastAction = saved.history_action?.id ?? lastAction;
          done += step.items.length;
          destinations += 1;
        } catch (error) {
          hideFaces(new Set(step.items.map((item) => item.face_id)), false);
          throw error;
        }
      }
      const only = steps.length === 1 ? steps[0].name : undefined;
      setFeedback({
        text: destinations > 1
          ? `${faces(done)} zu ${countWithLabel(destinations, "Person", "Personen")} verschoben. „Rückgängig“ macht den letzten Schritt rückgängig.`
          : outlierFeedback(request.kind, done, only ? personLabel(only) : undefined),
        undoActionId: lastAction,
      });
      if (request.kind !== "remove" && request.kind !== "not_face") void refreshPersons();
    } catch (error) {
      if (done > 0) setFeedback({ error: true, text: `${faces(done)} wurden verschoben. ${errorText(error, "Der Rest konnte nicht gespeichert werden.")}` });
      else setFeedback({ error: true, text: errorText(error, "Die Änderung konnte nicht gespeichert werden.") + (isConflict(error) ? " Die Liste wird neu geladen." : "") });
    } finally {
      mutating.current = false;
      setBusy(false);
      setHistoryRevision((value) => value + 1);
      reload();
    }
  };

  /** Faces a person decided on need one explicit confirmation first. */
  const request = (next: Pending) => {
    if (disabled || next.targets.length === 0) return;
    if (protectedWarning(next.targets)) setConfirmation(next);
    else void apply(next);
  };

  const moveToSuggestion = (targets: PersonOutlier[]) => {
    const withSuggestion = targets.filter((item) => item.suggested_person_id !== null);
    if (withSuggestion.length === 0) {
      setFeedback({ error: true, text: "Für dieses Gesicht gibt es keinen Vorschlag. Wähle über „Andere Person …“ eine Person." });
      return;
    }
    request({ kind: "move", targets: withSuggestion });
  };

  const openPhoto = (item: PersonOutlier, opener: HTMLElement) => {
    photoRequest.current?.abort();
    const controller = new AbortController();
    photoRequest.current = controller;
    photoOpener.current = opener;
    setLoadingPhoto(true);
    void fetchImageDetail(item.image_id, controller.signal, { resolveGeometry: true }).then((image) => {
      if (controller.signal.aborted) return;
      if (!image.faces.some(({ id }) => id === item.face_id)) {
        setFeedback({ error: true, text: "Das Gesicht ist auf diesem Foto nicht mehr verfügbar. Die Liste wird neu geladen." });
        reload();
        return;
      }
      setGallery({ image, highlight: item.face_id });
    }, (error) => {
      if (!controller.signal.aborted) setFeedback({ error: true, text: errorText(error, "Das Originalfoto konnte nicht geöffnet werden.") });
    }).finally(() => { if (!controller.signal.aborted) setLoadingPhoto(false); });
  };

  const closePhoto = () => {
    const opener = photoOpener.current;
    setGallery(undefined);
    if (opener) requestAnimationFrame(() => { if (opener.isConnected) opener.focus({ preventScroll: true }); });
  };

  const onKeyDown = (event: KeyboardEvent<HTMLUListElement>) => {
    if (event.defaultPrevented) return;
    const action = outlierKeyAction(event);
    const target = event.target as HTMLElement;
    if (!action || keyBelongsToControl(action, !!target.closest("button, input, a, summary"), isTextInput(target))) return;
    const cardId = Number(target.closest<HTMLElement>("[data-face-id]")?.dataset.faceId) || currentFocus;
    event.preventDefault();
    const focused = items.find((item) => item.face_id === cardId);
    switch (action.type) {
      case "focus":
        focusRequest.current = true;
        setFocusedId(moveFocus(items, cardId, action.delta));
        break;
      case "toggle":
        if (focused) setSelected((current) => toggleSelection(current, focused.face_id));
        break;
      case "move":
        moveToSuggestion(actionTargets(items, selected, cardId));
        break;
      case "remove":
        request({ kind: "remove", targets: actionTargets(items, selected, cardId) });
        break;
      case "open":
        if (focused) openPhoto(focused, target.closest<HTMLElement>("[data-face-id]") ?? target);
        break;
      case "clear":
        setSelected(new Set());
        break;
    }
  };

  const selectedItems = items.filter((item) => selected.has(item.face_id));
  const selectedWithSuggestion = selectedItems.filter((item) => item.suggested_person_id !== null);
  const everySelectable = selectableIds(items);

  const chooserDialog = chooser && person && <PersonChooser targets={chooser} personName={person.name}
    people={people.filter((candidate) => candidate.id !== personId)} ready={peopleReady} busy={busy}
    onClose={() => setChooser(undefined)}
    onChoose={(name) => {
      const targets = chooser;
      setChooser(undefined);
      const existing = people.find((candidate) => candidate.name === name);
      request({ kind: "assign", targets, targetName: name, targetId: existing?.id });
    }} />;

  return <section className="person-outliers" aria-busy={resource.loading || busy}>
    <header className="person-outliers__heading">
      <h1 ref={titleRef} tabIndex={-1} data-workspace-entry-heading>Auffälligste Gesichter zuerst</h1>
      <FaceActionHistory compact active busy={busy} revision={historyRevision} scope={`outliers:${personId}`}
        recentActionId={feedback?.undoActionId} recentActionDescription={feedbackId} onBusy={setBusy}
        onChanged={async () => {
          setFeedback(undefined);
          setRemoved(new Set());
          reload();
        }} />
    </header>

    {data && <p className="person-outliers__scope">
      Person: <strong>{labelOf(data.person_name)}</strong> · {faces(total)}
    </p>}
    <p className="person-outliers__intro">
      Die Liste beginnt mit den Gesichtern, die am wenigsten zum Rest dieser Person passen. Nichts wird automatisch geändert.
      Gesichter, die du selbst zugeordnet oder bestätigt hast, sind markiert und nie vorausgewählt.
    </p>

    {feedback && <p id={feedbackId} className={`review-workflow-feedback${feedback.error ? " review-workflow-feedback--error" : ""}`}
      role={feedback.error ? "alert" : "status"}>{feedback.text}</p>}
    {resource.error && <div className="review-workflow-feedback" role="alert">
      <span>{resource.error}</span>
      <button type="button" className="secondary-button" onClick={reload}>Erneut laden</button>
    </div>}
    {loadingPhoto && <p className="person-outliers__scope" role="status">Foto wird geladen …</p>}
    {!data && !resource.error && <p className="person-outliers__scope" role="status">Auffällige Gesichter werden geladen …</p>}
    {pending && <p className="person-outliers__scope" role="status">Auffällige Gesichter werden berechnet …</p>}

    {data && items.length > 0 && <>
      {flaggedSummary(flagged, items.length) && <p className="person-outliers__scope">{flaggedSummary(flagged, items.length)}</p>}
      <div className="person-outliers__toolbar" role="toolbar" aria-label="Auswahl und Sammelaktionen">
        <span role="status" className="person-outliers__count">
          {selectedItems.length > 0 ? `${faces(selectedItems.length)} ausgewählt` : "Nichts ausgewählt"}
        </span>
        <button type="button" className="secondary-button" disabled={disabled || everySelectable.length === 0}
          onClick={() => setSelected(new Set(everySelectable))}>Alle ohne Bestätigte auswählen</button>
        <button type="button" className="secondary-button" disabled={disabled || selectedItems.length === 0}
          onClick={() => setSelected(new Set())}>Auswahl aufheben</button>
        {selectedItems.length > 0 && <>
          <button type="button" className="primary-button" disabled={disabled || selectedWithSuggestion.length === 0}
            onClick={() => moveToSuggestion(selectedItems)}>
            Zu Vorschlägen verschieben ({selectedWithSuggestion.length})
          </button>
          <button type="button" className="secondary-button" disabled={disabled}
            onClick={() => setChooser(selectedItems)}>Andere Person …</button>
          <button type="button" className="secondary-button" disabled={disabled}
            onClick={() => request({ kind: "remove", targets: selectedItems })}>Aus Person entfernen</button>
          <button type="button" className="secondary-button" disabled={disabled}
            onClick={() => request({ kind: "not_face", targets: selectedItems })}>Kein Gesicht</button>
        </>}
      </div>
      <details className="person-outliers__keys">
        <summary>Tastenkürzel</summary>
        <p><kbd>J</kbd>/<kbd>K</kbd> nächstes/vorheriges Gesicht · <kbd>Leertaste</kbd> auswählen · <kbd>M</kbd> zum Vorschlag verschieben ·
          {" "}<kbd>R</kbd> aus Person entfernen · <kbd>Eingabe</kbd> Foto öffnen · <kbd>Esc</kbd> Auswahl aufheben.
          Ohne Auswahl wirken M und R auf das markierte Gesicht.</p>
      </details>
      <ul ref={gridRef} className="person-outliers__grid" aria-label="Gesichter, auffälligste zuerst" onKeyDown={onKeyDown}>
        {items.map((item) => <OutlierCard key={item.face_id} item={item} focused={item.face_id === currentFocus}
          selected={selected.has(item.face_id)} disabled={disabled} labelOf={labelOf}
          onFocus={() => setFocusedId(item.face_id)}
          onSelect={(on) => setSelected((current) => toggleSelection(current, item.face_id, on))}
          onOpen={(opener) => openPhoto(item, opener)}
          onMove={() => moveToSuggestion([item])}
          onOther={() => setChooser([item])}
          onRemove={() => request({ kind: "remove", targets: [item] })}
          onNotFace={() => request({ kind: "not_face", targets: [item] })} />)}
      </ul>
    </>}
    {data && items.length === 0 && !pending && !resource.error && <p className="person-outliers__empty">
      {total === 0 && !hasMore ? "Für diese Person gibt es keine Gesichter zu prüfen." : "Keine weiteren Gesichter in diesem Abschnitt."}
    </p>}
    {hasMore && <button type="button" className="secondary-button person-outliers__more" disabled={disabled || resource.loading}
      onClick={() => { wanted.current += OUTLIER_PAGE_SIZE; reload(); }}>Weitere laden</button>}
    {data && items.length > 0 && <p className="person-outliers__scope">{items.length.toLocaleString("de-DE")} von {total.toLocaleString("de-DE")} geladen</p>}
    <div className="person-outliers__links">
      <button type="button" className="secondary-button"
        onClick={() => onNavigateReview({ reviewView: "assignments", personId })}>Zu den Prüfhinweisen</button>
      <button type="button" className="secondary-button"
        onClick={() => onNavigateReview({ reviewView: "people", personId })}>Gesichter korrigieren</button>
    </div>

    {chooserDialog}
    {confirmation && <ConfirmActionDialog title="Selbst zugeordnete Gesichter ändern?"
      confirmLabel={confirmation.kind === "remove" ? "Trotzdem entfernen" : confirmation.kind === "not_face" ? "Trotzdem aussortieren" : "Trotzdem verschieben"}
      onClose={() => setConfirmation(undefined)}
      onConfirm={() => { const next = confirmation; setConfirmation(undefined); void apply(next); }}>
      <p>{protectedWarning(confirmation.targets)} Du kannst die Änderung danach rückgängig machen.</p>
    </ConfirmActionDialog>}
    {gallery && <FullscreenImageGallery images={[gallery.image]} activeIndex={0} onChange={() => undefined}
      onClose={closePhoto} onNavigateToCluster={(...target) => { setGallery(undefined); onNavigateToCluster(...target); }}
      sequence={{ activeIndex: 0, length: 1, onChange: () => undefined, itemLabel: "Foto", highlightedFaceId: gallery.highlight }} />}
  </section>;
}

function OutlierCard({ item, focused, selected, disabled, labelOf, onFocus, onSelect, onOpen, onMove, onOther, onRemove, onNotFace }: {
  item: PersonOutlier;
  focused: boolean;
  selected: boolean;
  disabled: boolean;
  labelOf: (name: string) => string;
  onFocus: () => void;
  onSelect: (selected: boolean) => void;
  onOpen: (opener: HTMLElement) => void;
  onMove: () => void;
  onOther: () => void;
  onRemove: () => void;
  onNotFace: () => void;
}) {
  const [missing, setMissing] = useState(false);
  const badge = outlierBadge(item);
  const suggestion = item.suggested_person_name ? labelOf(item.suggested_person_name) : undefined;
  return <li className="person-outliers__card" data-face-id={item.face_id} tabIndex={focused ? 0 : -1} onFocus={onFocus}
    data-selected={selected || undefined} data-flagged={isFlagged(item) || undefined} data-decided={badge ? "" : undefined}
    aria-label={`Gesicht ${item.face_id}: ${item.reason}${badge ? `, ${badge}` : ""}`}>
    <button type="button" className="person-outliers__photo" disabled={disabled} tabIndex={-1}
      aria-label={`Originalfoto zu Gesicht ${item.face_id} öffnen`} onClick={(event) => onOpen(event.currentTarget)}>
      {missing ? <span className="person-outliers__missing">Vorschau fehlt</span>
        : <img src={faceCropUrl(item.face_id)} alt="" loading="lazy" onError={() => setMissing(true)} />}
    </button>
    <label className="person-outliers__select">
      <input type="checkbox" checked={selected} disabled={disabled} onChange={(event) => onSelect(event.currentTarget.checked)}
        aria-label={`Gesicht ${item.face_id} auswählen`} />
    </label>
    {badge && <span className="person-outliers__badge" title={badge === "Bestätigt"
      ? "Du hast diese Zuordnung bestätigt." : "Du hast dieses Gesicht selbst zugeordnet."}>{badge}</span>}
    <p className="person-outliers__reason">{item.reason}</p>
    {suggestion && <p className="person-outliers__suggestion">Vorschlag: <strong>{suggestion}</strong></p>}
    <div className="person-outliers__actions">
      {suggestion && <button type="button" className="primary-button" disabled={disabled} onClick={onMove}>
        Zu „{suggestion}“ verschieben
      </button>}
      <button type="button" className="secondary-button" disabled={disabled} onClick={onOther}>Andere Person …</button>
      <button type="button" className="secondary-button" disabled={disabled} onClick={onRemove}>Aus Person entfernen</button>
      <button type="button" className="secondary-button" disabled={disabled} onClick={onNotFace}>Kein Gesicht</button>
    </div>
  </li>;
}

function PersonChooser({ targets, personName, people, ready, busy, onClose, onChoose }: {
  targets: PersonOutlier[];
  personName: string;
  people: Parameters<typeof PersonAssignment>[0]["people"];
  ready: boolean;
  busy: boolean;
  onClose: () => void;
  onChoose: (name: string) => void;
}) {
  const dialog = useRef<HTMLElement>(null);
  const titleId = useId();
  useModalFocus(dialog, onClose, !busy);
  return <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
    <section className="person-outliers__dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <h2 id={titleId}>Andere Person wählen</h2>
      <p className="person-outliers__scope">{faces(targets.length)} aus „{personLabel(personName)}“ verschieben. Gib einen Namen ein, um eine neue Person anzulegen.</p>
      <PersonAssignment people={people} peopleStatus={ready ? "ready" : "loading"} busy={busy} faceCount={targets.length}
        wholeGroup={false} explicitScope currentPersonName={personName} onRetry={() => void refreshPersons()} onAssign={onChoose} />
      <div className="person-outliers__dialog-actions">
        <button type="button" className="secondary-button" disabled={busy} onClick={onClose}>Abbrechen</button>
      </div>
    </section>
  </div>;
}
