import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { ClusterNavigationTarget } from "../../App";
import { useModalFocus } from "../../hooks/useModalFocus";
import {
  applyAssignmentReviewFaces,
  confirmAssignmentReviewReferences,
  dismissAssignmentReview,
  faceCropUrl,
  fetchAssignmentReview,
  fetchAssignmentReviewReferences,
  fetchAssignmentReviewStatus,
  fetchImageDetail,
  repairAssignmentReviewArchive,
  resolveAssignmentReview,
  splitAssignmentReviewWeakPair,
  undoAssignmentReviewArchive,
  type AssignmentReviewCase,
  type AssignmentReviewFace,
  type FaceImage,
} from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import { addArchiveRepairSnapshot, type ArchiveRepairBatch } from "../../utils/libraryMaintenance";
import { fetchPersonProfile, type PersonDirectoryEntry } from "../../utils/personDirectoryApi";
import type { NavigateToFaceGroup } from "../people/FaceOverlay";
import FullscreenImageGallery from "../people/FullscreenImageGallery";
import PhotoComparisonDialog, { type ComparisonPhoto } from "../people/PhotoComparisonDialog";
import FaceActionHistory from "./FaceActionHistory";
import { listPersons, usePersonLabeler, usePersons } from "../../utils/personNames";
import PersonAssignment, { type PersonOption } from "./PersonAssignment";
import PersonCombobox from "./PersonCombobox";
import GlossaryHint from "../shared/GlossaryHint";
import { showActivity } from "../import/activityNavigation";
import {
  ASSIGNMENT_REVIEW_ACTIVITY_ID,
  assignmentReviewActivityLabel,
  useAssignmentReviewActivity,
} from "./AssignmentReviewActivity";
import PersonManagement from "./PersonManagement";
import ReviewPersonSort, { type PersonSort } from "./ReviewPersonSort";
import { assignmentReviewKinds, caseTitle } from "./assignmentReviewLabels";
import "./review-workflow.css";
import "./assignment-review.css";

interface Props {
  personId?: number;
  faceId?: number;
  routeMode?: ReviewMode;
  routeCaseId?: string;
  personSort: PersonSort;
  onPersonSortChange: (value: PersonSort) => void;
  onRouteChange?: (mode: ReviewMode, caseId?: string) => void;
  onNavigateReview: (target: Omit<ClusterNavigationTarget, "token">) => void;
  onNavigateToCluster: NavigateToFaceGroup;
}

type ReviewResult = Awaited<ReturnType<typeof fetchAssignmentReview>>;
type FaceAction = Parameters<typeof applyAssignmentReviewFaces>[0];
type Confirmation =
  | { kind: "archive"; items: AssignmentReviewCase[] }
  | { kind: "archiveUndo"; batch: ArchiveRepairBatch };
type Feedback = { text: string; error?: boolean; undoActionId?: string; focus?: boolean };
type Evidence =
  | AssignmentReviewCase
  | {
      id: string;
      kind: "single";
      person_id: number;
      person_name: string;
      faces: AssignmentReviewFace[];
    };
type ReviewMode = "findings" | "weak_pairs" | "profile_comparisons";
type PageLocation = {
  scanAfter?: number;
  offset: number;
  archiveOffset: number;
  pageSource?: ReviewResult["page_source"];
  pageGeneration?: number;
  coverage: (number | undefined)[];
  returnToProfileLink?: boolean;
};
const rememberedCaseLocations = new Map<string, PageLocation>();
const emptyOptions: PersonOption[] = [];
const ARCHIVE_SELECTION_LIMIT = 200;
const REFERENCE_SELECTION_LIMIT = 32;
/** Empty scan windows continue by themselves, but only briefly: at most this many steps or this long. */
const AUTO_SCAN_STEPS = 8;
const AUTO_SCAN_MS = 3000;

const origins: Record<AssignmentReviewFace["assignment_origin"], string> = {
  unknown: "Herkunft der Zuordnung unbekannt",
  manual: "Manuell zugeordnet",
  confirmed: "Vorschlag bestätigt",
  automatic: "Automatisch zugeordnet",
};

const backupStates = {
  checked: "Geprüft",
  foreign: "Andere Bibliothek",
  changed: "Während der Prüfung geändert",
  unavailable: "Konnte nicht geöffnet werden",
};

const faceCount = (count: number) => countWithLabel(count, "Gesicht", "Gesichter");
const caseCount = (count: number) => countWithLabel(count, "Hinweis", "Hinweise");
const errorText = (error: unknown, fallback: string) =>
  error instanceof Error ? error.message : fallback;
const isConflict = (error: unknown) =>
  error instanceof Error && "status" in error && error.status === 409;
const dateFormat = new Intl.DateTimeFormat("de-DE", { dateStyle: "medium" });

function sourceDate(value?: string | null) {
  if (!value) return undefined;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return undefined;
  return dateFormat.format(date);
}

function archiveLabel(status: AssignmentReviewCase["restore_status"]) {
  if (status === "not_face") return "Früher als Fehlerkennung aussortiert";
  if (status === "unknown_person") return "Früher als unbekannte Person aussortiert";
  return "Früherer Archivstatus unklar";
}

function caseExplanation(item: AssignmentReviewCase) {
  switch (item.reason_code) {
    case "conflicting_backup_evidence":
      return "Die Sicherungen zeigen unterschiedliche Angaben oder der Ausschnitt ist mehrdeutig.";
    case "unusual_cluster":
      return "Die Gesichter in dieser Gruppe ähneln sich, weichen aber von den Vergleichsgesichtern des Profils ab.";
    case "mixed_cluster_pair":
      return "Die beiden Aufnahmen ähneln sich, weichen aber von den bestätigten Vergleichsgesichtern des Profils ab.";
    case "explicit_rejection":
      return "Bei einer früheren Korrektur wurde diese Person für das Gesicht ausdrücklich ausgeschlossen.";
    case "distinct_faces_exact_photo_copies":
      return "Mehrere Dateien zeigen dasselbe Foto. Die getrennten Ausschnitte sind derselben Person zugeordnet.";
    case "distinct_faces_unnamed_exact_copies":
      return "Mehrere Dateien zeigen dasselbe Foto. Die getrennten Ausschnitte liegen in derselben unbenannten Gruppe.";
    case "trusted_profile_conflict":
      return "Diese Aufnahmen weichen von den bestätigten Referenzen des Profils ab. Bestätigte Aufnahmen eines anderen Profils sind ähnlich.";
    default:
      return assignmentReviewKinds[item.kind][1];
  }
}

function mergeItems<T extends { id: string }>(previous: T[], next: T[]) {
  return [...new Map([...previous, ...next].map((item) => [item.id, item])).values()];
}

function toggleSetValue<T>(values: ReadonlySet<T>, value: T, selected: boolean) {
  if (values.has(value) === selected) return values;
  const next = new Set(values);
  if (selected) next.add(value);
  else next.delete(value);
  return next;
}

function Crop({
  faceId,
  attempt,
  onReady,
}: {
  faceId: number;
  attempt?: number;
  onReady?: (ready: boolean) => void;
}) {
  const [failed, setFailed] = useState(false);
  return failed ? (
    <span className="assignment-review__crop-missing">Vorschau fehlt</span>
  ) : (
    <img
      src={faceCropUrl(faceId, attempt)}
      alt=""
      loading="lazy"
      onLoad={() => onReady?.(true)}
      onError={() => {
        setFailed(true);
        onReady?.(false);
      }}
    />
  );
}

function FaceEvidence({
  face,
  occurrence,
  selected,
  disabled,
  selectable = true,
  selectionDisabled = false,
  onChange,
  onOpen,
}: {
  face: AssignmentReviewFace;
  occurrence?: string;
  selected: boolean;
  disabled: boolean;
  selectable?: boolean;
  selectionDisabled?: boolean;
  onChange: (selected: boolean) => void;
  onOpen: (opener: HTMLButtonElement) => void;
}) {
  const [preview, setPreview] = useState<"loading" | "ready" | "failed">("loading");
  const [retry, setRetry] = useState(0);
  const name = face.filename || `Gesicht ${face.face_id}`;
  const label = occurrence ? `${name} · ${occurrence}` : name;
  const origin =
    face.person_id === null
      ? face.assignment_origin === "automatic"
        ? "Automatisch gruppiert"
        : "Ohne Namen"
      : origins[face.assignment_origin];
  return (
    <li className="assignment-review__face" data-selected={selected || undefined}>
      <button
        type="button"
        className="assignment-review__face-photo"
        onClick={(event) => onOpen(event.currentTarget)}
        disabled={disabled}
        aria-label={`Originalfoto für ${label} öffnen`}
      >
        {preview === "failed" ? (
          <span className="assignment-review__crop-missing">Vorschau fehlt</span>
        ) : (
          <img
            src={faceCropUrl(face.face_id, retry)}
            alt=""
            loading="lazy"
            onLoad={() => setPreview("ready")}
            onError={() => {
              setPreview("failed");
              onChange(false);
            }}
          />
        )}
      </button>
      {selectable ? (
        <label className="assignment-review__face-choice">
          <input
            type="checkbox"
            checked={selected}
            disabled={disabled || selectionDisabled || preview !== "ready"}
            aria-label={`Gesicht ${face.face_id} auswählen`}
            onChange={(event) => onChange(event.currentTarget.checked)}
          />
          <span>{label}</span>
        </label>
      ) : (
        <span className="assignment-review__face-label">{label}</span>
      )}
      <small>
        {origin}
        {face.is_trusted && " · Bestätigte Referenz"}
      </small>
      {preview === "failed" && (
        <button
          type="button"
          className="secondary-button"
          disabled={disabled}
          onClick={() => {
            setPreview("loading");
            setRetry((attempt) => attempt + 1);
          }}
        >
          Vorschau erneut laden
        </button>
      )}
    </li>
  );
}

