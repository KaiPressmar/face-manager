import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import type { ClusterNavigationTarget } from "../../App";
import { useApiResource } from "../../hooks/useApiResource";
import { useModalFocus } from "../../hooks/useModalFocus";
import {
  confirmAssignmentReviewReferences,
  faceCropUrl,
  fetchImageDetail,
  type FaceImage,
} from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import {
  actionTargets,
  chunk,
  confirmedWarning,
  countFlagged,
  flaggedSummary,
  focusAfterRemoval,
  groupBySuggestion,
  groupOutgrowsCore,
  groupSizeLabel,
  groupTargets,
  GROUP_SIZE_HINT,
  isFlagged,
  moveFocus,
  OUTLIER_PAGE_SIZE,
  outlierBadge,
  outlierFeedback,
  outlierKeyAction,
  keyBelongsToControl,
  protectedWarning,
  pruneSelection,
  REVIEW_BATCH_LIMIT,
  selectableIds,
  toggleSelection,
  visibleGroups,
  withoutGroupFaces,
  type OutlierMutation,
  type PersonOutlier,
} from "../../utils/personOutliers";
import {
  fetchPersonOutlierGroups,
  fetchPersonOutliersUpTo,
  markOutliersNotFace,
  moveOutliersToPerson,
  removeOutliersFromPerson,
} from "../../utils/personOutliersApi";
import {
  confirmDescription,
  confirmLabel,
  CORE_PREVIEW_COUNT,
  coreHint,
  coreIsGuess,
  hintEmphasised,
  OUTLIERS_PENDING_TEXT,
  referenceCandidates,
  referenceFaces,
  referenceFeedback,
  type ConfirmableFace,
  type CoreOutlierGroup,
  type CoreOutlierGroupPage,
  type OutlierCore,
  type RankedOutlierPage,
} from "../../utils/personOutlierCore";
import {
  personLabel,
  refreshPersons,
  usePersonLabeler,
  usePersons,
  usePersonStoreReady,
} from "../../utils/personNames";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import DialogFrame from "../shared/DialogFrame";
import { showActivity } from "../import/activityNavigation";
import {
  SUGGESTION_ACTIVITY_ID,
  suggestionBlockerActivityId,
  suggestionWorkLabel,
  useSuggestionActivity,
} from "./SuggestionActivity";
import GlossaryHint from "../shared/GlossaryHint";
import type { NavigateToFaceGroup } from "../people/FaceOverlay";
import FullscreenImageGallery from "../people/FullscreenImageGallery";
import FaceActionHistory from "./FaceActionHistory";
import ReviewActionPopover from "./ReviewActionPopover";
import PersonAssignment from "./PersonAssignment";
import "./review-workflow.css";
import "./person-outlier-review.css";

interface Props {
  personId: number;
  onNavigateReview: (target: Omit<ClusterNavigationTarget, "token">) => void;
  onNavigateToCluster: NavigateToFaceGroup;
}

type Feedback = { text: string; error?: boolean; undoActionId?: string };
type Pending = {
  kind: OutlierMutation;
  targets: PersonOutlier[];
  targetName?: string;
  targetId?: number;
  /** A whole group: manual faces are normal there, only confirmed references need a question. */
  group?: boolean;
  warning?: string;
};

const errorText = (error: unknown, fallback: string) =>
  error instanceof Error && error.message ? error.message : fallback;
const isConflict = (error: unknown) =>
  error instanceof Error && "status" in error && error.status === 409;
const faces = (count: number) => countWithLabel(count, "Gesicht", "Gesichter");

function refreshAfterChange(topic: string, event?: { reason?: string }) {
  if (event?.reason === "database_import") return "reset" as const;
  return (
    topic !== "clusters" ||
    (event?.reason !== "background_progress" && event?.reason !== "library_identity")
  );
}

function isTextInput(target: EventTarget | null) {
  return (
    target instanceof HTMLElement &&
    (target.matches("input:not([type='checkbox']), textarea, select") ||
      target.isContentEditable ||
      target.closest("[role='combobox'], [role='listbox']") !== null)
  );
}

