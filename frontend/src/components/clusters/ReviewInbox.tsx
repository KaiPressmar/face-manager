import ReviewPlaceholder from "./ReviewPlaceholder";
import SearchField from "../shared/SearchField";
import { Icon } from "../shared/Icon";
import React, { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";

import {
  faceCropUrl,
  type PersonSuggestion,
  type PersonSuggestionDecision,
  type PersonSuggestionPhotoConflict,
  type PersonSuggestionSummary,
  type ReviewSuggestion,
} from "../../utils/api";
import { formatCount } from "../../utils/germanFormatting";
import { showActivity } from "../import/activityNavigation";
import { hasSuggestionFaces, type PersonSuggestionDetail } from "./usePersonSuggestionDetail";
import type { ReviewProposal } from "../../utils/navigation";
import {
  comparePersons,
  matchesPerson,
  usePersonLabeler,
  usePersonStore,
} from "../../utils/personNames";
import { PERSON_SORTS, type PersonSort } from "./ReviewPersonSort";
import "./review-person-filters.css";
import { PersonListTools, type GridSize } from "./PersonGridAppearance";
import ActionPopover from "../shared/ActionPopover";
import PersonAssignmentDialog from "./PersonAssignmentDialog";
import PersonBatchDismissals from "./PersonBatchDismissals";
import { useViewedFacePreviews } from "./useViewedFacePreviews";
import {
  SUGGESTION_ACTIVITY_ID,
  suggestionBlockerActivityId,
  useSuggestionActivity,
} from "./SuggestionActivity";
import "./review-workflow.css";
import "./review-inbox.css";

interface Props {
  openProposal?: ReviewProposal;
  onNavigateProposal: (target?: ReviewProposal) => void;
  /** Loaded pages of the list; their items carry previews, not every face. */
  personSuggestions: PersonSuggestionSummary[];
  /** Listed person suggestions in all, loaded or not. */
  personSuggestionTotal?: number;
  /** Further pages can be loaded. */
  morePersonSuggestions?: boolean;
  loadingMorePersonSuggestions?: boolean;
  loadMoreError?: string | null;
  /** Asks for at least `count` loaded person suggestions. */
  onLoadMorePersonSuggestions?: (count: number) => void;
  /** Search and sorting by person need the whole list. */
  onNeedAllPersonSuggestions?: (needed: boolean) => void;
  /** The opened person proposal read with all its faces. */
  openPersonSuggestion?: PersonSuggestionDetail;
  /** False while another view covers the inbox: it keeps its state but renders nothing (#317). */
  shown?: boolean;
  personScoped?: boolean;
  personId?: number;
  personLabel?: string;
  listTools?: React.ReactNode;
  reviewSuggestions: ReviewSuggestion[];
  busy: boolean;
  personSuggestionsBlocked: boolean;
  loading: boolean;
  pending: boolean;
  error: string | null;
  onRetry: () => Promise<void>;
  onOpenCluster: (clusterId: number) => void;
  onOpenFace?: (faceId: number, proposalToken: string, opener: HTMLButtonElement) => void;
  onAcceptSelectedPeople: (
    decisions: PersonSuggestionDecision[],
    onPhotoConflict: ReportPhotoConflict,
  ) => Promise<boolean>;
  reassignment?: Pick<
    React.ComponentProps<typeof PersonAssignmentDialog>,
    "people" | "peopleStatus" | "onRetry"
  > & {
    assign: (
      item: PersonSuggestion,
      selected: number[],
      name: string,
      targetId: number | null,
    ) => Promise<boolean>;
  };
  onDismissPerson: (item: PersonSuggestionSummary) => Promise<boolean>;
  onAcceptReview: (suggestions: ReviewSuggestion[]) => Promise<boolean>;
  onDismissReview: (item: ReviewSuggestion) => Promise<boolean>;
  onOpenNewFaces: () => void;
  canOpenNewFaces?: boolean;
}

const CARD_BATCH_SIZE = 18;
const FACE_BATCH_SIZE = 24;
type FaceStatus = "loaded" | "error";
type FaceLoads = Partial<Record<number, FaceStatus>>;
type FaceAttempts = Partial<Record<number, number>>;
type QueuePreviews = { loads: FaceLoads; attempts?: FaceAttempts };
type OpenFace = (id: number, opener: HTMLButtonElement) => void;
type ReportPhotoConflict = (conflict: PersonSuggestionPhotoConflict) => void;
type BatchConflict = { error: PersonSuggestionPhotoConflict; submittedKeys: ReadonlySet<string> };
const EMPTY_LOADS: FaceLoads = {};
const NO_EXCLUDED_FACES: ReadonlySet<number> = new Set();
const SAVING_REASON = "Die Änderung wird gespeichert. Danach kannst du weiter prüfen.";
const REFRESH_REASON =
  "Die Prüfdaten haben sich geändert. Sobald die Vorschläge aktualisiert sind, kannst du sie erneut prüfen.";
const LOAD_ERROR_REASON = "Lade die Vorschläge erneut, um die Prüfung fortzusetzen.";

const previewCropUrl = (id: number, attempt?: number) => faceCropUrl(id, attempt);

const uncertain = (item: PersonSuggestionSummary) =>
  item.proposal_kind === "hint" || !item.recommended;
const personKey = (item: Pick<PersonSuggestion, "cluster_id" | "proposal_token">) =>
  item.cluster_id + ":" + item.proposal_token;
const archiveKey = (item: ReviewSuggestion) =>
  JSON.stringify([
    item.library_id,
    item.cluster_id,
    item.review_status,
    item.face_count,
    item.support_count,
    item.preview_face_ids,
  ]);

function groupByPerson(suggestions: PersonSuggestionSummary[]) {
  const groups = new Map<number, PersonSuggestionSummary[]>();
  for (const suggestion of suggestions) {
    const group = groups.get(suggestion.person_id);
    if (group) group.push(suggestion);
    else groups.set(suggestion.person_id, [suggestion]);
  }
  return groups;
}

function selectedFaces(ids: number[], loads: FaceLoads, excluded: ReadonlySet<number>) {
  return ids.filter((id) => loads[id] === "loaded" && !excluded.has(id));
}

function selectedConflictFaces(
  conflict: PersonSuggestionPhotoConflict | undefined,
  selected: ReadonlySet<number>,
) {
  return new Set(conflict?.conflicts.filter((ids) => ids.every((id) => selected.has(id))).flat());
}

function focusFirstConflict(container: HTMLElement | null) {
  container?.querySelector<HTMLElement>("[data-review-conflict] input:enabled")?.focus();
}

function personDecision(
  item: Pick<PersonSuggestion, "cluster_id" | "person_id" | "proposal_token">,
  face_ids: number[],
  scope: PersonSuggestionDecision["scope"],
): PersonSuggestionDecision {
  return {
    cluster_id: item.cluster_id,
    person_id: item.person_id,
    proposal_token: item.proposal_token,
    face_ids,
    scope,
  };
}

interface FaceSelectionProps {
  ids: number[];
  loads: FaceLoads;
  excluded: ReadonlySet<number>;
  blocked: boolean;
  eager?: boolean;
  attempts?: FaceAttempts;
  conflictingFaces?: ReadonlySet<number>;
  onLoad: (id: number, status: FaceStatus) => void;
  onToggle?: (id: number) => void;
  onOpenFace?: OpenFace;
  reviewed?: ReadonlySet<number>;
}

const FaceSelection: React.FC<FaceSelectionProps> = ({
  ids,
  loads,
  excluded,
  blocked,
  eager,
  attempts,
  conflictingFaces,
  onLoad,
  onToggle,
  onOpenFace,
  reviewed,
}) => {
  const conflictLabel = useId();
  return (
    <div className="review-person-faces">
      {ids.map((id, index) => {
        const conflictId = conflictingFaces?.has(id) ? `${conflictLabel}-${id}` : undefined;
        const preview =
          loads[id] === "error" ? (
            <span className="review-person-face__unavailable">Vorschau nicht verfügbar</span>
          ) : (
            <img
              src={previewCropUrl(id, attempts?.[id])}
              alt={"Gesicht " + (index + 1)}
              data-preview-face={reviewed ? id : undefined}
              loading={eager ? "eager" : "lazy"}
              onLoad={(event) =>
                onLoad(id, event.currentTarget.naturalWidth > 0 ? "loaded" : "error")
              }
              onError={() => onLoad(id, "error")}
            />
          );
        return (
          <div
            className="review-person-face"
            key={id}
            data-review-face={id}
            tabIndex={-1}
            data-review-conflict={conflictId ? true : undefined}
            data-selected={
              Boolean(
                onToggle &&
                loads[id] === "loaded" &&
                !excluded.has(id) &&
                (!reviewed || reviewed.has(id)),
              ) || undefined
            }
          >
            {onOpenFace ? (
              <button
                type="button"
                className="review-person-face__open"
                aria-label={"Original zu Gesicht " + (index + 1) + " öffnen"}
                title="Originalfoto öffnen"
                disabled={blocked}
                onClick={(event) => onOpenFace(id, event.currentTarget)}
              >
                {preview}
                <span className="review-person-face__expand" aria-hidden="true">
                  ↗
                </span>
              </button>
            ) : (
              preview
            )}
            {onToggle && (
              <label className="review-person-face__select">
                <input
                  type="checkbox"
                  aria-label={"Gesicht " + (index + 1) + " auswählen"}
                  aria-describedby={conflictId}
                  checked={
                    loads[id] === "loaded" && !excluded.has(id) && (!reviewed || reviewed.has(id))
                  }
                  disabled={blocked || loads[id] !== "loaded"}
                  onChange={() => onToggle(id)}
                />
              </label>
            )}
            {conflictId && (
              <span className="review-person-face__conflict" id={conflictId}>
                Widerspruch
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
};

const ComparisonFaces: React.FC<{ ids: number[]; busy: boolean; onOpenFace?: OpenFace }> = ({
  ids,
  busy,
  onOpenFace,
}) => {
  if (!ids.length) return null;
  return (
    <div className="review-person-reference">
      <strong>Bestätigte Vergleichsfotos</strong>
      <div className="review-person-reference__photos">
        {ids.slice(0, 2).map((id, index) => {
          const label = "Vergleichsfoto " + (index + 1);
          const image = <img alt={label} loading="lazy" src={faceCropUrl(id)} />;
          return onOpenFace ? (
            <button
              type="button"
              aria-label={label + " öffnen"}
              key={id}
              disabled={busy}
              onClick={(event) => onOpenFace(id, event.currentTarget)}
            >
              {image}
            </button>
          ) : (
            <React.Fragment key={id}>{image}</React.Fragment>
          );
        })}
      </div>
    </div>
  );
};

const facesLabel = (count: number) => (count === 1 ? "1 Gesicht" : `${count} Gesichter`);
const archiveLabel = (item: ReviewSuggestion) =>
  item.review_status === "not_face" ? "Kein Gesicht" : "Unbekannte Person";

type Proposal =
  { kind: "person"; item: PersonSuggestionSummary } | { kind: "archive"; item: ReviewSuggestion };

/** A person proposal can be reviewed in detail only with all its faces. */
const reviewable = (proposal: Proposal | undefined): proposal is Proposal =>
  !!proposal && (proposal.kind === "archive" || hasSuggestionFaces(proposal.item));

const itemKey = (proposal: Proposal) =>
  proposal.kind === "person" ? personKey(proposal.item) : archiveKey(proposal.item);
const targetMatches = (proposal: Proposal, target: ReviewProposal) =>
  proposal.kind === target.kind && proposal.item.cluster_id === target.clusterId;

interface DetailProps {
  proposal: Proposal;
  current: Proposal | undefined;
  blocked: boolean;
  personSuggestionsBlocked: boolean;
  busy: boolean;
  loadError: string | null;
  conflicting: boolean;
  onClose: () => void;
  onRetry: Props["onRetry"];
  onRefresh: () => void;
  onOpenCluster: () => void;
  onOpenFace?: OpenFace;
  onAccept: Props["onAcceptSelectedPeople"];
  reassignment: Props["reassignment"];
  onAcceptReview: Props["onAcceptReview"];
  onDismiss: () => Promise<boolean>;
}

const ProposalDetail: React.FC<DetailProps> = ({
  proposal,
  current,
  blocked,
  personSuggestionsBlocked,
  busy,
  loadError,
  conflicting,
  onClose,
  onRetry,
  onRefresh,
  onOpenCluster,
  onOpenFace,
  onAccept,
  reassignment,
  onAcceptReview,
  onDismiss,
}) => {
  const labelOf = usePersonLabeler();
  const person = proposal.kind === "person" ? proposal.item : undefined;
  const archive = proposal.kind === "archive" ? proposal.item : undefined;
  const allIds = person?.face_ids ?? archive?.preview_face_ids ?? [];
  const titleRef = useRef<HTMLHeadingElement>(null);
  const detailRef = useRef<HTMLElement>(null);
  const candidatesHeadingRef = useRef<HTMLHeadingElement>(null);
  const candidatesRef = useRef<HTMLDivElement>(null);
  const jumpToConflictRef = useRef<HTMLButtonElement>(null);
  const [visibleCount, setVisibleCount] = useState(FACE_BATCH_SIZE);
  const [loads, setLoads] = useState<FaceLoads>({});
  const [excluded, setExcluded] = useState<ReadonlySet<number>>(
    () => new Set(allIds.slice(FACE_BATCH_SIZE)),
  );
  const [attempts, setAttempts] = useState<Record<number, number>>({});
  const [saving, setSaving] = useState(false);
  const [changingPerson, setChangingPerson] = useState(false);
  const [failed, setFailed] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [photoConflict, setPhotoConflict] = useState<PersonSuggestionPhotoConflict>();
  const previewViews = useViewedFacePreviews(candidatesRef, !!person);
  const [marked, setMarked] = useState<ReadonlySet<number>>(NO_EXCLUDED_FACES);
  const reviewed = new Set([...previewViews, ...marked]);
  const reasonId = useId();
  const ids = allIds.slice(0, visibleCount);
  const selected = selectedFaces(ids, loads, excluded).filter((id) => reviewed.has(id));
  const seen = ids.filter((id) => reviewed.has(id) && loads[id] === "loaded");
  const unavailable = ids.filter((id) => loads[id] === "error");
  const waitingForSelection = ids.some((id) => !loads[id] && !excluded.has(id));
  const conflictingFaces = selectedConflictFaces(photoConflict, new Set(selected));
  const completeArchive =
    !!archive && archive.face_count > 0 && archive.face_count === allIds.length;
  const stale = !current || itemKey(current) !== itemKey(proposal);
  const personActionUnavailable = !!person && personSuggestionsBlocked;
  const disabled = blocked || personActionUnavailable || saving || stale || conflicting || retrying;
  const canAssign =
    !disabled && !!person?.proposal_token && !conflictingFaces.size && selected.length > 0;
  const canFile = !disabled && completeArchive && allIds.every((id) => loads[id] === "loaded");
  let assignReason: string | undefined;
  if (person && !canAssign) {
    if (busy || saving) assignReason = SAVING_REASON;
    else if (retrying) assignReason = "Warte, bis die Vorschläge neu geladen sind.";
    else if (loadError) assignReason = LOAD_ERROR_REASON;
    else if (personActionUnavailable) assignReason = REFRESH_REASON;
    else if (stale)
      assignReason = current
        ? "Lade den aktuellen Vorschlag, um die Zuordnung zu prüfen."
        : "Diese Zuordnung braucht einen neuen Vorschlag. Prüfe die aktualisierte Liste.";
    else if (conflicting) assignReason = "Öffne die Gesichtsgruppe, um den Widerspruch zu prüfen.";
    else if (!person.proposal_token) assignReason = LOAD_ERROR_REASON;
    else if (conflictingFaces.size) assignReason = "Passe die markierte Auswahl an.";
    else if (waitingForSelection && !seen.length) assignReason = "Vorschauen werden geladen …";
    else if (!seen.length && unavailable.length)
      assignReason = "Lade die fehlenden Vorschauen erneut.";
    else assignReason = "Prüfe und markiere mindestens ein Gesicht.";
  }

  useLayoutEffect(() => titleRef.current?.focus({ preventScroll: true }), []);
  useLayoutEffect(() => {
    if (photoConflict) jumpToConflictRef.current?.focus({ preventScroll: true });
  }, [photoConflict]);

  const retryList = async (trigger: HTMLButtonElement) => {
    setRetrying(true);
    try {
      await onRetry();
    } finally {
      setRetrying(false);
      requestAnimationFrame(() => {
        if (document.activeElement === document.body || document.activeElement === trigger) {
          (trigger.isConnected ? trigger : titleRef.current)?.focus({ preventScroll: true });
        }
      });
    }
  };

  const retryPreviews = () => {
    candidatesHeadingRef.current?.focus({ preventScroll: true });
    setExcluded((previous) => new Set([...previous, ...unavailable]));
    setLoads((previous) => {
      const next = { ...previous };
      unavailable.forEach((id) => delete next[id]);
      return next;
    });
    setAttempts((previous) => {
      const next = { ...previous };
      unavailable.forEach((id) => {
        next[id] = (next[id] ?? 0) + 1;
      });
      return next;
    });
  };

  const showMoreFaces = () => {
    const next = allIds[visibleCount];
    setVisibleCount((count) => count + FACE_BATCH_SIZE);
    requestAnimationFrame(() => {
      const tile = detailRef.current?.querySelector<HTMLElement>(`[data-review-face="${next}"]`);
      (tile?.querySelector<HTMLElement>("button:not(:disabled)") ?? tile)?.focus();
    });
  };

  const save = async (action: (onPhotoConflict: ReportPhotoConflict) => Promise<boolean>) => {
    if (disabled) return;
    setSaving(true);
    setFailed(false);
    let hasPhotoConflict = false;
    try {
      if (
        await action((conflict) => {
          hasPhotoConflict = true;
          setChangingPerson(false);
          setPhotoConflict(conflict);
        })
      )
        onClose();
      else if (!hasPhotoConflict) setFailed(true);
    } catch {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section
      ref={detailRef}
      className="review-person-detail"
      aria-label={person ? "Gruppe prüfen" : "Ablagevorschlag prüfen"}
      onKeyDown={(event) => {
        if (event.defaultPrevented || event.key !== "Escape" || saving || changingPerson) return;
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }}
    >
      <button
        className="review-person-detail__back"
        type="button"
        disabled={saving}
        onClick={onClose}
      >
        <span aria-hidden="true">← </span>Zu den Vorschlägen
      </button>
      <header>
        <h2 ref={titleRef} tabIndex={-1}>
          {person
            ? `Gehören diese Gesichter zu „${labelOf(person.person_name)}“?`
            : `Als „${archiveLabel(archive!)}“ ablegen`}
        </h2>
        {person && uncertain(person) && (
          <p className="review-person-detail__uncertain">
            Unsicherer Vorschlag · Vergleiche die Gesichter und wähle nur die passenden aus.
          </p>
        )}
        <p>{person ? facesLabel(allIds.length) : facesLabel(archive!.face_count)}</p>
      </header>
      {(loadError || retrying) && (
        <div className="review-workflow-feedback">
          <span role={retrying ? "status" : "alert"}>
            {retrying ? "Vorschläge werden neu geladen …" : loadError}
          </span>
          <button
            type="button"
            className="secondary-button"
            disabled={busy || saving || retrying}
            onClick={(event) => void retryList(event.currentTarget)}
          >
            Erneut laden
          </button>
        </div>
      )}
      {!loadError && !retrying && (stale || failed || conflicting) && (
        <div className="review-workflow-feedback" role="alert">
          <span>
            {stale
              ? "Der Vorschlag hat sich geändert."
              : conflicting
                ? "Widersprüchliche Vorschläge. Prüfe die Gesichtsgruppe einzeln."
                : "Die Änderung konnte nicht gespeichert werden."}
          </span>
          {(stale || failed) && (
            <button
              type="button"
              className="secondary-button"
              disabled={blocked || saving}
              onClick={() => {
                setFailed(false);
                onRefresh();
              }}
            >
              {current && stale ? "Aktuellen Vorschlag laden" : "Vorschläge neu laden"}
            </button>
          )}
        </div>
      )}
      {!stale && conflictingFaces.size > 0 && (
        <div className="review-workflow-feedback">
          <span role="alert">{photoConflict?.message}</span>
          <button
            ref={jumpToConflictRef}
            type="button"
            className="secondary-button"
            disabled={disabled}
            onClick={() => focusFirstConflict(detailRef.current)}
          >
            Ersten Widerspruch anzeigen
          </button>
        </div>
      )}
      <div className="review-person-detail__evidence">
        {person && (
          <ComparisonFaces
            ids={person.reference_face_ids}
            busy={disabled}
            onOpenFace={onOpenFace}
          />
        )}
        <div ref={candidatesRef}>
          <h3 ref={candidatesHeadingRef} tabIndex={-1}>
            {person ? "Gesichter zum Prüfen" : "Gesichter in der Gruppe"}
          </h3>
          {archive && !completeArchive && (
            <p className="review-person-detail__hint">
              Öffne die Gesichtsgruppe, um alle Gesichter zu prüfen.
            </p>
          )}
          <FaceSelection
            ids={ids}
            loads={loads}
            excluded={excluded}
            blocked={disabled}
            eager
            attempts={attempts}
            conflictingFaces={conflictingFaces}
            onLoad={(id, status) =>
              setLoads((currentLoads) =>
                currentLoads[id] === status ? currentLoads : { ...currentLoads, [id]: status },
              )
            }
            onToggle={
              person
                ? (id) => {
                    if (!reviewed.has(id)) {
                      setMarked((before) => new Set([...before, id]));
                      setExcluded((before) => {
                        const next = new Set(before);
                        next.delete(id);
                        return next;
                      });
                      return;
                    }
                    setExcluded((before) => {
                      const next = new Set(before);
                      if (next.has(id)) next.delete(id);
                      else next.add(id);
                      return next;
                    });
                  }
                : undefined
            }
            reviewed={person ? reviewed : undefined}
            onOpenFace={onOpenFace}
          />
          <div className="review-person-detail__selection-tools">
            {unavailable.length > 0 && (
              <button
                type="button"
                className="secondary-button"
                disabled={disabled}
                onClick={retryPreviews}
              >
                Fehlende Vorschauen erneut laden
              </button>
            )}
            {visibleCount < allIds.length && (
              <button
                type="button"
                className="secondary-button"
                disabled={disabled}
                onClick={showMoreFaces}
              >
                Weitere Gesichter anzeigen
              </button>
            )}
          </div>
        </div>
      </div>
      <footer className="review-person-detail__actions">
        {person && (
          <>
            <button
              type="button"
              className="primary-button"
              disabled={!canAssign}
              aria-describedby={assignReason ? reasonId : undefined}
              onClick={() => {
                setExcluded(new Set(allIds.filter((id) => !selected.includes(id))));
                void save((onPhotoConflict) =>
                  onAccept([personDecision(person, selected, "detail")], onPhotoConflict),
                );
              }}
            >
              {selected.length === 1
                ? "1 ausgewähltes Gesicht zuordnen"
                : selected.length > 1
                  ? `${selected.length} ausgewählte Gesichter zuordnen`
                  : "Gesichter zuordnen"}
            </button>
            {reassignment && hasSuggestionFaces(person) && (
              <>
                <button
                  type="button"
                  className="secondary-button"
                  disabled={!canAssign}
                  aria-haspopup="dialog"
                  onClick={() => {
                    // Freeze the reviewed subset before more previews can enter the viewport.
                    setExcluded(new Set(allIds.filter((id) => !selected.includes(id))));
                    setFailed(false);
                    setChangingPerson(true);
                  }}
                >
                  Andere Person wählen
                </button>
                {changingPerson && (
                  <PersonAssignmentDialog
                    people={reassignment.people}
                    peopleStatus={reassignment.peopleStatus}
                    busy={saving}
                    faceCount={saving || canAssign ? selected.length : 0}
                    wholeGroup={false}
                    explicitScope
                    onRetry={reassignment.onRetry}
                    error={
                      saving
                        ? undefined
                        : (assignReason ??
                          (failed
                            ? "Die Änderung konnte nicht gespeichert werden. Versuche es erneut."
                            : undefined))
                    }
                    onClose={() => setChangingPerson(false)}
                    onAssign={(name, targetId) => {
                      if (!canAssign) return;
                      void save((onConflict) =>
                        targetId === person.person_id
                          ? onAccept([personDecision(person, selected, "detail")], onConflict)
                          : reassignment.assign(person, selected, name, targetId),
                      );
                    }}
                  />
                )}
              </>
            )}
            {selected.length > 0 && (
              <button
                type="button"
                className="secondary-button"
                disabled={disabled}
                onClick={() => {
                  candidatesHeadingRef.current?.focus({ preventScroll: true });
                  setExcluded(new Set(allIds));
                }}
              >
                Auswahl aufheben
              </button>
            )}
          </>
        )}
        {archive && completeArchive && !conflicting && (
          <button
            type="button"
            className="primary-button"
            disabled={!canFile}
            onClick={() => void save(() => onAcceptReview([archive]))}
          >
            Als „{archiveLabel(archive)}“ ablegen
          </button>
        )}
        {archive && (
          <button
            type="button"
            className="secondary-button"
            disabled={saving}
            onClick={onOpenCluster}
          >
            Gesichtsgruppe öffnen
          </button>
        )}
        <ActionPopover label="Weitere Vorschlagsaktionen" triggerText="…">
          {person && seen.length > 0 && (seen.length > selected.length || waitingForSelection) && (
            <button
              type="button"
              className="secondary-button"
              disabled={disabled}
              onClick={() => setExcluded(new Set(allIds.filter((id) => !seen.includes(id))))}
            >
              Gesehene Gesichter auswählen
            </button>
          )}
          {person && (
            <button
              type="button"
              className="secondary-button"
              disabled={saving}
              onClick={onOpenCluster}
            >
              Gesichtsgruppe öffnen
            </button>
          )}
          <button
            type="button"
            className="secondary-button"
            disabled={disabled}
            aria-describedby={person && disabled ? reasonId : undefined}
            onClick={() => void save(onDismiss)}
          >
            {person ? "Zuordnung ablehnen" : "Aussortieren ablehnen"}
          </button>
        </ActionPopover>
        {person && (
          <p role="status">
            {allIds.length > seen.length && (
              <>
                <span className="review-inbox__quantity">
                  {facesLabel(allIds.length - seen.length)}
                </span>
                {" noch nicht gesehen"}
              </>
            )}
            {assignReason && (
              <span id={reasonId} className="review-action-reason">
                {assignReason}
              </span>
            )}
          </p>
        )}
      </footer>
    </section>
  );
};

function QueuePhotos({
  ids,
  loads,
  attempts,
  onLoad,
}: {
  ids: number[];
  loads: FaceLoads;
  attempts?: FaceAttempts;
  onLoad: (id: number, status: FaceStatus) => void;
}) {
  return (
    <span className="review-queue-row__photos" aria-hidden="true">
      {Array.from(new Set(ids)).map((id) =>
        loads[id] === "error" ? (
          <span className="review-queue-row__placeholder" key={id}>
            –
          </span>
        ) : (
          <img
            key={id}
            alt=""
            loading="lazy"
            src={previewCropUrl(id, attempts?.[id])}
            onLoad={(event) =>
              onLoad(id, event.currentTarget.naturalWidth > 0 ? "loaded" : "error")
            }
            onError={() => onLoad(id, "error")}
          />
        ),
      )}
      {ids.length === 0 && <span className="review-queue-row__placeholder">–</span>}
    </span>
  );
}

const ReviewInbox: React.FC<Props> = ({
  openProposal,
  onNavigateProposal,
  personSuggestions,
  personSuggestionTotal,
  morePersonSuggestions = false,
  loadingMorePersonSuggestions = false,
  loadMoreError,
  onLoadMorePersonSuggestions,
  onNeedAllPersonSuggestions,
  openPersonSuggestion,
  shown = true,
  personScoped,
  personId,
  personLabel,
  listTools,
  reviewSuggestions,
  busy,
  personSuggestionsBlocked,
  loading,
  pending,
  error,
  onRetry,
  onOpenCluster,
  onOpenFace,
  onAcceptSelectedPeople,
  reassignment,
  onDismissPerson,
  onAcceptReview,
  onDismissReview,
  onOpenNewFaces,
  canOpenNewFaces = false,
}) => {
  const labelOf = usePersonLabeler();
  const { index } = usePersonStore();
  const activity = useSuggestionActivity();
  const waitingForImport = activity?.state === "waiting" && activity.reason === "import";
  const blockingImport = suggestionBlockerActivityId(activity, "groups");
  const [personSearch, setPersonSearch] = useState("");
  const [previewSize, setPreviewSize] = useState<GridSize>("standard");
  const [personSort, setPersonSort] = useState<PersonSort>("default");
  const [visiblePersonCount, setVisiblePersonCount] = useState(CARD_BATCH_SIZE);
  const [visibleReviewCount, setVisibleReviewCount] = useState(CARD_BATCH_SIZE);
  const [visibleBatchPersonCount, setVisibleBatchPersonCount] = useState(CARD_BATCH_SIZE);
  const [previewsByKey, setPreviewsByKey] = useState<Record<string, QueuePreviews>>({});
  const [batch, setBatch] = useState<ReviewProposal["kind"] | null>(null);
  const [batchPersonId, setBatchPersonId] = useState<number | null>(null);
  const [marks, setMarks] = useState<ReadonlySet<string>>(new Set());
  const [batchExclusions, setBatchExclusions] = useState<Record<string, ReadonlySet<number>>>({});
  const [batchConflict, setBatchConflict] = useState<BatchConflict>();
  const [detailSnapshot, setDetailSnapshot] = useState<Proposal | undefined>();
  const rootRef = useRef<HTMLDivElement>(null);
  const queueRef = useRef<HTMLDivElement>(null);
  const batchRef = useRef<HTMLElement>(null);
  const jumpToConflictRef = useRef<HTMLButtonElement>(null);
  const loadMoreRef = useRef<HTMLButtonElement>(null);
  /** Row to focus once „Weitere … anzeigen“ has loaded the next page. */
  const pendingQueueFocus = useRef<number | null>(null);
  const returnToBatchOpener = useRef<string | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const openerRef = useRef<{
    button: HTMLButtonElement;
    next: HTMLButtonElement | undefined;
    scrollTop: number;
  } | null>(null);
  const wasOpen = useRef(false);
  const batchReasonId = useId();
  const batchConflictReasonId = useId();

  const personGroups = useMemo(() => groupByPerson(personSuggestions), [personSuggestions]);
  const query = personSearch.trim();
  const groupedOrder = useMemo(() => {
    const groups = [...personGroups.values()]
      .map((items) => ({
        items,
        person: index.find(items[0].person_name) ?? { name: items[0].person_name },
      }))
      .filter(({ person }) => !query || matchesPerson(person, query));
    if (personSort !== "default") {
      const direction = personSort === "asc" ? 1 : -1;
      groups.sort(
        (left, right) =>
          direction * comparePersons({ name: left.person.name }, { name: right.person.name }),
      );
    }
    return groups.flatMap(({ items }) => items);
  }, [index, personGroups, personSort, query]);
  const proposals = useMemo<Proposal[]>(
    () => [
      ...personSuggestions.map((item): Proposal => ({ kind: "person", item })),
      ...(personScoped
        ? []
        : reviewSuggestions.map((item): Proposal => ({ kind: "archive", item }))),
    ],
    [personSuggestions, personScoped, reviewSuggestions],
  );
  const conflictingIds = useMemo(() => {
    const personIds = new Set(personSuggestions.map((item) => item.cluster_id));
    return new Set(
      reviewSuggestions
        .filter((item) => personIds.has(item.cluster_id))
        .map((item) => item.cluster_id),
    );
  }, [personSuggestions, reviewSuggestions]);

  const blocked = busy || !!error;
  const personQueue =
    batchPersonId === null ? groupedOrder : (personGroups.get(batchPersonId) ?? []);
  const visibleCount = batchPersonId === null ? visiblePersonCount : visibleBatchPersonCount;
  const shownPeople = personQueue.slice(0, visibleCount);
  const shownPersonGroups = groupByPerson(shownPeople);
  const batchPerson = batchPersonId === null ? undefined : personGroups.get(batchPersonId)?.[0];
  const shownArchive = personScoped || query ? [] : reviewSuggestions.slice(0, visibleReviewCount);
  // The list is ordered by person: only the person loaded last can continue on the next page.
  const lastLoadedPersonId = personSuggestions[personSuggestions.length - 1]?.person_id;
  const partialPersonId = morePersonSuggestions ? lastLoadedPersonId : undefined;
  const queueContinues =
    morePersonSuggestions &&
    (batchPersonId === null ? !query : batchPersonId === lastLoadedPersonId);
  const canShowMorePeople = visibleCount < personQueue.length || queueContinues;
  const listedCurrent = openProposal
    ? proposals.find((proposal) => targetMatches(proposal, openProposal))
    : undefined;
  const openedPerson =
    openProposal?.kind === "person" &&
    openPersonSuggestion &&
    openPersonSuggestion.status !== "idle"
      ? openPersonSuggestion
      : undefined;
  // An opened person proposal is read on its own with all its faces; the list row only tells whether it is current.
  const current: Proposal | undefined = !openedPerson
    ? listedCurrent
    : openedPerson.status === "ready" && openedPerson.item
      ? { kind: "person", item: openedPerson.item }
      : openedPerson.status === "missing"
        ? undefined
        : listedCurrent;
  const snapshotMatches =
    openProposal &&
    detailSnapshot &&
    targetMatches(detailSnapshot, openProposal) &&
    reviewable(detailSnapshot);
  const detail = snapshotMatches ? detailSnapshot : reviewable(current) ? current : undefined;

  useLayoutEffect(() => {
    if (!openProposal) {
      if (detailSnapshot) setDetailSnapshot(undefined);
    } else if (
      reviewable(current) &&
      (!detailSnapshot ||
        !targetMatches(detailSnapshot, openProposal) ||
        !reviewable(detailSnapshot))
    ) {
      setDetailSnapshot(current);
    }
  }, [openProposal, current, detailSnapshot]);

  // Search and sorting by person must see every suggestion, not just the loaded pages.
  const needsAll = !personScoped && (!!query || personSort !== "default");
  useEffect(() => {
    onNeedAllPersonSuggestions?.(needsAll);
  }, [needsAll, onNeedAllPersonSuggestions]);
  useEffect(() => () => onNeedAllPersonSuggestions?.(false), [onNeedAllPersonSuggestions]);

  const requestMorePeople = () =>
    onLoadMorePersonSuggestions?.(personSuggestions.length + CARD_BATCH_SIZE);
  // Fetch the next page shortly before the shown rows run out, so „Weitere … anzeigen“ answers at once.
  const prefetchMore =
    queueContinues &&
    !loadMoreError &&
    !loadingMorePersonSuggestions &&
    visibleCount + CARD_BATCH_SIZE > personQueue.length;
  useEffect(() => {
    const button = loadMoreRef.current;
    if (!prefetchMore || !button || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) requestMorePeople();
      },
      { rootMargin: "400px 0px" },
    );
    observer.observe(button);
    return () => observer.disconnect();
    // requestMorePeople only reads the current length.
  }, [prefetchMore, personSuggestions.length]);

  useLayoutEffect(() => {
    const index = pendingQueueFocus.current;
    if (index === null) return;
    const next = personQueue[index];
    if (!next) {
      if (!queueContinues || loadMoreError) pendingQueueFocus.current = null;
      return;
    }
    pendingQueueFocus.current = null;
    focusQueueRow(`person:${next.cluster_id}:${next.person_id}`);
  });

  useLayoutEffect(() => {
    if (batch) batchRef.current?.focus();
    else if (returnToBatchOpener.current !== null) {
      const opener = queueRef.current?.querySelector<HTMLButtonElement>(
        `button[data-batch-opener="${returnToBatchOpener.current}"]:not(:disabled)`,
      );
      (opener ?? headingRef.current)?.focus();
      returnToBatchOpener.current = null;
    }
  }, [batch, batchPersonId]);

  useLayoutEffect(() => {
    if (batchConflict) jumpToConflictRef.current?.focus({ preventScroll: true });
  }, [batchConflict]);

  useLayoutEffect(() => {
    const opening = Boolean(openProposal);
    if (opening === wasOpen.current) return;
    wasOpen.current = opening;
    const scroller = rootRef.current?.closest<HTMLElement>(".page-content");
    if (opening) {
      scroller?.scrollTo({ top: 0 });
      return;
    }
    const opener = openerRef.current;
    openerRef.current = null;
    if (!opener) return;
    const frame = window.requestAnimationFrame(() => {
      if (!rootRef.current?.getClientRects().length || rootRef.current.closest("[inert]")) return;
      scroller?.scrollTo({ top: opener.scrollTop });
      const focus = [opener.button, opener.next, headingRef.current].find(
        (node) =>
          node?.isConnected && node.getClientRects().length > 0 && !node.matches(":disabled"),
      );
      focus?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [openProposal]);

  useEffect(() => {
    const keys = new Set(proposals.map(itemKey));
    setPreviewsByKey((current) => {
      const kept = Object.entries(current).filter(([key]) => keys.has(key));
      return kept.length === Object.keys(current).length ? current : Object.fromEntries(kept);
    });
    setMarks((currentMarks) => {
      const kept = [...currentMarks].filter((key) => keys.has(key));
      return kept.length === currentMarks.size ? currentMarks : new Set(kept);
    });
    setBatchExclusions((current) => {
      const kept = Object.entries(current).filter(([key]) => keys.has(key));
      return kept.length === Object.keys(current).length ? current : Object.fromEntries(kept);
    });
  }, [proposals]);

  const faceLoaded = (key: string, id: number, status: FaceStatus) => {
    setPreviewsByKey((current) =>
      current[key]?.loads[id] === status
        ? current
        : {
            ...current,
            [key]: { ...current[key], loads: { ...current[key]?.loads, [id]: status } },
          },
    );
  };

  const retryBatchPreviews = (key: string, failedIds: number[]) => {
    setPreviewsByKey((current) => {
      const loads = { ...current[key]?.loads };
      const attempts = { ...current[key]?.attempts };
      failedIds.forEach((id) => {
        delete loads[id];
        attempts[id] = (attempts[id] ?? 0) + 1;
      });
      return { ...current, [key]: { loads, attempts } };
    });
    setMarks((current) => {
      if (!current.has(key)) return current;
      const next = new Set(current);
      next.delete(key);
      return next;
    });
  };

  const batchEligible = (proposal: Proposal) => {
    const { item } = proposal;
    if (!item.recommended || conflictingIds.has(item.cluster_id)) return false;
    return proposal.kind === "person"
      ? proposal.item.proposal_kind !== "hint" &&
          !!proposal.item.proposal_token &&
          proposal.item.preview_face_ids.length > 0
      : item.face_count > 0 && item.face_count === item.preview_face_ids.length;
  };
  const markable = (proposal: Proposal, ids: number[]) => {
    const loads = previewsByKey[itemKey(proposal)]?.loads;
    return ids.length > 0 && batchEligible(proposal) && ids.every((id) => loads?.[id] === "loaded");
  };

  const peopleInBatch = shownPeople.filter((item) => batchEligible({ kind: "person", item }));
  const chosenPeople = peopleInBatch.flatMap((item) => {
    const proposal = { kind: "person", item } as const;
    const ids = item.preview_face_ids;
    const key = personKey(item);
    if (!marks.has(key) || !markable(proposal, ids)) return [];
    const included = ids.filter((id) => !batchExclusions[key]?.has(id));
    return included.length ? [personDecision(item, included, "preview")] : [];
  });
  const chosenArchive = shownArchive.filter(
    (item) =>
      marks.has(archiveKey(item)) && markable({ kind: "archive", item }, item.preview_face_ids),
  );
  const readyBatchKeys =
    batch === "person"
      ? peopleInBatch
          .filter((item) => markable({ kind: "person", item }, item.preview_face_ids))
          .map(personKey)
      : shownArchive
          .filter((item) => markable({ kind: "archive", item }, item.preview_face_ids))
          .map(archiveKey);
  const conflictingFaces = selectedConflictFaces(
    batchConflict?.error,
    new Set(
      chosenPeople
        .filter((item) => batchConflict?.submittedKeys.has(personKey(item)))
        .flatMap((item) => item.face_ids),
    ),
  );
  const activePhotoConflict = conflictingFaces.size > 0 ? batchConflict?.error : undefined;
  const chosenCount = batch === "person" ? chosenPeople.length : chosenArchive.length;
  const chosenFaces =
    batch === "person"
      ? chosenPeople.reduce((count, item) => count + item.face_ids.length, 0)
      : chosenArchive.reduce((count, item) => count + item.face_count, 0);
  let batchBlockReason: string | undefined;
  if (batch === "person") {
    if (busy) batchBlockReason = SAVING_REASON;
    else if (error) batchBlockReason = LOAD_ERROR_REASON;
    else if (personSuggestionsBlocked) batchBlockReason = REFRESH_REASON;
    else if (!chosenCount)
      batchBlockReason = readyBatchKeys.length
        ? "Markiere einen Vorschlag und wähle mindestens ein Gesicht aus."
        : "Warte auf die Vorschauen oder lade fehlende Vorschauen erneut.";
  }

  const show = (proposal: Proposal, button: HTMLButtonElement) => {
    const buttons = Array.from(
      queueRef.current?.querySelectorAll<HTMLButtonElement>("button[data-proposal-open]") ?? [],
    );
    const index = buttons.indexOf(button);
    openerRef.current = {
      button,
      next: buttons[index + 1] ?? buttons[index - 1],
      scrollTop: rootRef.current?.closest<HTMLElement>(".page-content")?.scrollTop ?? 0,
    };
    setDetailSnapshot(reviewable(proposal) ? proposal : undefined);
    onNavigateProposal({ kind: proposal.kind, clusterId: proposal.item.cluster_id });
  };
  const toggleBatch = (kind: ReviewProposal["kind"], personId: number | null = null) => {
    if (batch === kind)
      returnToBatchOpener.current = batchPersonId === null ? kind : `person-${batchPersonId}`;
    setMarks(new Set());
    setBatchExclusions({});
    setBatchConflict(undefined);
    setBatch(batch === kind ? null : kind);
    setBatchPersonId(batch === kind ? null : personId);
    setVisibleBatchPersonCount(CARD_BATCH_SIZE);
  };

  const toggleBatchFace = (key: string, id: number) => {
    setBatchExclusions((current) => {
      const excluded = new Set(current[key]);
      if (excluded.has(id)) excluded.delete(id);
      else excluded.add(id);
      return { ...current, [key]: excluded };
    });
  };

  const focusQueueRow = (anchor: string) =>
    requestAnimationFrame(() => {
      const next = queueRef.current?.querySelector<HTMLElement>(
        `[data-suggestion-anchor="${anchor}"]`,
      );
      (
        next?.querySelector<HTMLElement>("button:not(:disabled), input:not(:disabled)") ?? next
      )?.focus();
    });

  const row = (proposal: Proposal, groupPosition?: number) => {
    const { item } = proposal;
    const person = proposal.kind === "person" ? proposal.item : undefined;
    const archive = proposal.kind === "archive" ? proposal.item : undefined;
    const key = itemKey(proposal);
    const inBatch = batch === proposal.kind && batchEligible(proposal);
    const personBatch = inBatch && person;
    const selectionBlocked = blocked || (!!person && personSuggestionsBlocked);
    const ids = item.preview_face_ids;
    const previews = previewsByKey[key];
    const loads = previews?.loads ?? EMPTY_LOADS;
    const failedIds = inBatch ? ids.filter((id) => loads[id] === "error") : [];
    const pending = inBatch && ids.some((id) => !loads[id]);
    const previewIds = inBatch
      ? ids
      : person
        ? [...person.reference_face_ids.slice(0, 1), ...ids.slice(0, 2)]
        : ids.slice(0, 3);
    const label = person ? labelOf(person.person_name) : archiveLabel(archive!);
    const position = groupPosition === undefined ? "" : ` ${groupPosition}`;
    const anchor = person
      ? `person:${item.cluster_id}:${person.person_id}`
      : `archive:${item.cluster_id}`;
    const previewStatusId = `review-preview-${anchor}`;
    const summary = conflictingIds.has(item.cluster_id)
      ? "Widersprüchliche Vorschläge"
      : person && uncertain(person)
        ? `Unsicherer Vorschlag · ${facesLabel(person.face_count)}`
        : inBatch && person
          ? `${facesLabel(ids.length)} in der Vorschau`
          : facesLabel(item.face_count);
    const contents = (
      <>
        {!personBatch && (
          <QueuePhotos
            ids={previewIds}
            loads={loads}
            attempts={previews?.attempts}
            onLoad={(id, status) => faceLoaded(key, id, status)}
          />
        )}
        <span className="review-queue-row__text">
          <strong>
            {groupPosition === undefined ? label : `Gruppe ${formatCount(groupPosition)}`}
          </strong>
          <small>{summary}</small>
        </span>
      </>
    );
    return (
      <article
        key={key}
        aria-label={
          person ? `Personenvorschlag${position} für ${label}` : `Ablagevorschlag: ${label}`
        }
        tabIndex={-1}
        data-suggestion-anchor={anchor}
        className="review-queue-row"
      >
        {inBatch ? (
          <label
            className={`review-queue-row__control${personBatch ? " review-queue-row__control--selection" : ""}`}
            data-marked={marks.has(key) || undefined}
          >
            {contents}
            <input
              type="checkbox"
              checked={marks.has(key) && markable(proposal, ids)}
              aria-label={
                position
                  ? `Vorschlag${position} für ${label} markieren`
                  : `${label} für die Sammelbestätigung markieren`
              }
              aria-describedby={
                selectionBlocked && person
                  ? batchReasonId
                  : failedIds.length || pending
                    ? previewStatusId
                    : undefined
              }
              disabled={selectionBlocked || !markable(proposal, ids)}
              onChange={(event) => {
                const checked = event.currentTarget.checked;
                setMarks((before) => {
                  const next = new Set(before);
                  if (checked) next.add(key);
                  else next.delete(key);
                  return next;
                });
              }}
            />
          </label>
        ) : (
          <button
            type="button"
            className="review-queue-row__control"
            data-proposal-open
            disabled={busy}
            aria-label={
              person
                ? `Vorschlag${position} für ${label} prüfen`
                : `Ablagevorschlag „${label}“ prüfen`
            }
            onClick={(event) => show(proposal, event.currentTarget)}
          >
            {contents}
            <span className="review-queue-row__next" aria-hidden="true">
              <Icon name="forward" size={16} />
            </span>
          </button>
        )}
        {personBatch && (
          <FaceSelection
            ids={ids}
            loads={loads}
            attempts={previews?.attempts}
            excluded={batchExclusions[key] ?? NO_EXCLUDED_FACES}
            eager
            conflictingFaces={conflictingFaces}
            blocked={selectionBlocked}
            onLoad={(id, status) => faceLoaded(key, id, status)}
            onToggle={marks.has(key) ? (id) => toggleBatchFace(key, id) : undefined}
            onOpenFace={
              onOpenFace ? (id, opener) => onOpenFace(id, person.proposal_token, opener) : undefined
            }
          />
        )}
        {(failedIds.length > 0 || pending) && (
          <div className="review-queue-row__recovery">
            <span id={previewStatusId} role="status">
              {failedIds.length === 1
                ? "1 Vorschau nicht verfügbar"
                : failedIds.length > 1
                  ? `${failedIds.length} Vorschauen nicht verfügbar`
                  : "Vorschauen werden geladen …"}
            </span>
            {failedIds.length > 0 && (
              <button
                type="button"
                className="secondary-button"
                disabled={busy}
                onClick={(event) => {
                  event.currentTarget.closest("article")?.focus({ preventScroll: true });
                  retryBatchPreviews(key, failedIds);
                }}
              >
                Fehlende Vorschauen erneut laden
              </button>
            )}
          </div>
        )}
      </article>
    );
  };

  // Hidden behind another view: keep every state above, render nothing (no hidden images, #317).
  if (!shown) return null;

  return (
    <div
      ref={rootRef}
      className="review-inbox"
      data-preview-size={previewSize}
      aria-busy={busy || (loading && !proposals.length && !error)}
    >
      <div ref={queueRef} hidden={!!openProposal} className="review-queue">
        {!batch && (!personScoped || listTools) && (
          <div className="review-person-filters review-queue__filters">
            {!personScoped && (
              <PersonListTools<PersonSort>
                sort={personSort}
                disabled={busy}
                options={PERSON_SORTS}
                onSort={(sort) => {
                  setPersonSort(sort);
                  setVisiblePersonCount(CARD_BATCH_SIZE);
                }}
                size={{ label: "Vorschaugröße", value: previewSize, onChange: setPreviewSize }}
              >
                <SearchField
                  pageSearch
                  label="Person suchen"
                  className="review-person-filters__field"
                  value={personSearch}
                  disabled={busy}
                  onChange={(value) => {
                    setPersonSearch(value);
                    setVisiblePersonCount(CARD_BATCH_SIZE);
                  }}
                />
              </PersonListTools>
            )}
            {listTools && <div className="review-queue__extra-tools">{listTools}</div>}
          </div>
        )}
        {error && (
          <div className="review-workflow-feedback" role="alert">
            <span>{error}</span>
            <button type="button" className="secondary-button" onClick={onRetry} disabled={busy}>
              Erneut laden
            </button>
          </div>
        )}
        {waitingForImport && !error && (
          <div className="review-workflow-feedback">
            <span role="status">
              Neue Vorschläge warten auf den Import.
              {!personSuggestionsBlocked && personSuggestions.length > 0
                ? " Vorhandene Vorschläge kannst du weiter prüfen."
                : ""}
            </span>
            <button
              type="button"
              className="secondary-button"
              onClick={() => showActivity(blockingImport ?? SUGGESTION_ACTIVITY_ID)}
            >
              {blockingImport ? "Import in Aktivitäten ansehen" : "Aktivitäten öffnen"}
            </button>
            {canOpenNewFaces && !personScoped && (
              <button
                type="button"
                className="secondary-button"
                onClick={onOpenNewFaces}
                disabled={busy}
              >
                Ohne Namen prüfen
              </button>
            )}
          </div>
        )}
        {loading && !proposals.length && !waitingForImport && !error && (
          <ReviewPlaceholder>Vorschläge werden geladen …</ReviewPlaceholder>
        )}
        {(loading || pending) &&
          (proposals.length > 0 || !loading) &&
          !waitingForImport &&
          !error && (
            <p className="review-workflow-feedback" role="status">
              {!proposals.length
                ? "Neue Vorschläge stehen zur Aktualisierung an."
                : personSuggestionsBlocked
                  ? "Vorschläge werden nach geänderten Prüfdaten aktualisiert."
                  : "Vorschläge werden aktualisiert. Vorhandene Vorschläge kannst du weiter prüfen."}
            </p>
          )}
        {!query &&
          !proposals.length &&
          !loading &&
          !pending &&
          !waitingForImport &&
          !loadingMorePersonSuggestions &&
          !morePersonSuggestions &&
          !error && (
            <section className="review-inbox-empty">
              <h2 ref={headingRef} tabIndex={-1}>
                {personScoped
                  ? "Keine passenden Gesichter vorgeschlagen"
                  : "Keine Vorschläge offen"}
              </h2>
              {!personScoped && (
                <button className="primary-button" onClick={onOpenNewFaces} type="button">
                  Ohne Namen öffnen
                </button>
              )}
            </section>
          )}
        {query &&
          !groupedOrder.length &&
          !loading &&
          !pending &&
          !waitingForImport &&
          !loadingMorePersonSuggestions &&
          !morePersonSuggestions &&
          !error && <p role="status">Keine Vorschläge für diese Suche.</p>}
        {batch && (
          <section
            ref={batchRef}
            tabIndex={-1}
            className="review-inbox-bulk"
            aria-label="Sammelbestätigung"
          >
            <p role="status">
              {batchPerson && <>{labelOf(batchPerson.person_name)} · </>}
              {chosenCount === 1 ? "1 Vorschlag" : `${chosenCount} Vorschläge`} ·{" "}
              {facesLabel(chosenFaces)}
              {batchBlockReason && (
                <span id={batchReasonId} className="review-action-reason">
                  {batchBlockReason}
                </span>
              )}
              {activePhotoConflict && (
                <span id={batchConflictReasonId} className="review-action-reason" role="alert">
                  {activePhotoConflict.message}
                </span>
              )}
            </p>
            <div>
              <button
                className="review-inbox-bulk__select"
                type="button"
                disabled={busy}
                onClick={() => toggleBatch(batch)}
              >
                Auswahl beenden
              </button>
              {(batchPerson ? peopleInBatch.length > 0 : readyBatchKeys.length > 1) && (
                <button
                  className="review-inbox-bulk__select"
                  type="button"
                  disabled={
                    blocked ||
                    (batch === "person" && personSuggestionsBlocked) ||
                    readyBatchKeys.every((key) => marks.has(key))
                  }
                  aria-describedby={
                    personSuggestionsBlocked && batch === "person" ? batchReasonId : undefined
                  }
                  onClick={() => setMarks((current) => new Set([...current, ...readyBatchKeys]))}
                >
                  {batchPerson
                    ? "Alle verfügbaren Empfehlungen markieren"
                    : "Geladene Empfehlungen markieren"}
                </button>
              )}
              {activePhotoConflict && (
                <button
                  ref={jumpToConflictRef}
                  className="review-inbox-bulk__select"
                  type="button"
                  disabled={blocked || personSuggestionsBlocked}
                  onClick={() => focusFirstConflict(queueRef.current)}
                >
                  Ersten Widerspruch anzeigen
                </button>
              )}
              <button
                className="primary-button"
                type="button"
                disabled={
                  blocked || chosenCount === 0 || !!batchBlockReason || !!activePhotoConflict
                }
                aria-describedby={
                  batchBlockReason
                    ? batchReasonId
                    : activePhotoConflict
                      ? batchConflictReasonId
                      : undefined
                }
                onClick={() => {
                  const result =
                    batch === "person"
                      ? onAcceptSelectedPeople(chosenPeople, (error) => {
                          setBatchConflict({
                            error,
                            submittedKeys: new Set(chosenPeople.map(personKey)),
                          });
                        })
                      : onAcceptReview(chosenArchive);
                  void result.then((accepted) => {
                    if (accepted) {
                      setBatch(null);
                      setBatchPersonId(null);
                      setMarks(new Set());
                      setBatchExclusions({});
                      setBatchConflict(undefined);
                      requestAnimationFrame(() =>
                        headingRef.current?.focus({ preventScroll: true }),
                      );
                    }
                  });
                }}
              >
                {batch === "person"
                  ? `${facesLabel(chosenFaces)} zuordnen`
                  : chosenCount === 1
                    ? "1 Gruppe ablegen"
                    : `${chosenCount} Gruppen ablegen`}
              </button>
            </div>
          </section>
        )}
        {shownPeople.length > 0 && (
          <section className="review-queue__section">
            <header className="review-queue__heading">
              <h2 ref={headingRef} tabIndex={-1}>
                Personen zuordnen
              </h2>
              {!batch && shownPeople.some((item) => batchEligible({ kind: "person", item })) && (
                <button
                  type="button"
                  className="secondary-button"
                  disabled={blocked}
                  data-batch-opener="person"
                  onClick={() => toggleBatch("person")}
                >
                  Mehrere auswählen
                </button>
              )}
            </header>
            <div className="review-queue__items">
              {[...shownPersonGroups].map(([personId, items]) => {
                const total = personGroups.get(personId)?.length ?? items.length;
                // The person loaded last may continue on the next page.
                const partial = personId === partialPersonId;
                if (total === 1 && !partial) return row({ kind: "person", item: items[0] });
                const name = labelOf(items[0].person_name);
                return (
                  <section
                    key={personId}
                    className="review-queue__person"
                    aria-label={`Vorschläge für ${name}`}
                  >
                    <header className="review-queue__person-heading">
                      <div>
                        <h3>{name}</h3>
                        <span className="review-inbox__quantity">
                          {partial ? `mindestens ${formatCount(total)}` : formatCount(total)}
                          {total === 1 && !partial ? " Vorschlag" : " Vorschläge"}
                        </span>
                      </div>
                      {!batch &&
                        personGroups
                          .get(personId)
                          ?.some((item) => batchEligible({ kind: "person", item })) && (
                          <button
                            type="button"
                            className="secondary-button"
                            disabled={blocked}
                            data-batch-opener={`person-${personId}`}
                            aria-label={`Vorschläge für ${name} auswählen`}
                            onClick={() => toggleBatch("person", personId)}
                          >
                            Vorschläge auswählen
                          </button>
                        )}
                    </header>
                    <div className="review-queue__items">
                      {items.map((item, index) => row({ kind: "person", item }, index + 1))}
                    </div>
                  </section>
                );
              })}
            </div>
            {canShowMorePeople && (
              <button
                ref={loadMoreRef}
                className="review-inbox-load-more"
                type="button"
                disabled={visibleCount >= personQueue.length && loadingMorePersonSuggestions}
                onClick={() => {
                  const next = personQueue[visibleCount];
                  const showMore =
                    batchPersonId === null ? setVisiblePersonCount : setVisibleBatchPersonCount;
                  if (visibleCount + CARD_BATCH_SIZE > personQueue.length && queueContinues)
                    requestMorePeople();
                  if (visibleCount < personQueue.length)
                    showMore((count) => count + CARD_BATCH_SIZE);
                  if (next) focusQueueRow(`person:${next.cluster_id}:${next.person_id}`);
                  else pendingQueueFocus.current = visibleCount;
                }}
              >
                {visibleCount >= personQueue.length && loadingMorePersonSuggestions
                  ? "Weitere Personenvorschläge werden geladen …"
                  : loadMoreError && visibleCount >= personQueue.length
                    ? "Weitere Personenvorschläge erneut laden"
                    : "Weitere Personenvorschläge anzeigen"}
              </button>
            )}
            {loadMoreError && (
              <p className="review-workflow-feedback" role="alert">
                {loadMoreError}
              </p>
            )}
            {personSuggestionTotal !== undefined &&
              batchPersonId === null &&
              !query &&
              personSuggestionTotal > shownPeople.length && (
                <p className="review-queue__count">
                  {formatCount(shownPeople.length)} von {formatCount(personSuggestionTotal)}{" "}
                  Personenvorschlägen angezeigt
                </p>
              )}
          </section>
        )}
        {shownArchive.length > 0 && (
          <section className="review-queue__section">
            <header className="review-queue__heading">
              <h2 ref={shownPeople.length ? undefined : headingRef} tabIndex={-1}>
                Vorschläge zum Aussortieren · {formatCount(reviewSuggestions.length)}
              </h2>
              {!batch && shownArchive.some((item) => batchEligible({ kind: "archive", item })) && (
                <button
                  type="button"
                  className="secondary-button"
                  disabled={blocked}
                  data-batch-opener="archive"
                  onClick={() => toggleBatch("archive")}
                >
                  Mehrere Ablagevorschläge auswählen
                </button>
              )}
            </header>
            <div className="review-queue__items">
              {shownArchive.map((item) => row({ kind: "archive", item }))}
            </div>
            {visibleReviewCount < reviewSuggestions.length && (
              <button
                className="review-inbox-load-more"
                type="button"
                onClick={() => {
                  const next = reviewSuggestions[visibleReviewCount];
                  setVisibleReviewCount((count) => count + CARD_BATCH_SIZE);
                  focusQueueRow(`archive:${next.cluster_id}`);
                }}
              >
                Weitere Ablagevorschläge anzeigen
              </button>
            )}
          </section>
        )}
        {personId !== undefined && !openProposal && !batch && (
          <PersonBatchDismissals personId={personId} personLabel={personLabel} />
        )}
      </div>
      {openProposal &&
        (detail ? (
          <ProposalDetail
            key={itemKey(detail)}
            proposal={detail}
            current={current}
            blocked={blocked}
            busy={busy}
            personSuggestionsBlocked={personSuggestionsBlocked}
            loadError={error}
            onRetry={onRetry}
            conflicting={conflictingIds.has(detail.item.cluster_id)}
            onClose={() => onNavigateProposal()}
            onRefresh={() =>
              current && itemKey(current) !== itemKey(detail)
                ? setDetailSnapshot(current)
                : onRetry()
            }
            onOpenCluster={() => onOpenCluster(detail.item.cluster_id)}
            onOpenFace={
              detail.kind === "person" && onOpenFace
                ? (id, opener) => onOpenFace(id, detail.item.proposal_token, opener)
                : undefined
            }
            onAccept={onAcceptSelectedPeople}
            reassignment={reassignment}
            onAcceptReview={onAcceptReview}
            onDismiss={() =>
              detail.kind === "person" ? onDismissPerson(detail.item) : onDismissReview(detail.item)
            }
          />
        ) : (
          <section className="review-person-detail" aria-label="Vorschlag prüfen">
            <button
              type="button"
              className="review-person-detail__back"
              onClick={() => onNavigateProposal()}
            >
              <span aria-hidden="true">← </span>Zu den Vorschlägen
            </button>
            <p role={error || openedPerson?.status === "error" ? "alert" : "status"}>
              {error ??
                (openedPerson?.status === "error"
                  ? "Der Vorschlag konnte nicht geladen werden."
                  : loading || (current && !reviewable(current))
                    ? "Vorschlag wird geladen …"
                    : pending
                      ? "Dieser Vorschlag ist momentan nicht verfügbar."
                      : "Dieser Vorschlag ist nicht mehr offen.")}
            </p>
            {(error || openedPerson?.status === "error") && (
              <button type="button" className="secondary-button" onClick={onRetry}>
                Erneut laden
              </button>
            )}
          </section>
        ))}
    </div>
  );
};

export default ReviewInbox;