function ComparisonGroup({
  title,
  faces,
  count,
  disabled,
  onOpen,
  selection,
}: {
  title: string;
  faces: AssignmentReviewFace[];
  count: number;
  disabled: boolean;
  onOpen: (face: AssignmentReviewFace, opener: HTMLButtonElement) => void;
  selection?: {
    marked: ReadonlySet<number>;
    disabled: boolean;
    faceId?: number;
    onChange: (faceId: number, selected: boolean) => void;
  };
}) {
  const id = useId();
  return (
    <section className="assignment-review__comparison-group" aria-labelledby={id}>
      <h3 id={id}>{title}</h3>
      <p className="assignment-review__scope">{faceCount(count)}</p>
      {faces.length < count && (
        <p className="assignment-review__scope">
          {countWithLabel(faces.length, "Beispiel", "Beispiele")}
        </p>
      )}
      <ul
        className={`assignment-review__comparison-crops${selection ? " assignment-review__comparison-crops--selectable" : ""}`}
      >
        {faces.map((face) =>
          selection ? (
            <FaceEvidence
              key={face.face_id}
              face={face}
              occurrence={faceOccurrence(faces, face)}
              selected={selection.marked.has(face.face_id)}
              disabled={disabled}
              selectionDisabled={selection.disabled}
              selectable={selection.faceId === undefined || selection.faceId === face.face_id}
              onChange={(next) => selection.onChange(face.face_id, next)}
              onOpen={(opener) => onOpen(face, opener)}
            />
          ) : (
            <li key={face.face_id}>
              <button
                type="button"
                className="assignment-review__face-photo"
                disabled={disabled}
                aria-label={`Originalfoto für ${face.filename || `Gesicht ${face.face_id}`} öffnen`}
                onClick={(event) => onOpen(face, event.currentTarget)}
              >
                <Crop faceId={face.face_id} />
              </button>
            </li>
          ),
        )}
      </ul>
    </section>
  );
}

function faceOccurrence(faces: AssignmentReviewFace[], face: AssignmentReviewFace) {
  if (!face.filename) return undefined;
  const matches = faces.filter((candidate) => candidate.filename === face.filename);
  if (matches.length < 2) return undefined;
  return `Gesicht ${matches.findIndex((candidate) => candidate.face_id === face.face_id) + 1} von ${matches.length}`;
}