export default function PersonOutlierReview({
  personId,
  onNavigateReview,
  onNavigateToCluster,
}: Props) {
  const labelOf = usePersonLabeler();
  const activity = useSuggestionActivity();
  const outliersPhase = activity && suggestionWorkLabel(activity, "outliers");
  const rankingPhase = outliersPhase ?? (activity && suggestionWorkLabel(activity, "batch"));
  const blockingImport = suggestionBlockerActivityId(
    activity,
    outliersPhase ? "outliers" : "batch",
  );
  const people = usePersons();
  const peopleReady = usePersonStoreReady();
  const wanted = useRef(OUTLIER_PAGE_SIZE);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const gridRef = useRef<HTMLUListElement>(null);
  const selectionToolbarRef = useRef<HTMLDivElement>(null);
  const feedbackId = useId();
  const mutating = useRef(false);
  const focusRequest = useRef(false);
  const photoRequest = useRef<AbortController>();
  const photoOpener = useRef<HTMLElement>();

  const resource = useApiResource(
    `person-outliers:${personId}`,
    async (signal): Promise<RankedOutlierPage> => {
      const page = await fetchPersonOutliersUpTo(personId, wanted.current, signal);
      // The faces of whole groups sit at the top but are listed apart: read past them.
      return page.foreign_face_count && page.items.length < page.total
        ? fetchPersonOutliersUpTo(personId, wanted.current + page.foreign_face_count, signal)
        : page;
    },
    {
      topics: ["person-suggestions", "clusters"],
      shouldReload: refreshAfterChange,
      debounceMs: 300,
    },
  );
  const groupResource = useApiResource(
    `person-outlier-groups:${personId}`,
    (signal) => fetchPersonOutlierGroups(personId, signal) as Promise<CoreOutlierGroupPage>,
    {
      topics: ["person-suggestions", "clusters"],
      shouldReload: refreshAfterChange,
      debounceMs: 300,
    },
  );
  const { data } = resource;
  const reload = useCallback(() => {
    resource.reload();
    groupResource.reload();
  }, [resource.reload, groupResource.reload]);

  const [removed, setRemoved] = useState<ReadonlySet<number>>(new Set());
  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());
  const [focusedId, setFocusedId] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<Feedback>();
  const [historyRevision, setHistoryRevision] = useState(0);
  const [chooser, setChooser] = useState<{ targets: PersonOutlier[]; group?: boolean }>();
  const [confirmation, setConfirmation] = useState<Pending>();
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [gallery, setGallery] = useState<{ image: FaceImage; highlight: number }>();
  const [loadingPhoto, setLoadingPhoto] = useState(false);

  const person = useMemo(
    () => (data ? { id: personId, name: data.person_name } : undefined),
    [data, personId],
  );
  const groups = useMemo(
    () => visibleGroups(groupResource.data?.items ?? [], removed) as CoreOutlierGroup[],
    [groupResource.data, removed],
  );
  const core = groupResource.data?.core;
  const guessedCore = coreIsGuess(core, groups) ? core : undefined;
  const groupFaceIds = useMemo(
    () => new Set((groupResource.data?.items ?? []).flatMap((group) => group.face_ids)),
    [groupResource.data],
  );
  const items = useMemo(() => {
    // A face you assigned yourself has no proposal, but the card still says "Liegt nah an <Person>".
    // That person is then the target of M, so the key and the card never contradict each other.
    const named = new Map(people.map((candidate) => [candidate.id, candidate.name]));
    const withTarget = (data?.items ?? [])
      .filter((item) => !removed.has(item.face_id))
      .map((item) => {
        const related =
          item.reason_code === "closer_to_other" &&
          item.suggested_person_id === null &&
          item.related_person_id !== null &&
          item.related_person_id !== personId
            ? named.get(item.related_person_id)
            : undefined;
        return related
          ? { ...item, suggested_person_id: item.related_person_id, suggested_person_name: related }
          : item;
      });
    return withoutGroupFaces(withTarget, groupResource.data?.items ?? []);
  }, [data, removed, groupResource.data, people, personId]);
  const removedOutsideGroups = [...removed].filter((id) => !groupFaceIds.has(id)).length;
  const total = Math.max(0, (data?.total ?? 0) - groupFaceIds.size - removedOutsideGroups);
  const hasMore = !!data && data.items.length > 0 && data.total > data.items.length;
  const groupsPending = groupResource.data?.pending === true;
  // The proposals are out, the unusual faces are still being ranked (published in two steps).
  const outliersPending =
    data?.outliers_pending === true || groupResource.data?.outliers_pending === true;
  const flagged = countFlagged(items);
  const currentFocus = items.some((item) => item.face_id === focusedId)
    ? focusedId
    : items[0]?.face_id;
  const disabled = busy || !data;

  // A fresh server answer replaces the optimistic hiding, unless a change is still running.
  useEffect(() => {
    if (!mutating.current) setRemoved(new Set());
  }, [data, groupResource.data]);
  useEffect(() => {
    setSelected((current) => pruneSelection(current, items));
  }, [items]);
  useEffect(() => {
    titleRef.current?.focus({ preventScroll: true });
  }, []);

  // The background pass runs for a while after a change; the SSE event normally ends the wait, the timer is a fallback.
  const pending = data?.pending === true || groupsPending || outliersPending;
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
    const focusInGrid =
      !document.activeElement ||
      document.activeElement === document.body ||
      !!gridRef.current?.contains(document.activeElement);
    const next = focusAfterRemoval(items, ids, currentFocus);
    hideFaces(ids, true);
    setSelected((current) =>
      pruneSelection(
        current,
        items.filter((item) => !ids.has(item.face_id)),
      ),
    );
    if (focusInGrid) {
      focusRequest.current = true;
      setFocusedId(next);
    }
    let lastAction: string | undefined;
    let done = 0;
    let destinations = 0;
    let calls = 0;
    try {
      // Moving to the suggestion may span several people: one change per person.
      const steps =
        request.kind === "move" && request.targetId === undefined
          ? groupBySuggestion(targets).map((group) => ({
              items: group.faces,
              id: group.personId,
              name: group.personName,
            }))
          : [{ items: targets, id: request.targetId, name: request.targetName ?? "" }];
      for (const step of steps) {
        // The correction endpoints take a limited number of faces per change.
        for (const part of chunk(step.items, REVIEW_BATCH_LIMIT)) {
          try {
            const saved =
              request.kind === "remove"
                ? await removeOutliersFromPerson(part, person, data.library_id)
                : request.kind === "not_face"
                  ? await markOutliersNotFace(part, person, data.library_id)
                  : await moveOutliersToPerson(
                      part,
                      person,
                      { id: step.id, name: step.name },
                      data.library_id,
                    );
            lastAction = saved.history_action?.id ?? lastAction;
            done += part.length;
            calls += 1;
          } catch (error) {
            hideFaces(new Set(part.map((item) => item.face_id)), false);
            throw error;
          }
        }
        destinations += 1;
      }
      const only = steps.length === 1 ? steps[0].name : undefined;
      setFeedback({
        text:
          destinations > 1
            ? `${faces(done)} zu ${countWithLabel(destinations, "Person", "Personen")} verschoben. „Rückgängig“ macht den letzten Schritt rückgängig.`
            : outlierFeedback(request.kind, done, only ? personLabel(only) : undefined) +
              (calls > 1
                ? " „Rückgängig“ nimmt nur den letzten Teilschritt zurück; weitere findest du im Änderungsverlauf."
                : ""),
        undoActionId: lastAction,
      });
      if (request.kind !== "remove" && request.kind !== "not_face") void refreshPersons();
    } catch (error) {
      if (done > 0)
        setFeedback({
          error: true,
          text: `${faces(done)} wurden verschoben. ${errorText(error, "Der Rest konnte nicht gespeichert werden.")}`,
        });
      else
        setFeedback({
          error: true,
          text:
            errorText(error, "Die Änderung konnte nicht gespeichert werden.") +
            (isConflict(error) ? " Die Liste wird neu geladen." : ""),
        });
    } finally {
      mutating.current = false;
      setBusy(false);
      setHistoryRevision((value) => value + 1);
      reload();
    }
  };

  /** „Das ist {Name}“: confirms the most central faces as references with the existing, undoable endpoint. */
  const confirmReferences = async (faces: readonly ConfirmableFace[]) => {
    if (!data || !person || mutating.current || disabled) return;
    const picked = referenceCandidates(faces);
    if (picked.length === 0) {
      setFeedback({
        error: true,
        text: "Diese Gesichter sind schon bestätigt oder lassen sich nicht bestätigen.",
      });
      return;
    }
    mutating.current = true;
    setBusy(true);
    setFeedback(undefined);
    try {
      const saved = await confirmAssignmentReviewReferences(
        referenceFaces(picked, person),
        data.library_id,
      );
      setFeedback({
        text: referenceFeedback(saved.updated_count || picked.length),
        undoActionId: saved.history_action?.id,
      });
    } catch (error) {
      setFeedback({
        error: true,
        text:
          errorText(error, "Die Referenzen konnten nicht bestätigt werden.") +
          (isConflict(error) ? " Die Liste wird neu geladen." : ""),
      });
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
    const warning = next.group ? confirmedWarning(next.targets) : protectedWarning(next.targets);
    if (warning) setConfirmation({ ...next, warning });
    else void apply(next);
  };

  const moveToSuggestion = (targets: PersonOutlier[]) => {
    const withSuggestion = targets.filter((item) => item.suggested_person_id !== null);
    if (withSuggestion.length === 0) {
      setFeedback({
        error: true,
        text: "Für dieses Gesicht gibt es keinen Vorschlag. Wähle über „Andere Person …“ eine Person.",
      });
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
    void fetchImageDetail(item.image_id, controller.signal, { resolveGeometry: true })
      .then(
        (image) => {
          if (controller.signal.aborted) return;
          if (!image.faces.some(({ id }) => id === item.face_id)) {
            setFeedback({
              error: true,
              text: "Das Gesicht ist auf diesem Foto nicht mehr verfügbar. Die Liste wird neu geladen.",
            });
            reload();
            return;
          }
          setGallery({ image, highlight: item.face_id });
        },
        (error) => {
          if (!controller.signal.aborted)
            setFeedback({
              error: true,
              text: errorText(error, "Das Originalfoto konnte nicht geöffnet werden."),
            });
        },
      )
      .finally(() => {
        if (!controller.signal.aborted) setLoadingPhoto(false);
      });
  };

  const closePhoto = () => {
    const opener = photoOpener.current;
    setGallery(undefined);
    if (opener)
      requestAnimationFrame(() => {
        if (opener.isConnected) opener.focus({ preventScroll: true });
      });
  };

  const onKeyDown = (event: KeyboardEvent<HTMLUListElement>) => {
    if (event.defaultPrevented) return;
    const action = outlierKeyAction(event);
    const target = event.target as HTMLElement;
    if (
      !action ||
      keyBelongsToControl(
        action,
        !!target.closest("button, input, a, summary"),
        isTextInput(target),
      )
    )
      return;
    const cardId =
      Number(target.closest<HTMLElement>("[data-face-id]")?.dataset.faceId) || currentFocus;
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
  const setToolbarSelection = (targets: number[]) => {
    setSelected(new Set(targets));
    requestAnimationFrame(() => {
      selectionToolbarRef.current
        ?.querySelector<HTMLElement>("button:not(:disabled)")
        ?.focus({ preventScroll: true });
    });
  };

  const chooserDialog = chooser && person && (
    <PersonChooser
      targets={chooser.targets}
      personName={person.name}
      people={people.filter((candidate) => candidate.id !== personId)}
      ready={peopleReady}
      busy={busy}
      onClose={() => setChooser(undefined)}
      onChoose={(name) => {
        const { targets, group } = chooser;
        setChooser(undefined);
        const existing = people.find((candidate) => candidate.name === name);
        request({ kind: "assign", targets, targetName: name, targetId: existing?.id, group });
      }}
    />
  );

  return (
    <section className="person-outliers" aria-busy={resource.loading || busy}>
      <header className="person-outliers__heading">
        <div>
          <div className="person-outliers__title">
            <h1 ref={titleRef} tabIndex={-1} data-workspace-entry-heading>
              Auffällige Gesichter
            </h1>
            <GlossaryHint term="faceFit" />
          </div>
          {data && (
            <p className="person-outliers__scope">
              <strong>{labelOf(data.person_name)}</strong> · {faces(total)}
            </p>
          )}
        </div>
        <FaceActionHistory
          compact
          active
          busy={busy}
          revision={historyRevision}
          scope={`outliers:${personId}`}
          recentActionId={feedback?.undoActionId}
          recentActionDescription={feedbackId}
          onBusy={setBusy}
          onChanged={async () => {
            setFeedback(undefined);
            setRemoved(new Set());
            reload();
          }}
        />
      </header>

      {feedback?.error && (
        <p id={feedbackId} className="review-workflow-feedback" role="alert">
          {feedback.text}
        </p>
      )}
      {groupResource.error && (
        <div className="review-workflow-feedback" role="alert">
          <span>{groupResource.error}</span>
          <button type="button" className="secondary-button" onClick={groupResource.reload}>
            Erneut laden
          </button>
        </div>
      )}
      {resource.error && (
        <div className="review-workflow-feedback" role="alert">
          <span>{resource.error}</span>
          <button type="button" className="secondary-button" onClick={reload}>
            Erneut laden
          </button>
        </div>
      )}
      {loadingPhoto && (
        <p className="person-outliers__scope" role="status">
          Foto wird geladen …
        </p>
      )}
      {!data && !resource.error && (
        <p className="person-outliers__scope" role="status">
          Gesichter werden geladen …
        </p>
      )}
      {pending && (
        <div className="person-outliers__scope">
          <p role="status">
            {rankingPhase ??
              (outliersPending && data?.pending !== true && !groupsPending
                ? OUTLIERS_PENDING_TEXT
                : "Die Reihenfolge steht zur Aktualisierung an.")}
          </p>
          {rankingPhase && (
            <button
              type="button"
              className="secondary-button"
              onClick={() => showActivity(blockingImport ?? SUGGESTION_ACTIVITY_ID)}
            >
              {blockingImport ? "Import in Aktivitäten ansehen" : "In Aktivitäten ansehen"}
            </button>
          )}
        </div>
      )}

      {data && groups.length > 0 && (
        <section className="person-outliers__groups" aria-labelledby={`${feedbackId}-groups`}>
          <h2 id={`${feedbackId}-groups`}>Auffällige Gruppen</h2>
          {guessedCore && (
            <CoreCard
              core={guessedCore}
              personName={labelOf(data.person_name)}
              disabled={disabled}
              emphasised={hintEmphasised(groups)}
              onConfirm={(faces) => void confirmReferences(faces)}
            />
          )}
          <ul className="person-outliers__group-list">
            {groups.map((group) => (
              <GroupCard
                key={group.group_id}
                group={group}
                personName={labelOf(data.person_name)}
                disabled={disabled}
                labelOf={labelOf}
                onConfirm={guessedCore ? (faces) => void confirmReferences(faces) : undefined}
                onOpen={(face, opener) => openPhoto(face, opener)}
                onMove={(targets) =>
                  group.suggested_person_id !== null &&
                  request({
                    kind: "move",
                    targets,
                    targetId: group.suggested_person_id,
                    targetName: group.suggested_person_name ?? "",
                    group: true,
                  })
                }
                onOther={(targets) => setChooser({ targets, group: true })}
                onRemove={(targets) => request({ kind: "remove", targets, group: true })}
              />
            ))}
          </ul>
        </section>
      )}

      {data && items.length > 0 && (
        <>
          {(flagged > 0 || groups.length === 0) && flaggedSummary(flagged, items.length) && (
            <p className="person-outliers__scope">{flaggedSummary(flagged, items.length)}</p>
          )}
          <div
            ref={selectionToolbarRef}
            className="person-outliers__toolbar"
            role="toolbar"
            aria-label="Auswahl und Sammelaktionen"
          >
            <span role="status" className="person-outliers__count">
              {selectedItems.length > 0
                ? `${faces(selectedItems.length)} ausgewählt`
                : "Einzelne Gesichter"}
            </span>
            {selectedItems.length === 0 ? (
              <>
                <ReviewActionPopover label="Mehrfachauswahl" triggerText="Auswahl">
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={disabled || everySelectable.length === 0}
                    onClick={() => setToolbarSelection(everySelectable)}
                  >
                    Automatisch zugeordnete auswählen
                  </button>
                </ReviewActionPopover>
                <button
                  type="button"
                  className="secondary-button person-outliers__keys"
                  aria-haspopup="dialog"
                  aria-label="Tastenkürzel"
                  title="Tastenkürzel"
                  onClick={() => setShortcutsOpen(true)}
                >
                  <span aria-hidden="true">?</span>
                </button>
              </>
            ) : (
              <>
                {selectedWithSuggestion.length > 0 && (
                  <button
                    type="button"
                    className="primary-button"
                    disabled={disabled}
                    onClick={() => moveToSuggestion(selectedItems)}
                  >
                    {selectedItems.length === 1 && selectedItems[0].suggested_person_name
                      ? `Zu „${labelOf(selectedItems[0].suggested_person_name)}“ verschieben`
                      : `Vorschläge übernehmen (${selectedWithSuggestion.length})`}
                  </button>
                )}
                <button
                  type="button"
                  className={selectedWithSuggestion.length ? "secondary-button" : "primary-button"}
                  disabled={disabled}
                  onClick={() => setChooser({ targets: selectedItems })}
                >
                  Andere Person …
                </button>
                <ReviewActionPopover
                  label="Weitere Aktionen für die Auswahl"
                  triggerText="Weitere Aktionen"
                >
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={disabled}
                    onClick={() => request({ kind: "remove", targets: selectedItems })}
                  >
                    Aus Person entfernen
                  </button>
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={disabled}
                    onClick={() => request({ kind: "not_face", targets: selectedItems })}
                  >
                    Kein Gesicht
                  </button>
                </ReviewActionPopover>
                <button
                  type="button"
                  className="secondary-button"
                  disabled={disabled}
                  onClick={() => setToolbarSelection([])}
                >
                  Auswahl aufheben
                </button>
              </>
            )}
          </div>
          <ul
            ref={gridRef}
            className="person-outliers__grid"
            aria-label="Gesichter, unsicherste zuerst"
            onKeyDown={onKeyDown}
          >
            {items.map((item) => (
              <OutlierCard
                key={item.face_id}
                item={item}
                focused={item.face_id === currentFocus}
                selected={selected.has(item.face_id)}
                disabled={disabled}
                labelOf={labelOf}
                onFocus={() => setFocusedId(item.face_id)}
                onSelect={(on) =>
                  setSelected((current) => toggleSelection(current, item.face_id, on))
                }
                onOpen={(opener) => openPhoto(item, opener)}
              />
            ))}
          </ul>
        </>
      )}
      {data && items.length === 0 && groups.length === 0 && !pending && !resource.error && (
        <p className="person-outliers__empty">
          {total === 0 && !hasMore
            ? "Für diese Person gibt es keine Gesichter zu prüfen."
            : "Keine weiteren Gesichter in diesem Abschnitt."}
        </p>
      )}
      {hasMore && (
        <button
          type="button"
          className="secondary-button person-outliers__more"
          disabled={disabled || resource.loading}
          onClick={() => {
            wanted.current += OUTLIER_PAGE_SIZE;
            reload();
          }}
        >
          Weitere laden
        </button>
      )}
      {data && items.length > 0 && (
        <p className="person-outliers__scope">
          {items.length.toLocaleString("de-DE")} von {total.toLocaleString("de-DE")} geladen
        </p>
      )}
      <div className="person-outliers__links">
        <button
          type="button"
          className="secondary-button"
          onClick={() => onNavigateReview({ reviewView: "assignments", personId })}
        >
          Zu den möglichen Fehlern
        </button>
        <button
          type="button"
          className="secondary-button"
          onClick={() => onNavigateReview({ reviewView: "people", personId })}
        >
          Gesichter korrigieren
        </button>
      </div>

      {feedback && !feedback.error && (
        <p id={feedbackId} className="person-outliers__scope" role="status">
          {feedback.text}
        </p>
      )}
      {chooserDialog}
      {shortcutsOpen && (
        <div className="modal-backdrop">
          <DialogFrame
            title="Tastenkürzel"
            className="person-outliers__dialog"
            onClose={() => setShortcutsOpen(false)}
          >
            <dl className="person-outliers__shortcut-list">
              <dt>
                <kbd>J</kbd> / <kbd>K</kbd>
              </dt>
              <dd>Nächstes oder vorheriges Gesicht</dd>
              <dt>
                <kbd>Leertaste</kbd>
              </dt>
              <dd>Gesicht auswählen</dd>
              <dt>
                <kbd>M</kbd>
              </dt>
              <dd>Zu Vorschlägen verschieben</dd>
              <dt>
                <kbd>R</kbd>
              </dt>
              <dd>Aus Person entfernen</dd>
              <dt>
                <kbd>Eingabe</kbd>
              </dt>
              <dd>Originalfoto öffnen</dd>
              <dt>
                <kbd>Esc</kbd>
              </dt>
              <dd>Auswahl aufheben</dd>
            </dl>
            <p className="person-outliers__scope">
              Ohne Auswahl wirken M und R auf das aktive Gesicht.
            </p>
            <div className="person-outliers__dialog-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={() => setShortcutsOpen(false)}
              >
                Schließen
              </button>
            </div>
          </DialogFrame>
        </div>
      )}
      {confirmation && (
        <ConfirmActionDialog
          title={
            confirmation.group
              ? "Bestätigte Gesichter ändern?"
              : "Selbst zugeordnete Gesichter ändern?"
          }
          confirmLabel={
            confirmation.kind === "remove"
              ? "Trotzdem entfernen"
              : confirmation.kind === "not_face"
                ? "Trotzdem aussortieren"
                : "Trotzdem verschieben"
          }
          onClose={() => setConfirmation(undefined)}
          onConfirm={() => {
            const next = confirmation;
            setConfirmation(undefined);
            void apply(next);
          }}
        >
          <p>{confirmation.warning} Du kannst die Änderung danach rückgängig machen.</p>
        </ConfirmActionDialog>
      )}
      {gallery && (
        <FullscreenImageGallery
          images={[gallery.image]}
          activeIndex={0}
          onChange={() => undefined}
          onClose={closePhoto}
          onNavigateToCluster={(...target) => {
            setGallery(undefined);
            onNavigateToCluster(...target);
          }}
          sequence={{
            activeIndex: 0,
            length: 1,
            onChange: () => undefined,
            itemLabel: "Foto",
            highlightedFaceId: gallery.highlight,
          }}
        />
      )}
    </section>
  );
}

function OutlierCard({
  item,
  focused,
  selected,
  disabled,
  labelOf,
  onFocus,
  onSelect,
  onOpen,
}: {
  item: PersonOutlier;
  focused: boolean;
  selected: boolean;
  disabled: boolean;
  labelOf: (name: string) => string;
  onFocus: () => void;
  onSelect: (selected: boolean) => void;
  onOpen: (opener: HTMLElement) => void;
}) {
  const [missing, setMissing] = useState(false);
  const badge = outlierBadge(item);
  const suggestion = item.suggested_person_name ? labelOf(item.suggested_person_name) : undefined;
  return (
    <li
      className="person-outliers__card"
      data-face-id={item.face_id}
      tabIndex={focused ? 0 : -1}
      onFocus={onFocus}
      data-selected={selected || undefined}
      data-flagged={isFlagged(item) || undefined}
      data-decided={badge ? "" : undefined}
      aria-label={`Gesicht ${item.face_id}: ${item.reason}${badge ? `, ${badge}` : ""}`}
    >
      <button
        type="button"
        className="person-outliers__photo"
        disabled={disabled}
        tabIndex={-1}
        aria-label={`Originalfoto zu Gesicht ${item.face_id} öffnen`}
        onClick={(event) => onOpen(event.currentTarget)}
      >
        {missing ? (
          <span className="person-outliers__missing">Vorschau fehlt</span>
        ) : (
          <img
            src={faceCropUrl(item.face_id)}
            alt=""
            loading="lazy"
            onError={() => setMissing(true)}
          />
        )}
      </button>
      <label className="person-outliers__select">
        <input
          type="checkbox"
          checked={selected}
          disabled={disabled}
          onChange={(event) => onSelect(event.currentTarget.checked)}
          aria-label={`Gesicht ${item.face_id} auswählen`}
        />
      </label>
      {badge && (
        <span
          className="person-outliers__badge"
          title={
            badge === "Bestätigt"
              ? "Du hast diese Zuordnung bestätigt."
              : "Du hast dieses Gesicht selbst zugeordnet."
          }
        >
          {badge}
        </span>
      )}
      {item.reason_code !== "typical" && (
        <p className="person-outliers__reason" data-reason={item.reason_code}>
          {item.reason}
        </p>
      )}
      {suggestion && (
        <p className="person-outliers__suggestion">
          Vorschlag: <strong>{suggestion}</strong>
        </p>
      )}
    </li>
  );
}

/** The guessed core: what the groups were compared with, and one click to confirm it. */
function CoreCard({
  core,
  personName,
  disabled,
  emphasised,
  onConfirm,
}: {
  core: OutlierCore;
  personName: string;
  disabled: boolean;
  emphasised: boolean;
  onConfirm: (faces: ConfirmableFace[]) => void;
}) {
  const titleId = useId();
  const candidates = referenceCandidates(core.preview_faces);
  return (
    <section
      className="person-outliers__core"
      aria-labelledby={titleId}
      data-emphasised={emphasised || undefined}
    >
      <p className="person-outliers__core-hint" role="note">
        {coreHint(personName, core)}
      </p>
      <h3 id={titleId}>Als typisch verwendet</h3>
      <ul className="person-outliers__group-preview" aria-hidden="true">
        {core.preview_faces.slice(0, CORE_PREVIEW_COUNT).map((face) => (
          <li key={face.face_id}>
            <img
              src={faceCropUrl(face.face_id)}
              alt=""
              loading="lazy"
              onError={(event) => {
                event.currentTarget.hidden = true;
              }}
            />
          </li>
        ))}
      </ul>
      <button
        type="button"
        className="secondary-button"
        disabled={disabled || candidates.length === 0}
        aria-label={confirmDescription(personName, candidates.length, "core")}
        onClick={() => onConfirm(candidates)}
      >
        {confirmLabel(personName)}
      </button>
    </section>
  );
}

function GroupCard({
  group,
  personName,
  disabled,
  labelOf,
  onConfirm,
  onOpen,
  onMove,
  onOther,
  onRemove,
}: {
  group: CoreOutlierGroup;
  personName: string;
  disabled: boolean;
  labelOf: (name: string) => string;
  /** Offered while no face of the person is confirmed: this group may be the right side. */
  onConfirm?: (faces: ConfirmableFace[]) => void;
  onOpen: (face: PersonOutlier, opener: HTMLElement) => void;
  onMove: (targets: PersonOutlier[]) => void;
  onOther: (targets: PersonOutlier[]) => void;
  onRemove: (targets: PersonOutlier[]) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [deselected, setDeselected] = useState<ReadonlySet<number>>(new Set());
  const kept = group.faces.filter((face) => !deselected.has(face.face_id));
  const targets = groupTargets(group, deselected);
  const partial = deselected.size > 0 && kept.length < group.faces.length;
  const suggestion = group.suggested_person_name ? labelOf(group.suggested_person_name) : undefined;
  const count = partial ? ` (${kept.length.toLocaleString("de-DE")})` : "";
  const asOutlier = (id: number) =>
    groupTargets(group, new Set(group.face_ids.filter((other) => other !== id)))[0];
  const references = onConfirm ? referenceCandidates(group.faces) : [];
  return (
    <li className="person-outliers__group" data-has-suggestion={suggestion ? "" : undefined}>
      <ul className="person-outliers__group-preview" aria-hidden="true">
        {group.preview_face_ids.map((id) => (
          <li key={id}>
            <img
              src={faceCropUrl(id)}
              alt=""
              loading="lazy"
              onError={(event) => {
                event.currentTarget.hidden = true;
              }}
            />
          </li>
        ))}
      </ul>
      <div className="person-outliers__group-body">
        <p className="person-outliers__group-size">
          <strong>{groupSizeLabel(group.face_count)}</strong>
          {suggestion && (
            <span className="person-outliers__suggestion">
              Vorschlag: <strong>{suggestion}</strong>
            </span>
          )}
        </p>
        <p className="person-outliers__reason" data-reason="foreign_group">
          {group.reason}
        </p>
        {groupOutgrowsCore(group) && (
          <p className="person-outliers__group-hint" role="note">
            {GROUP_SIZE_HINT}
          </p>
        )}
        <div className="person-outliers__group-actions">
          <button
            type="button"
            className="secondary-button"
            aria-haspopup="dialog"
            onClick={() => setExpanded(true)}
          >
            Gesichter ansehen
          </button>
          {onConfirm && (
            <button
              type="button"
              className="secondary-button person-outliers__confirm"
              disabled={disabled || references.length === 0}
              aria-label={confirmDescription(personName, references.length, "group")}
              onClick={() => onConfirm(references)}
            >
              {confirmLabel(personName)}
            </button>
          )}
        </div>
        {expanded && (
          <div className="modal-backdrop">
            <DialogFrame
              title="Gesichter der Gruppe prüfen"
              className="person-outliers__dialog person-outliers__group-dialog"
              onClose={() => setExpanded(false)}
              headerActions={
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => setExpanded(false)}
                >
                  Schließen
                </button>
              }
            >
              <p className="person-outliers__scope" role="status">
                {faceWord(kept.length)} von {group.faces.length.toLocaleString("de-DE")} ausgewählt.
                Entferne das Häkchen bei Gesichtern, die in „{personName}“ bleiben sollen.
              </p>
              <ul className="person-outliers__group-faces">
                {group.faces.map((face) => (
                  <li key={face.face_id} data-kept={!deselected.has(face.face_id) || undefined}>
                    <button
                      type="button"
                      className="person-outliers__group-photo"
                      disabled={disabled}
                      aria-label={`Originalfoto zu Gesicht ${face.face_id} öffnen`}
                      onClick={(event) => onOpen(asOutlier(face.face_id), event.currentTarget)}
                    >
                      <img
                        src={faceCropUrl(face.face_id)}
                        alt=""
                        loading="lazy"
                        onError={(event) => {
                          event.currentTarget.hidden = true;
                        }}
                      />
                    </button>
                    <input
                      type="checkbox"
                      checked={!deselected.has(face.face_id)}
                      disabled={disabled}
                      aria-label={`Gesicht ${face.face_id} verschieben`}
                      onChange={(event) => {
                        const keep = event.currentTarget.checked;
                        setDeselected((current) => toggleSelection(current, face.face_id, !keep));
                      }}
                    />
                    {face.is_confirmed && (
                      <span className="person-outliers__badge person-outliers__badge--small">
                        Bestätigt
                      </span>
                    )}
                  </li>
                ))}
              </ul>
              <div className="person-outliers__group-actions">
                {suggestion && (
                  <button
                    type="button"
                    className="primary-button"
                    disabled={disabled || targets.length === 0}
                    onClick={() => onMove(targets)}
                  >
                    Zu „{suggestion}“ verschieben{count}
                  </button>
                )}
                <button
                  type="button"
                  className="secondary-button"
                  disabled={disabled || targets.length === 0}
                  onClick={() => onOther(targets)}
                >
                  Andere Person …{count}
                </button>
                <button
                  type="button"
                  className="secondary-button"
                  disabled={disabled || targets.length === 0}
                  onClick={() => onRemove(targets)}
                >
                  Aus „{personName}“ entfernen{count}
                </button>
              </div>
            </DialogFrame>
          </div>
        )}
      </div>
    </li>
  );
}

const faceWord = (count: number) =>
  `${count.toLocaleString("de-DE")} ${count === 1 ? "Gesicht" : "Gesichter"}`;

function PersonChooser({
  targets,
  personName,
  people,
  ready,
  busy,
  onClose,
  onChoose,
}: {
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
  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <section
        className="person-outliers__dialog"
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId}>Andere Person wählen</h2>
        <p className="person-outliers__scope">
          {faces(targets.length)} aus „{personLabel(personName)}“ verschieben. Gib einen Namen ein,
          um eine neue Person anzulegen.
        </p>
        <PersonAssignment
          people={people}
          peopleStatus={ready ? "ready" : "loading"}
          busy={busy}
          faceCount={targets.length}
          wholeGroup={false}
          explicitScope
          currentPersonName={personName}
          onRetry={() => void refreshPersons()}
          onAssign={onChoose}
        />
        <div className="person-outliers__dialog-actions">
          <button type="button" className="secondary-button" disabled={busy} onClick={onClose}>
            Abbrechen
          </button>
        </div>
      </section>
    </div>
  );
}