function ArchiveConfirmation({
  confirmation,
  busy,
  onClose,
  onConfirm,
}: {
  confirmation: Confirmation;
  busy: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const dialog = useRef<HTMLElement>(null);
  const titleId = useId();
  useModalFocus(dialog, onClose, !busy);
  const undo = confirmation.kind === "archiveUndo";
  const count = undo ? confirmation.batch.count : confirmation.items.length;
  return (
    <div className="modal-backdrop">
      <section
        className="assignment-review__dialog"
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-busy={busy}
      >
        <h2 id={titleId}>
          {undo
            ? "Letzte Archivkorrektur rückgängig machen?"
            : "Früheren Archivstatus wiederherstellen?"}
        </h2>
        <p>
          {undo
            ? `Für ${faceCount(count)} wird die vorherige Zuordnung wiederhergestellt.`
            : `Für ${faceCount(count)} wird der frühere Archivstatus aus der Sicherung übernommen. Die Gesichter verschwinden aus den Personenprofilen.`}
        </p>
        <div className="assignment-review__actions">
          <button
            type="button"
            className="secondary-button"
            disabled={busy}
            data-initial-focus
            onClick={onClose}
          >
            Abbrechen
          </button>
          <button type="button" className="primary-button" disabled={busy} onClick={onConfirm}>
            {undo ? "Archivkorrektur rückgängig machen" : "Archivstatus wiederherstellen"}
          </button>
        </div>
      </section>
    </div>
  );
}

function References({
  personId,
  revision,
  disabled,
  onOpen,
  onChange,
  onCorrect,
}: {
  personId: number;
  revision: number;
  disabled: boolean;
  onOpen: (face: AssignmentReviewFace) => void;
  onChange: (faces: AssignmentReviewFace[], trusted: boolean) => void;
  onCorrect?: (
    action: "move_to_unnamed" | "mark_unknown_person",
    faces: AssignmentReviewFace[],
  ) => void;
}) {
  const [items, setItems] = useState<AssignmentReviewFace[]>([]);
  const [marked, setMarked] = useState<ReadonlySet<number>>(new Set());
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController>();
  const load = useCallback(
    async (offset = 0) => {
      pending.current?.abort();
      const controller = new AbortController();
      pending.current = controller;
      setLoading(true);
      setError("");
      try {
        const next = await fetchAssignmentReviewReferences(personId, {
          offset,
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        setItems((current) => (offset ? [...current, ...next.items] : next.items));
        setTotal(next.total);
        if (!offset) setMarked(new Set());
        setHasMore(next.has_more);
      } catch (error) {
        if (!controller.signal.aborted)
          setError(errorText(error, "Die Referenzgesichter konnten nicht geladen werden."));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    },
    [personId],
  );
  useEffect(() => {
    if (open) void load();
    return () => pending.current?.abort();
  }, [load, open, revision]);
  const selected = items.filter((face) => marked.has(face.face_id));
  const atLimit = selected.length >= REFERENCE_SELECTION_LIMIT;
  const trusted = selected.filter((face) => face.is_trusted);
  const untrusted = selected.filter((face) => !face.is_trusted);
  return (
    <details
      className="assignment-review__references"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>{onCorrect ? "Gesichter im Profil" : "Referenzgesichter"}</summary>
      <p className="assignment-review__scope">
        Bestätigte Referenzgesichter dienen als Vergleich für künftige Prüfungen. Wähle dafür gut
        erkennbare Gesichter, deren Zuordnung du sicher bestätigen kannst.
      </p>
      {loading && <p role="status">Referenzgesichter werden geladen …</p>}
      {error && (
        <div className="review-workflow-feedback" role="alert">
          {error}
          <button type="button" className="secondary-button" onClick={() => void load()}>
            Erneut laden
          </button>
        </div>
      )}
      {!loading && !error && items.length === 0 && (
        <p>Für diese Person sind keine Gesichter verfügbar.</p>
      )}
      {items.length > 0 && (
        <>
          <p className="assignment-review__scope" role="status">
            {items.length} von {total} geladen · {faceCount(selected.length)} ausgewählt
          </p>
          {atLimit && (
            <p className="assignment-review__scope">
              Pro Änderung kannst du {REFERENCE_SELECTION_LIMIT} Referenzgesichter auswählen.
            </p>
          )}
          <ul className="assignment-review__faces">
            {items.map((face) => (
              <FaceEvidence
                key={face.face_id}
                face={face}
                occurrence={faceOccurrence(items, face)}
                selected={marked.has(face.face_id)}
                disabled={disabled || loading || !!error || (atLimit && !marked.has(face.face_id))}
                onOpen={() => onOpen(face)}
                onChange={(value) =>
                  setMarked((current) =>
                    value && current.size >= REFERENCE_SELECTION_LIMIT
                      ? current
                      : toggleSetValue(current, face.face_id, value),
                  )
                }
              />
            ))}
          </ul>
          <div className="assignment-review__actions">
            <button
              type="button"
              className="secondary-button"
              disabled={disabled || loading || !!error || !untrusted.length}
              onClick={() => onChange(untrusted, true)}
            >
              Als Referenz bestätigen{untrusted.length > 1 && ` (${untrusted.length})`}
            </button>
            {items.some((face) => face.is_trusted) && (
              <button
                type="button"
                className="secondary-button"
                disabled={disabled || loading || !!error || !trusted.length}
                onClick={() => onChange(trusted, false)}
              >
                Referenzauswahl entfernen{trusted.length > 1 && ` (${trusted.length})`}
              </button>
            )}
          </div>
          {onCorrect && selected.length > 0 && (
            <div
              className="assignment-review__actions"
              aria-label="Ausgewählte Gesichter korrigieren"
            >
              <button
                type="button"
                className="secondary-button"
                disabled={disabled || loading || !!error}
                onClick={() => onCorrect("move_to_unnamed", selected)}
              >
                Zu „Ohne Namen“ verschieben
              </button>
              <button
                type="button"
                className="secondary-button"
                disabled={disabled || loading || !!error}
                onClick={() => onCorrect("mark_unknown_person", selected)}
              >
                Als unbekannt aussortieren
              </button>
            </div>
          )}
        </>
      )}
      {hasMore && (
        <button
          type="button"
          className="secondary-button"
          disabled={loading}
          onClick={() => void load(items.length)}
        >
          Weitere Referenzgesichter laden
        </button>
      )}
    </details>
  );
}

export default function AssignmentReview({
  personId,
  faceId,
  routeMode = "findings",
  routeCaseId,
  onRouteChange,
  personSort,
  onPersonSortChange,
  onNavigateReview,
  onNavigateToCluster,
}: Props) {
  const labelOf = usePersonLabeler();
  const directory = usePersons();
  const [personSearch, setPersonSearch] = useState("");
  const titleRef = useRef<HTMLHeadingElement>(null);
  const detailRef = useRef<HTMLHeadingElement>(null);
  const coverageStatusRef = useRef<HTMLParagraphElement>(null);
  const caseListRef = useRef<HTMLUListElement>(null);
  const photoOpenerRef = useRef<HTMLButtonElement>();
  const snapshotInput = useRef<HTMLInputElement>(null);
  const scope = useRef({ personId, faceId }).current;
  const readRequest = useRef<AbortController>();
  const imageRequest = useRef<AbortController>();
  const personRequest = useRef<AbortController>();
  const readState = useRef<ReviewResult>();
  const coverage = useRef<(number | undefined)[]>([undefined]);
  const autoScan = useRef({ steps: 0, started: 0, scanned: 0 });
  const [autoScanned, setAutoScanned] = useState<number>();
  const offsets = useRef({ current: 0, archive: 0 });
  const modeRef = useRef<ReviewMode>(routeMode);
  const sortRef = useRef(personSort);
  const caseRef = useRef(routeCaseId);
  const routedCase = useRef(routeCaseId);
  routedCase.current = routeCaseId;
  const locations = useRef(new Map<string, PageLocation>());
  const returnToProfileLink = useRef(
    routeCaseId ? rememberedCaseLocations.get(routeCaseId)?.returnToProfileLink : false,
  );
  const routeChange = useRef(onRouteChange);
  routeChange.current = onRouteChange;
  const active = useRef(false);
  const mutation = useRef(false);
  const [result, setResult] = useState<ReviewResult>();
  const [loading, setLoading] = useState(true);
  const [readError, setReadError] = useState("");
  const [tab, setTab] = useState<"current" | "archive">("current");
  const [caseId, setCaseId] = useState(routeCaseId);
  const [editingComparisonId, setEditingComparisonId] = useState<string>();
  const [reviewMode, setReviewMode] = useState<ReviewMode>(routeMode);
  const showWeakPairs = reviewMode === "weak_pairs";
  const showProfileComparisons = reviewMode === "profile_comparisons";
  const [marked, setMarked] = useState<ReadonlySet<number>>(new Set());
  const [archiveMarked, setArchiveMarked] = useState<ReadonlySet<string>>(new Set());
  const [archivePreviews, setArchivePreviews] = useState<
    Partial<Record<string, "ready" | "failed">>
  >({});
  const [archiveAttempts, setArchiveAttempts] = useState<Partial<Record<string, number>>>({});
  const [feedback, setFeedback] = useState<Feedback>();
  const [historyNearFeedback, setHistoryNearFeedback] = useState(false);
  const [feedbackFocus, setFeedbackFocus] = useState(0);
  const feedbackId = useId();
  const feedbackRef = useRef<HTMLDivElement>(null);
  const [confirmation, setConfirmation] = useState<Confirmation>();
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState(false);
  const [referenceRevision, setReferenceRevision] = useState(0);
  const [historyRevision, setHistoryRevision] = useState(0);
  const [people, setPeople] = useState<PersonOption[]>(emptyOptions);
  const [peopleStatus, setPeopleStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [profile, setProfile] = useState<{
    person: PersonDirectoryEntry;
    sourceName: string;
    mergeTarget?: PersonOption;
  }>();
  const [gallery, setGallery] = useState<{ image: FaceImage; highlight: number }>();
  const [photoComparison, setPhotoComparison] = useState<{
    caseId: string;
    photos: readonly [ComparisonPhoto, ComparisonPhoto];
  }>();
  const [contextLoading, setContextLoading] = useState(false);

  const updateCase = useCallback((id?: string) => {
    caseRef.current = id;
    setCaseId(id);
    if (modeRef.current === "profile_comparisons" || routedCase.current)
      routeChange.current?.(modeRef.current, id);
  }, []);

  const load = useCallback(
    async (
      mode?: "current" | "archive" | "nextCoverage" | "previousCoverage" | "reset" | "restoreCase",
    ) => {
      const previous = readState.current;
      readRequest.current?.abort();
      const request = new AbortController();
      readRequest.current = request;
      setLoading(true);
      setReadError("");
      try {
        const trail = coverage.current;
        const initialCase = caseRef.current;
        const remembered =
          (mode === "restoreCase" || !previous) && initialCase
            ? rememberedCaseLocations.get(initialCase)
            : undefined;
        let changesCoverage = mode === "nextCoverage" || mode === "previousCoverage";
        let scanAfter =
          remembered?.scanAfter ??
          (mode === "reset" || mode === "restoreCase"
            ? undefined
            : mode === "nextCoverage"
              ? (previous?.next_scan_after ?? undefined)
              : mode === "previousCoverage"
                ? trail[trail.length - 2]
                : trail[trail.length - 1]);
        let offset = remembered?.offset ?? (mode === "current" ? offsets.current.current : 0);
        let archiveOffset =
          remembered?.archiveOffset ?? (mode === "archive" ? offsets.current.archive : 0);
        const pin =
          remembered ??
          (changesCoverage || mode === "current" || mode === "archive"
            ? {
                pageSource: previous?.page_source,
                pageGeneration: previous?.page_generation,
              }
            : undefined);
        const fetchPage = (pagePin?: typeof pin) =>
          fetchAssignmentReview({
            ...scope,
            offset,
            archiveOffset,
            scanAfter,
            pageSource: pagePin?.pageSource,
            pageGeneration: pagePin?.pageGeneration,
            includeWeakPairs: modeRef.current === "weak_pairs",
            includeProfileComparisons: modeRef.current === "profile_comparisons",
            personSort:
              scope.personId === undefined &&
              scope.faceId === undefined &&
              modeRef.current !== "weak_pairs" &&
              sortRef.current !== "default"
                ? sortRef.current
                : undefined,
            signal: request.signal,
          });
        let next;
        try {
          next = await fetchPage(pin);
        } catch (error) {
          if (request.signal.aborted || pin?.pageSource === undefined || !isConflict(error))
            throw error;
          mode = "reset";
          offset = archiveOffset = 0;
          scanAfter = undefined;
          changesCoverage = false;
          next = await fetchPage();
          if (request.signal.aborted) return;
          setFeedback({
            text: "Die Hinweise wurden aktualisiert. Die Liste beginnt wieder auf der ersten Seite.",
          });
          setFeedbackFocus((value) => value + 1);
        }
        if (request.signal.aborted) return;
        const sameLibrary = previous?.library_id === next.library_id;
        const response =
          (mode === "current" || mode === "archive" || changesCoverage) && previous && sameLibrary
            ? {
                ...next,
                items:
                  mode === "current"
                    ? mergeItems(previous.items, next.items)
                    : changesCoverage
                      ? next.items
                      : previous.items,
                has_more: mode === "archive" ? previous.has_more : next.has_more,
                page_source: mode === "archive" ? previous.page_source : next.page_source,
                page_generation:
                  mode === "archive" ? previous.page_generation : next.page_generation,
                archive:
                  mode === "archive"
                    ? {
                        ...next.archive,
                        items: mergeItems(previous.archive.items, next.archive.items),
                      }
                    : previous.archive,
              }
            : next;
        if (mode !== "archive") offsets.current.current = offset + next.items.length;
        if (mode !== "current" && !changesCoverage)
          offsets.current.archive = archiveOffset + next.archive.items.length;
        if (mode === "reset") coverage.current = [undefined];
        else if (remembered) coverage.current = remembered.coverage;
        else if (!sameLibrary) coverage.current = [undefined];
        else if (mode === "nextCoverage") coverage.current = [...trail, scanAfter];
        else if (mode === "previousCoverage") coverage.current = trail.slice(0, -1);
        const requestedCase = caseRef.current;
        if (requestedCase && next.archive.items.some((item) => item.id === requestedCase))
          setTab("archive");
        else if (requestedCase && next.items.some((item) => item.id === requestedCase))
          setTab("current");
        else if (
          !previous &&
          !requestedCase &&
          modeRef.current === "findings" &&
          next.archive.total > 0 &&
          faceId === undefined
        )
          setTab("archive");
        if ((mode !== "current" && mode !== "archive") || !sameLibrary) {
          setMarked(new Set());
          if (!changesCoverage || !sameLibrary) setArchiveMarked(new Set());
          if (!sameLibrary) {
            setArchivePreviews({});
            setArchiveAttempts({});
          }
        }
        if (
          requestedCase &&
          ((previous && !sameLibrary) ||
            ![...response.items, ...response.archive.items].some(
              (item) => item.id === requestedCase,
            ))
        ) {
          returnToProfileLink.current = false;
          updateCase();
        }
        const page = {
          scanAfter,
          offset,
          archiveOffset,
          pageSource: next.page_source,
          pageGeneration: next.page_generation,
          coverage: coverage.current,
        };
        next.items.forEach((item) => locations.current.set(item.id, { ...page, archiveOffset: 0 }));
        next.archive.items.forEach((item) =>
          locations.current.set(item.id, { ...page, offset: 0 }),
        );
        readState.current = response;
        setResult(response);
        setStale(false);
        if (changesCoverage) requestAnimationFrame(() => coverageStatusRef.current?.focus());
      } catch (error) {
        if (!request.signal.aborted)
          setReadError(errorText(error, "Zuordnungen konnten nicht geladen werden."));
      } finally {
        if (!request.signal.aborted) setLoading(false);
      }
    },
    [scope, faceId, updateCase],
  );

  useEffect(() => {
    active.current = true;
    void load();
    return () => {
      active.current = false;
      readRequest.current?.abort();
      imageRequest.current?.abort();
      personRequest.current?.abort();
    };
  }, [load]);

  useEffect(() => {
    const modeChanged = modeRef.current !== routeMode;
    if (modeChanged) {
      modeRef.current = routeMode;
      setReviewMode(routeMode);
    }
    if (caseRef.current !== routeCaseId || modeChanged) {
      caseRef.current = routeCaseId;
      setCaseId(routeCaseId);
      setMarked(new Set());
      if (modeChanged || (routeCaseId && !locations.current.has(routeCaseId)))
        void load("restoreCase");
    }
  }, [load, routeCaseId, routeMode]);

  useLayoutEffect(() => {
    if (feedbackFocus > 0) feedbackRef.current?.focus();
  }, [feedbackFocus]);

  const loadPeople = useCallback(async () => {
    setPeopleStatus("loading");
    try {
      setPeople(await listPersons());
      setPeopleStatus("ready");
    } catch {
      setPeopleStatus("error");
    }
  }, []);

  const cases =
    tab === "current"
      ? (result?.items ?? []).filter((item) => {
          const isUnnamed = item.kind === "weak_pair" || item.kind === "unnamed_copy_conflict";
          if (showWeakPairs) return isUnnamed;
          if (showProfileComparisons) return item.kind === "profile_comparison";
          return !isUnnamed && item.kind !== "profile_comparison";
        })
      : (result?.archive.items ?? []);
  const opened = cases.find((item) => item.id === caseId);
  const single = result?.face;
  const direct: Evidence | undefined =
    single?.person_id && single.person_name && single.review_status === "active"
      ? {
          id: "face-" + single.face_id,
          kind: "single",
          person_id: single.person_id,
          person_name: single.person_name,
          faces: [single],
        }
      : undefined;
  const evidence = opened ?? direct;
  const weakPair = evidence?.kind === "weak_pair" ? evidence : undefined;
  const unnamedConflict = evidence?.kind === "unnamed_copy_conflict" ? evidence : undefined;
  const neutralComparison = evidence?.kind === "profile_comparison" ? evidence : undefined;
  const editingComparison =
    neutralComparison !== undefined && neutralComparison.id === editingComparisonId;
  const trustedComparison =
    opened?.kind === "outlier" && opened.reason_code === "trusted_profile_conflict"
      ? opened
      : undefined;
  const namedEvidence =
    evidence?.kind !== "weak_pair" &&
    evidence?.kind !== "unnamed_copy_conflict" &&
    (!neutralComparison || editingComparison) &&
    !trustedComparison
      ? evidence
      : undefined;
  const readOnlyEvidence = neutralComparison || unnamedConflict || trustedComparison;
  const weakPairClusterId = weakPair?.faces[0]?.cluster_id;
  const faces = neutralComparison
    ? [...neutralComparison.faces, ...neutralComparison.comparison_faces]
    : (evidence?.faces ?? []);
  const selected = faces.filter(
    (face) =>
      (faceId === undefined || face.face_id === faceId) &&
      marked.has(face.face_id) &&
      face.review_status === "active" &&
      face.person_id === evidence?.person_id,
  );
  const firstOriginal =
    selected.length === 2
      ? selected[0]
      : (neutralComparison?.faces.find(
          (face) => face.image_id !== neutralComparison.comparison_faces[0]?.image_id,
        ) ?? neutralComparison?.faces[0]);
  const secondOriginal =
    selected.length === 2
      ? selected[1]
      : neutralComparison?.comparison_faces.find(
          (face) => face.image_id !== firstOriginal?.image_id,
        );
  const canCompareOriginals =
    (selected.length === 0 || selected.length === 2) &&
    firstOriginal &&
    secondOriginal &&
    firstOriginal.image_id !== secondOriginal.image_id;
  const scopedFace = faces.find((face) => face.face_id === faceId);
  const selectedArchive =
    result?.archive.items.filter(
      (item) =>
        item.archive_token &&
        archivePreviews[item.archive_token] === "ready" &&
        archiveMarked.has(item.archive_token),
    ) ?? [];
  const readyArchive =
    result?.archive.items.flatMap((item) =>
      item.archive_token && archivePreviews[item.archive_token] === "ready"
        ? [item.archive_token]
        : [],
    ) ?? [];
  const archiveAtLimit = selectedArchive.length >= ARCHIVE_SELECTION_LIMIT;
  const disabled = loading || busy || stale || !!readError;
  const historyActionDisabled = disabled || !result?.history_available;
  const globalReview = personId === undefined && faceId === undefined;
  const scopePerson =
    result?.person && (personId === undefined || result.person.id === personId)
      ? result.person
      : undefined;
  const canAssignPerson = namedEvidence !== undefined && selected.length > 0;
  const latestArchive = result?.archive.latest_batch;
  const reviewPending =
    reviewMode === "findings" &&
    faceId === undefined &&
    result?.background_status?.pending === true;
  const reviewActivity = useAssignmentReviewActivity();
  const comparisonLimited =
    result &&
    (result.comparison_limited ??
      (!result.complete && result.next_scan_after == null && !reviewPending));
  const moreCoverage = result?.next_scan_after != null;
  const autoContinue =
    reviewMode === "findings" &&
    tab === "current" &&
    !!result &&
    result.items.length === 0 &&
    moreCoverage &&
    !loading &&
    !busy &&
    !stale &&
    !readError &&
    !reviewPending;
  useEffect(() => {
    const auto = autoScan.current;
    if (!autoContinue || !result) {
      if (!loading) {
        auto.steps = 0;
        setAutoScanned(undefined);
      }
      return;
    }
    const now = Date.now();
    if (auto.steps === 0) {
      auto.started = now;
      auto.scanned = 0;
    }
    if (auto.steps >= AUTO_SCAN_STEPS || now - auto.started > AUTO_SCAN_MS) {
      setAutoScanned(undefined);
      return;
    }
    auto.steps += 1;
    auto.scanned += result.scanned_count;
    setAutoScanned(auto.scanned);
    void load("nextCoverage");
  }, [autoContinue, load, loading, result]);
  const guardedCase = opened && namedEvidence && opened.kind !== "archive" ? opened : undefined;
  const correctionDisabled = disabled || (guardedCase !== undefined && !result?.history_available);
  const multipleConflictingFaces = guardedCase?.kind === "same_photo" && selected.length > 1;

  useLayoutEffect(() => {
    if (opened) {
      const heading = detailRef.current;
      const opener = returnToProfileLink.current
        ? heading
            ?.closest(".assignment-review__detail")
            ?.querySelector<HTMLButtonElement>("[data-review-profile-link]")
        : null;
      returnToProfileLink.current = false;
      (opener ?? heading)?.focus();
      if (!opener && window.matchMedia("(max-height: 660px)").matches) {
        heading?.scrollIntoView({ block: "start" });
      }
    } else if (!caseId) {
      titleRef.current?.focus({ preventScroll: true });
    }
  }, [opened?.id, caseId]);

  useEffect(() => {
    if (
      !reviewPending ||
      tab !== "current" ||
      opened ||
      faceId !== undefined ||
      busy ||
      loading ||
      archiveMarked.size
    )
      return;
    const request = new AbortController();
    let timer: number;
    const check = async () => {
      try {
        const status = await fetchAssignmentReviewStatus(request.signal);
        if (request.signal.aborted) return;
        if (!status.pending) {
          void load();
          return;
        }
        setResult((current) => (current ? { ...current, background_status: status } : current));
      } catch {
        // Periodic status reads are advisory. Existing evidence stays available.
      }
      if (!request.signal.aborted) timer = window.setTimeout(check, 3000);
    };
    timer = window.setTimeout(check, 3000);
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [archiveMarked.size, busy, faceId, load, loading, opened, reviewPending, tab]);

  useEffect(() => {
    if (canAssignPerson && peopleStatus === "idle") void loadPeople();
  }, [canAssignPerson, loadPeople, peopleStatus]);

  const toggleFace = (id: number, selected: boolean) => {
    setMarked((current) => toggleSetValue(current, id, selected));
  };

  const toggleArchive = (token: string, selected: boolean) => {
    setArchiveMarked((current) =>
      selected && current.size >= ARCHIVE_SELECTION_LIMIT
        ? current
        : toggleSetValue(current, token, selected),
    );
  };

  const retryArchive = (token: string) => {
    setArchivePreviews((current) => ({ ...current, [token]: undefined }));
    setArchiveAttempts((current) => ({ ...current, [token]: (current[token] ?? 0) + 1 }));
    toggleArchive(token, false);
  };

  const run = async (operation: (libraryId: string) => Promise<Feedback>, returnToList = false) => {
    if (disabled || !result || mutation.current) return;
    mutation.current = true;
    setBusy(true);
    setConfirmation(undefined);
    setFeedback(undefined);
    try {
      const notification = await operation(result.library_id);
      if (!active.current) return;
      if (returnToList) updateCase();
      setFeedback(notification);
      const hasUndo = !!notification.undoActionId && result.history_available;
      if (hasUndo) setHistoryNearFeedback(true);
      setHistoryRevision((value) => value + 1);
      await load();
      if (active.current && (hasUndo || notification.focus)) setFeedbackFocus((value) => value + 1);
    } catch (error) {
      if (!active.current) return;
      if (isConflict(error)) {
        setStale(true);
        setMarked(new Set());
        setArchiveMarked(new Set());
        setReferenceRevision((value) => value + 1);
      }
      setFeedback({
        error: true,
        text: errorText(error, "Die Änderung konnte nicht gespeichert werden."),
      });
    } finally {
      mutation.current = false;
      if (active.current) setBusy(false);
    }
  };

  const applyFaces = (action: FaceAction, name?: string, selection = selected) => {
    if (
      !selection.length ||
      correctionDisabled ||
      (action === "assign_person" && multipleConflictingFaces)
    )
      return;
    const target = name
      ? { id: people.find((person) => person.name === name)?.id, name }
      : undefined;
    const count = faceCount(selection.length);
    const text =
      action === "move_to_unnamed"
        ? `${count} zu „Ohne Namen“ verschoben.`
        : action === "mark_unknown_person"
          ? `${count} als unbekannt aussortiert.`
          : `${count} „${name ? labelOf(name) : name}“ zugeordnet.`;
    void run(async (libraryId) => {
      const saved = guardedCase
        ? await resolveAssignmentReview(guardedCase, action, selection, libraryId, scope, target)
        : await applyAssignmentReviewFaces(action, selection, libraryId, target);
      setReferenceRevision((value) => value + 1);
      return { text, undoActionId: saved.history_action?.id };
    });
  };

  const changeReferences = (faces: AssignmentReviewFace[], trusted: boolean, fromCase = false) => {
    if (
      fromCase &&
      (correctionDisabled || (guardedCase?.kind === "same_photo" && faces.length !== 1))
    )
      return;
    void run(async (libraryId) => {
      const saved =
        fromCase && guardedCase && trusted
          ? await resolveAssignmentReview(
              guardedCase,
              "confirm_references",
              faces,
              libraryId,
              scope,
            )
          : await confirmAssignmentReviewReferences(faces, libraryId, trusted);
      setReferenceRevision((value) => value + 1);
      return {
        text: trusted
          ? `${faceCount(saved.updated_count)} als Referenz für „${labelOf(faces[0].person_name)}“ bestätigt.`
          : `${faceCount(saved.updated_count)} als Referenz entfernt. Die Zuordnung bleibt bestehen.`,
        undoActionId: saved.history_action?.id,
      };
    });
  };

  const splitWeakPair = () => {
    if (!weakPair || selected.length !== 2 || historyActionDisabled) return;
    void run(async (libraryId) => {
      const saved = await splitAssignmentReviewWeakPair(
        weakPair.id,
        selected.map((face) => face.face_id),
        libraryId,
      );
      return {
        text: "Gruppe getrennt. Beide Gesichter findest du einzeln unter „Ohne Namen“.",
        undoActionId: saved.history_action?.id,
      };
    }, true);
  };

  const confirmWeakPair = () => {
    if (!weakPair || selected.length !== 2 || historyActionDisabled) return;
    void run(async (libraryId) => {
      const saved = await resolveAssignmentReview(
        weakPair,
        "confirm_group",
        selected,
        libraryId,
        scope,
      );
      return { text: "Die Zweiergruppe wurde bestätigt.", undoActionId: saved.history_action?.id };
    }, true);
  };

  const dismissCase = (item: AssignmentReviewCase) => {
    void run(async (libraryId) => {
      await dismissAssignmentReview(item, libraryId);
      if (item.kind === "profile_comparison") {
        return { text: "Profilvergleich ausgeblendet.", focus: true };
      }
      if (
        item.kind === "unnamed_copy_conflict" ||
        item.reason_code === "trusted_profile_conflict"
      ) {
        return { text: "Hinweis ausgeblendet.", focus: true };
      }
      return {
        text:
          item.kind === "weak_pair"
            ? "Hinweis ausgeblendet. Die Gesichter bleiben in derselben Gruppe."
            : "Hinweis ausgeblendet. Die Zuordnung bleibt bestehen.",
        focus: true,
      };
    }, true);
  };

  const confirmArchive = () => {
    if (historyActionDisabled || !confirmation) return;
    if (confirmation.kind === "archiveUndo") {
      const { batch } = confirmation;
      void run(async (libraryId) => {
        await undoAssignmentReviewArchive(batch.batch_id, libraryId);
        return { text: "Die letzte Archivkorrektur wurde rückgängig gemacht." };
      });
      return;
    }
    const tokens = confirmation.items.flatMap((item) =>
      item.archive_token ? [item.archive_token] : [],
    );
    if (!tokens.length) return;
    void run(async (libraryId) => {
      const batch = await repairAssignmentReviewArchive(tokens, libraryId, scope);
      return { text: `${faceCount(batch.count)} wieder aussortiert.` };
    }, true);
  };

  const openPhoto = (face: AssignmentReviewFace, opener?: HTMLButtonElement) => {
    imageRequest.current?.abort();
    const request = new AbortController();
    imageRequest.current = request;
    photoOpenerRef.current = opener;
    setContextLoading(true);
    void fetchImageDetail(face.image_id, request.signal, { resolveGeometry: true })
      .then(
        (image) => {
          if (request.signal.aborted) return;
          if (!image.faces.some(({ id }) => id === face.face_id)) {
            setFeedback({
              error: true,
              text: "Das Gesicht ist auf diesem Foto nicht mehr verfügbar. Lade die Zuordnungen erneut.",
            });
            setStale(true);
            return;
          }
          setGallery({ image, highlight: face.face_id });
        },
        (error) => {
          if (!request.signal.aborted)
            setFeedback({
              error: true,
              text: errorText(error, "Das Originalfoto konnte nicht geöffnet werden."),
            });
        },
      )
      .finally(() => {
        if (!request.signal.aborted) setContextLoading(false);
      });
  };

  const closePhoto = () => {
    const opener = photoOpenerRef.current;
    photoOpenerRef.current = undefined;
    setGallery(undefined);
    if (opener)
      requestAnimationFrame(() => {
        if (opener.isConnected && !opener.disabled) opener.focus({ preventScroll: true });
        else detailRef.current?.focus({ preventScroll: true });
      });
  };

  const openManagement = (id: number, sourceName: string, mergeTarget?: PersonOption) => {
    personRequest.current?.abort();
    const request = new AbortController();
    personRequest.current = request;
    setContextLoading(true);
    void fetchPersonProfile(id, request.signal)
      .then((next) => {
        if (request.signal.aborted) return;
        if (
          next?.assignment_library_id !== readState.current?.library_id ||
          next?.name !== sourceName
        ) {
          setStale(true);
          setFeedback({
            error: true,
            text: "Das Personenprofil hat sich geändert. Lade die Zuordnungen erneut.",
          });
        } else if (next) setProfile({ person: next, sourceName, mergeTarget });
      })
      .catch((error) => {
        if (!request.signal.aborted)
          setFeedback({
            error: true,
            text: errorText(error, "Das Personenprofil konnte nicht geladen werden."),
          });
      })
      .finally(() => {
        if (!request.signal.aborted) setContextLoading(false);
      });
  };

  const closeCase = () => {
    updateCase();
    setMarked(new Set());
    setEditingComparisonId(undefined);
    if (caseId)
      requestAnimationFrame(() => {
        caseListRef.current
          ?.querySelector<HTMLButtonElement>(`[data-case-id="${CSS.escape(caseId)}"]`)
          ?.focus();
      });
  };

  const changeReviewMode = (nextMode: ReviewMode) => {
    modeRef.current = nextMode;
    setReviewMode(nextMode);
    caseRef.current = undefined;
    setCaseId(undefined);
    routeChange.current?.(nextMode);
    setFeedback(undefined);
    void load("reset");
  };

  const changePersonSort = (nextSort: PersonSort) => {
    sortRef.current = nextSort;
    onPersonSortChange(nextSort);
    setResult(undefined);
    coverage.current = [undefined];
    locations.current.clear();
    void load("reset");
  };

  const rememberCase = (id: string, returnToProfileLink = false) => {
    const location = locations.current.get(id);
    if (!location) return;
    rememberedCaseLocations.delete(id);
    rememberedCaseLocations.set(id, { ...location, returnToProfileLink });
    const oldest = rememberedCaseLocations.keys().next().value;
    if (oldest !== undefined && rememberedCaseLocations.size > 40)
      rememberedCaseLocations.delete(oldest);
  };

  const comparisonSelection = editingComparison
    ? { marked, disabled: correctionDisabled, faceId, onChange: toggleFace }
    : undefined;

  const history = result?.history_available && (
    <FaceActionHistory
      compact
      active
      busy={disabled}
      revision={historyRevision}
      recentActionId={feedback?.undoActionId}
      recentActionDescription={feedbackId}
      onBusy={setBusy}
      onChanged={async () => {
        setFeedback(undefined);
        setReferenceRevision((value) => value + 1);
        await load();
      }}
    />
  );

  return (
    <section className="assignment-review" data-case-open={opened ? "" : undefined}>
      <header className="assignment-review__heading">
        <span className="assignment-review__title">
          <h1 ref={titleRef} tabIndex={-1} data-workspace-entry-heading>
            Zuordnungen prüfen
          </h1>
          {!opened && <GlossaryHint term={globalReview ? "possibleErrors" : "toReview"} />}
        </span>
        {opened && (
          <button
            type="button"
            className="secondary-button assignment-review__back"
            onClick={closeCase}
          >
            <span aria-hidden="true">← </span>Zu den Hinweisen
          </button>
        )}
        {!historyNearFeedback && history}
      </header>

      {scopePerson && !opened && (
        <p className="assignment-review__scope">
          Person:{" "}
          <strong
            title={labelOf(scopePerson.name) !== scopePerson.name ? scopePerson.name : undefined}
          >
            {labelOf(scopePerson.name)}
          </strong>
        </p>
      )}
      {faceId !== undefined && (
        <p className="assignment-review__scope">
          Einzelnes Gesicht{single?.filename && ` · ${single.filename}`}
        </p>
      )}
      {(feedback || (historyNearFeedback && history)) && (
        <div
          className="assignment-review__feedback"
          ref={feedbackRef}
          tabIndex={-1}
          aria-describedby={feedback ? feedbackId : undefined}
        >
          {feedback && (
            <p
              className="review-workflow-feedback"
              id={feedbackId}
              role={feedback.error ? "alert" : "status"}
            >
              {feedback.text}
            </p>
          )}
          {historyNearFeedback && history}
        </div>
      )}
      {readError && (
        <div className="review-workflow-feedback" role="alert">
          <span>{readError}</span>
          <button
            type="button"
            className="secondary-button"
            disabled={busy || loading}
            onClick={() => void load()}
          >
            Erneut laden
          </button>
        </div>
      )}
      {stale && !readError && (
        <div className="review-workflow-feedback">
          <span>Vor weiteren Änderungen ist eine erneute Prüfung nötig.</span>
          <button
            type="button"
            className="secondary-button"
            disabled={busy || loading}
            onClick={() => void load()}
          >
            Zuordnungen neu laden
          </button>
        </div>
      )}
      {loading && (
        <p className="assignment-review__scope" role="status">
          Zuordnungen werden geladen …
        </p>
      )}
      {contextLoading && (
        <p className="assignment-review__scope" role="status">
          Foto oder Profil wird geladen …
        </p>
      )}
      {!opened && globalReview && !showWeakPairs && (
        <div className="review-person-filters">
          <div className="review-person-filters__field">
            <span aria-hidden="true">Person suchen</span>
            <PersonCombobox
              people={directory}
              label="Person suchen"
              value={personSearch}
              placeholder="Vor-, Nach- oder Spitzname"
              maxOptions={30}
              disabled={busy}
              onChange={setPersonSearch}
              onSelect={(person) => {
                const scroller = titleRef.current?.closest<HTMLElement>(".page-content");
                onNavigateReview({
                  reviewView: "assignments",
                  personId: person.id,
                  ...(showProfileComparisons
                    ? { assignmentMode: "profile_comparisons" as const }
                    : {}),
                });
                scroller?.scrollTo({ top: 0 });
              }}
            />
          </div>
          <ReviewPersonSort value={personSort} disabled={busy} onChange={changePersonSort} />
        </div>
      )}
      {!opened && personId !== undefined && (
        <button
          type="button"
          className="secondary-button"
          onClick={() => onNavigateReview({ reviewView: "assignments" })}
        >
          Alle möglichen Fehler der Bibliothek
        </button>
      )}
      {result && (
        <>
          {result.history_blocked_reason && (
            <p className="assignment-review__scope">{result.history_blocked_reason}</p>
          )}
          {!opened && reviewMode === "findings" && (
            <div
              className="assignment-review__tabs"
              role="group"
              aria-label="Bereiche der Zuordnungsprüfung"
            >
              <button
                type="button"
                className="secondary-button"
                aria-pressed={tab === "current"}
                onClick={() => setTab("current")}
              >
                Aktuelle Hinweise <span>{result.total}</span>
              </button>
              <button
                type="button"
                className="secondary-button"
                aria-pressed={tab === "archive"}
                onClick={() => setTab("archive")}
              >
                Frühere Aussortierung <span>{result.archive.total}</span>
              </button>
            </div>
          )}

          {!opened && (
            <>
              <div className="assignment-review__filters">
                {tab === "current" && faceId === undefined && (
                  <>
                    {!showWeakPairs && (
                      <button
                        type="button"
                        className="secondary-button assignment-review__mode"
                        disabled={busy}
                        aria-pressed={showProfileComparisons}
                        onClick={() =>
                          changeReviewMode(
                            showProfileComparisons ? "findings" : "profile_comparisons",
                          )
                        }
                      >
                        Profilaufnahmen vergleichen
                      </button>
                    )}
                    {globalReview && !showProfileComparisons && (
                      <label className="assignment-review__weak-pair-filter">
                        <input
                          type="checkbox"
                          checked={showWeakPairs}
                          disabled={busy}
                          onChange={(event) =>
                            changeReviewMode(
                              event.currentTarget.checked ? "weak_pairs" : "findings",
                            )
                          }
                        />
                        Unbenannte Gruppen prüfen
                      </label>
                    )}
                  </>
                )}
              </div>
              {showProfileComparisons && (
                <p className="assignment-review__scope">
                  Vergleiche die Originalfotos beider Teilgruppen.
                  {result.history_available &&
                    " Im geöffneten Vergleich kannst du einzelne Gesichter auswählen."}
                </p>
              )}
              {tab === "current" && reviewPending && (
                <div className="assignment-review__actions">
                  <p className="assignment-review__scope" role="status">
                    {reviewActivity
                      ? assignmentReviewActivityLabel(reviewActivity)
                      : "Die Hintergrundprüfung ist noch nicht abgeschlossen."}
                  </p>
                  {reviewActivity && (
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => showActivity(ASSIGNMENT_REVIEW_ACTIVITY_ID)}
                    >
                      In Aktivitäten ansehen
                    </button>
                  )}
                </div>
              )}
              {tab === "archive" && (
                <>
                  {(selectedArchive.length > 0 || readyArchive.length > 1) && (
                    <div className="assignment-review__actions">
                      {selectedArchive.length > 0 && (
                        <button
                          type="button"
                          className="primary-button"
                          disabled={historyActionDisabled}
                          onClick={() =>
                            setConfirmation({ kind: "archive", items: selectedArchive })
                          }
                        >
                          Archivstatus für {faceCount(selectedArchive.length)} wiederherstellen
                        </button>
                      )}
                      {readyArchive.length > 1 && (
                        <button
                          type="button"
                          className="secondary-button"
                          disabled={
                            historyActionDisabled ||
                            archiveAtLimit ||
                            readyArchive.every((token) => archiveMarked.has(token))
                          }
                          onClick={() =>
                            setArchiveMarked(
                              (current) =>
                                new Set(
                                  [...new Set([...current, ...readyArchive])].slice(
                                    0,
                                    ARCHIVE_SELECTION_LIMIT,
                                  ),
                                ),
                            )
                          }
                        >
                          Geladene Treffer auswählen
                        </button>
                      )}
                      {selectedArchive.length > 0 && (
                        <button
                          type="button"
                          className="secondary-button"
                          disabled={disabled}
                          onClick={() => setArchiveMarked(new Set())}
                        >
                          Auswahl aufheben
                        </button>
                      )}
                      {archiveAtLimit && (
                        <p role="status">
                          Maximal {ARCHIVE_SELECTION_LIMIT} Treffer pro Korrektur.
                        </p>
                      )}
                    </div>
                  )}
                  {latestArchive && (
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={historyActionDisabled}
                      onClick={() => setConfirmation({ kind: "archiveUndo", batch: latestArchive })}
                    >
                      Letzte Archivkorrektur rückgängig machen
                    </button>
                  )}
                </>
              )}
              {cases.length === 0 ? (
                <p className="assignment-review__empty">
                  {tab === "current" && autoScanned !== undefined && loading
                    ? `Weitere Gesichter werden geprüft … ${faceCount(autoScanned)} geprüft.`
                    : tab === "current"
                      ? showWeakPairs
                        ? "In diesem Prüfbereich wurden keine unsicheren Zweiergruppen gefunden."
                        : reviewPending
                          ? "Sobald Hinweise gefunden werden, erscheinen sie hier."
                          : comparisonLimited
                            ? "Im geprüften Teil wurden keine Hinweise gefunden."
                            : moreCoverage || coverage.current.length > 1
                              ? "In diesem Prüfbereich wurden keine Hinweise gefunden."
                              : "Für diese Auswahl gibt es derzeit nichts zu prüfen."
                      : "Keine offenen Hinweise aus Sicherungen gefunden."}
                </p>
              ) : (
                <ul ref={caseListRef} className="assignment-review__cases">
                  {cases.map((item) => {
                    const token = item.archive_token;
                    const attempt = token ? archiveAttempts[token] : undefined;
                    return (
                      <li key={item.id} className="assignment-review__case">
                        <button
                          type="button"
                          className="assignment-review__case-open"
                          data-case-id={item.id}
                          onClick={() => {
                            if (item.kind === "profile_comparison") rememberCase(item.id);
                            setFeedback(undefined);
                            setHistoryNearFeedback(false);
                            updateCase(item.id);
                            setMarked(new Set());
                          }}
                        >
                          {item.kind === "profile_comparison" ? (
                            <span className="assignment-review__pair-crops">
                              {[item.faces[0], item.comparison_faces[0]]
                                .filter(Boolean)
                                .map((face) => (
                                  <Crop key={face.face_id} faceId={face.face_id} />
                                ))}
                            </span>
                          ) : item.kind === "weak_pair" || item.kind === "unnamed_copy_conflict" ? (
                            <span className="assignment-review__pair-crops">
                              {item.faces.slice(0, 2).map((face) => (
                                <Crop key={face.face_id} faceId={face.face_id} />
                              ))}
                            </span>
                          ) : (
                            item.faces[0] && (
                              <Crop
                                key={`${item.faces[0].face_id}:${token ?? ""}:${attempt ?? 0}`}
                                faceId={item.faces[0].face_id}
                                attempt={attempt}
                                onReady={(ready) => {
                                  if (!token) return;
                                  const status = ready ? "ready" : "failed";
                                  setArchivePreviews((current) =>
                                    current[token] === status
                                      ? current
                                      : { ...current, [token]: status },
                                  );
                                  if (!ready) toggleArchive(token, false);
                                }}
                              />
                            )
                          )}
                          <span>
                            <strong>{caseTitle(item)}</strong>
                            <span>
                              {item.person_name && `${labelOf(item.person_name)} · `}
                              {item.target_person_name && `${labelOf(item.target_person_name)} · `}
                              {item.kind === "profile_comparison"
                                ? faceCount(item.cohort_face_count + item.comparison_face_count)
                                : faceCount(item.faces.length)}
                            </span>
                            {item.kind !== "archive" &&
                              item.kind !== "profile_comparison" &&
                              item.faces[0]?.filename && (
                                <span className="assignment-review__case-file">
                                  {item.faces[0].filename}
                                </span>
                              )}
                            {item.kind === "archive" && (
                              <span>{archiveLabel(item.restore_status)}</span>
                            )}
                          </span>
                        </button>
                        {token && (
                          <label className="assignment-review__archive-mark">
                            <input
                              type="checkbox"
                              disabled={
                                historyActionDisabled ||
                                archivePreviews[token] !== "ready" ||
                                (archiveAtLimit && !archiveMarked.has(token))
                              }
                              checked={archiveMarked.has(token)}
                              aria-label={`Früheren Archivstatus für ${item.faces[0]?.filename || `Gesicht ${item.faces[0]?.face_id}`} auswählen`}
                              onChange={(event) =>
                                toggleArchive(token, event.currentTarget.checked)
                              }
                            />
                            Auswählen
                          </label>
                        )}
                        {token && archivePreviews[token] === "failed" && (
                          <button
                            type="button"
                            className="secondary-button"
                            disabled={busy || loading}
                            onClick={() => retryArchive(token)}
                          >
                            Vorschau erneut laden
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
              {(tab === "current" ? result.has_more : result.archive.has_more) && (
                <button
                  type="button"
                  className="secondary-button"
                  disabled={disabled}
                  onClick={() => void load(tab)}
                >
                  Weitere Hinweise laden
                </button>
              )}
              {tab === "current" &&
                (comparisonLimited || moreCoverage || coverage.current.length > 1) && (
                  <div className="assignment-review__coverage">
                    <p ref={coverageStatusRef} className="assignment-review__scope" tabIndex={-1}>
                      {comparisonLimited
                        ? "Vergleich nur teilweise möglich."
                        : moreCoverage
                          ? "Für weitere Gesichter steht noch eine Prüfung aus."
                          : "Letzter Prüfbereich erreicht."}
                    </p>
                    {comparisonLimited && (
                      <details className="assignment-review__references">
                        <summary>Warum ist der Vergleich begrenzt?</summary>
                        <p className="assignment-review__scope">
                          Bei sehr vielen Vergleichsgesichtern oder Profilen berücksichtigt Face
                          Manager nur einen Teil der Aufnahmen. Wenn dir eine Zuordnung auffällt,
                          kannst du ihr Originalfoto oder das Personenprofil direkt prüfen.
                        </p>
                      </details>
                    )}
                    {(moreCoverage || coverage.current.length > 1) && (
                      <div className="assignment-review__actions">
                        <span className="assignment-review__scope">
                          Prüfbereich {coverage.current.length}
                          {reviewMode === "findings" &&
                            ` · ${faceCount(result.scanned_count)} geprüft`}
                        </span>
                        {coverage.current.length > 1 && (
                          <button
                            type="button"
                            className="secondary-button"
                            disabled={disabled}
                            onClick={() => void load("previousCoverage")}
                          >
                            Vorheriger Prüfbereich
                          </button>
                        )}
                        {moreCoverage && (
                          <button
                            type="button"
                            className="secondary-button"
                            disabled={disabled}
                            onClick={() => {
                              autoScan.current.steps = 0;
                              void load("nextCoverage");
                            }}
                          >
                            Nächster Prüfbereich
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                )}
              {personId !== undefined && result.person && (
                <References
                  personId={personId}
                  revision={referenceRevision}
                  disabled={disabled || contextLoading}
                  onOpen={openPhoto}
                  onChange={changeReferences}
                  onCorrect={(action, picked) => applyFaces(action, undefined, picked)}
                />
              )}
              <div className="assignment-review__actions">
                <button
                  type="button"
                  className="secondary-button"
                  disabled={busy || loading}
                  onClick={() => void load("reset")}
                >
                  Erneut prüfen
                </button>
              </div>
              {tab === "archive" && (
                <>
                  <p className="assignment-review__scope">
                    {countWithLabel(
                      result.archive.checked_backups,
                      "passende Sicherung geprüft",
                      "passende Sicherungen geprüft",
                    )}
                    .
                    {result.archive.skipped_conflicts > 0 &&
                      ` Bei ${faceCount(result.archive.skipped_conflicts)} waren die Sicherungsangaben widersprüchlich oder mehrdeutig.`}
                    {result.archive.dismissed_count > 0 &&
                      ` ${caseCount(result.archive.dismissed_count)} ausgeblendet.`}
                  </p>
                  {result.archive.diagnostics && (
                    <details className="assignment-review__diagnostics assignment-review__references">
                      <summary>Geprüfte Sicherungen und Grenzen</summary>
                      {result.archive.diagnostics.scan_limited && (
                        <p>Nur ein Teil der verfügbaren Sicherungen oder Fotos wurde geprüft.</p>
                      )}
                      <p>
                        {countWithLabel(
                          result.archive.diagnostics.available_backups,
                          "Sicherung gefunden",
                          "Sicherungen gefunden",
                        )}
                        .
                        {result.archive.diagnostics.skipped_backups > 0 &&
                          ` ${countWithLabel(result.archive.diagnostics.skipped_backups, "Sicherung übersprungen", "Sicherungen übersprungen")}.`}
                      </p>
                      {!!result.archive.diagnostics.backup_sources.length && (
                        <ul>
                          {result.archive.diagnostics.backup_sources.map((source) => (
                            <li key={`${source.name}:${source.date}`}>
                              {source.name}
                              {sourceDate(source.date) && ` · ${sourceDate(source.date)}`} ·{" "}
                              {backupStates[source.state]}
                            </li>
                          ))}
                        </ul>
                      )}
                    </details>
                  )}
                  <div className="assignment-review__actions">
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={disabled}
                      onClick={() => snapshotInput.current?.click()}
                    >
                      Sicherung zum Vergleich hinzufügen
                    </button>
                    <input
                      ref={snapshotInput}
                      type="file"
                      hidden
                      accept=".sqlite,.sqlite3,.db,application/octet-stream"
                      onChange={(event) => {
                        const file = event.currentTarget.files?.[0];
                        event.currentTarget.value = "";
                        if (file)
                          void run(async () => {
                            await addArchiveRepairSnapshot(file);
                            return { text: "Die Sicherung wurde zum Vergleich hinzugefügt." };
                          });
                      }}
                    />
                  </div>
                </>
              )}
            </>
          )}

          {evidence ? (
            <section
              className="assignment-review__detail"
              aria-labelledby="assignment-review-detail"
            >
              <header>
                <h2 id="assignment-review-detail" ref={detailRef} tabIndex={-1}>
                  {evidence.kind === "single"
                    ? `Zuordnung zu ${labelOf(evidence.person_name)}`
                    : evidence.person_name
                      ? `${caseTitle(evidence)} · ${labelOf(evidence.person_name)}`
                      : caseTitle(evidence)}
                </h2>
              </header>

              {neutralComparison && (
                <>
                  <div className="assignment-review__neutral-comparison">
                    <ComparisonGroup
                      title="Teilgruppe 1"
                      faces={neutralComparison.faces}
                      count={neutralComparison.cohort_face_count}
                      disabled={contextLoading}
                      onOpen={openPhoto}
                      selection={comparisonSelection}
                    />
                    <ComparisonGroup
                      title="Teilgruppe 2"
                      faces={neutralComparison.comparison_faces}
                      count={neutralComparison.comparison_face_count}
                      disabled={contextLoading}
                      onOpen={openPhoto}
                      selection={comparisonSelection}
                    />
                  </div>
                  <div className="assignment-review__actions">
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={disabled || contextLoading || !canCompareOriginals}
                      onClick={() => {
                        if (!canCompareOriginals) return;
                        setPhotoComparison({
                          caseId: neutralComparison.id,
                          photos: [
                            { id: firstOriginal.image_id, filename: firstOriginal.filename },
                            { id: secondOriginal.image_id, filename: secondOriginal.filename },
                          ],
                        });
                      }}
                    >
                      Originalfotos vergleichen
                    </button>
                    {result.history_available && (
                      <button
                        type="button"
                        className="secondary-button"
                        disabled={disabled || contextLoading}
                        aria-pressed={editingComparison}
                        onClick={() => {
                          setMarked(new Set());
                          setEditingComparisonId(
                            editingComparison ? undefined : neutralComparison.id,
                          );
                        }}
                      >
                        Gesichter auswählen
                      </button>
                    )}
                  </div>
                  {editingComparison && (
                    <p className="assignment-review__scope" role="status">
                      {faceCount(selected.length)} ausgewählt
                    </p>
                  )}
                  <div className="assignment-review__actions">
                    <button
                      type="button"
                      className="secondary-button"
                      data-review-profile-link
                      onClick={() => {
                        rememberCase(neutralComparison.id, true);
                        onNavigateReview({
                          reviewView: "directory",
                          personId: neutralComparison.person_id,
                        });
                      }}
                    >
                      Personenprofil öffnen
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={disabled || contextLoading}
                      onClick={() => dismissCase(neutralComparison)}
                    >
                      Vergleich ausblenden
                    </button>
                  </div>
                </>
              )}
              {unnamedConflict && (
                <>
                  <div className="assignment-review__single-comparison">
                    <ComparisonGroup
                      title="Bildausschnitte"
                      faces={unnamedConflict.faces}
                      count={unnamedConflict.faces.length}
                      disabled={contextLoading}
                      onOpen={openPhoto}
                    />
                  </div>
                  <div className="assignment-review__actions">
                    {unnamedConflict.faces[0]?.cluster_id != null && (
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() =>
                          onNavigateReview({
                            reviewView: "open",
                            clusterId: unnamedConflict.faces[0].cluster_id!,
                          })
                        }
                      >
                        Gesichtsgruppe öffnen
                      </button>
                    )}
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={disabled || contextLoading}
                      onClick={() => dismissCase(unnamedConflict)}
                    >
                      Hinweis ausblenden
                    </button>
                  </div>
                </>
              )}
              {!neutralComparison && !unnamedConflict && !!opened?.reference_face_ids.length && (
                <div className="assignment-review__comparison">
                  {!!opened.comparison_face_ids?.length && (
                    <div>
                      <h3>Vergleich aus dem Profil von {labelOf(opened.person_name)}</h3>
                      <div className="assignment-review__reference-list">
                        {opened.comparison_face_ids.map((id) => (
                          <Crop key={id} faceId={id} />
                        ))}
                      </div>
                    </div>
                  )}
                  <div>
                    <h3>
                      {opened.target_person_name
                        ? `Vergleich aus dem Profil von ${labelOf(opened.target_person_name)}`
                        : "Vergleichsgesichter zum Hinweis"}
                    </h3>
                    <div className="assignment-review__reference-list">
                      {opened.reference_face_ids.map((id) => (
                        <Crop key={id} faceId={id} />
                      ))}
                    </div>
                  </div>
                </div>
              )}
              {trustedComparison && (
                <>
                  <div className="assignment-review__single-comparison">
                    <ComparisonGroup
                      title="Aufnahmen zum Vergleichen"
                      faces={faces}
                      count={faces.length}
                      disabled={contextLoading}
                      onOpen={openPhoto}
                    />
                  </div>
                  <div className="assignment-review__actions">
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() =>
                        onNavigateReview({
                          reviewView: "directory",
                          personId: trustedComparison.person_id,
                        })
                      }
                    >
                      Personenprofil öffnen
                    </button>
                    {trustedComparison.target_person_id !== undefined && (
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() =>
                          onNavigateReview({
                            reviewView: "directory",
                            personId: trustedComparison.target_person_id,
                          })
                        }
                      >
                        Vergleichsprofil öffnen
                      </button>
                    )}
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={disabled || contextLoading}
                      onClick={() => dismissCase(trustedComparison)}
                    >
                      Hinweis ausblenden
                    </button>
                  </div>
                </>
              )}
              {!readOnlyEvidence && !!faces.length && (
                <div className="assignment-review__evidence">
                  <h3>{faces.length === 1 ? "Gesicht zum Prüfen" : "Gesichter zum Prüfen"}</h3>
                  <ul
                    className={
                      weakPair
                        ? "assignment-review__faces assignment-review__faces--pair"
                        : "assignment-review__faces"
                    }
                  >
                    {faces.map((face) => (
                      <FaceEvidence
                        key={face.face_id}
                        face={face}
                        occurrence={faceOccurrence(faces, face)}
                        selected={marked.has(face.face_id)}
                        disabled={disabled || contextLoading}
                        selectionDisabled={correctionDisabled}
                        selectable={faceId === undefined || face.face_id === faceId}
                        onChange={(value) => toggleFace(face.face_id, value)}
                        onOpen={() => openPhoto(face)}
                      />
                    ))}
                  </ul>
                  <p className="assignment-review__scope">
                    {weakPair
                      ? "Markiere beide Gesichter, um die Gruppe zu bestätigen oder zu trennen."
                      : faceId !== undefined && faces.length > 1
                        ? "Hier kannst du nur das geöffnete Gesicht auswählen. Die anderen Ausschnitte dienen zum Vergleich."
                        : "Der Ausschnitt öffnet das Originalfoto. Das Häkchen wählt das Gesicht für eine Aktion aus."}
                  </p>
                </div>
              )}
              {opened && (
                <div className="assignment-review__case-context">
                  <p>{caseExplanation(opened)}</p>
                  {neutralComparison?.has_limited_quality && (
                    <p>
                      Mindestens ein Ausschnitt ist schwer vergleichbar. Öffne bei Bedarf das
                      Originalfoto.
                    </p>
                  )}
                  {opened?.archive_token && (
                    <p>
                      {archiveLabel(opened.restore_status)}
                      {opened.source_name && ` · ${opened.source_name}`}
                      {sourceDate(opened.source_date) && ` · ${sourceDate(opened.source_date)}`}
                    </p>
                  )}
                  {opened?.kind === "recurrence" &&
                    opened.reason_code !== "explicit_rejection" &&
                    !!opened.support_count && (
                      <p>
                        {countWithLabel(
                          opened.support_count,
                          "ähnliche frühere Entscheidung",
                          "ähnliche frühere Entscheidungen",
                        )}
                      </p>
                    )}
                  {opened?.target_person_name && opened.kind !== "profile_comparison" && (
                    <p>
                      {opened.kind === "similar_name" ? "Ähnlicher Name" : "Vergleichsprofil"}{" "}
                      <strong>{opened.target_person_name}</strong>
                    </p>
                  )}
                </div>
              )}

              {!readOnlyEvidence && (
                <p className="assignment-review__scope" role="status">
                  {faceCount(selected.length)} ausgewählt
                </p>
              )}

              {weakPair && (
                <div className="assignment-review__actions">
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={historyActionDisabled || contextLoading || selected.length !== 2}
                    onClick={confirmWeakPair}
                  >
                    Gruppe bestätigen
                  </button>
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={historyActionDisabled || contextLoading || selected.length !== 2}
                    onClick={splitWeakPair}
                  >
                    In zwei Einzelgesichter trennen
                  </button>
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={disabled || contextLoading}
                    onClick={() => dismissCase(weakPair)}
                  >
                    Hinweis ausblenden
                  </button>
                  {weakPairClusterId != null && (
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() =>
                        onNavigateReview({ reviewView: "open", clusterId: weakPairClusterId })
                      }
                    >
                      Gesichtsgruppe öffnen
                    </button>
                  )}
                </div>
              )}
              {namedEvidence && (
                <>
                  <div className="assignment-review__actions">
                    {!!opened?.archive_token && (
                      <button
                        type="button"
                        className="primary-button"
                        disabled={historyActionDisabled || !selected.length}
                        onClick={() => setConfirmation({ kind: "archive", items: [opened] })}
                      >
                        Früheren Archivstatus wiederherstellen
                      </button>
                    )}
                    <button
                      type="button"
                      className={guardedCase ? "primary-button" : "secondary-button"}
                      disabled={
                        correctionDisabled ||
                        !selected.length ||
                        (guardedCase?.kind === "same_photo" && selected.length !== 1)
                      }
                      onClick={() => changeReferences(selected, true, true)}
                    >
                      {guardedCase
                        ? "Zuordnung als Referenz bestätigen"
                        : "Als Referenz bestätigen"}
                    </button>
                    <button
                      type="button"
                      className={opened ? "secondary-button" : "primary-button"}
                      disabled={correctionDisabled || !selected.length}
                      onClick={() => applyFaces("move_to_unnamed")}
                    >
                      Zu „Ohne Namen“ verschieben
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={correctionDisabled || !selected.length}
                      onClick={() => applyFaces("mark_unknown_person")}
                    >
                      Als unbekannt aussortieren
                    </button>
                  </div>
                  {multipleConflictingFaces && (
                    <p className="assignment-review__scope">
                      Wähle ein einzelnes Gesicht, wenn du die Zuordnung bestätigen oder einen
                      anderen Namen vergeben möchtest.
                    </p>
                  )}
                  {selected.length > 0 && !multipleConflictingFaces && (
                    <PersonAssignment
                      key={namedEvidence.id}
                      people={people}
                      peopleStatus={peopleStatus}
                      busy={correctionDisabled}
                      faceCount={selected.length}
                      wholeGroup={false}
                      currentPersonName={namedEvidence.person_name}
                      explicitScope
                      onRetry={() => void loadPeople()}
                      onAssign={(name) => applyFaces("assign_person", name)}
                    />
                  )}
                  {!neutralComparison && (
                    <div className="assignment-review__actions">
                      {opened && (
                        <button
                          type="button"
                          className="secondary-button"
                          disabled={disabled}
                          onClick={() => dismissCase(opened)}
                        >
                          Hinweis ausblenden
                        </button>
                      )}
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() =>
                          onNavigateReview({
                            reviewView: "directory",
                            personId: namedEvidence.person_id,
                          })
                        }
                      >
                        Profil von {labelOf(namedEvidence.person_name)} öffnen
                      </button>
                      {opened?.target_person_id !== undefined && (
                        <button
                          type="button"
                          className="secondary-button"
                          onClick={() =>
                            onNavigateReview({
                              reviewView: "directory",
                              personId: opened.target_person_id,
                            })
                          }
                        >
                          Profil von {labelOf(opened.target_person_name!)} öffnen
                        </button>
                      )}
                      {scopedFace?.cluster_id != null && (
                        <button
                          type="button"
                          className="secondary-button"
                          onClick={() =>
                            onNavigateReview({
                              reviewView: "people",
                              personId: namedEvidence.person_id,
                              clusterId: scopedFace.cluster_id!,
                              personName: namedEvidence.person_name,
                            })
                          }
                        >
                          Gesichtsgruppe öffnen
                        </button>
                      )}
                    </div>
                  )}
                  {!neutralComparison && (
                    <details className="assignment-review__references">
                      <summary>Gesamtes Personenprofil bearbeiten</summary>
                      <p className="assignment-review__scope">
                        Diese Aktionen betreffen alle Gesichter des Profils.
                      </p>
                      <div className="assignment-review__actions">
                        <button
                          type="button"
                          className="secondary-button"
                          disabled={disabled || contextLoading}
                          onClick={() =>
                            openManagement(namedEvidence.person_id, namedEvidence.person_name)
                          }
                        >
                          Person umbenennen
                        </button>
                        {opened?.kind === "similar_name" &&
                          typeof opened.target_person_id === "number" &&
                          opened.target_person_name && (
                            <button
                              type="button"
                              className="secondary-button"
                              disabled={disabled || contextLoading}
                              onClick={() =>
                                openManagement(namedEvidence.person_id, namedEvidence.person_name, {
                                  id: opened.target_person_id!,
                                  name: opened.target_person_name!,
                                })
                              }
                            >
                              Zusammenführung prüfen
                            </button>
                          )}
                      </div>
                    </details>
                  )}
                  {!neutralComparison && (opened || personId === undefined) ? (
                    <References
                      key={namedEvidence.person_id}
                      personId={namedEvidence.person_id}
                      revision={referenceRevision}
                      disabled={disabled || contextLoading}
                      onOpen={openPhoto}
                      onChange={changeReferences}
                    />
                  ) : null}
                </>
              )}
            </section>
          ) : (
            faceId !== undefined && (
              <p className="assignment-review__empty">
                Dieses Gesicht ist keiner benannten Person zugeordnet oder in dieser Bibliothek
                nicht verfügbar.
              </p>
            )
          )}
        </>
      )}
      <footer className="assignment-review__footer">
        <div className="assignment-review__actions">
          {!globalReview && (
            <button
              type="button"
              className="secondary-button"
              onClick={() => onNavigateReview({ reviewView: "assignments" })}
            >
              Alle möglichen Fehler ansehen
            </button>
          )}
          {globalReview && (
            <button
              type="button"
              className="secondary-button"
              onClick={() => onNavigateReview({ reviewView: "directory" })}
            >
              Personenverzeichnis
            </button>
          )}
        </div>
      </footer>
      {confirmation && (
        <ArchiveConfirmation
          confirmation={confirmation}
          busy={busy}
          onClose={() => setConfirmation(undefined)}
          onConfirm={confirmArchive}
        />
      )}
      {profile && (
        <PersonManagement
          person={profile.person}
          reviewScope={profile}
          onClose={() => setProfile(undefined)}
          onChanged={(nextId) => {
            setProfile(undefined);
            // The merge or rename is a new history entry; without a reload the first undo sends a stale revision.
            setHistoryRevision((value) => value + 1);
            if (personId !== undefined && nextId !== personId) {
              onNavigateReview({ reviewView: "assignments", personId: nextId });
            } else void load();
          }}
        />
      )}
      {photoComparison && photoComparison.caseId === neutralComparison?.id && (
        <PhotoComparisonDialog
          photos={photoComparison.photos}
          onClose={() => setPhotoComparison(undefined)}
        />
      )}
      {gallery && (
        <FullscreenImageGallery
          images={[gallery.image]}
          activeIndex={0}
          onChange={() => undefined}
          onClose={closePhoto}
          onNavigateToCluster={(...target) => {
            setGallery(undefined);
            if (target[3] === undefined || target[3] !== faceId) onNavigateToCluster(...target);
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
