import { archivedFaces } from "./useReviewTotals";
import React, { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";

import { createPortal } from "react-dom";

import type { ClusterNavigationTarget } from "../../App";
import {
  acceptPersonSuggestionsWithHistory,
  acceptReviewSuggestionsWithHistory,
  batchUpdateFaces,
  ClusterDetails,
  ClusterFace,
  ClusterSummary,
  dismissPersonSuggestion,
  dismissReviewSuggestion,
  FACE_REVIEW_GROUP_PAGE_SIZE,
  FaceReviewGroupDetails,
  FaceReviewGroupKey,
  FaceReviewGroupSummary,
  FaceImage,
  fetchImageDetail,
  fetchClusterFaces,
  fetchClusterOverview,
  fetchClusters,
  fetchFaceReviewGroupFaces,
  fetchFaceReviewGroups,
  fetchFaceImage,
  fetchPersonSuggestionPage,
  fetchReviewSuggestions,
  invalidatePersonsCache,
  lookupFaceGroup,
  PersonSuggestionDecision,
  PersonSuggestionPhotoConflict,
  PersonSuggestionSummary,
  type PersonSuggestion,
  ReviewSuggestion,
  renameCluster,
} from "../../utils/api";
import {
  type ClustersEvent,
  getConnectionStatus,
  subscribeToConnectionStatus,
  subscribeToTopic,
} from "../../utils/events";
import {
  changesGroups,
  changesSuggestions,
  createEchoFilter,
  type OwnWrite,
} from "../../utils/refreshCoalescing";
import { majorityGroup, remapByRepresentative, sampleFaces } from "../../utils/selectionRemap";
import { comparePersons, matchesPerson } from "../../utils/personNameCore";
import { neighbourGroup } from "../../utils/reviewShortcuts";
import { loadArchiveFaces, missingArchiveFaces } from "../../utils/archiveFacePages";
import {
  continueSuggestionList,
  EMPTY_SUGGESTION_LIST,
  loadSuggestionList,
  SUGGESTION_PAGE_SIZE,
  withoutSuggestions,
  type FetchSuggestionPage,
  type PersonSuggestionList,
} from "../../utils/personSuggestionPages";
import {
  clampSectionRange,
  extendRangeDown,
  extendRangeUp,
  initialSectionRange,
  rangeAroundActive,
  SECTION_BATCH_SIZE,
  type SectionRange,
} from "../../utils/sectionWindow";
import {
  findPerson,
  listPersons,
  personLabel,
  usePersonLabeler,
  usePersonStore,
} from "../../utils/personNames";
import { countWithLabel, formatCount } from "../../utils/germanFormatting";
import { workspaceLayoutScale } from "../../utils/workspaceZoom";
import GroupSectionCard, { type GroupSectionActions } from "./GroupSectionCard";
import { canArchiveUnnamedFace } from "./ClusterFacesGrid";
import type { FaceGalleryArchiveReason } from "../people/FullscreenImageGallery";
import FaceGroupGallery from "./FaceGroupGallery";
import ClusterList, { isPlacementPending } from "./ClusterList";
import PersonBatchReview from "./PersonBatchReview";
import { usePersonBatchSuggestions } from "./usePersonBatchSuggestions";
import { personReferenceHint } from "./personReferenceHint";
import { usePersonSuggestionDetail } from "./usePersonSuggestionDetail";
import {
  arrangeOpenGroups,
  groupNumberLabel,
  groupTitle,
  type OpenGroupSize,
  type OpenGroupSort,
} from "./openGroupFilters";
import {
  groupLimitText,
  groupSelectionBlock,
  MAX_GROUP_ACTION_FACES,
  planGroupSelection,
} from "./groupSelectionLimits";
import ReviewNavigation, { type ReviewNavigationTarget } from "./ReviewNavigation";
import ReviewStatusLine from "./ReviewStatusLine";
import { useAssignmentScopeEpoch } from "./assignmentScopeEpoch";
import { pickReviewStatus, type ReviewStatusMessage } from "./reviewStatus";
import { useWorkflowFallback } from "./useWorkflowFallback";
import { useRememberAssignedPerson } from "./useRememberAssignedPerson";
import {
  AUTO_REVIEW_BATCH_BUDGET_MS,
  chooseAutoReviewView,
  useTimeBudgetOver,
} from "./autoReviewStart";
import LibraryBusyNotice from "../shared/LibraryBusyNotice";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import DialogFrame from "../shared/DialogFrame";
import ActionPopover from "../shared/ActionPopover";
import ReviewInbox from "./ReviewInbox";
import PersonAssignment, { type PersonOption } from "./PersonAssignment";
import PersonAssignmentDialog from "./PersonAssignmentDialog";
import PersonManagement from "./PersonManagement";
import { useModalFocus } from "../../hooks/useModalFocus";
import type { SharedLibraryController } from "../../hooks/useSharedLibrary";
import SharedLibraryReview from "./SharedLibraryReview";
import FaceActionHistory, { describeFaceAction } from "./FaceActionHistory";
import { useWorkspaceNavigation } from "../../hooks/useWorkspaceNavigation";
import { fetchPersonProfile, type PersonDirectoryEntry } from "../../utils/personDirectoryApi";
import { importReviewLabel, useImportReview } from "./useImportReview";
import PartialImportReview from "./PartialImportReview";
import { SavedReviewFilters } from "../shared/SavedFilters";
import type { ReviewFilter } from "../../utils/savedFilters";
import "./cluster-workspace.css";

const UNKNOWN_PERSON_LABEL = "Noch zu prüfen";

interface ClusterPageProps {
  navigationTarget: ClusterNavigationTarget | null;
  sharedLibrary: SharedLibraryController;
  onLeaveSharedReview: () => void;
  onNavigateReview?: (target: Omit<ClusterNavigationTarget, "token">) => void;
  /** Whether this page is the visible one; background polling pauses when not. */
  active?: boolean;
  /**
   * Keyboard integration point: a React hook that the page calls on every render with the review
   * state below. Pass `useReviewShortcuts` from the app shell; the page binds nothing itself.
   */
  useShortcuts?: (context: ClusterShortcutContext) => void;
}

/** What a keyboard layer needs to drive the review without knowing the page's internals. */
export interface ClusterShortcutContext {
  /** The page is visible and no dialog, gallery or shared review covers it. */
  enabled: boolean;
  workspaceView: ReviewWorkspaceView;
  busy: boolean;
  /** Open group and the faces marked in it. */
  selectedClusterId: number | null;
  markedFaceIds: readonly number[];
  /** Groups of the current list in display order (unnamed groups, or the person's groups). */
  groupIds: readonly number[];
  selectGroup: (clusterId: number) => void;
  /** Mark or unmark faces of the open group. */
  setMarkedFaces: (faceIds: number[]) => void;
}

interface ReviewFeedback {
  kind: "error" | "success";
  message: string;
  undoActionId?: string;
  /** Label of the notice's own undo button; only for a change that one undo takes back completely. */
  undoLabel?: string;
  openUnnamed?: boolean;
  openSuggestions?: boolean;
}

type BatchActionType =
  | "remove_from_cluster"
  | "create_cluster"
  | "assign_person"
  | "mark_unknown_person"
  | "mark_not_face"
  | "restore_to_manual_review";
type SortOutAction = "mark_unknown_person" | "mark_not_face";

interface SortOutConfirmation {
  action: SortOutAction;
  faces: ClusterFace[];
  groups: number;
  librarySignal: AbortSignal;
  view: ReviewWorkspaceView;
  clusterId: number | null;
  navigationToken?: number;
  clearsGroupSelection: boolean;
}

const SORT_OUT_LABELS: Record<SortOutAction, string> = {
  mark_unknown_person: "Als unbekannte Person aussortieren",
  mark_not_face: "Als Fehlerkennung aussortieren",
};
const SORT_OUT_REASONS = ["mark_unknown_person", "mark_not_face"] as const;

type SelectionTarget =
  { type: "cluster"; clusterId: number } | { type: "group"; groupKey: FaceReviewGroupKey };

type ReviewWorkspaceView = "suggestions" | "open" | "people" | "archive";
interface ArchiveSelection {
  groupKey: FaceReviewGroupKey;
  sectionKey: string;
}
interface ReviewWorkspace {
  view: ReviewWorkspaceView;
  target: SelectionTarget | null;
  archive: ArchiveSelection | null;
  search: string;
  sectionCount: number;
  /** First rendered group of the window; 0 when missing. */
  sectionStart?: number;
  scrollTop: number;
  sidebarTop: number;
}

type DetailModalState = null | { type: "rename_cluster" };

interface FaceGalleryContext {
  faces: ClusterFace[];
  initialFaceId: number;
  initialImage: FaceImage;
  contextLabel: string;
  groupLabel: string;
  opener?: HTMLButtonElement;
}

const NO_FACE_IDS: number[] = [];

/** „Weitere Gesichter laden“ below an archive queue; loads on its own once scrolled near. */
function ArchiveLoadMore({
  loading,
  loaded,
  missing,
  onLoad,
}: {
  loading: boolean;
  loaded: number;
  missing: number;
  onLoad: () => void;
}) {
  const button = useRef<HTMLButtonElement>(null);
  const load = useRef(onLoad);
  load.current = onLoad;
  useEffect(() => {
    const node = button.current;
    if (loading || !node || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) load.current();
      },
      { rootMargin: "300px 0px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [loading, loaded]);
  return (
    <div className="cluster-archive-more">
      <p role="status">
        {formatCount(loaded)} von {formatCount(loaded + missing)} Gesichtern geladen
      </p>
      <button
        ref={button}
        className="cluster-nav-load-more"
        type="button"
        disabled={loading}
        onClick={onLoad}
      >
        {loading
          ? "Weitere Gesichter werden geladen …"
          : `Weitere ${formatCount(Math.min(FACE_REVIEW_GROUP_PAGE_SIZE, missing))} Gesichter laden`}
      </button>
    </div>
  );
}
/** Naming the open group without marks asks first above this many faces: one Enter must not name a huge group. */
// One history step holds at most this many faces (face_action_history.MAX_GROUPED_FACES).
const MAX_HISTORY_STEP_FACES = 50_000;
const WHOLE_GROUP_CONFIRM_FACES = 200;
const LIVE_REFRESH_BATCH_MS = 2500;
const FINAL_REFRESH_DELAY_MS = 120;
const USER_IDLE_DELAY_MS = 900;
/** Fallback refresh of pending suggestions, only while the live event stream is down. */
const SUGGESTION_POLL_MS = 15_000;
/** Face lookups used to follow an open group through a background regrouping. */
const REMAP_LOOKUPS = 6;
const REMAP_TIMEOUT_MS = 6_000;
/** Concurrent face loads for an action on several selected groups. */
const GROUP_LOAD_CONCURRENCY = 6;
const REVIEW_SPLIT_WIDTH = 880;
const WIDE_EVIDENCE_WIDTH = 1240;
const INITIAL_COMPACT_REVIEW_QUERY = "(max-width: 1050px), (max-height: 660px)";

const DEFAULT_REVIEW_GROUPS: FaceReviewGroupSummary[] = [
  { group_key: "unknown_person", label: "Unbekannte Personen", face_count: 0, cluster_count: 0 },
  { group_key: "not_face", label: "Keine Gesichter", face_count: 0, cluster_count: 0 },
];

/** Pick which target should stay/become selected after a list refresh. */
function resolveSelectedTarget(
  current: SelectionTarget | null,
  clusters: ClusterSummary[],
  reviewGroups: FaceReviewGroupSummary[],
  pendingClusterId: number | null,
): SelectionTarget | null {
  if (
    pendingClusterId !== null &&
    clusters.some((cluster) => cluster.cluster_id === pendingClusterId)
  ) {
    return { type: "cluster", clusterId: pendingClusterId };
  }
  if (current?.type === "cluster") {
    if (clusters.some((cluster) => cluster.cluster_id === current.clusterId)) {
      return current;
    }
  } else if (current?.type === "group") {
    if (reviewGroups.some((group) => group.group_key === current.groupKey)) {
      return current;
    }
  }
  if (clusters.length > 0) {
    return { type: "cluster", clusterId: clusters[0].cluster_id };
  }
  if (reviewGroups.length > 0) {
    return { type: "group", groupKey: reviewGroups[0].group_key };
  }
  return null;
}

/**
 * First cluster as it appears in the people sidebar, which groups clusters by
 * person and sorts the persons alphabetically (see ClusterList). A stable sort
 * by person name reproduces that order, so element 0 is the first cluster of the
 * alphabetically first person — the one that should be selected by default.
 */
function firstAssignedClusterInSidebarOrder(
  assignedClusters: ClusterSummary[],
): ClusterSummary | null {
  if (assignedClusters.length === 0) {
    return null;
  }
  const sortable = (cluster: ClusterSummary) => {
    const name = (cluster.person_name || "").trim();
    return findPerson(name) ?? { name, label: name };
  };
  return [...assignedClusters].sort((a, b) => comparePersons(sortable(a), sortable(b)))[0];
}

function mergeReviewGroups(reviewGroups: FaceReviewGroupSummary[]): FaceReviewGroupSummary[] {
  const map = new Map(reviewGroups.map((group) => [group.group_key, group]));
  return DEFAULT_REVIEW_GROUPS.map((group) => map.get(group.group_key) || group);
}

const ClusterPage: React.FC<ClusterPageProps> = ({
  navigationTarget,
  sharedLibrary,
  onLeaveSharedReview,
  onNavigateReview,
  active = true,
  useShortcuts,
}) => {
  const labelOf = usePersonLabeler();
  const personStore = usePersonStore();
  const sharedReviewActive = navigationTarget?.reviewView === "shared";
  const profileId =
    navigationTarget?.reviewView === "people" ? navigationTarget.personId : undefined;
  const suggestionPersonId =
    navigationTarget?.reviewView === "suggestions" ? navigationTarget.personId : undefined;
  const profileCorrection = profileId !== undefined;
  const proposalDetail = navigationTarget?.proposal;
  const [matchesCompact, setMatchesCompact] = useState(
    () => window.matchMedia(INITIAL_COMPACT_REVIEW_QUERY).matches,
  );
  const [wideEvidence, setWideEvidence] = useState(false);
  const [wideOverview, setWideOverview] = useState(false);
  const compact = matchesCompact && Boolean(onNavigateReview);
  const hasGroupDestination =
    navigationTarget?.clusterId !== undefined || Boolean(navigationTarget?.groupKey);
  const compactDetail = compact && !profileCorrection && hasGroupDestination;
  const showDetail = (!compact && !wideOverview) || hasGroupDestination || profileCorrection;
  const canSelectGroupsFromList = !profileCorrection && !hasGroupDestination;
  const [clusters, setClusters] = useState<ClusterSummary[]>([]);
  const importJobId =
    navigationTarget?.reviewView === "open" ? navigationTarget.importJobId : undefined;
  const [reviewGroups, setReviewGroups] = useState<FaceReviewGroupSummary[]>(DEFAULT_REVIEW_GROUPS);
  const [selectedTarget, setSelectedTarget] = useState<SelectionTarget | null>(null);
  const [reviewGroupDetails, setReviewGroupDetails] = useState<FaceReviewGroupDetails | null>(null);
  const reviewGroupDetailsRef = useRef(reviewGroupDetails);
  reviewGroupDetailsRef.current = reviewGroupDetails;
  const [archiveMoreLoading, setArchiveMoreLoading] = useState(false);
  const archiveMoreRequest = useRef(false);
  const [persons, setPersons] = useState<PersonOption[]>([]);
  const profileName =
    profileId === undefined ? undefined : persons.find((person) => person.id === profileId)?.name;
  const [peopleStatus, setPeopleStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const rememberAssignedPerson = useRememberAssignedPerson(persons);
  const correctionName = peopleStatus === "ready" ? profileName?.trim() : undefined;
  const suggestionPersonName = persons.find((person) => person.id === suggestionPersonId)?.name;
  // Loaded pages of the suggestion list, scoped to `suggestionPersonId` by the server (#317).
  const [personSuggestionList, setPersonSuggestionList] =
    useState<PersonSuggestionList>(EMPTY_SUGGESTION_LIST);
  const personSuggestionListRef = useRef(personSuggestionList);
  personSuggestionListRef.current = personSuggestionList;
  const personSuggestions = personSuggestionList.items;
  const visiblePersonSuggestions = useMemo(
    () =>
      suggestionPersonId === undefined
        ? personSuggestions
        : personSuggestions.filter((item) => item.person_id === suggestionPersonId),
    [personSuggestions, suggestionPersonId],
  );
  /** Suggestions the list should hold: grows with „Weitere laden“, a reload reads as many again. */
  const [suggestionsWanted, setSuggestionsWanted] = useState(SUGGESTION_PAGE_SIZE);
  /** The inbox searches or sorts by person: that needs the whole list. */
  const [inboxNeedsAllSuggestions, setInboxNeedsAllSuggestions] = useState(false);
  const [suggestionsLoadingMore, setSuggestionsLoadingMore] = useState(false);
  const [suggestionsMoreError, setSuggestionsMoreError] = useState<string | null>(null);
  /** Counts finished list loads, so suggestions opened on their own are read again afterwards. */
  const [suggestionRevision, setSuggestionRevision] = useState(0);
  const [reviewSuggestions, setReviewSuggestions] = useState<ReviewSuggestion[]>([]);
  const [suggestionsLoading, setSuggestionsLoading] = useState(true);
  const [suggestionsPending, setSuggestionsPending] = useState(false);
  const [personSuggestionsBlocked, setPersonSuggestionsBlocked] = useState(false);
  const [suggestionsError, setSuggestionsError] = useState<string | null>(null);
  const autoReviewToken = useRef<number>();
  // Once the reviewer acts on the page (opens „Mehr“, marks a face, types), a start tab decided later
  // must not switch the area under them; they stay where they are.
  const [, setAutoReviewYielded] = useState(0);
  const yieldAutoReview = () => {
    if (autoReviewToken.current === undefined) return;
    autoReviewToken.current = undefined;
    setAutoReviewYielded((count) => count + 1);
  };
  const [workflowFeedback, setWorkflowFeedback] = useState<ReviewFeedback | null>(null);
  const workflowFeedbackId = useId();
  /** Undo of the change the success notice describes, offered by the change history while it is the latest. */
  const [noticeUndo, setNoticeUndo] = useState<() => void>();
  const handleRecentUndo = React.useCallback(
    (undo: (() => void) | undefined) => setNoticeUndo(() => undo),
    [],
  );
  // Success notices must not follow the user to other pages or linger for minutes.
  useEffect(() => {
    if (!active) setWorkflowFeedback(null);
  }, [active]);
  useEffect(() => {
    if (!workflowFeedback || workflowFeedback.kind === "error") return;
    const timer = window.setTimeout(() => setWorkflowFeedback(null), 60_000);
    return () => window.clearTimeout(timer);
  }, [workflowFeedback]);
  // Opening the page through a jump must not flash the suggestions inbox first:
  // derive the work area from the destination right away.
  const [workspaceView, setWorkspaceView] = useState<ReviewWorkspaceView>(() => {
    if (importJobId) return "open";
    if (navigationTarget?.groupKey) {
      return "archive";
    }
    if (typeof navigationTarget?.clusterId === "number") {
      return navigationTarget.personName ? "people" : "open";
    }
    const requested = navigationTarget?.reviewView;
    return requested &&
      requested !== "shared" &&
      requested !== "directory" &&
      requested !== "assignments"
      ? requested
      : "suggestions";
  });
  const workspaceViewRef = useRef(workspaceView);
  workspaceViewRef.current = workspaceView;
  const {
    jobs: importJobs,
    review: importReview,
    error: importReviewError,
    refresh: refreshImportReview,
  } = useImportReview(active && workspaceView === "open" && !sharedReviewActive, importJobId);
  const selectedImport = importJobs.find((job) => job.id === importJobId);
  const importHasPartialReview = Boolean(
    importJobId &&
    selectedImport?.photos_available &&
    !["completed", "cancelled", "failed"].includes(selectedImport.status) &&
    !importReview?.review_ready,
  );
  const [workingImport, setWorkingImport] = useState<string>();
  const partialImportShown = Boolean(
    importJobId && (importHasPartialReview || workingImport === importJobId),
  );

  // Every change also reaches this window as an event. Own writes reload right
  // away; their echo must not reload the same data a second time.
  const [echo] = useState(createEchoFilter);
  useEffect(
    () => subscribeToTopic<ClustersEvent>("clusters", (event) => echo.note(event?.reason)),
    [echo],
  );
  const [streamOpen, setStreamOpen] = useState(() => getConnectionStatus() === "open");
  useEffect(() => subscribeToConnectionStatus((status) => setStreamOpen(status === "open")), []);

  // The concrete proposals are the default; batch review is an explicit choice.
  const [suggestionModeChoice, setSuggestionModeChoice] = useState<"person" | "groups">("groups");
  const batchEnabled = active && !sharedReviewActive && !profileCorrection;
  const perGroupCount =
    personSuggestionList.total + (suggestionPersonId === undefined ? reviewSuggestions.length : 0);
  const [batchVisible, setBatchVisible] = useState(false);
  const batch = usePersonBatchSuggestions({
    enabled: batchEnabled,
    visible: batchVisible,
    personId: suggestionPersonId,
    echo,
    onAccepted: ({ personName, count, historyAction, parts }) => {
      rememberAssignedPerson(personName);
      // Parts of one accept are one step; only several separate steps have no single undo.
      setWorkflowFeedback({
        kind: "success",
        undoActionId: historyAction?.id,
        undoLabel: parts > 1 ? undefined : "Zuordnung rückgängig",
        message:
          `${countWithLabel(count, "Gesicht", "Gesichter")} „${labelOf(personName)}“ zugeordnet.` +
          (parts > 1
            ? ` Rückgängig machen kannst du das im Änderungsverlauf in ${parts} Schritten.` +
              (count > MAX_HISTORY_STEP_FACES
                ? ` Ein Schritt umfasst höchstens ${MAX_HISTORY_STEP_FACES.toLocaleString("de-DE")} Gesichter.`
                : "")
            : ""),
      });
      setAssignmentRevision((revision) => revision + 1);
    },
    onMessage: (kind, message) => setWorkflowFeedback({ kind, message }),
  });
  const batchHasItems =
    batch.state.reviewable && (batch.state.persons.length > 0 || batch.state.total > 0);
  const batchWaiting =
    batchEnabled && (!batch.state.loaded || (batch.state.pending && !batch.state.reviewable));
  const suggestionMode = proposalDetail ? "groups" : suggestionModeChoice;
  const referenceHint = personReferenceHint(
    batch.state.references,
    suggestionPersonName ? labelOf(suggestionPersonName) : "dieser Person",
    perGroupCount,
  );
  const nextBatchVisible =
    batchEnabled &&
    workspaceView === "suggestions" &&
    !proposalDetail &&
    suggestionMode === "person";
  useEffect(() => setBatchVisible(nextBatchVisible), [nextBatchVisible]);
  const showSuggestionModes =
    !proposalDetail &&
    batchEnabled &&
    (suggestionMode === "person" || batchHasItems || batch.state.pending);
  const reviewClusterCounts = importReview?.group_counts;
  const newFaceIds = useMemo(() => new Set(importReview?.face_ids ?? []), [importReview]);

  const [assignmentRevision, setAssignmentRevision] = useState(0);
  const [archiveSelection, setArchiveSelection] = useState<ArchiveSelection | null>(null);
  const [clusterSearch, setClusterSearch] = useState("");
  const savedFilterNavigation = useRef<ReviewFilter>();
  /** Window of stacked groups that is in the DOM (see utils/sectionWindow). */
  const [sectionRange, setSectionRange] = useState<SectionRange>(initialSectionRange);
  const [rangeFollow, setRangeFollow] = useState<{
    scope: string | null;
    key: string | null;
    index: number;
  }>({ scope: null, key: null, index: -1 });
  /** Section whose screen position is kept while the window grows or shrinks. */
  const pendingWindowAnchor = useRef<{ key: string; offset: number } | null>(null);
  // Groups to continue with when the current one disappears after a mutation; expires (#324).
  const workflowFallback = useWorkflowFallback();
  /** Until when focus goes to the next group's „Ganze Gruppe auswählen“ once an action from the review area is done. */
  const focusNextGroupUntil = useRef<number>();
  // Full picture behind a face crop, so a crop can be judged in its context.
  const [faceGallery, setFaceGallery] = useState<FaceGalleryContext | null>(null);
  const [galleryAssignment, setGalleryAssignment] = useState<{
    gallery: FaceGalleryContext;
    face: ClusterFace;
    error?: string;
  }>();
  const [galleryAssignments, setGalleryAssignments] = useState<{
    gallery: FaceGalleryContext;
    ids: ReadonlySet<number>;
    lastFaceId: number;
    notice: string;
  }>();
  const activeGalleryAssignment =
    galleryAssignment?.gallery === faceGallery ? galleryAssignment : undefined;
  const activeGalleryAssignments =
    galleryAssignments?.gallery === faceGallery ? galleryAssignments : undefined;
  const lastGalleryArchiveAttempt = useRef<FaceGalleryContext | null>(null);
  const suggestionPhotoRequest = useRef<AbortController | null>(null);
  const groupPhotoRequest = useRef<AbortController | null>(null);
  const personManagementRequest = useRef<AbortController>();
  const [clusterLabelInput, setClusterLabelInput] = useState("");
  const [managedPerson, setManagedPerson] = useState<PersonDirectoryEntry>();
  const [managementLoading, setManagementLoading] = useState(false);
  const [selectedFaceIds, setSelectedFaceIds] = useState<number[]>([]);
  const [faceSelectionMode, setFaceSelectionMode] = useState(false);
  const [groupSelectionMode, setGroupSelectionMode] = useState(false);
  const [groupAssignmentOpen, setGroupAssignmentOpen] = useState(false);
  useLayoutEffect(() => {
    setSelectedFaceIds((current) => (current.length ? [] : current));
  }, [importJobId]);
  const selectedFaceIdsRef = useRef(selectedFaceIds);
  selectedFaceIdsRef.current = selectedFaceIds;
  const selectedTargetRef = useRef(selectedTarget);
  selectedTargetRef.current = selectedTarget;
  // „Ohne Namen“: size order and filter, and groups chosen for one shared action.
  const [openSort, setOpenSort] = useState<OpenGroupSort>("default");
  const [openSize, setOpenSize] = useState<OpenGroupSize>("all");
  const [groupSelection, setGroupSelection] = useState<ReadonlySet<number>>(() => new Set());
  /** Known faces per selected group, to follow it through a background regrouping. */
  const groupSelectionFaces = useRef(new Map<number, number[]>());
  const [groupProgress, setGroupProgress] = useState<{ done: number; total: number }>();
  const [sortOutConfirmation, setSortOutConfirmation] = useState<SortOutConfirmation>();
  const [assignmentEditorOpen, setAssignmentEditorOpen] = useState(false);
  const preparingSortOut = useRef(false);
  /** Group that vanished in a background regrouping while it was open; being followed. */
  const remapRef = useRef<number | null>(null);
  const [remapVersion, setRemapVersion] = useState(0);
  /** Faces last seen in the open group. */
  const openGroupFaces = useRef<{ clusterId: number; faceIds: number[] }>();

  const [detailModal, setDetailModal] = useState<DetailModalState>(null);
  const [modalError, setModalError] = useState<string | null>(null);
  const [isListLoading, setIsListLoading] = useState(true);
  const [listReady, setListReady] = useState(false);
  const listReadyRef = useRef(listReady);
  listReadyRef.current = listReady;
  const [listError, setListError] = useState("");
  const [loadingArchive, setLoadingArchive] = useState<FaceReviewGroupKey | null>(null);
  const [archiveError, setArchiveError] = useState<{ group: FaceReviewGroupKey; text: string }>();
  const [isMutating, setIsMutating] = useState(false);
  const detailModalRef = useRef<HTMLElement>(null);
  useModalFocus(
    detailModalRef,
    () => setDetailModal(null),
    !isMutating,
    detailModal !== null && !sharedReviewActive,
  );
  const [highlightedClusterId, setHighlightedClusterId] = useState<number | null>(null);
  const [clusterDetailsMap, setClusterDetailsMap] = useState<Record<number, ClusterDetails>>({});
  const [loadingClusterIds, setLoadingClusterIds] = useState<Set<number>>(new Set());
  const [clusterErrors, setClusterErrors] = useState<Record<number, string>>({});
  const libraryRequests = useRef(new AbortController());
  const listRequestIdRef = useRef(0);
  const suggestionRequest = useRef<AbortController | null>(null);
  const moreSuggestionsRequest = useRef<AbortController | null>(null);
  const suggestionLibrary = useRef<string | null>(null);
  const suggestionMutation = useRef<AbortSignal>();
  const suggestionPane = useRef<HTMLDivElement>(null);
  const suggestionAnchor = useRef<{
    scroller: HTMLElement;
    cards: { key: string; top: number }[];
  }>();
  const detailsRequestIdRef = useRef(0);
  const appliedNavigationTokenRef = useRef<number | null>(null);
  const compactRoutePending =
    compact && hasGroupDestination && appliedNavigationTokenRef.current !== navigationTarget?.token;
  const pendingNavigationClusterIdRef = useRef<number | null>(null);
  const pendingMainScrollClusterIdRef = useRef<number | null>(null);
  const selectionSourceRef = useRef<"explicit" | "navigation" | "scroll" | "system">("system");
  // Tracks the view the default-selection effect last resolved, so it can tell a
  // fresh entry into a view (snap to the sidebar's first item) from later reruns
  // within the same view (preserve the user's pick).
  const resolvedWorkspaceViewRef = useRef<ReviewWorkspaceView | null>(null);
  const clusterDetailsMapRef = useRef<Record<number, ClusterDetails>>({});
  const loadingClusterIdsRef = useRef<Set<number>>(new Set());
  const headerRef = useRef<HTMLDivElement | null>(null);
  const detailContentRef = useRef<HTMLDivElement | null>(null);
  const sidebarRef = useRef<HTMLElement>(null);
  const reviewPageRef = useRef<HTMLDivElement>(null);
  const compactBackRef = useRef<HTMLButtonElement>(null);
  const compactNavigationRef = useRef<HTMLDivElement>(null);
  const compactSidebarScroll = useRef<Partial<Record<ReviewWorkspaceView, number>>>({});
  const compactListOpener = useRef<HTMLElement | null>(null);
  const compactFocus = useRef<"list" | "detail">();
  const pendingCompactArchiveSection = useRef<string>();
  const restoredReview = useRef<ReviewWorkspace>();
  const pendingWorkspaceScroll = useRef<Pick<ReviewWorkspace, "scrollTop" | "sidebarTop">>();
  const pendingArchiveScroll = useRef<string>();
  const sectionRefs = useRef<Record<string, HTMLElement | null>>({});
  const appendedSectionFocus = useRef<{ key: string; scope: string }>();
  const liveRefreshTimerRef = useRef<number | null>(null);
  const needsCatchUpRefreshRef = useRef(false);
  const reviewLiveRevision = useRef(0);
  const reviewConnection = useRef<"connecting" | "open" | "closed">();
  const reviewConnectionOpened = useRef(false);
  const suggestionsBootstrapped = useRef(false);
  /** Schedules the coalesced list refresh; set while the page is active. */
  const scheduleListRefreshRef = useRef<(delay?: number) => void>();
  const startRemapRef = useRef<(clusterId: number, next: ClusterSummary[]) => void>();
  const suggestionsNeedRefresh = useRef(false);
  const followupSuggestions = useRef(false);
  const getDetailScroller = React.useCallback(() => {
    const inner = detailContentRef.current;
    if (!compact && inner && getComputedStyle(inner).overflowY === "auto") return inner;
    return reviewPageRef.current?.closest<HTMLElement>(".page-content") ?? null;
  }, [compact]);

  const { replaceWithOverview } = useWorkspaceNavigation<ReviewWorkspace>("review", {
    capture: () => ({
      view: workspaceView,
      target: selectedTarget,
      archive: archiveSelection,
      search: clusterSearch,
      sectionCount: sectionRange.end,
      sectionStart: sectionRange.start,
      scrollTop: detailContentRef.current?.scrollTop ?? 0,
      sidebarTop:
        sidebarRef.current?.querySelector(
          ".cluster-nav-section__body--scroll, .cluster-person-tree__list",
        )?.scrollTop ?? 0,
    }),
    restore: (snapshot) => {
      savedFilterNavigation.current = undefined;
      restoredReview.current = snapshot;
      pendingWorkspaceScroll.current = {
        scrollTop: snapshot?.scrollTop ?? 0,
        sidebarTop: snapshot?.sidebarTop ?? 0,
      };
      compactFocus.current = undefined;
      pendingCompactArchiveSection.current = undefined;
      if (!snapshot) {
        compactSidebarScroll.current = {};
        compactListOpener.current = null;
      }
      pendingArchiveScroll.current = undefined;
      cancelPendingNavigation();
      selectionSourceRef.current = "navigation";
      setWorkspaceView(snapshot?.view ?? "suggestions");
      setSelectedTarget(snapshot?.target ?? null);
      setArchiveSelection(snapshot?.archive ?? null);
      setClusterSearch(snapshot?.search ?? "");
      setSectionRange(
        snapshot
          ? { start: snapshot.sectionStart ?? 0, end: snapshot.sectionCount }
          : initialSectionRange(),
      );
      setSelectedFaceIds([]);
      setDetailModal(null);
      setSortOutConfirmation(undefined);
      setAssignmentEditorOpen(false);
      setFaceGallery(null);
      setWorkflowFeedback(null);
      setAssignmentRevision((value) => value + 1);
    },
  });

  useEffect(() => {
    setModalError(null);
  }, [detailModal?.type]);

  const selectedClusterId = selectedTarget?.type === "cluster" ? selectedTarget.clusterId : null;
  const selectedReviewGroupKey = selectedTarget?.type === "group" ? selectedTarget.groupKey : null;
  useLayoutEffect(() => {
    setFaceSelectionMode(false);
    setGroupSelectionMode(false);
    setGroupAssignmentOpen(false);
  }, [workspaceView, importJobId, profileId, selectedReviewGroupKey]);
  const sortOutContext = useMemo(
    () => ({ active, workspaceView, selectedClusterId, token: navigationTarget?.token }),
    [active, navigationTarget?.token, selectedClusterId, workspaceView],
  );
  const currentSortOutContext = useRef(sortOutContext);
  currentSortOutContext.current = sortOutContext;
  useEffect(() => setSortOutConfirmation(undefined), [sortOutContext]);
  const isDetailsLoading =
    selectedClusterId !== null
      ? loadingClusterIds.has(selectedClusterId)
      : selectedReviewGroupKey !== null && loadingArchive === selectedReviewGroupKey;
  const selectedArchiveError =
    archiveError?.group === selectedReviewGroupKey ? archiveError.text : "";

  const selectedSummary = useMemo(
    () =>
      selectedClusterId === null
        ? null
        : clusters.find((cluster) => cluster.cluster_id === selectedClusterId) || null,
    [clusters, selectedClusterId],
  );

  const selectedReviewGroupSummary = useMemo(
    () =>
      selectedReviewGroupKey === null
        ? null
        : reviewGroups.find((group) => group.group_key === selectedReviewGroupKey) || null,
    [reviewGroups, selectedReviewGroupKey],
  );

  const allOpenClusters = useMemo(
    () => clusters.filter((cluster) => !(cluster.person_name || "").trim()),
    [clusters],
  );
  const openClusters = useMemo(
    () =>
      importJobId
        ? allOpenClusters.filter((cluster) => Boolean(reviewClusterCounts?.[cluster.cluster_id]))
        : allOpenClusters,
    [allOpenClusters, importJobId, reviewClusterCounts],
  );

  const suggestedNames = useMemo(() => {
    const names = new Map<number, string>();
    for (const item of personSuggestions) names.set(item.cluster_id, item.person_name);
    for (const person of batch.state.persons) {
      for (const group of person.groups)
        if (group.cluster_id !== null && !names.has(group.cluster_id))
          names.set(group.cluster_id, person.person_name);
    }
    return names;
  }, [batch.state.persons, personSuggestions]);

  // The queue, keyboard navigation and post-action continuation use the same matches.
  const sortedOpenGroups = useMemo(
    () => arrangeOpenGroups(openClusters, openSort, openSize),
    [openClusters, openSize, openSort],
  );
  const openSearch = clusterSearch.trim().toLocaleLowerCase("de");
  const listedOpenClusters = useMemo(() => {
    if (workspaceView !== "open" || !openSearch) return sortedOpenGroups;
    return sortedOpenGroups.filter((group) => {
      const name = suggestedNames.get(group.cluster_id);
      return (
        [groupTitle(group), groupNumberLabel(group.cluster_id), UNKNOWN_PERSON_LABEL].some(
          (label) => label.toLocaleLowerCase("de").includes(openSearch),
        ) || Boolean(name && matchesPerson(personStore.index.find(name) ?? { name }, openSearch))
      );
    });
  }, [openSearch, personStore.index, sortedOpenGroups, suggestedNames, workspaceView]);

  const importGroupsPending = Boolean(
    importReview?.review_ready &&
    (!listReady || Object.keys(reviewClusterCounts ?? {}).length > openClusters.length),
  );

  const currentScope = useMemo(() => {
    if (
      selectedTarget?.type !== "cluster" ||
      (profileCorrection && (!profileName || selectedSummary?.person_name !== profileName))
    ) {
      return null;
    }
    if (
      importJobId &&
      !openClusters.some((cluster) => cluster.cluster_id === selectedTarget.clusterId)
    )
      return null;
    const personName = selectedSummary?.person_name?.trim() || "";
    if (personName) {
      // All groups of this person, so they can be scrolled through in one pass.
      return {
        kind: "person" as const,
        label: personName,
        displayLabel: labelOf(personName),
        description: "Alle Gesichtsgruppen dieser Person",
        clusters: clusters.filter((cluster) => (cluster.person_name || "").trim() === personName),
      };
    }
    // The unnamed queue is ordered independently of the single group shown on the right.
    return {
      kind: "unknown" as const,
      label: UNKNOWN_PERSON_LABEL,
      description: "Alle neuen Gesichtsgruppen",
      clusters: listedOpenClusters,
    };
  }, [
    clusters,
    importJobId,
    labelOf,
    listedOpenClusters,
    openClusters,
    profileCorrection,
    profileName,
    selectedSummary,
    selectedTarget,
  ]);

  const scopedClusterIds = useMemo(
    () => currentScope?.clusters.map((cluster) => cluster.cluster_id) ?? [],
    [currentScope],
  );

  // Archived faces arrive as one flat list spanning many clusters. Group them by
  // their original cluster so related crops stay together instead of forming one
  // undifferentiated wall of faces.
  const reviewGroupSections = useMemo(() => {
    if (
      selectedReviewGroupKey === null ||
      reviewGroupDetails?.group_key !== selectedReviewGroupKey
    ) {
      return [] as Array<{ key: string; label: string; faces: ClusterFace[] }>;
    }
    const byCluster = new Map<number, ClusterFace[]>();
    const ungrouped: ClusterFace[] = [];
    reviewGroupDetails.faces.forEach((face) => {
      if (face.cluster_id == null) {
        ungrouped.push(face);
        return;
      }
      const existing = byCluster.get(face.cluster_id);
      if (existing) {
        existing.push(face);
      } else {
        byCluster.set(face.cluster_id, [face]);
      }
    });

    const sections = Array.from(byCluster.entries())
      .sort((a, b) => b[1].length - a[1].length)
      .map(([clusterId, faces]) => {
        const summary = clusters.find((cluster) => cluster.cluster_id === clusterId);
        return {
          key: `cluster-${clusterId}`,
          label: summary?.cluster_label?.trim() || `Gruppe ${clusterId}`,
          faces,
        };
      });

    if (ungrouped.length > 0) {
      sections.push({ key: "ungrouped", label: "Einzelne Gesichter", faces: ungrouped });
    }
    return sections;
  }, [selectedReviewGroupKey, reviewGroupDetails, clusters]);

  /**
   * One uniform list of stacked groups for the detail pane, used by all three
   * work areas: the archive's sub-groups, every group of the selected person,
   * while „Ohne Namen“ shows one group at a time. Cluster-backed sections load
   * their faces lazily.
   */
  const detailSections = useMemo(() => {
    if (selectedTarget?.type === "group") {
      return reviewGroupSections.map((section) => ({
        key: section.key,
        clusterId: null as number | null,
        label: section.label,
        faceCount: section.faces.length,
        faces: section.faces,
        loaded: true,
        placementPending: false,
      }));
    }
    const groups = currentScope?.clusters ?? [];
    const visibleGroups =
      workspaceView === "open"
        ? groups.filter((group) => group.cluster_id === selectedClusterId)
        : groups;
    return visibleGroups.map((cluster) => {
      const entry = clusterDetailsMap[cluster.cluster_id];
      return {
        key: `cluster-${cluster.cluster_id}`,
        clusterId: cluster.cluster_id as number | null,
        label: groupTitle(cluster),
        faceCount: entry?.face_count ?? cluster.face_count,
        faces: entry?.faces ?? [],
        loaded: !!entry,
        placementPending: isPlacementPending(cluster),
      };
    });
  }, [
    selectedTarget,
    selectedClusterId,
    reviewGroupSections,
    currentScope,
    clusterDetailsMap,
    workspaceView,
  ]);

  /** Section the sidebar highlights / the header acts on. */
  const activeArchiveSectionKey =
    archiveSelection?.groupKey === selectedReviewGroupKey ? archiveSelection.sectionKey : null;
  const activeSectionKey =
    selectedTarget?.type === "cluster"
      ? `cluster-${selectedTarget.clusterId}`
      : activeArchiveSectionKey;

  // Render the stack in batches so a large scope stays responsive, but always
  // include the active group so it can be scrolled to.
  const activeSectionIndex = detailSections.findIndex(
    (section) => section.key === activeSectionKey,
  );
  const actionSection = detailSections[activeSectionIndex];
  const actionSectionFaceIds = actionSection?.faces.map((face) => face.id) ?? [];
  const actionSectionNewFaceIds = importJobId
    ? actionSectionFaceIds.filter((id) => newFaceIds.has(id))
    : [];
  const scopedSections = useMemo(
    () =>
      compactDetail && activeSectionKey
        ? detailSections.filter((section) => section.key === activeSectionKey)
        : detailSections,
    [activeSectionKey, compactDetail, detailSections],
  );
  const scopeFacesById = useMemo(
    () =>
      new Map(
        scopedSections.flatMap((section) => section.faces.map((face) => [face.id, face] as const)),
      ),
    [scopedSections],
  );
  const checkedFaceIds = selectedFaceIds.filter((faceId) => scopeFacesById.has(faceId));
  const selectedFaceIdSet = new Set(checkedFaceIds);
  const scopeResetKey = `${workspaceView}:${currentScope?.label ?? ""}:${selectedReviewGroupKey ?? ""}`;
  const scopedActiveIndex = scopedSections.findIndex((section) => section.key === activeSectionKey);
  // Only a window of the stack is rendered, however deep the active group is. A new scope starts at
  // the top; a new active group pulls the window to it. Both are derived while rendering.
  let storedRange = sectionRange;
  if (
    rangeFollow.scope !== scopeResetKey ||
    rangeFollow.key !== activeSectionKey ||
    rangeFollow.index !== scopedActiveIndex
  ) {
    storedRange = rangeAroundActive(
      rangeFollow.scope === scopeResetKey ? sectionRange : initialSectionRange(),
      scopedSections.length,
      scopedActiveIndex,
    );
    setSectionRange(storedRange);
    setRangeFollow({ scope: scopeResetKey, key: activeSectionKey, index: scopedActiveIndex });
  }
  const windowRange = clampSectionRange(storedRange, scopedSections.length);
  const visibleSections = useMemo(
    () => scopedSections.slice(windowRange.start, windowRange.end),
    [scopedSections, windowRange.start, windowRange.end],
  );
  const hiddenBeforeCount = windowRange.start;
  const archiveFacesMissing =
    selectedTarget?.type === "group" && reviewGroupDetails?.group_key === selectedReviewGroupKey
      ? missingArchiveFaces(reviewGroupDetails)
      : 0;
  const hiddenSectionCount = scopedSections.length - windowRange.end;

  useEffect(() => {
    const position = pendingWorkspaceScroll.current;
    if (
      !active ||
      !position ||
      workspaceView === "suggestions" ||
      isListLoading ||
      isDetailsLoading
    )
      return;
    const frame = window.requestAnimationFrame(() => {
      if (pendingWorkspaceScroll.current !== position) return;
      detailContentRef.current?.scrollTo({ top: position.scrollTop });
      sidebarRef.current
        ?.querySelector(".cluster-nav-section__body--scroll, .cluster-person-tree__list")
        ?.scrollTo({ top: position.sidebarTop });
      pendingWorkspaceScroll.current = undefined;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [active, detailSections, isDetailsLoading, isListLoading, workspaceView]);

  useLayoutEffect(() => {
    if (
      !active ||
      !compact ||
      profileCorrection ||
      sharedReviewActive ||
      workspaceView === "suggestions" ||
      pendingWorkspaceScroll.current
    )
      return;
    const focus = compactFocus.current;
    const scroller = getDetailScroller();
    if (!scroller) return;
    if (compactDetail) {
      scroller.scrollTop = 0;
      if (focus === "detail") {
        compactBackRef.current?.focus({ preventScroll: true });
        compactFocus.current = undefined;
      }
    } else if (focus === "list") {
      scroller.scrollTop = compactSidebarScroll.current[workspaceView] ?? 0;
      const opener = compactListOpener.current;
      (opener?.isConnected && sidebarRef.current?.contains(opener)
        ? opener
        : sidebarRef.current
      )?.focus({ preventScroll: true });
      compactFocus.current = undefined;
    }
  }, [
    active,
    compact,
    compactDetail,
    getDetailScroller,
    navigationTarget?.token,
    profileCorrection,
    sharedReviewActive,
    workspaceView,
  ]);
  const faceGalleryContextLabel =
    selectedTarget?.type === "group"
      ? `Kategorie: ${selectedReviewGroupSummary?.label || "Gesichter prüfen"}`
      : currentScope?.kind === "person"
        ? `Person: ${currentScope.displayLabel}`
        : `Kategorie: ${currentScope?.label || UNKNOWN_PERSON_LABEL}`;

  useLayoutEffect(() => {
    const appended = appendedSectionFocus.current;
    if (!appended) return;
    appendedSectionFocus.current = undefined;
    if (active && showDetail && appended.scope === scopeResetKey) {
      sectionRefs.current[appended.key]?.focus();
    }
  }, [active, scopeResetKey, showDetail, visibleSections]);

  /** Scroll one stacked group into view. Returns false if it is not rendered. */
  const scrollToSection = React.useCallback(
    (sectionKey: string, behavior: ScrollBehavior = "smooth") => {
      const node = sectionRefs.current[sectionKey];
      const scroller = getDetailScroller();
      if (!node || !scroller) {
        return false;
      }
      if (activeSectionKey === sectionKey && workspaceView === "open") {
        scroller.scrollTo({ top: 0, behavior });
        return true;
      }
      if (compactDetail && activeSectionKey === sectionKey) return true;
      const offset =
        (node.getBoundingClientRect().top - scroller.getBoundingClientRect().top) /
        workspaceLayoutScale();
      const nextTop = scroller.scrollTop + offset - 8;
      scroller.scrollTo({ top: Math.max(0, nextTop), behavior });
      return true;
    },
    [activeSectionKey, compactDetail, getDetailScroller, workspaceView],
  );

  const captureDetailAnchor = React.useCallback(() => {
    if (!showDetail) return null;
    const scroller = getDetailScroller();
    if (!scroller || pendingMainScrollClusterIdRef.current !== null) {
      return null;
    }
    const scrollerTop = scroller.getBoundingClientRect().top;
    const anchor = Object.entries(sectionRefs.current)
      .map(([key, node]) => ({ key, node }))
      .filter((entry): entry is { key: string; node: HTMLElement } => !!entry.node)
      .sort((a, b) => a.node.getBoundingClientRect().top - b.node.getBoundingClientRect().top)
      .find((entry) => entry.node.getBoundingClientRect().bottom > scrollerTop);
    if (!anchor) return null;
    return {
      key: anchor.key,
      offset: (anchor.node.getBoundingClientRect().top - scrollerTop) / workspaceLayoutScale(),
    };
  }, [getDetailScroller, showDetail]);

  const restoreDetailAnchor = React.useCallback(
    (anchor: ReturnType<typeof captureDetailAnchor>) => {
      if (!anchor || pendingMainScrollClusterIdRef.current !== null) return;
      window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => {
          const scroller = getDetailScroller();
          const node = sectionRefs.current[anchor.key];
          if (!scroller || !node || pendingMainScrollClusterIdRef.current !== null) {
            return;
          }
          const nextOffset =
            (node.getBoundingClientRect().top - scroller.getBoundingClientRect().top) /
            workspaceLayoutScale();
          scroller.scrollTop += nextOffset - anchor.offset;
        });
      });
    },
    [getDetailScroller],
  );

  // Keeps the group the person was looking at in place while the window gains or loses groups.
  useLayoutEffect(() => {
    const anchor = pendingWindowAnchor.current;
    if (!anchor) return;
    pendingWindowAnchor.current = null;
    const scroller = getDetailScroller();
    const node = sectionRefs.current[anchor.key];
    if (!scroller || !node) return;
    const offset =
      (node.getBoundingClientRect().top - scroller.getBoundingClientRect().top) /
      workspaceLayoutScale();
    scroller.scrollTop += offset - anchor.offset;
  }, [getDetailScroller, windowRange.start, windowRange.end]);

  const showEarlierSections = () => {
    pendingWindowAnchor.current = captureDetailAnchor();
    setSectionRange(extendRangeUp(windowRange, scopedSections.length));
  };

  const showLaterSections = () => {
    const nextSection = scopedSections[windowRange.end];
    if (!nextSection) return;
    appendedSectionFocus.current = { key: nextSection.key, scope: scopeResetKey };
    pendingWindowAnchor.current = captureDetailAnchor();
    setSectionRange(extendRangeDown(windowRange, scopedSections.length));
  };

  // Compact shape for the sidebar, which lists the archive sub-groups the same
  // way the other work areas list their clusters.
  const archiveSectionSummaries = useMemo(
    () =>
      reviewGroupSections.map((section) => ({
        key: section.key,
        label: section.label,
        faceCount: section.faces.length,
        representativeFaceId: section.faces[0]?.id,
      })),
    [reviewGroupSections],
  );

  const selectedClusterLabel =
    selectedTarget?.type === "cluster"
      ? selectedSummary
        ? groupTitle({
            ...selectedSummary,
            face_count: actionSection?.faceCount ?? selectedSummary.face_count,
          })
        : groupNumberLabel(selectedTarget.clusterId)
      : actionSection?.label || selectedReviewGroupSummary?.label || "Arbeitsliste";

  const assignedClusters = useMemo(
    () => clusters.filter((cluster) => (cluster.person_name || "").trim()),
    [clusters],
  );
  const suggestionCount =
    (batchHasItems ? batch.state.total : personSuggestionList.total) + reviewSuggestions.length;
  const updateLoadingClusterIds = React.useCallback((clusterIds: number[], isLoading: boolean) => {
    if (clusterIds.length === 0) {
      return;
    }
    const next = new Set(loadingClusterIdsRef.current);
    clusterIds.forEach((clusterId) => {
      if (isLoading) {
        next.add(clusterId);
      } else {
        next.delete(clusterId);
      }
    });
    loadingClusterIdsRef.current = next;
    setLoadingClusterIds(next);
  }, []);

  const normalizeClusterDetails = React.useCallback(
    (details: ClusterDetails): ClusterDetails => ({
      ...details,
      faces: Array.isArray(details.faces) ? details.faces : [],
    }),
    [],
  );

  const mergeClusterDetails = React.useCallback((entries: Record<number, ClusterDetails>) => {
    if (Object.keys(entries).length === 0) {
      return;
    }
    clusterDetailsMapRef.current = {
      ...clusterDetailsMapRef.current,
      ...entries,
    };
    setClusterDetailsMap(clusterDetailsMapRef.current);
  }, []);

  // Load one cluster's faces on demand. Cached and in-flight clusters are
  // skipped so repeated triggers (scroll, neighbour preload, re-observe) never
  // hit the backend twice for the same cluster.
  const loadClusterFaces = React.useCallback(
    async (clusterId: number, refresh = false) => {
      if (
        (!refresh && clusterDetailsMapRef.current[clusterId]) ||
        loadingClusterIdsRef.current.has(clusterId)
      ) {
        return;
      }
      const { signal } = libraryRequests.current;
      updateLoadingClusterIds([clusterId], true);
      try {
        const details = await fetchClusterFaces(clusterId, signal);
        if (signal.aborted) return;
        if (!details) {
          // A background regrouping may have replaced the group; the list refresh follows its faces.
          const open = selectedTargetRef.current;
          if (
            open?.type === "cluster" &&
            open.clusterId === clusterId &&
            remapRef.current !== clusterId
          ) {
            scheduleListRefreshRef.current?.(FINAL_REFRESH_DELAY_MS);
          }
          throw new Error("Diese Gesichtsgruppe ist nicht mehr verfügbar.");
        }
        mergeClusterDetails({ [clusterId]: normalizeClusterDetails(details) });
        setClusterErrors((current) =>
          current[clusterId] ? { ...current, [clusterId]: "" } : current,
        );
      } catch (error) {
        if (!signal.aborted)
          setClusterErrors((current) => ({
            ...current,
            [clusterId]:
              error instanceof Error
                ? error.message
                : "Die Gesichtsgruppe konnte nicht geladen werden.",
          }));
      } finally {
        if (!signal.aborted) updateLoadingClusterIds([clusterId], false);
      }
    },
    [mergeClusterDetails, normalizeClusterDetails, updateLoadingClusterIds],
  );

  const personsLoadedRef = useRef(false);
  const personsLoadingRef = useRef(false);
  // The shared person store reloads on rename and merge events; mirror it so the
  // combobox labels do not stay stale until the page is reloaded.
  useEffect(() => {
    if (personStore.ready && personsLoadedRef.current)
      setPersons(personStore.index.persons as PersonOption[]);
  }, [personStore]);
  const ensurePersonsLoaded = React.useCallback((refresh = false) => {
    if (personsLoadingRef.current || (personsLoadedRef.current && !refresh)) return;
    personsLoadingRef.current = true;
    const { signal } = libraryRequests.current;
    setPeopleStatus("loading");
    void listPersons()
      .then((data) => {
        if (signal.aborted) return;
        personsLoadedRef.current = true;
        setPersons(data);
        setPeopleStatus("ready");
      })
      .catch((error) => {
        if (signal.aborted) return;
        personsLoadedRef.current = false;
        setPeopleStatus("error");
        console.error("Fehler beim Laden der Personenliste:", error);
      })
      .finally(() => {
        if (!signal.aborted) personsLoadingRef.current = false;
      });
  }, []);

  useEffect(() => {
    if (
      active &&
      peopleStatus === "idle" &&
      (workspaceView !== "suggestions" ||
        detailModal ||
        proposalDetail ||
        suggestionPersonId !== undefined)
    ) {
      ensurePersonsLoaded();
    }
  }, [
    active,
    workspaceView,
    detailModal,
    proposalDetail,
    ensurePersonsLoaded,
    peopleStatus,
    suggestionPersonId,
  ]);

  const captureSuggestionAnchor = React.useCallback(() => {
    const pane = suggestionPane.current;
    const scroller = pane?.closest<HTMLElement>(".page-content");
    if (!pane || pane.hidden || !scroller?.scrollTop || suggestionAnchor.current) return;
    const viewport = scroller.getBoundingClientRect();
    const scale = workspaceLayoutScale();
    const cards = Array.from(
      pane.querySelectorAll<HTMLElement>("[data-suggestion-anchor]"),
    ).flatMap((card) => {
      const { top, bottom } = card.getBoundingClientRect();
      return bottom > viewport.top && top < viewport.bottom
        ? [{ key: card.dataset.suggestionAnchor!, top: (top - viewport.top) / scale }]
        : [];
    });
    suggestionAnchor.current = { scroller, cards };
  }, []);

  useLayoutEffect(() => {
    const anchor = suggestionAnchor.current;
    suggestionAnchor.current = undefined;
    if (!anchor || !active || suggestionPane.current?.hidden) return;
    const cards = new Map(
      Array.from(
        suggestionPane.current?.querySelectorAll<HTMLElement>("[data-suggestion-anchor]") ?? [],
      ).map((card) => [card.dataset.suggestionAnchor, card]),
    );
    for (const { key, top } of anchor.cards) {
      const card = cards.get(key);
      if (!card) continue;
      const offset =
        (card.getBoundingClientRect().top - anchor.scroller.getBoundingClientRect().top) /
        workspaceLayoutScale();
      anchor.scroller.scrollTop += offset - top;
      break;
    }
  });

  // „Ohne Namen“ shows the proposed person of every open group and offers it in the name field,
  // so it needs the whole (summary) list; „Vorschläge“ pages through it.
  const needAllSuggestions = workspaceView === "open" || inboxNeedsAllSuggestions;
  const suggestionDemand = useRef({ personId: suggestionPersonId, wanted: SUGGESTION_PAGE_SIZE });
  suggestionDemand.current = {
    personId: suggestionPersonId,
    wanted: needAllSuggestions ? Infinity : Math.max(SUGGESTION_PAGE_SIZE, suggestionsWanted),
  };
  const suggestionPageReader =
    (personId: number | undefined): FetchSuggestionPage =>
    (query, signal) =>
      fetchPersonSuggestionPage({ ...query, personId }, signal);

  const loadSuggestions = React.useCallback(
    async function load() {
      if (suggestionMutation.current) return;
      if (suggestionRequest.current && !suggestionRequest.current.signal.aborted) {
        followupSuggestions.current = true;
        return;
      }
      const request = new AbortController();
      suggestionRequest.current = request;
      // A reload replaces the list; a page still loading for the old one is not needed.
      moreSuggestionsRequest.current?.abort();
      const { personId, wanted } = suggestionDemand.current;
      try {
        const [people, reviews] = await Promise.all([
          loadSuggestionList(suggestionPageReader(personId), wanted, request.signal),
          fetchReviewSuggestions(request.signal),
        ]);
        if (request.signal.aborted) return;
        if (suggestionDemand.current.personId !== personId) {
          // The scope changed while loading: read the list of the new scope instead.
          followupSuggestions.current = true;
          return;
        }
        captureSuggestionAnchor();
        const sameLibrary = people.libraryId === suggestionLibrary.current;
        suggestionLibrary.current = people.libraryId;
        if (!people.pending || !sameLibrary || people.reviewable) {
          setPersonSuggestionList(people);
          setSuggestionsMoreError(null);
        }
        setSuggestionRevision((revision) => revision + 1);
        setPersonSuggestionsBlocked(people.reviewable === false);
        setReviewSuggestions(
          people.libraryId
            ? reviews.filter((item) => item.library_id === people.libraryId)
            : reviews,
        );
        setSuggestionsPending(people.pending);
        setSuggestionsError(null);
        suggestionsBootstrapped.current = true;
      } catch {
        if (!request.signal.aborted) {
          captureSuggestionAnchor();
          setSuggestionsError("Die Vorschläge konnten nicht geladen werden.");
        }
      } finally {
        if (suggestionRequest.current === request) {
          suggestionRequest.current = undefined;
          if (!request.signal.aborted) {
            setSuggestionsLoading(false);
            if (followupSuggestions.current) {
              followupSuggestions.current = false;
              void load();
            }
          }
        }
      }
    },
    [captureSuggestionAnchor],
  );

  /** Loads further pages of the list until `suggestionDemand` is met; a reload in flight takes precedence. */
  const loadMoreSuggestions = React.useCallback(async () => {
    const list = personSuggestionListRef.current;
    const { personId, wanted } = suggestionDemand.current;
    if (
      suggestionMutation.current ||
      suggestionRequest.current ||
      moreSuggestionsRequest.current ||
      list.nextCursor === null ||
      list.items.length >= wanted
    )
      return;
    const request = new AbortController();
    moreSuggestionsRequest.current = request;
    setSuggestionsLoadingMore(true);
    setSuggestionsMoreError(null);
    try {
      const next = await continueSuggestionList(
        suggestionPageReader(personId),
        list,
        wanted,
        request.signal,
      );
      if (
        request.signal.aborted ||
        personSuggestionListRef.current !== list ||
        suggestionDemand.current.personId !== personId
      )
        return;
      if (next.libraryId !== list.libraryId || next.pending !== list.pending) {
        // Another library or a pass in progress: the full reload decides what stays reviewable.
        void loadSuggestions();
        return;
      }
      captureSuggestionAnchor();
      setPersonSuggestionList(next);
      if (next.generation !== list.generation) setSuggestionRevision((revision) => revision + 1);
    } catch {
      if (!request.signal.aborted)
        setSuggestionsMoreError("Weitere Vorschläge konnten nicht geladen werden.");
    } finally {
      if (moreSuggestionsRequest.current === request) {
        moreSuggestionsRequest.current = null;
        setSuggestionsLoadingMore(false);
      }
    }
    // Reads the current demand through refs.
  }, [captureSuggestionAnchor, loadSuggestions]);

  // Top the list up whenever it holds fewer suggestions than wanted. A failed page waits for
  // „Erneut versuchen“ instead of retrying in a loop.
  useEffect(() => {
    if (
      !active ||
      sharedReviewActive ||
      profileCorrection ||
      suggestionsMoreError ||
      !suggestionsBootstrapped.current
    )
      return;
    if (personSuggestionList.nextCursor === null) return;
    if (personSuggestionList.items.length >= (needAllSuggestions ? Infinity : suggestionsWanted))
      return;
    void loadMoreSuggestions();
  }, [
    active,
    loadMoreSuggestions,
    needAllSuggestions,
    personSuggestionList,
    profileCorrection,
    sharedReviewActive,
    suggestionsMoreError,
    suggestionsWanted,
  ]);

  const requestMoreSuggestions = React.useCallback((count: number) => {
    setSuggestionsMoreError(null);
    setSuggestionsWanted((wanted) => Math.max(wanted, count));
  }, []);

  // The server scopes the list to one person, so another person reads another list.
  const loadedSuggestionScope = useRef(suggestionPersonId);
  useEffect(() => {
    if (loadedSuggestionScope.current === suggestionPersonId) return;
    loadedSuggestionScope.current = suggestionPersonId;
    moreSuggestionsRequest.current?.abort();
    setPersonSuggestionList(EMPTY_SUGGESTION_LIST);
    setSuggestionsWanted(SUGGESTION_PAGE_SIZE);
    setSuggestionsMoreError(null);
    if (!suggestionsBootstrapped.current) return;
    if (active && !sharedReviewActive && !profileCorrection) {
      setSuggestionsLoading(true);
      void loadSuggestions();
    } else {
      suggestionsNeedRefresh.current = true;
    }
  }, [active, loadSuggestions, profileCorrection, sharedReviewActive, suggestionPersonId]);

  const cancelPendingNavigation = React.useCallback(() => {
    pendingNavigationClusterIdRef.current = null;
    pendingMainScrollClusterIdRef.current = null;
    setHighlightedClusterId(null);
  }, []);

  const resolvePendingNavigation = React.useCallback(
    (summaries: ClusterSummary[]) => {
      const clusterId = pendingNavigationClusterIdRef.current;
      if (clusterId === null) return;
      const destination = summaries.find((cluster) => cluster.cluster_id === clusterId);
      if (destination) {
        setWorkspaceView(destination.person_name?.trim() ? "people" : "open");
      } else {
        cancelPendingNavigation();
        setWorkflowFeedback({
          kind: "error",
          message: "Diese Gesichtsgruppe ist nicht mehr verfügbar. Die Übersicht ist geöffnet.",
        });
        replaceWithOverview();
      }
    },
    [cancelPendingNavigation, replaceWithOverview],
  );

  const loadSidebarData = React.useCallback(
    async (background = false, bootstrap = false) => {
      const requestId = ++listRequestIdRef.current;
      const { signal } = libraryRequests.current;
      if (!background) setIsListLoading(true);

      try {
        const overview = bootstrap ? await fetchClusterOverview(signal).catch(() => null) : null;
        if (signal.aborted || listRequestIdRef.current !== requestId) return;
        const [nextClusters, nextReviewGroups] = overview
          ? [overview.clusters, overview.review_groups]
          : await Promise.all([
              fetchClusters(signal, { prefetch: background }),
              fetchFaceReviewGroups(signal, { prefetch: background }),
            ]);
        if (signal.aborted || listRequestIdRef.current !== requestId) return;

        const mergedGroups = mergeReviewGroups(nextReviewGroups);
        if (overview?.first_cluster) {
          const first = normalizeClusterDetails(overview.first_cluster);
          mergeClusterDetails({ [first.cluster_id]: first });
        }
        resolvePendingNavigation(nextClusters);
        // An open group that vanished without an own action was regrouped in the
        // background: follow its faces instead of dropping the view and selection.
        const open = selectedTargetRef.current;
        if (
          open?.type === "cluster" &&
          remapRef.current === null &&
          !workflowFallback.isLive() &&
          pendingNavigationClusterIdRef.current === null &&
          listReadyRef.current &&
          !nextClusters.some((cluster) => cluster.cluster_id === open.clusterId)
        ) {
          startRemapRef.current?.(open.clusterId, nextClusters);
        }
        setClusters(nextClusters);
        setReviewGroups(mergedGroups);
        setListReady(true);
        setListError("");
        // A group emptied by an own action is replaced by the view's continuation (next group in the list),
        // not by the first group of the raw list.
        setSelectedTarget((current) =>
          current?.type === "cluster" &&
          (current.clusterId === remapRef.current ||
            (workflowFallback.isLive() && pendingNavigationClusterIdRef.current === null))
            ? current
            : resolveSelectedTarget(
                current,
                nextClusters,
                mergedGroups,
                pendingNavigationClusterIdRef.current,
              ),
        );
      } catch (error) {
        if (!signal.aborted && listRequestIdRef.current === requestId) {
          setListError(
            error instanceof Error
              ? error.message
              : "Die Gesichtsgruppen konnten nicht geladen werden.",
          );
        }
      } finally {
        if (!signal.aborted && listRequestIdRef.current === requestId) setIsListLoading(false);
      }
    },
    [mergeClusterDetails, normalizeClusterDetails, resolvePendingNavigation, workflowFallback],
  );

  useEffect(() => {
    // Import readiness can arrive before a cluster-list broadcast while another
    // folder is still running. Load the groups mentioned by the ready snapshot.
    if (active && listReady && importGroupsPending) void loadSidebarData(true);
  }, [active, importGroupsPending, listReady, loadSidebarData, reviewClusterCounts]);

  const loadTargetDetails = React.useCallback(
    async (target: SelectionTarget | null, refresh = false) => {
      const requestId = ++detailsRequestIdRef.current;
      if (target?.type !== "group") {
        setLoadingArchive(null);
        if (target) await loadClusterFaces(target.clusterId, refresh);
        return;
      }

      const { groupKey } = target;
      const { signal } = libraryRequests.current;
      setLoadingArchive(groupKey);
      try {
        // Archive queues can hold thousands of faces: read them in pages; a reload reads as many as were shown.
        const shown = reviewGroupDetailsRef.current;
        const wanted = refresh && shown?.group_key === groupKey ? shown.faces.length : 0;
        const details = await loadArchiveFaces(
          (page) => fetchFaceReviewGroupFaces(groupKey, signal, page),
          null,
          Math.max(FACE_REVIEW_GROUP_PAGE_SIZE, wanted),
          FACE_REVIEW_GROUP_PAGE_SIZE,
        );
        if (signal.aborted || detailsRequestIdRef.current !== requestId) return;
        if (!details) throw new Error("Diese Archivkategorie ist nicht mehr verfügbar.");
        setReviewGroupDetails(details);
        setArchiveError(undefined);
      } catch (error) {
        if (!signal.aborted && detailsRequestIdRef.current === requestId) {
          setArchiveError({
            group: groupKey,
            text:
              error instanceof Error
                ? error.message
                : "Die Gesichter im Archiv konnten nicht geladen werden.",
          });
        }
      } finally {
        if (!signal.aborted && detailsRequestIdRef.current === requestId) setLoadingArchive(null);
      }
    },
    [loadClusterFaces],
  );

  const loadMoreArchiveFaces = async () => {
    const shown = reviewGroupDetailsRef.current;
    if (!shown || archiveMoreRequest.current || missingArchiveFaces(shown) === 0) return;
    archiveMoreRequest.current = true;
    const requestId = detailsRequestIdRef.current;
    const { signal } = libraryRequests.current;
    const groupKey = shown.group_key;
    setArchiveMoreLoading(true);
    try {
      const details = await loadArchiveFaces(
        (page) => fetchFaceReviewGroupFaces(groupKey, signal, page),
        shown,
        shown.faces.length + FACE_REVIEW_GROUP_PAGE_SIZE,
        FACE_REVIEW_GROUP_PAGE_SIZE,
      );
      if (
        signal.aborted ||
        detailsRequestIdRef.current !== requestId ||
        reviewGroupDetailsRef.current !== shown
      )
        return;
      if (details) setReviewGroupDetails(details);
    } catch {
      if (!signal.aborted && detailsRequestIdRef.current === requestId) {
        setArchiveError({
          group: groupKey,
          text: "Weitere Gesichter im Archiv konnten nicht geladen werden.",
        });
      }
    } finally {
      archiveMoreRequest.current = false;
      if (!signal.aborted) setArchiveMoreLoading(false);
    }
  };

  useEffect(() => {
    void loadSidebarData(false, true);
    return () => {
      libraryRequests.current.abort();
      libraryRequests.current = new AbortController();
      loadingClusterIdsRef.current = new Set();
      personsLoadingRef.current = false;
    };
  }, [loadSidebarData]);

  // Kept-alive workspaces must invalidate their data even when hidden during a
  // restore. IDs and counts can coincide in two different libraries.
  useEffect(
    () =>
      subscribeToTopic<{ reason?: string }>("clusters", (event) => {
        if (event?.reason !== "database_import") return;
        libraryRequests.current.abort();
        libraryRequests.current = new AbortController();
        listRequestIdRef.current += 1;
        detailsRequestIdRef.current += 1;
        groupPhotoRequest.current?.abort();
        suggestionPhotoRequest.current?.abort();
        suggestionRequest.current?.abort();
        moreSuggestionsRequest.current?.abort();
        followupSuggestions.current = false;
        suggestionsBootstrapped.current = false;
        suggestionMutation.current = undefined;
        personManagementRequest.current?.abort();
        invalidatePersonsCache();
        personsLoadedRef.current = false;
        personsLoadingRef.current = false;
        workflowFallback.clear();
        loadingClusterIdsRef.current = new Set();
        clusterDetailsMapRef.current = {};
        suggestionLibrary.current = null;
        remapRef.current = null;
        openGroupFaces.current = undefined;
        groupSelectionFaces.current.clear();
        setGroupSelection(new Set());

        setClusters([]);
        setReviewGroups(DEFAULT_REVIEW_GROUPS);
        setListReady(false);
        setListError("");
        setIsListLoading(true);
        setSelectedTarget(null);
        setClusterDetailsMap({});
        setLoadingClusterIds(new Set());
        setClusterErrors({});
        setReviewGroupDetails(null);
        setLoadingArchive(null);
        setArchiveError(undefined);
        setFaceGallery(null);
        setDetailModal(null);
        setManagedPerson(undefined);
        setManagementLoading(false);
        setIsMutating(false);
        setSelectedFaceIds([]);
        setArchiveSelection(null);
        setPersons([]);
        setPeopleStatus("idle");
        setWorkflowFeedback(null);
        setAssignmentRevision((value) => value + 1);
        setPersonSuggestionList(EMPTY_SUGGESTION_LIST);
        setSuggestionsWanted(SUGGESTION_PAGE_SIZE);
        setSuggestionsMoreError(null);
        setPersonSuggestionsBlocked(false);
        setReviewSuggestions([]);
        setSuggestionsPending(false);
        setSuggestionsError(null);
        setSuggestionsLoading(true);
        if (active) void loadSidebarData(false, true);
      }),
    [active, loadSidebarData, workflowFallback],
  );

  useEffect(() => {
    const markDirty = () => {
      needsCatchUpRefreshRef.current = true;
      reviewLiveRevision.current += 1;
    };
    const subscribeRefresh = (refresh: (delay: number, replace: boolean) => void) => {
      const unsubscribe = subscribeToTopic<ClustersEvent>("clusters", (update) => {
        const reason = update?.reason;
        echo.note(reason);
        if (reason === "database_import" || reason === "library_identity") return;
        // Dismissed suggestions and renamed files leave the groups as they are,
        // and the echo of an own write is already being reloaded.
        if (!changesGroups(reason) || echo.shouldSkip("list", reason)) return;
        markDirty();
        // While suggestions are reviewed, the large group list only feeds a
        // counter: gather several changes into one reload.
        const checkpoint =
          reason === "background_progress" || workspaceViewRef.current === "suggestions";
        refresh(checkpoint ? LIVE_REFRESH_BATCH_MS : FINAL_REFRESH_DELAY_MS, !checkpoint);
      });
      const unsubscribeConnection = subscribeToConnectionStatus((status) => {
        const previous = reviewConnection.current;
        reviewConnection.current = status;
        if (status !== "open") return;
        if (reviewConnectionOpened.current && previous !== "open") {
          markDirty();
          refresh(FINAL_REFRESH_DELAY_MS, true);
        }
        reviewConnectionOpened.current = true;
      });
      return () => {
        unsubscribe();
        unsubscribeConnection();
      };
    };
    // Hidden workspaces keep their revision but do not load a new view.
    if (!active) return subscribeRefresh(() => {});
    let isMounted = true;
    let refreshInFlight = false;
    let refreshPending = false;
    let userBusyUntil = 0;

    const refreshVisibleData = async () => {
      if (document.visibilityState !== "visible") {
        needsCatchUpRefreshRef.current = true;
        return;
      }
      if (isMutating) {
        needsCatchUpRefreshRef.current = true;
        return;
      }
      const idleIn = userBusyUntil - performance.now();
      if (idleIn > 0) {
        maybeRefreshVisibleData(idleIn + 50);
        return;
      }
      if (refreshInFlight) {
        refreshPending = true;
        return;
      }
      refreshInFlight = true;
      const { signal } = libraryRequests.current;
      const revision = reviewLiveRevision.current;
      // Reclustering is scoped now, so a change usually touches only some
      // groups. Dropping every cached group here would collapse all sections to
      // their reserved height and throw the user's scroll position and marking
      // away. Instead just refetch, and let the reconciliation effect below
      // discard exactly the groups that really changed.
      try {
        const anchor = captureDetailAnchor();
        await loadSidebarData(true);
        if (!isMounted || signal.aborted) return;
        await loadTargetDetails(selectedTarget, true);
        if (!isMounted || signal.aborted) return;
        restoreDetailAnchor(anchor);
        if (revision === reviewLiveRevision.current) needsCatchUpRefreshRef.current = false;
      } finally {
        refreshInFlight = false;
        if (isMounted && refreshPending) {
          refreshPending = false;
          maybeRefreshVisibleData(LIVE_REFRESH_BATCH_MS);
        }
      }
    };

    const maybeRefreshVisibleData = (delay = LIVE_REFRESH_BATCH_MS, replacePending = false) => {
      if (liveRefreshTimerRef.current !== null) {
        if (!replacePending) return;
        window.clearTimeout(liveRefreshTimerRef.current);
      }
      liveRefreshTimerRef.current = window.setTimeout(() => {
        liveRefreshTimerRef.current = null;
        // The reload after an own write may have caught up meanwhile: an accept whose change event
        // arrived before its answer loaded the groups a second time (#317).
        if (!needsCatchUpRefreshRef.current) return;
        void refreshVisibleData();
      }, delay);
    };

    const refreshIfChanged = () => {
      if (!document.hidden && needsCatchUpRefreshRef.current)
        maybeRefreshVisibleData(FINAL_REFRESH_DELAY_MS, true);
    };
    const noteUserActivity = () => {
      userBusyUntil = performance.now() + USER_IDLE_DELAY_MS;
    };
    const unsubscribeRefresh = subscribeRefresh(maybeRefreshVisibleData);
    scheduleListRefreshRef.current = (delay = FINAL_REFRESH_DELAY_MS) => {
      markDirty();
      maybeRefreshVisibleData(delay, true);
    };
    document.addEventListener("visibilitychange", refreshIfChanged);
    document.addEventListener("scroll", noteUserActivity, true);
    document.addEventListener("pointerdown", noteUserActivity, true);
    document.addEventListener("keydown", noteUserActivity, true);
    window.addEventListener("focus", refreshIfChanged);

    if (needsCatchUpRefreshRef.current && !isMutating) {
      maybeRefreshVisibleData(FINAL_REFRESH_DELAY_MS, true);
    }

    return () => {
      isMounted = false;
      if (liveRefreshTimerRef.current !== null) {
        window.clearTimeout(liveRefreshTimerRef.current);
        liveRefreshTimerRef.current = null;
      }
      unsubscribeRefresh();
      scheduleListRefreshRef.current = undefined;
      document.removeEventListener("visibilitychange", refreshIfChanged);
      document.removeEventListener("scroll", noteUserActivity, true);
      document.removeEventListener("pointerdown", noteUserActivity, true);
      document.removeEventListener("keydown", noteUserActivity, true);
      window.removeEventListener("focus", refreshIfChanged);
    };
  }, [
    active,
    captureDetailAnchor,
    echo,
    isMutating,
    loadSidebarData,
    loadTargetDetails,
    restoreDetailAnchor,
    selectedTarget,
  ]);

  const followSuggestions =
    !sharedReviewActive &&
    !profileCorrection &&
    (workspaceView === "suggestions" ||
      Boolean(proposalDetail) ||
      Boolean(navigationTarget?.autoReview && (suggestionsLoading || suggestionsPending)));
  useEffect(() => {
    const canLoad = active && !sharedReviewActive && !profileCorrection;
    let timer: number | undefined;
    const run = () => {
      suggestionsNeedRefresh.current = false;
      void loadSuggestions();
    };
    const schedule = (terminal = false) => {
      suggestionsNeedRefresh.current = true;
      if (!canLoad || (!followSuggestions && !terminal) || document.hidden || timer !== undefined)
        return;
      timer = window.setTimeout(() => {
        timer = undefined;
        if (!document.hidden) run();
      }, FINAL_REFRESH_DELAY_MS);
    };
    const refreshIfNeeded = () => {
      if (followSuggestions || suggestionsNeedRefresh.current) schedule(true);
    };
    const unsubscribe = subscribeToTopic("person-suggestions", () => schedule(true));
    const unsubscribeClusters = subscribeToTopic<ClustersEvent>("clusters", (event) => {
      const reason = event?.reason;
      echo.note(reason);
      if (!changesSuggestions(reason) || echo.shouldSkip("suggestions", reason)) return;
      schedule(
        reason === "autocluster" || reason === "import_completed" || reason === "database_import",
      );
    });
    let wasOpen = false;
    let disconnected = false;
    const unsubscribeConnection = subscribeToConnectionStatus((status) => {
      if (status === "open") {
        if (disconnected) schedule(true);
        wasOpen = true;
        disconnected = false;
      } else if (wasOpen) disconnected = true;
    });
    document.addEventListener("visibilitychange", refreshIfNeeded);
    window.addEventListener("focus", refreshIfNeeded);
    if (
      canLoad &&
      !document.hidden &&
      (!suggestionsBootstrapped.current || suggestionsNeedRefresh.current)
    )
      run();
    return () => {
      window.clearTimeout(timer);
      unsubscribe();
      unsubscribeClusters();
      unsubscribeConnection();
      document.removeEventListener("visibilitychange", refreshIfNeeded);
      window.removeEventListener("focus", refreshIfNeeded);
      if (suggestionRequest.current) {
        suggestionsNeedRefresh.current = true;
        suggestionRequest.current.abort();
      }
      followupSuggestions.current = false;
    };
  }, [active, echo, followSuggestions, loadSuggestions, profileCorrection, sharedReviewActive]);

  // The live stream announces finished suggestion passes. Only while it is
  // down, check now and then whether pending suggestions are ready.
  useEffect(() => {
    if (!active || !followSuggestions || !suggestionsPending || streamOpen) return;
    const timer = window.setInterval(() => {
      if (!document.hidden && getConnectionStatus() !== "open") void loadSuggestions();
    }, SUGGESTION_POLL_MS);
    return () => window.clearInterval(timer);
  }, [active, followSuggestions, loadSuggestions, streamOpen, suggestionsPending]);

  useEffect(() => {
    return () => suggestionPhotoRequest.current?.abort();
  }, [active, workspaceView]);

  // Reconcile cached faces with a refreshed cluster list. A background rebuild
  // touches only some groups, so anything whose face count still matches is
  // kept — that is what stops the view from jumping when the group the user is
  // looking at did not change at all.
  useEffect(() => {
    const byId = new Map(clusters.map((cluster) => [cluster.cluster_id, cluster]));
    setClusterDetailsMap((current) => {
      let dropped = false;
      const next: Record<number, ClusterDetails> = {};
      Object.entries(current).forEach(([key, details]) => {
        const clusterId = Number(key);
        const summary = byId.get(clusterId);
        if (summary && summary.face_count === details.face_count) {
          next[clusterId] = details;
        } else {
          dropped = true;
        }
      });
      if (!dropped) {
        return current;
      }
      clusterDetailsMapRef.current = next;
      return next;
    });
  }, [clusters]);

  // Marks are kept as face ids, so they survive a background regrouping that
  // replaces the groups' ids (#275). Actions only ever use the marked faces that
  // are currently loaded (`checkedFaceIds`), so a mark on a face that moved
  // elsewhere is never acted on. Remember the faces of the open group so it can
  // be followed if it vanishes.
  useEffect(() => {
    if (selectedClusterId === null) return;
    const details = clusterDetailsMap[selectedClusterId];
    if (details?.faces.length)
      openGroupFaces.current = {
        clusterId: selectedClusterId,
        faceIds: details.faces.map((face) => face.id),
      };
  }, [clusterDetailsMap, selectedClusterId]);

  // Refresh once when returning to the cluster page so kept-alive data catches
  // up with anything that changed while it was in the background.
  const wasActiveRef = useRef(active);
  useEffect(() => {
    if (active && !wasActiveRef.current && !isMutating) {
      void loadSidebarData(true);
    }
    wasActiveRef.current = active;
  }, [active, isMutating, loadSidebarData]);

  useEffect(() => {
    const selectionSource = selectionSourceRef.current;
    if (active && (showDetail || workspaceView === "archive"))
      void loadTargetDetails(selectedTarget);
    if (selectionSource !== "scroll") {
      setSelectedFaceIds([]);
      setDetailModal(null);
    }
    selectionSourceRef.current = "system";
  }, [active, loadTargetDetails, selectedTarget, showDetail, workspaceView]);

  // Eagerly load only the selected cluster and its immediate neighbours so the
  // initial view and nearby scrolling feel instant. Everything else is loaded
  // lazily by the viewport observer below instead of fetching the whole scope.
  useEffect(() => {
    if (!active || !showDetail || compact || scopedClusterIds.length === 0) {
      return;
    }
    const anchorIndex =
      selectedClusterId != null ? Math.max(0, scopedClusterIds.indexOf(selectedClusterId)) : 0;
    const startIndex = Math.max(0, anchorIndex - 1);
    const endIndex = Math.min(scopedClusterIds.length, anchorIndex + 2);
    scopedClusterIds.slice(startIndex, endIndex).forEach((id) => {
      void loadClusterFaces(id);
    });
  }, [active, scopedClusterIds, selectedClusterId, loadClusterFaces, compact, showDetail]);

  // Load the remaining groups as their section approaches the viewport, so a
  // long scope (every group of a person, every new group) never fetches all
  // faces up front. Sections reserve their height meanwhile, keeping scrolling
  // stable.
  useEffect(() => {
    if (!active || !showDetail) return;
    const pending = visibleSections.filter(
      (section) =>
        section.clusterId != null && !section.loaded && !clusterErrors[section.clusterId],
    );
    if (pending.length === 0) {
      return;
    }
    const nodeToClusterId = new Map<Element, number>();
    pending.forEach((section) => {
      const node = sectionRefs.current[section.key];
      if (node && section.clusterId != null) {
        nodeToClusterId.set(node, section.clusterId);
      }
    });
    if (nodeToClusterId.size === 0) {
      return;
    }

    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) {
            return;
          }
          const clusterId = nodeToClusterId.get(entry.target);
          if (clusterId != null) {
            loadClusterFaces(clusterId);
          }
        });
      },
      { root: getDetailScroller(), rootMargin: "600px 0px", threshold: 0 },
    );
    nodeToClusterId.forEach((_, node) => observer.observe(node));
    return () => observer.disconnect();
  }, [active, clusterErrors, getDetailScroller, loadClusterFaces, showDetail, visibleSections]);

  useEffect(() => {
    if (selectedTarget?.type !== "cluster") {
      setClusterLabelInput("");
      return;
    }
    setClusterLabelInput(
      selectedSummary?.cluster_label?.trim() || `Gruppe ${selectedTarget.clusterId}`,
    );
  }, [selectedSummary, selectedTarget]);

  useEffect(() => {
    setManagedPerson(undefined);
    setManagementLoading(false);
    return () => personManagementRequest.current?.abort();
  }, [active, selectedClusterId]);

  // Apply the destination before a retained workspace can paint its previous tab.
  useLayoutEffect(() => {
    const restored = restoredReview.current;
    restoredReview.current = undefined;
    if (!navigationTarget) {
      return;
    }
    if (appliedNavigationTokenRef.current === navigationTarget.token) {
      return;
    }
    const savedFilter = savedFilterNavigation.current;
    savedFilterNavigation.current = undefined;
    appliedNavigationTokenRef.current = navigationTarget.token;
    autoReviewToken.current =
      navigationTarget.autoReview && !restored ? navigationTarget.token : undefined;
    if (restored) return;
    if (navigationTarget.autoReview) {
      cancelPendingNavigation();
      setWorkspaceView("suggestions");
      setSelectedTarget(null);
      return;
    }
    if (
      navigationTarget.reviewView === "shared" ||
      navigationTarget.reviewView === "directory" ||
      navigationTarget.reviewView === "assignments"
    ) {
      cancelPendingNavigation();
      suggestionPhotoRequest.current?.abort();
      setFaceGallery(null);
      setDetailModal(null);
      return;
    }
    if (
      !navigationTarget.groupKey &&
      navigationTarget.clusterId === undefined &&
      navigationTarget.reviewView
    ) {
      cancelPendingNavigation();
      if (savedFilter?.view === navigationTarget.reviewView) {
        setClusterSearch(savedFilter.search);
        setSelectedTarget(null);
        setArchiveSelection(null);
        setSelectedFaceIds([]);
        setSectionRange(initialSectionRange());
      } else if (resolvedWorkspaceViewRef.current !== navigationTarget.reviewView)
        setClusterSearch("");
      setWorkspaceView(navigationTarget.reviewView);
      return;
    }
    if (navigationTarget.groupKey) {
      cancelPendingNavigation();
      const sectionKey =
        navigationTarget.archiveClusterId === undefined
          ? pendingCompactArchiveSection.current
          : `cluster-${navigationTarget.archiveClusterId}`;
      pendingCompactArchiveSection.current = undefined;
      setArchiveSelection(sectionKey ? { groupKey: navigationTarget.groupKey, sectionKey } : null);
      pendingArchiveScroll.current = sectionKey;
      setWorkspaceView("archive");
      selectionSourceRef.current = "navigation";
      setSelectedTarget({ type: "group", groupKey: navigationTarget.groupKey });
      return;
    }
    if (typeof navigationTarget.clusterId !== "number") {
      return;
    }

    const destination = clusters.find(
      (cluster) => cluster.cluster_id === navigationTarget.clusterId,
    );
    // A known person or an explicit hint can route immediately. An unseen
    // destination is resolved against the next successful server response.
    if (navigationTarget.importJobId) {
      setWorkspaceView("open");
    } else if (navigationTarget.personId !== undefined) {
      setWorkspaceView("people");
    } else if (navigationTarget.personName !== undefined) {
      setWorkspaceView(navigationTarget.personName ? "people" : "open");
    } else if (destination) {
      setWorkspaceView(destination.person_name?.trim() ? "people" : "open");
    }

    pendingNavigationClusterIdRef.current = navigationTarget.clusterId;
    pendingMainScrollClusterIdRef.current = navigationTarget.clusterId;
    selectionSourceRef.current = "navigation";
    setSelectedTarget({ type: "cluster", clusterId: navigationTarget.clusterId });
    setHighlightedClusterId(navigationTarget.clusterId);
    if (!destination && !isListLoading) void loadSidebarData(true);

    const timeoutId = window.setTimeout(() => {
      setHighlightedClusterId((current) =>
        current === navigationTarget.clusterId ? null : current,
      );
    }, 2600);

    return () => {
      window.clearTimeout(timeoutId);
    };
    // Only a new navigation token should start a jump. The data loaders
    // resolve the pending destination when an authoritative list arrives.
  }, [navigationTarget, cancelPendingNavigation, loadSidebarData]);

  // „Gesichter prüfen“ opens „Vorschläge“ when there are any. The Pro Person answer counts too, so it
  // is waited for, but only within a short budget (#315).
  const autoReviewBudgetOver = useTimeBudgetOver(
    active && navigationTarget?.autoReview ? navigationTarget.token : undefined,
    AUTO_REVIEW_BATCH_BUDGET_MS,
  );
  useEffect(() => {
    if (
      !active ||
      !navigationTarget?.autoReview ||
      autoReviewToken.current !== navigationTarget.token
    )
      return;
    const view = chooseAutoReviewView({
      suggestionsLoading,
      suggestionsPending,
      suggestionsError: Boolean(suggestionsError),
      listLoading: isListLoading,
      listReady,
      listError: Boolean(listError),
      batchWaiting,
      batchBudgetOver: autoReviewBudgetOver,
      suggestionCount,
      openCount: openClusters.length,
    });
    if (!view) return;
    autoReviewToken.current = undefined;
    setWorkspaceView(view);
  }, [
    active,
    navigationTarget,
    suggestionsLoading,
    suggestionsPending,
    isListLoading,
    listReady,
    suggestionsError,
    listError,
    suggestionCount,
    openClusters.length,
    batchWaiting,
    autoReviewBudgetOver,
  ]);

  useEffect(() => {
    const sectionKey = pendingArchiveScroll.current;
    if (
      !sectionKey ||
      !reviewGroupDetails ||
      reviewGroupDetails.group_key !== selectedReviewGroupKey ||
      isDetailsLoading
    )
      return;
    if (compactDetail && activeArchiveSectionKey !== sectionKey) return;
    const frame = window.requestAnimationFrame(() => {
      if (pendingArchiveScroll.current !== sectionKey) return;
      pendingArchiveScroll.current = undefined;
      if (scrollToSection(sectionKey, "auto")) return;
      setArchiveSelection(null);
      setWorkflowFeedback({
        kind: "error",
        message: "Diese Gesichtsgruppe ist im Archiv nicht mehr verfügbar.",
      });
      replaceWithOverview();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [
    activeArchiveSectionKey,
    compactDetail,
    isDetailsLoading,
    replaceWithOverview,
    reviewGroupDetails,
    scrollToSection,
    selectedReviewGroupKey,
  ]);

  /**
   * After a group was emptied by an assignment, continue with the one that
   * followed it instead of snapping back to the top of the list — that is what
   * keeps a review session flowing. Consumed once, then cleared.
   */
  const pickContinuation = (available: ClusterSummary[]): number | null =>
    workflowFallback.take(available);

  useEffect(() => {
    const enteringWorkspaceView = resolvedWorkspaceViewRef.current !== workspaceView;
    resolvedWorkspaceViewRef.current = workspaceView;
    if (workspaceView === "suggestions") return;
    // The open group is being followed through a background regrouping.
    if (remapRef.current !== null) return;

    // An explicit jump (e.g. clicking a face in the pictures view) switches the
    // work area *and* the selection at once. Entering a view normally snaps to
    // its first group, which would immediately discard that destination — so
    // the pending jump owns the selection until it has been applied.
    if (pendingNavigationClusterIdRef.current !== null) {
      return;
    }
    if (workspaceView === "open") {
      const selectedIsOpen =
        selectedTarget?.type === "cluster" &&
        listedOpenClusters.some((cluster) => cluster.cluster_id === selectedTarget.clusterId);
      if (!selectedIsOpen && (!importJobId || importReview?.review_ready)) {
        const next =
          pickContinuation(listedOpenClusters) ?? listedOpenClusters[0]?.cluster_id ?? null;
        // The header acts on the selected group, so the stack must show it as well (P2-01).
        if (next !== null && !enteringWorkspaceView) pendingMainScrollClusterIdRef.current = next;
        if (next !== null || selectedTarget !== null)
          setSelectedTarget(next !== null ? { type: "cluster", clusterId: next } : null);
      } else {
        // Selection survived, so the continuation hint is stale.
        workflowFallback.clear();
      }
      return;
    }
    if (workspaceView === "people") {
      const eligibleClusters = profileCorrection
        ? assignedClusters.filter((cluster) => profileName && cluster.person_name === profileName)
        : assignedClusters;
      const selectedIsAssigned =
        selectedTarget?.type === "cluster" &&
        eligibleClusters.some((cluster) => cluster.cluster_id === selectedTarget.clusterId);
      // On entering the view (or when the selection is invalid for it) default to
      // the first cluster as shown in the sidebar — grouped by person, sorted
      // alphabetically — instead of the raw data order. Once inside the view a
      // deliberate pick is preserved.
      if (!selectedIsAssigned) {
        const continuation = enteringWorkspaceView ? null : pickContinuation(eligibleClusters);
        const first = firstAssignedClusterInSidebarOrder(eligibleClusters);
        const nextClusterId = continuation ?? (first ? first.cluster_id : null);
        const currentClusterId =
          selectedTarget?.type === "cluster" ? selectedTarget.clusterId : null;
        if (nextClusterId !== currentClusterId) {
          if (nextClusterId !== null && !enteringWorkspaceView)
            pendingMainScrollClusterIdRef.current = nextClusterId;
          setSelectedTarget(
            nextClusterId !== null ? { type: "cluster", clusterId: nextClusterId } : null,
          );
        }
      } else {
        workflowFallback.clear();
      }
      return;
    }
    // The navigation effect selects an explicit archive category. The default
    // must not overwrite it using the previous render's selection.
    if (
      navigationTarget?.groupKey &&
      reviewGroups.some((group) => group.group_key === navigationTarget.groupKey)
    )
      return;
    const selectedIsArchive =
      selectedTarget?.type === "group" &&
      reviewGroups.some((group) => group.group_key === selectedTarget.groupKey);
    if (!selectedIsArchive) {
      // Open on a category that has entries; an empty "Unbekannte Personen" next to a filled one is a dead end.
      const filled = (key: string) =>
        reviewGroups.find((group) => group.group_key === key && group.face_count > 0);
      const preferred =
        filled("unknown_person") ??
        filled("not_face") ??
        reviewGroups.find((group) => group.face_count > 0) ??
        reviewGroups.find((group) => group.group_key === "unknown_person") ??
        reviewGroups.find((group) => group.group_key === "not_face");
      setSelectedTarget(preferred ? { type: "group", groupKey: preferred.group_key } : null);
    }
  }, [
    assignedClusters,
    importJobId,
    importReview?.review_ready,
    listedOpenClusters,
    navigationTarget?.groupKey,
    profileCorrection,
    profileName,
    remapVersion,
    reviewGroups,
    selectedTarget,
    workspaceView,
  ]);

  useEffect(() => {
    const pendingClusterId = pendingMainScrollClusterIdRef.current;
    if (pendingClusterId === null || selectedTarget?.type !== "cluster") {
      return;
    }
    if (selectedTarget.clusterId !== pendingClusterId) {
      return;
    }
    // A group that cannot be loaded is never scrolled to; keep the scroll anchors working.
    if (clusterErrors[pendingClusterId]) {
      pendingMainScrollClusterIdRef.current = null;
      return;
    }
    // Wait until the target's real face grid has replaced its placeholder, then
    // wait two frames for masonry/layout measurements. Scrolling earlier can
    // land on a neighbouring group when the first navigation causes the detail
    // pane to mount and expand at the same time.
    if (!clusterDetailsMap[pendingClusterId]) return;
    let secondFrame = 0;
    const firstFrame = window.requestAnimationFrame(() => {
      secondFrame = window.requestAnimationFrame(() => {
        if (
          pendingMainScrollClusterIdRef.current === pendingClusterId &&
          scrollToSection(`cluster-${pendingClusterId}`, "auto")
        ) {
          pendingMainScrollClusterIdRef.current = null;
        }
      });
    });
    return () => {
      window.cancelAnimationFrame(firstFrame);
      if (secondFrame) window.cancelAnimationFrame(secondFrame);
    };
  }, [selectedTarget, clusterDetailsMap, clusterErrors, scopedClusterIds, scrollToSection]);

  useEffect(() => {
    const pendingClusterId = pendingNavigationClusterIdRef.current;
    if (pendingClusterId === null) {
      return;
    }
    if (
      selectedTarget?.type === "cluster" &&
      selectedTarget.clusterId === pendingClusterId &&
      selectedSummary
    ) {
      pendingNavigationClusterIdRef.current = null;
    }
  }, [selectedSummary, selectedTarget]);

  const refreshAllData = React.useCallback(async () => {
    const { signal } = libraryRequests.current;
    await loadSidebarData(true);
    if (!signal.aborted) await loadTargetDetails(selectedTarget, true);
  }, [loadSidebarData, loadTargetDetails, selectedTarget]);

  /**
   * Reload after an own write. Its change event either arrived already (this
   * reload includes it) or is expected and skipped once, so the large group
   * list is fetched only once per write.
   */
  const refreshAfterWrite = async (
    write: OwnWrite,
    refresh: () => Promise<unknown>,
    consumers: string[] = ["list"],
  ) => {
    const revision = reviewLiveRevision.current;
    echo.settle(write, consumers);
    await refresh();
    if (revision === reviewLiveRevision.current) needsCatchUpRefreshRef.current = false;
  };

  const clustersRef = useRef(clusters);
  clustersRef.current = clusters;
  startRemapRef.current = (oldId, next) => {
    remapRef.current = oldId;
    const groupFaces =
      openGroupFaces.current?.clusterId === oldId ? openGroupFaces.current.faceIds : [];
    const selected = selectedFaceIdsRef.current;
    const { signal } = libraryRequests.current;
    const finish = (target: number | null) => {
      if (remapRef.current !== oldId) return;
      remapRef.current = null;
      if (
        !signal.aborted &&
        target !== null &&
        target !== oldId &&
        clustersRef.current.some((cluster) => cluster.cluster_id === target)
      ) {
        selectionSourceRef.current = "scroll";
        pendingMainScrollClusterIdRef.current = target;
        setSelectedTarget({ type: "cluster", clusterId: target });
        if (selected.length)
          setWorkflowFeedback({
            kind: "success",
            message:
              "Die Gesichter wurden im Hintergrund neu gruppiert. Die geöffnete Gruppe und deine Auswahl bleiben erhalten.",
          });
      }
      setRemapVersion((version) => version + 1);
    };
    const direct = remapByRepresentative([...selected, ...groupFaces], next);
    const sample = sampleFaces(selected, groupFaces, REMAP_LOOKUPS);
    if (direct !== null || !sample.length) {
      finish(direct);
      return;
    }
    const controller = new AbortController();
    const stop = () => controller.abort();
    signal.addEventListener("abort", stop, { once: true });
    const timer = window.setTimeout(stop, REMAP_TIMEOUT_MS);
    const lookups = new Map<number, number | null>();
    void Promise.all(
      sample.map(async (faceId) => {
        try {
          lookups.set(faceId, await lookupFaceGroup(faceId, controller.signal));
        } catch {
          // An unanswered lookup only lowers the evidence.
        }
      }),
    ).then(() => {
      window.clearTimeout(timer);
      signal.removeEventListener("abort", stop);
      finish(
        majorityGroup(lookups, new Set(clustersRef.current.map((cluster) => cluster.cluster_id))),
      );
    });
  };

  /** After a rejected change, reload the marked faces where they are now instead of dropping them. */
  const reloadSelection = async () => {
    const { signal } = libraryRequests.current;
    await loadSidebarData(true);
    if (signal.aborted) return;
    const marked = new Set(selectedFaceIdsRef.current);
    const holding = Object.values(clusterDetailsMapRef.current)
      .filter((details) => details.faces.some((face) => marked.has(face.id)))
      .map((details) => details.cluster_id);
    const target = selectedTargetRef.current;
    await Promise.all([
      ...holding
        .filter((id) => target?.type !== "cluster" || id !== target.clusterId)
        .map((id) => loadClusterFaces(id, true)),
      loadTargetDetails(target, true),
    ]);
  };

  const runSuggestionAction = async (
    reason: string,
    save: () => Promise<Omit<ReviewFeedback, "kind">>,
    onPhotoConflict?: (conflict: PersonSuggestionPhotoConflict) => void,
  ) => {
    if (suggestionMutation.current || isMutating || suggestionsError) return false;
    const { signal } = libraryRequests.current;
    suggestionMutation.current = signal;
    suggestionRequest.current?.abort();
    setIsMutating(true);
    const write = echo.begin(reason);
    try {
      const feedback = await save();
      if (signal.aborted) return false;
      captureSuggestionAnchor();
      setWorkflowFeedback({ kind: "success", ...feedback });
      if (feedback.undoActionId) setAssignmentRevision((revision) => revision + 1);
      setSuggestionsPending(true);
      // The suggestions reload in `finally`; the group list only changes when groups did.
      void refreshAfterWrite(
        write,
        () => (changesGroups(reason) ? loadSidebarData(true) : Promise.resolve()),
        changesGroups(reason) ? ["list", "suggestions"] : ["suggestions"],
      );
      return true;
    } catch (error) {
      if (signal.aborted) return false;
      if (error instanceof PersonSuggestionPhotoConflict && onPhotoConflict) {
        setWorkflowFeedback(null);
        onPhotoConflict(error);
        return false;
      }
      const detail = error instanceof Error ? error.message : "";
      const message = /stale|no longer|not found/i.test(detail)
        ? "Mindestens ein Vorschlag hat sich geändert. Prüfe die aktualisierte Liste."
        : detail || "Die Änderung konnte nicht gespeichert werden.";
      captureSuggestionAnchor();
      setWorkflowFeedback({ kind: "error", message });
      setSuggestionsPending(true);
      return false;
    } finally {
      if (suggestionMutation.current === signal) suggestionMutation.current = undefined;
      if (!signal.aborted) {
        setIsMutating(false);
        void loadSuggestions();
      }
    }
  };

  const removeAcceptedSuggestions = (clusterIds: number[]) => {
    captureSuggestionAnchor();
    const ids = new Set(clusterIds);
    setPersonSuggestionList((current) =>
      withoutSuggestions(current, (item) => !ids.has(item.cluster_id)),
    );
    setReviewSuggestions((current) => current.filter((item) => !ids.has(item.cluster_id)));
    const details = { ...clusterDetailsMapRef.current };
    ids.forEach((id) => delete details[id]);
    clusterDetailsMapRef.current = details;
    setClusterDetailsMap(details);
  };

  const handleAcceptSelectedPeople = (
    assignments: PersonSuggestionDecision[],
    onPhotoConflict?: (conflict: PersonSuggestionPhotoConflict) => void,
  ) => {
    if (personSuggestionsBlocked) return Promise.resolve(false);
    return runSuggestionAction(
      "accept_person_suggestions",
      async () => {
        const { signal } = libraryRequests.current;
        const result = await acceptPersonSuggestionsWithHistory(assignments);
        if (signal.aborted) return { message: "" };
        removeAcceptedSuggestions(assignments.map((item) => item.cluster_id));
        new Set(assignments.map((item) => item.person_id)).forEach(rememberAssignedPerson);
        const count = assignments.reduce((total, item) => total + item.face_ids.length, 0);
        return {
          message:
            count === 1
              ? "Ein Gesicht wurde zugeordnet."
              : `${countWithLabel(count, "Gesicht", "Gesichter")} wurden zugeordnet.`,
          undoActionId: result.history_action?.id,
          undoLabel: "Zuordnung rückgängig",
        };
      },
      onPhotoConflict,
    );
  };

  const assignProposalElsewhere = (
    item: PersonSuggestion,
    selected: number[],
    name: string,
    targetId: number | null,
  ) => {
    const libraryId = suggestionLibrary.current;
    // Deep links can open a proposal beyond the currently loaded list page.
    if (
      !libraryId ||
      personSuggestionsBlocked ||
      peopleStatus !== "ready" ||
      !selected.length ||
      targetId === item.person_id ||
      !selected.every((id) => item.face_ids.includes(id)) ||
      openPersonSuggestion.item?.proposal_token !== item.proposal_token
    ) {
      return Promise.resolve(false);
    }
    return runSuggestionAction("faces_batch:assign_person", async () => {
      const { signal } = libraryRequests.current;
      const result = await batchUpdateFaces({
        action: "assign_person",
        person_name: name,
        face_ids: selected,
        expected_library_id: libraryId,
        expected_target_person_id: targetId,
        expected_faces: selected.map((id) => ({
          id,
          cluster_id: item.cluster_id,
          review_status: "active",
          person_name: null,
        })),
      });
      if (signal.aborted) return { message: "" };
      removeAcceptedSuggestions([item.cluster_id]);
      rememberAssignedPerson(name);
      ensurePersonsLoaded(true);
      return {
        message: `${countWithLabel(selected.length, "Gesicht", "Gesichter")} „${name}“ zugeordnet.`,
        undoActionId: result.history_action?.id,
        undoLabel: "Zuordnung rückgängig",
      };
    });
  };

  const handleDismissSuggestion = (item: PersonSuggestionSummary) => {
    if (personSuggestionsBlocked) return Promise.resolve(false);
    return runSuggestionAction("dismiss_person_suggestion", async () => {
      const { signal } = libraryRequests.current;
      await dismissPersonSuggestion(item);
      if (signal.aborted) return { message: "" };
      captureSuggestionAnchor();
      setPersonSuggestionList((current) =>
        withoutSuggestions(current, (listed) => listed.proposal_token !== item.proposal_token),
      );
      return { message: "Vorschlag verworfen. Die Gruppe bleibt unter „Ohne Namen“." };
    });
  };

  const handleAcceptReviewSuggestions = (suggestions: ReviewSuggestion[]) => {
    return runSuggestionAction("accept_review_suggestions", async () => {
      const { signal } = libraryRequests.current;
      const { accepted_count: accepted, history_action } =
        await acceptReviewSuggestionsWithHistory(suggestions);
      if (signal.aborted) return { message: "" };
      if (accepted === suggestions.length) {
        removeAcceptedSuggestions(suggestions.map((item) => item.cluster_id));
      }
      return {
        message:
          accepted === 1
            ? "Eine Gruppe wurde aussortiert."
            : `${countWithLabel(accepted, "Gruppe", "Gruppen")} wurden aussortiert.`,
        undoActionId: history_action?.id,
        undoLabel: "Änderung rückgängig",
      };
    });
  };

  const handleDismissReviewSuggestion = (item: ReviewSuggestion) => {
    return runSuggestionAction("dismiss_review_suggestion", async () => {
      const { signal } = libraryRequests.current;
      await dismissReviewSuggestion(item);
      if (signal.aborted) return { message: "" };
      captureSuggestionAnchor();
      setReviewSuggestions((items) =>
        items.filter((current) => current.cluster_id !== item.cluster_id),
      );
      return { message: "Vorschlag verworfen. Die Gruppe bleibt unter „Ohne Namen“." };
    });
  };

  const toggleFaceSelection = (faceId: number) => {
    setSelectedFaceIds((current) =>
      current.includes(faceId) ? current.filter((id) => id !== faceId) : [...current, faceId],
    );
  };

  /** Remember to continue keyboard work in the next group if focus is in the review area now. */
  const noteReviewFocus = () => {
    const focused = document.activeElement;
    focusNextGroupUntil.current =
      focused && focused !== document.body && reviewPageRef.current?.contains(focused)
        ? Date.now() + 15_000
        : undefined;
  };

  /** Groups to fall back to, nearest first, if the current one disappears. */
  const remainingScopeAfterSelection = () => {
    const scopeIds = (currentScope?.clusters ?? []).map((cluster) => cluster.cluster_id);
    const index = selectedClusterId === null ? -1 : scopeIds.indexOf(selectedClusterId);
    if (index === -1) {
      return scopeIds;
    }
    return [...scopeIds.slice(index + 1), ...scopeIds.slice(0, index).reverse()];
  };

  const openFaceContext = React.useCallback(
    async (
      face: ClusterFace,
      groupFaces: ClusterFace[],
      groupLabel: string,
      contextLabel: string,
      opener: HTMLButtonElement,
    ) => {
      groupPhotoRequest.current?.abort();
      const request = new AbortController();
      groupPhotoRequest.current = request;
      try {
        const initialImage = await fetchImageDetail(face.image_id, request.signal, {
          resolveGeometry: true,
        });
        if (request.signal.aborted || !opener.isConnected || !opener.getClientRects().length)
          return;
        setFaceGallery({
          faces: groupFaces,
          initialFaceId: face.id,
          initialImage,
          groupLabel,
          contextLabel,
          opener,
        });
      } catch (error) {
        if (!request.signal.aborted)
          setWorkflowFeedback({
            kind: "error",
            message:
              error instanceof Error ? error.message : "Das Foto konnte nicht geöffnet werden.",
          });
      }
    },
    [],
  );

  useEffect(() => () => groupPhotoRequest.current?.abort(), [active, navigationTarget?.token]);

  const openSuggestionPhoto = async (faceId: number, token: string, opener: HTMLButtonElement) => {
    suggestionPhotoRequest.current?.abort();
    const request = new AbortController();
    suggestionPhotoRequest.current = request;
    try {
      const initialImage = await fetchFaceImage(faceId, token, request.signal);
      if (request.signal.aborted || !opener.isConnected || !opener.getClientRects().length) return;
      const face = initialImage.faces.find((item) => item.id === faceId);
      if (!face) throw new Error("Das Gesicht wurde im Foto nicht gefunden.");
      setFaceGallery({
        faces: [{ ...face, image_id: initialImage.id }],
        initialFaceId: faceId,
        initialImage,
        groupLabel: "",
        contextLabel: "Vorschlag prüfen",
        opener,
      });
    } catch (error) {
      if (request.signal.aborted || !opener.isConnected || !opener.getClientRects().length) return;
      setWorkflowFeedback({
        kind: "error",
        message: error instanceof Error ? error.message : "Das Foto konnte nicht geöffnet werden.",
      });
    } finally {
      if (suggestionPhotoRequest.current === request) suggestionPhotoRequest.current = null;
    }
  };

  /** Mark or unmark every face of one archive section at once. */
  const setFaceGroupSelection = (faceIds: number[], selected: boolean) => {
    setSelectedFaceIds((current) => {
      const next = new Set(current);
      faceIds.forEach((id) => (selected ? next.add(id) : next.delete(id)));
      return Array.from(next);
    });
  };

  // Stable handlers for the memoized group cards; they always call the latest versions.
  const sectionHandlers = useRef({
    selectCluster: (_clusterId: number) => undefined as void,
    markFaces: (_faceIds: number[], _selected: boolean) => undefined as void,
    reloadFaces: (_clusterId: number) => undefined as void,
    toggleFace: (_faceId: number) => undefined as void,
    openImage: (
      _face: ClusterFace,
      _groupFaces: ClusterFace[],
      _groupLabel: string,
      _opener: HTMLButtonElement,
    ) => undefined as void,
  });
  sectionHandlers.current = {
    selectCluster: (clusterId) => selectCluster(clusterId, { source: "explicit" }),
    markFaces: setFaceGroupSelection,
    reloadFaces: (clusterId) => void loadClusterFaces(clusterId, true),
    toggleFace: toggleFaceSelection,
    openImage: (face, groupFaces, groupLabel, opener) =>
      void openFaceContext(face, groupFaces, groupLabel, faceGalleryContextLabel, opener),
  };
  const sectionActions = useMemo<GroupSectionActions>(
    () => ({
      registerNode: (key, node) => {
        sectionRefs.current[key] = node;
      },
      selectCluster: (clusterId) => sectionHandlers.current.selectCluster(clusterId),
      markFaces: (faceIds, selected) => sectionHandlers.current.markFaces(faceIds, selected),
      reloadFaces: (clusterId) => sectionHandlers.current.reloadFaces(clusterId),
      toggleFace: (faceId) => sectionHandlers.current.toggleFace(faceId),
      openImage: (face, groupFaces, groupLabel, opener) =>
        sectionHandlers.current.openImage(face, groupFaces, groupLabel, opener),
      getScrollContainer: getDetailScroller,
    }),
    [getDetailScroller],
  );
  /** Checked faces of one group, as the same array until that group's marks change. */
  const sectionChecks = useRef(new Map<string, number[]>());
  const checkedFacesOfSection = (section: { key: string; faces: ClusterFace[] }): number[] => {
    const ids = selectedFaceIdSet.size
      ? section.faces.filter((face) => selectedFaceIdSet.has(face.id)).map((face) => face.id)
      : NO_FACE_IDS;
    const before = sectionChecks.current.get(section.key);
    if (before && before.length === ids.length && before.every((id, index) => id === ids[index]))
      return before;
    if (sectionChecks.current.size > 500) sectionChecks.current.clear();
    sectionChecks.current.set(section.key, ids);
    return ids;
  };

  const handleBatchAction = async (
    action: BatchActionType,
    faceIds: number[],
    {
      person,
      snapshot,
      onApplied,
      onFailure,
    }: {
      person?: { name: string; id: number | null };
      snapshot?: readonly ClusterFace[];
      onApplied?: () => void;
      onFailure?: (message: string) => void;
    } = {},
  ) => {
    if (faceIds.length === 0 || isMutating) {
      return;
    }

    const payload: Parameters<typeof batchUpdateFaces>[0] = {
      action,
      face_ids: faceIds,
    };

    if (action === "remove_from_cluster") {
      if (selectedTarget?.type !== "cluster") {
        return;
      }
      payload.cluster_id = selectedTarget.clusterId;
    }

    if (action === "assign_person") {
      if (!person?.name.trim()) return;
      payload.person_name = person.name.trim();
      payload.expected_target_person_id = person.id;
    }
    payload.expected_faces = [];
    const libraryIds = new Set<string | undefined>();
    const snapshotById = snapshot && new Map(snapshot.map((face) => [face.id, face]));
    for (const id of faceIds) {
      const face = (snapshotById ?? scopeFacesById).get(id);
      if (!face) return;
      libraryIds.add(face.assignment_library_id);
      payload.expected_faces.push({
        id,
        cluster_id: face.cluster_id,
        review_status: face.review_status,
        person_name: face.person_name,
      });
    }
    if (libraryIds.size !== 1 || libraryIds.has(undefined)) {
      const message =
        libraryIds.size > 1
          ? "Die Auswahl enthält Gesichter aus unterschiedlichen Bibliotheksständen. Lade die Ansicht neu."
          : "Der Bibliotheksstand dieser Auswahl konnte nicht geprüft werden. Lade die Gesichter erneut.";
      setWorkflowFeedback({
        kind: "error",
        message,
      });
      onFailure?.(message);
      void loadTargetDetails(selectedTarget, true);
      return;
    }
    [payload.expected_library_id] = libraryIds;

    const { signal } = libraryRequests.current;
    noteReviewFocus();
    if ((faceGallery && !activeGalleryAssignment) || assignmentEditorOpen)
      focusNextGroupUntil.current = Date.now() + 15_000;
    setIsMutating(true);
    setWorkflowFeedback(null);
    const write = echo.begin(`faces_batch:${action}`);
    try {
      // Assigning must not pull the view out of the current work area: the new
      // cluster belongs to a person, so selecting it while reviewing new faces
      // would bounce the selection to the top of the list. Stay put, refresh,
      // and only move on if the current group is gone — then to the *next* one.
      workflowFallback.set(remainingScopeAfterSelection());
      const result = await batchUpdateFaces(payload);
      if (signal.aborted) return;
      onApplied?.();
      setAssignmentRevision((value) => value + 1);
      setAssignmentEditorOpen(false);
      const appliedFaces = new Set(faceIds);
      setSelectedFaceIds((current) => current.filter((id) => !appliedFaces.has(id)));
      if (selectedFaceIdsRef.current.every((id) => appliedFaces.has(id)))
        setFaceSelectionMode(false);
      setDetailModal(null);
      if (result.history_action) {
        setWorkflowFeedback({
          kind: "success",
          message: `${describeFaceAction(result.history_action)}.`,
          undoActionId: result.history_action.id,
          openSuggestions: action === "assign_person" && workspaceView === "open",
          undoLabel: action === "assign_person" ? "Zuordnung rückgängig" : "Änderung rückgängig",
          openUnnamed: action === "restore_to_manual_review",
        });
      } else if (action === "assign_person") {
        setWorkflowFeedback({
          kind: "success",
          openSuggestions: workspaceView === "open",
          message:
            faceIds.length === 1
              ? "Ein Gesicht wurde „" + personLabel(payload.person_name) + "“ zugewiesen."
              : `${countWithLabel(faceIds.length, "Gesicht", "Gesichter")} wurden „${personLabel(payload.person_name)}“ zugewiesen.`,
        });
      } else if (action === "mark_unknown_person" || action === "mark_not_face") {
        const reason = action === "mark_unknown_person" ? "unbekannte Person" : "Fehlerkennung";
        setWorkflowFeedback({
          kind: "success",
          message: `${countWithLabel(result.updated_count ?? faceIds.length, "Gesicht", "Gesichter")} als ${reason} aussortiert.`,
        });
      } else if (action === "restore_to_manual_review") {
        setWorkflowFeedback({
          kind: "success",
          openUnnamed: true,
          message: `${countWithLabel(result.updated_count ?? faceIds.length, "Gesicht", "Gesichter")} erneut zur Prüfung vorgelegt.`,
        });
      } else if (action === "remove_from_cluster") {
        setWorkflowFeedback({
          kind: "success",
          message: `${countWithLabel(result.updated_count ?? faceIds.length, "Gesicht", "Gesichter")} aus der Gruppe gelöst.`,
        });
      }
      if (action === "assign_person") {
        rememberAssignedPerson(payload.person_name!);
        ensurePersonsLoaded(true);
      }
      refreshImportReview();
      await refreshAfterWrite(write, async () => {
        await loadSidebarData(true);
        if (!signal.aborted) await loadTargetDetails(selectedTarget, true);
      });
    } catch (error) {
      if (signal.aborted) return;
      workflowFallback.clear();
      focusNextGroupUntil.current = undefined;
      if ((error as { status?: number }).status === 409) {
        // The faces changed meanwhile, usually through a background regrouping.
        // Keep the marks and show them where they are now.
        setWorkflowFeedback({
          kind: "error",
          message:
            "Die Gesichter wurden inzwischen neu gruppiert. Deine Auswahl bleibt erhalten – prüfe sie und bestätige erneut.",
        });
        onFailure?.(
          "Dieses Gesicht oder das Zielprofil hat sich geändert. Öffne das Gesicht erneut, bevor du es zuweist.",
        );
        await reloadSelection();
        return;
      }
      const message =
        error instanceof Error ? error.message : "Die Änderung konnte nicht gespeichert werden.";
      setWorkflowFeedback({ kind: "error", message });
      onFailure?.(message);
    } finally {
      setIsMutating(false);
    }
  };

  function archiveIndividualFace(face: ClusterFace, reason: FaceGalleryArchiveReason) {
    if (
      workspaceView !== "open" ||
      isMutating ||
      !scopeFacesById.has(face.id) ||
      !canArchiveUnnamedFace(face)
    )
      return;
    lastGalleryArchiveAttempt.current = faceGallery;
    void handleBatchAction(reason, [face.id], {
      snapshot: [face],
      onApplied: faceGallery
        ? () => setFaceGallery((current) => (current === faceGallery ? null : current))
        : undefined,
    });
  }

  const assignFaceFromOriginal = (name: string, id: number | null) => {
    if (!activeGalleryAssignment || !faceGallery || isMutating) return;
    const { face, gallery } = activeGalleryAssignment;
    if (!scopeFacesById.has(face.id)) {
      setGalleryAssignment({
        gallery,
        face,
        error: "Dieses Gesicht ist nicht mehr in der offenen Gruppe.",
      });
      return;
    }
    setGalleryAssignment({ gallery, face });
    void handleBatchAction("assign_person", [face.id], {
      person: { name, id },
      snapshot: [face],
      onApplied: () => {
        setGalleryAssignment(undefined);
        setGalleryAssignments((previous) => ({
          gallery,
          ids: new Set([...(previous?.gallery === gallery ? previous.ids : []), face.id]),
          lastFaceId: face.id,
          notice: `Gesicht „${labelOf(name)}“ zugeordnet.`,
        }));
      },
      onFailure: (error) => setGalleryAssignment({ gallery, face, error }),
    });
  };

  // ---- „Ohne Namen“: one action for several selected groups ----

  const openClusterIds = useMemo(
    () => new Set(allOpenClusters.map((cluster) => cluster.cluster_id)),
    [allOpenClusters],
  );
  const selectedGroupIds = useMemo(
    () => [...groupSelection].filter((id) => openClusterIds.has(id)),
    [groupSelection, openClusterIds],
  );
  const selectedGroupFaceCount = useMemo(() => {
    const ids = new Set(selectedGroupIds);
    return allOpenClusters.reduce(
      (sum, cluster) => (ids.has(cluster.cluster_id) ? sum + cluster.face_count : sum),
      0,
    );
  }, [allOpenClusters, selectedGroupIds]);

  const rememberGroupFaces = (clusterId: number) => {
    const summary = clustersRef.current.find((cluster) => cluster.cluster_id === clusterId);
    const known = clusterDetailsMapRef.current[clusterId]?.faces.map((face) => face.id) ?? [];
    groupSelectionFaces.current.set(clusterId, [
      ...(summary?.representative_face_id ? [summary.representative_face_id] : []),
      ...known,
    ]);
  };

  // Both limits of one shared action apply while choosing, so the action never fails on them later.
  const openFaceCounts = useMemo(
    () => new Map(allOpenClusters.map((cluster) => [cluster.cluster_id, cluster.face_count])),
    [allOpenClusters],
  );
  const facesOfGroups = (ids: Iterable<number>) => {
    let sum = 0;
    for (const id of ids) sum += openFaceCounts.get(id) ?? 0;
    return sum;
  };
  /** Limit that kept the last choice short; named next to the selection. */
  const [groupLimit, setGroupLimit] = useState<"groups" | "faces">();

  const toggleGroupSelection = (clusterId: number) => {
    const next = new Set(groupSelection);
    if (next.has(clusterId)) {
      next.delete(clusterId);
      groupSelectionFaces.current.delete(clusterId);
      setGroupLimit(undefined);
    } else {
      const block = groupSelectionBlock(
        openFaceCounts.get(clusterId) ?? 0,
        next.size,
        facesOfGroups(next),
      );
      if (block) {
        setGroupLimit(block);
        return;
      }
      next.add(clusterId);
      rememberGroupFaces(clusterId);
      setWideOverview(true);
    }
    setGroupSelection(next);
  };

  const selectGroups = (clusterIds: number[], selected: boolean) => {
    const next = new Set(groupSelection);
    if (!selected) {
      for (const id of clusterIds) {
        next.delete(id);
        groupSelectionFaces.current.delete(id);
      }
      setGroupLimit(undefined);
    } else {
      const plan = planGroupSelection(
        clusterIds.map((id) => ({ cluster_id: id, face_count: openFaceCounts.get(id) ?? 0 })),
        next,
        facesOfGroups(next),
      );
      for (const id of plan.add) {
        next.add(id);
        rememberGroupFaces(id);
      }
      if (plan.add.length) setWideOverview(true);
      setGroupLimit(plan.limitedBy ?? undefined);
    }
    setGroupSelection(next);
  };

  const clearGroupSelection = () => {
    groupSelectionFaces.current.clear();
    setGroupLimit(undefined);
    setGroupSelection(new Set());
    setGroupAssignmentOpen(false);
  };

  // Selected groups follow a background regrouping through their portrait face.
  useEffect(() => {
    if (!groupSelection.size || !listReady) return;
    const vanished = [...groupSelection].filter((id) => !openClusterIds.has(id));
    if (!vanished.length) return;
    const known = new Set(clusters.map((cluster) => cluster.cluster_id));
    const next = new Set(groupSelection);
    let lost = 0;
    for (const id of vanished) {
      next.delete(id);
      const faces = groupSelectionFaces.current.get(id) ?? [];
      groupSelectionFaces.current.delete(id);
      // A group that now has a name was handled; it simply leaves the selection.
      if (known.has(id)) continue;
      const target = remapByRepresentative(faces, allOpenClusters);
      if (target !== null) {
        next.add(target);
        rememberGroupFaces(target);
      } else lost += 1;
    }
    setGroupSelection(next);
    if (lost)
      setWorkflowFeedback({
        kind: "error",
        message:
          lost === 1
            ? "Eine ausgewählte Gruppe wurde im Hintergrund neu gruppiert. Prüfe die Auswahl."
            : `${lost} ausgewählte Gruppen wurden im Hintergrund neu gruppiert. Prüfe die Auswahl.`,
      });
    // Only a changed list can make a selected group vanish.
  }, [clusters, listReady]);

  /** Faces of the given groups, from the cache when it is current, otherwise loaded a few at a time. */
  const loadGroupFaces = async (clusterIds: number[], signal: AbortSignal, refresh = false) => {
    const summaries = new Map(clustersRef.current.map((cluster) => [cluster.cluster_id, cluster]));
    const result = new Map<number, ClusterDetails | null>();
    const missing: number[] = [];
    for (const id of clusterIds) {
      const cached = clusterDetailsMapRef.current[id];
      if (!refresh && cached && cached.face_count === summaries.get(id)?.face_count)
        result.set(id, cached);
      else missing.push(id);
    }
    let done = result.size;
    setGroupProgress({ done, total: clusterIds.length });
    let next = 0;
    const worker = async () => {
      while (next < missing.length && !signal.aborted) {
        const id = missing[next++];
        result.set(id, await fetchClusterFaces(id, signal));
        done += 1;
        setGroupProgress({ done, total: clusterIds.length });
      }
    };
    await Promise.all(
      Array.from({ length: Math.min(GROUP_LOAD_CONCURRENCY, missing.length) }, worker),
    );
    return result;
  };

  const confirmSortOut = (
    action: SortOutAction,
    faces: ClusterFace[],
    groups: number,
    clearsGroupSelection = false,
  ) => {
    if (!faces.length || faces.length > MAX_HISTORY_STEP_FACES) return;
    setSortOutConfirmation({
      action,
      faces,
      groups,
      librarySignal: libraryRequests.current.signal,
      view: workspaceView,
      clusterId: selectedClusterId,
      navigationToken: navigationTarget?.token,
      clearsGroupSelection,
    });
  };

  const prepareGroupSortOut = async (action: SortOutAction) => {
    if (!selectedGroupIds.length || isMutating || preparingSortOut.current) return;
    const { signal } = libraryRequests.current;
    const requestContext = currentSortOutContext.current;
    preparingSortOut.current = true;
    setIsMutating(true);
    setWorkflowFeedback(null);
    try {
      const details = await loadGroupFaces(selectedGroupIds, signal, true);
      if (signal.aborted || currentSortOutContext.current !== requestContext) return;
      const groups = selectedGroupIds.map((id) => details.get(id));
      const faces = groups.flatMap((group) => group?.faces ?? []);
      if (
        groups.some((group, index) => {
          const id = selectedGroupIds[index];
          if (!group?.faces.length || group.faces.length !== openFaceCounts.get(id)) return true;
          const known = groupSelectionFaces.current.get(id) ?? [];
          const observed = new Set(group.faces.map((face) => face.id));
          return known.some((faceId) => !observed.has(faceId));
        }) ||
        faces.length > MAX_GROUP_ACTION_FACES ||
        faces.some((face) => !canArchiveUnnamedFace(face))
      ) {
        await loadSidebarData(true);
        throw new Error("Die gewählten Gruppen haben sich geändert. Prüfe die Auswahl erneut.");
      }
      confirmSortOut(action, faces, groups.length, true);
    } catch (error) {
      if (!signal.aborted && currentSortOutContext.current === requestContext)
        setWorkflowFeedback({
          kind: "error",
          message:
            error instanceof Error ? error.message : "Die Gruppen konnten nicht geprüft werden.",
        });
    } finally {
      preparingSortOut.current = false;
      setGroupProgress(undefined);
      setIsMutating(false);
    }
  };

  const assignSelectedGroups = async (personName: string, personId: number | null) => {
    const ids = selectedGroupIds;
    const name = personName?.trim();
    if (!ids.length || isMutating || !name) return;
    const { signal } = libraryRequests.current;
    noteReviewFocus();
    setIsMutating(true);
    setWorkflowFeedback(null);
    const write = echo.begin("faces_batch:assign_person");
    try {
      const details = await loadGroupFaces(ids, signal);
      if (signal.aborted) return;
      const changed = ids.filter((id) => !details.get(id)?.faces.length);
      if (changed.length) {
        setWorkflowFeedback({
          kind: "error",
          message:
            changed.length === 1
              ? "Eine ausgewählte Gruppe wurde inzwischen geändert. Prüfe die Auswahl und versuche es erneut."
              : `${formatCount(changed.length)} ausgewählte Gruppen wurden inzwischen geändert. Prüfe die Auswahl und versuche es erneut.`,
        });
        await loadSidebarData(true);
        return;
      }
      const faces = ids.flatMap((id) => details.get(id)!.faces);
      if (faces.length > MAX_GROUP_ACTION_FACES) {
        setWorkflowFeedback({
          kind: "error",
          message: `Wähle Gruppen mit höchstens ${formatCount(MAX_GROUP_ACTION_FACES)} Gesichtern auf einmal aus.`,
        });
        return;
      }
      const libraryIds = new Set(faces.map((face) => face.assignment_library_id));
      if (libraryIds.size !== 1 || libraryIds.has(undefined)) {
        setWorkflowFeedback({
          kind: "error",
          message:
            "Die Auswahl stammt aus unterschiedlichen Bibliotheksständen. Lade die Ansicht neu.",
        });
        await loadSidebarData(true);
        return;
      }
      const open = selectedTargetRef.current;
      workflowFallback.set(
        open?.type === "cluster" && ids.includes(open.clusterId)
          ? remainingScopeAfterSelection()
          : [],
      );
      const result = await batchUpdateFaces({
        action: "assign_person",
        face_ids: faces.map((face) => face.id),
        person_name: name,
        expected_target_person_id: personId,
        expected_faces: faces.map(({ id, cluster_id, review_status, person_name }) => ({
          id,
          cluster_id,
          review_status,
          person_name,
        })),
        expected_library_id: [...libraryIds][0],
      });
      if (signal.aborted) return;
      clearGroupSelection();
      setAssignmentRevision((value) => value + 1);
      const groups = countWithLabel(ids.length, "Gruppe", "Gruppen");
      setWorkflowFeedback({
        kind: "success",
        undoActionId: result.history_action?.id,
        undoLabel: "Zuordnung rückgängig",
        openSuggestions: true,
        message: result.history_action
          ? `${describeFaceAction(result.history_action)} (${groups}).`
          : `${countWithLabel(faces.length, "Gesicht", "Gesichter")} aus ${groups} „${personLabel(name)}“ zugewiesen.`,
      });
      rememberAssignedPerson(name);
      ensurePersonsLoaded(true);
      refreshImportReview();
      await refreshAfterWrite(write, async () => {
        await loadSidebarData(true);
        if (!signal.aborted) await loadTargetDetails(selectedTargetRef.current, true);
      });
    } catch (error) {
      if (signal.aborted) return;
      workflowFallback.clear();
      focusNextGroupUntil.current = undefined;
      if ((error as { status?: number }).status === 409) {
        setWorkflowFeedback({
          kind: "error",
          message:
            "Die ausgewählten Gruppen wurden inzwischen geändert. Deine Auswahl bleibt erhalten – prüfe sie und bestätige erneut.",
        });
        await loadSidebarData(true);
        return;
      }
      setWorkflowFeedback({
        kind: "error",
        message:
          error instanceof Error ? error.message : "Die Änderung konnte nicht gespeichert werden.",
      });
    } finally {
      setGroupProgress(undefined);
      setIsMutating(false);
    }
  };

  // A whole-group action always targets one chosen cluster. An archive status
  // and the catch-all section for ungrouped faces are not clusters.
  const hasFaceSelection = checkedFaceIds.length > 0;
  const selectingFaces = faceSelectionMode || hasFaceSelection;
  const canSelectWholeGroup =
    !profileCorrection &&
    !!actionSection &&
    actionSection.key !== "ungrouped" &&
    actionSection.loaded &&
    actionSectionFaceIds.length > 0;
  const removableFaceIds = actionSectionFaceIds.filter((id) => selectedFaceIdSet.has(id));
  const wholeGroupSelected =
    canSelectWholeGroup &&
    checkedFaceIds.length === actionSectionFaceIds.length &&
    removableFaceIds.length === actionSectionFaceIds.length;
  // In „Ohne Namen“ the name field is there right away: without marks it names the whole open group (#315).
  const wholeGroupByDefault =
    !faceSelectionMode &&
    !hasFaceSelection &&
    canSelectWholeGroup &&
    workspaceView === "open" &&
    selectedTarget?.type === "cluster";
  const entireGroupFaces =
    wholeGroupByDefault && actionSection
      ? actionSection.faces.filter((face) => scopeFacesById.has(face.id))
      : [];
  const canSortOutEntireGroup =
    entireGroupFaces.length > 0 &&
    entireGroupFaces.length <= MAX_HISTORY_STEP_FACES &&
    entireGroupFaces.length === actionSectionFaceIds.length &&
    entireGroupFaces.length === actionSection?.faceCount &&
    entireGroupFaces.every(canArchiveUnnamedFace);
  const groupDetailArchivable = workspaceView === "open" && !profileCorrection;
  const assignFaceIds = hasFaceSelection
    ? checkedFaceIds
    : wholeGroupByDefault
      ? actionSectionFaceIds
      : NO_FACE_IDS;
  const assignmentScopeEpoch = useAssignmentScopeEpoch(hasFaceSelection);
  const [wholeGroupConfirm, setWholeGroupConfirm] = useState<{
    clusterId: number | null;
    count: number;
    personName: string;
    run: () => void;
  }>();
  /** Runs a naming of the field's faces; a large group named without marks is confirmed first. */
  const confirmWholeGroup = (personName: string, run: () => void) => {
    if (wholeGroupByDefault && assignFaceIds.length > WHOLE_GROUP_CONFIRM_FACES) {
      setWholeGroupConfirm({
        clusterId: selectedClusterId,
        count: assignFaceIds.length,
        personName,
        run,
      });
    } else {
      run();
    }
  };
  // The question belongs to the group it was asked for.
  useEffect(() => {
    if (
      wholeGroupConfirm &&
      (wholeGroupConfirm.clusterId !== selectedClusterId || hasFaceSelection)
    )
      setWholeGroupConfirm(undefined);
  }, [hasFaceSelection, selectedClusterId, wholeGroupConfirm]);
  // A suggestion for the open group is offered in the name field only when it covers exactly the
  // faces the field acts on, so Enter never assigns faces the person did not mean.
  // The list pages leave the faces out: the open group's suggestion is read on its own to compare them.
  const matchingCandidate =
    profileCorrection ||
    personSuggestionsBlocked ||
    selectedClusterId === null ||
    !assignFaceIds.length
      ? undefined
      : personSuggestions.find((item) => item.cluster_id === selectedClusterId);
  const matchingDetail = usePersonSuggestionDetail(
    matchingCandidate?.cluster_id ?? null,
    matchingCandidate,
    suggestionRevision,
  ).item;
  const matchingSuggestion = useMemo(() => {
    if (!matchingDetail || matchingDetail.cluster_id !== matchingCandidate?.cluster_id)
      return undefined;
    const meant = new Set(assignFaceIds);
    return matchingDetail.face_ids.length === meant.size &&
      matchingDetail.face_ids.every((id) => meant.has(id))
      ? matchingDetail
      : undefined;
  }, [assignFaceIds, matchingCandidate?.cluster_id, matchingDetail]);
  // After an action the marked faces and with them the name field are gone. Keyboard work continues on
  // The keyboard continues at an action in the open group instead of the page start.
  useEffect(() => {
    const until = focusNextGroupUntil.current;
    if (until !== undefined && !active) {
      focusNextGroupUntil.current = undefined;
      return;
    }
    if (until === undefined || isMutating || hasFaceSelection || workflowFallback.isLive()) return;
    const focused = document.activeElement;
    if (Date.now() > until || (focused && focused !== document.body && focused.isConnected)) {
      focusNextGroupUntil.current = undefined;
      return;
    }
    const header = headerRef.current;
    const wholeGroupButton = header?.querySelector<HTMLButtonElement>(
      "[data-select-whole-group]:enabled, [data-review-primary]:enabled",
    );
    // The next group may still be chosen or its faces may still be loading; the effect runs again then.
    const failed =
      actionSection?.clusterId != null && Boolean(clusterErrors[actionSection.clusterId]);
    if (
      !wholeGroupButton &&
      selectedTarget?.type === "cluster" &&
      (!actionSection || (!actionSection.loaded && !failed))
    )
      return;
    focusNextGroupUntil.current = undefined;
    const target =
      wholeGroupButton ??
      header?.querySelector<HTMLElement>("[data-face-selection-toggle]") ??
      reviewPageRef.current?.querySelector<HTMLElement>("[data-review-empty]") ??
      sidebarRef.current;
    target?.focus({ preventScroll: true });
  }, [
    actionSection,
    active,
    clusterErrors,
    hasFaceSelection,
    isMutating,
    selectedTarget,
    workflowFallback,
  ]);

  const runQuickAction = (action: BatchActionType) => {
    void handleBatchAction(
      action,
      action === "remove_from_cluster" ? removableFaceIds : checkedFaceIds,
    );
  };

  const openAssignmentEditor = () => setAssignmentEditorOpen(true);
  const focusAssignmentEntry = () =>
    requestAnimationFrame(() =>
      headerRef.current
        ?.querySelector<HTMLElement>('[data-review-primary], [role="combobox"]')
        ?.focus({ preventScroll: true }),
    );

  const handleRenameCluster = async () => {
    if (selectedTarget?.type !== "cluster" || isMutating) {
      return false;
    }
    const nextLabel = clusterLabelInput.trim();
    if (!nextLabel) {
      return false;
    }
    setModalError(null);
    setIsMutating(true);
    const write = echo.begin("rename_cluster");
    try {
      await renameCluster(selectedTarget.clusterId, nextLabel);
      await refreshAfterWrite(write, refreshAllData);
      return true;
    } catch (error) {
      console.error("Fehler beim Umbenennen des Clusters:", error);
      setModalError(
        error instanceof Error ? error.message : "Die Gruppe konnte nicht umbenannt werden.",
      );
      return false;
    } finally {
      setIsMutating(false);
    }
  };

  const openPersonManagement = async (sourceName: string) => {
    if (managementLoading || isMutating) return;
    personManagementRequest.current?.abort();
    const request = new AbortController();
    personManagementRequest.current = request;
    const librarySignal = libraryRequests.current.signal;
    const libraryId =
      selectedClusterId === null
        ? undefined
        : clusterDetailsMap[selectedClusterId]?.faces[0]?.assignment_library_id;
    setManagementLoading(true);
    setWorkflowFeedback(null);
    try {
      const person = (await listPersons()).find(({ name }: PersonOption) => name === sourceName);
      if (request.signal.aborted || librarySignal.aborted) return;
      const profile = person && (await fetchPersonProfile(person.id, request.signal));
      if (request.signal.aborted || librarySignal.aborted) return;
      if (
        !profile?.assignment_library_id ||
        profile.name !== sourceName ||
        (libraryId !== undefined && profile.assignment_library_id !== libraryId)
      ) {
        throw new Error("Die Zuordnung hat sich geändert. Prüfe die aktualisierte Gesichtsgruppe.");
      }
      setManagedPerson(profile);
    } catch (error) {
      if (!request.signal.aborted && !librarySignal.aborted)
        setWorkflowFeedback({
          kind: "error",
          message:
            error instanceof Error
              ? error.message
              : "Das Personenprofil konnte nicht geladen werden.",
        });
    } finally {
      if (!request.signal.aborted) setManagementLoading(false);
    }
  };

  // The "sort out" actions beside the assignment combobox. Person assignment is
  // handled by the combobox, and splitting off a new group is obsolete now that
  // faces can be assigned directly — so neither appears here.
  const secondaryActions = useMemo(() => {
    if (!selectedTarget) {
      return [] as Array<{ action: BatchActionType; label: string; description: string }>;
    }

    const actions: Array<{ action: BatchActionType; label: string; description: string }> = [
      {
        action: "mark_unknown_person",
        label: SORT_OUT_LABELS.mark_unknown_person,
        description:
          "Legt die Gesichter als unbekannte Person ab und berücksichtigt diese Entscheidung künftig.",
      },
      {
        action: "mark_not_face",
        label: SORT_OUT_LABELS.mark_not_face,
        description: "Legt Fehlerkennungen ab und berücksichtigt diese Entscheidung künftig.",
      },
    ];

    if (selectedTarget.type === "cluster") {
      actions.push({
        action: "remove_from_cluster",
        label: "Aus Gesichtsgruppe lösen",
        description:
          "Löst die ausgewählten Gesichter aus dieser Gruppe und legt sie erneut zur Prüfung vor.",
      });
    }

    if (
      selectedTarget.type === "group" &&
      (selectedTarget.groupKey === "unknown_person" || selectedTarget.groupKey === "not_face")
    ) {
      actions.push({
        action: "restore_to_manual_review",
        label: "Erneut prüfen",
        description: "Legt die Gesichter erneut unter „Ohne Namen“ zur Prüfung vor.",
      });
    }

    return actions.filter(
      ({ action }) =>
        selectedTarget.type !== "group" ||
        ((selectedTarget.groupKey !== "unknown_person" || action !== "mark_unknown_person") &&
          (selectedTarget.groupKey !== "not_face" || action !== "mark_not_face")),
    );
  }, [selectedTarget]);

  const rememberCompactList = React.useCallback(() => {
    if (!compact || compactDetail) return;
    compactSidebarScroll.current[workspaceView] = getDetailScroller()?.scrollTop ?? 0;
    const focused = document.activeElement;
    compactListOpener.current =
      focused instanceof HTMLElement && sidebarRef.current?.contains(focused) ? focused : null;
    compactFocus.current = "detail";
  }, [compact, compactDetail, getDetailScroller, workspaceView]);

  const selectCluster = (
    clusterId: number,
    options: {
      scrollToCluster?: boolean;
      source?: "explicit" | "navigation" | "scroll" | "system";
    } = {},
  ) => {
    if (options.source !== "scroll" && options.source !== "system") {
      setAssignmentEditorOpen(false);
      setFaceSelectionMode(false);
    }
    setWideOverview(false);
    if (
      onNavigateReview &&
      options.source !== "navigation" &&
      options.source !== "scroll" &&
      options.source !== "system"
    ) {
      const destination = clusters.find((item) => item.cluster_id === clusterId);
      onNavigateReview({
        clusterId,
        personName: destination?.person_name,
        ...(importJobId ? { importJobId, reviewView: "open" as const } : {}),
        ...(profileCorrection ? { personId: profileId, reviewView: "people" as const } : {}),
      });
      return;
    }
    cancelPendingNavigation();
    if (options.scrollToCluster) {
      pendingMainScrollClusterIdRef.current = clusterId;
    }
    selectionSourceRef.current = options.source ?? "explicit";
    setSelectedTarget({ type: "cluster", clusterId });
  };

  /** Keep the active group in view after an order or size change. */
  const keepSelectedGroupInView = () => {
    if (selectedClusterId !== null) pendingMainScrollClusterIdRef.current = selectedClusterId;
  };

  const selectReviewGroup = (groupKey: FaceReviewGroupKey) => {
    setAssignmentEditorOpen(false);
    setWideOverview(false);
    if (onNavigateReview) {
      onNavigateReview({ groupKey });
      return;
    }
    cancelPendingNavigation();
    selectionSourceRef.current = "explicit";
    setArchiveSelection(null);
    setSelectedTarget({ type: "group", groupKey });
  };

  const scrollMainContentToTop = React.useCallback(() => {
    if (compact) return;
    const scroller = getDetailScroller();
    if (scroller) {
      scroller.scrollTo({ top: 0, behavior: "smooth" });
    }
  }, [compact, getDetailScroller]);

  /** Jump to one group from the sidebar (table-of-contents style). */
  const selectArchiveSection = React.useCallback(
    (sectionKey: string) => {
      if (selectedReviewGroupKey === null) return;
      const clusterId = sectionKey.startsWith("cluster-")
        ? Number(sectionKey.slice("cluster-".length))
        : undefined;
      if (onNavigateReview && (clusterId !== undefined || compact)) {
        rememberCompactList();
        if (clusterId === undefined) pendingCompactArchiveSection.current = sectionKey;
        onNavigateReview({ groupKey: selectedReviewGroupKey, archiveClusterId: clusterId });
        return;
      }
      cancelPendingNavigation();
      setSelectedFaceIds([]);
      setArchiveSelection({ groupKey: selectedReviewGroupKey, sectionKey });
      scrollToSection(sectionKey);
    },
    [
      cancelPendingNavigation,
      compact,
      onNavigateReview,
      rememberCompactList,
      scrollToSection,
      selectedReviewGroupKey,
    ],
  );

  const selectWorkspaceView = (view: ReviewWorkspaceView, overview = false) => {
    setWorkflowFeedback(null);
    if (overview || workspaceView !== view) setAssignmentEditorOpen(false);
    if (overview) setWideOverview(true);
    else if (workspaceView !== view) setWideOverview(false);
    if (onNavigateReview) {
      if (workspaceView !== view || sharedReviewActive || overview)
        onNavigateReview({
          reviewView: view,
          ...(view === "open" && importJobId ? { importJobId } : {}),
        });
      return;
    }
    if (sharedReviewActive) onLeaveSharedReview();
    if (pendingNavigationClusterIdRef.current !== null) setSelectedTarget(null);
    cancelPendingNavigation();
    setWorkspaceView(view);
  };

  const applySavedReviewFilter = (filter: ReviewFilter) => {
    if (onNavigateReview) {
      savedFilterNavigation.current = filter;
      onNavigateReview({ reviewView: filter.view });
      return;
    }
    selectWorkspaceView(filter.view);
    setClusterSearch(filter.search);
    setSelectedTarget(null);
    setArchiveSelection(null);
    setSelectedFaceIds([]);
  };

  const renderSecondaryAction = (item: (typeof secondaryActions)[number], primary = false) => {
    const requiresSelection = item.action === "remove_from_cluster";
    const actionCount = requiresSelection ? removableFaceIds.length : checkedFaceIds.length;
    return (
      <button
        key={item.action}
        type="button"
        className={primary ? "primary-button" : "cluster-action-button"}
        title={
          requiresSelection && removableFaceIds.length === 0
            ? "Zuerst Gesichter dieser Gruppe markieren"
            : item.description
        }
        disabled={isMutating || actionCount === 0}
        onClick={() => runQuickAction(item.action)}
      >
        {item.label}
        {actionCount > 0 && ` (${countWithLabel(actionCount, "Gesicht", "Gesichter")})`}
      </button>
    );
  };

  const groupSelectionPanel = workspaceView === "open" && selectedGroupIds.length > 0 && (
    <section className="cluster-group-selection" aria-label="Ausgewählte Gruppen">
      <p role="status">
        {countWithLabel(selectedGroupIds.length, "Gruppe", "Gruppen")} ausgewählt ·{" "}
        {countWithLabel(selectedGroupFaceCount, "Gesicht", "Gesichter")}
        {groupLimit && (
          <span className="cluster-group-selection__limit"> {groupLimitText(groupLimit)}</span>
        )}
      </p>
      <div className="cluster-group-selection__actions">
        <button
          type="button"
          className="primary-button"
          aria-haspopup="dialog"
          disabled={isMutating}
          onClick={() => setGroupAssignmentOpen(true)}
        >
          Person zuweisen
        </button>
        <ActionPopover label="Aussortieren…">
          {SORT_OUT_REASONS.map((action) => (
            <button
              key={action}
              type="button"
              className="cluster-action-button"
              disabled={isMutating}
              onClick={() => void prepareGroupSortOut(action)}
            >
              {SORT_OUT_LABELS[action]}
            </button>
          ))}
        </ActionPopover>
      </div>
    </section>
  );

  const hasCompactDetail = compactDetail && workspaceView !== "suggestions" && !sharedReviewActive;
  const hasCompactList =
    compact &&
    !compactDetail &&
    !profileCorrection &&
    workspaceView !== "suggestions" &&
    !sharedReviewActive;
  const correctionHeading = correctionName
    ? `Zuordnungen von ${labelOf(correctionName)}`
    : "Zuordnungen korrigieren";
  const suggestionHeading = suggestionPersonName
    ? `Vorschläge für ${labelOf(suggestionPersonName)}`
    : "Vorschläge für diese Person";
  const correctionLoading =
    profileCorrection &&
    (workspaceView !== "people" ||
      peopleStatus === "loading" ||
      peopleStatus === "idle" ||
      (isListLoading && !currentScope));
  useLayoutEffect(() => {
    const navigation = compactNavigationRef.current;
    const scroller = getDetailScroller();
    if (!navigation || !scroller) return;

    const update = () =>
      navigation.toggleAttribute(
        "data-unpinned",
        navigation.offsetHeight * 2 > scroller.clientHeight,
      );
    update();
    const observer = new ResizeObserver(update);
    observer.observe(navigation);
    observer.observe(scroller);
    return () => observer.disconnect();
  }, [getDetailScroller, hasCompactDetail]);

  const savedReviewFilters = active && !compactDetail && !sharedReviewActive && (
    <SavedReviewFilters
      value={{
        view: workspaceView,
        search: workspaceView === "suggestions" ? "" : clusterSearch.trim(),
      }}
      canSave={!importJobId}
      onApply={applySavedReviewFilter}
      compact={hasCompactList}
    />
  );
  useLayoutEffect(() => {
    const page = reviewPageRef.current;
    if (!page) return;
    const shortWindow = window.matchMedia("(max-height: 660px)");
    const update = () => {
      if (!page.clientWidth) return;
      setMatchesCompact(page.clientWidth < REVIEW_SPLIT_WIDTH || shortWindow.matches);
      setWideEvidence(page.clientWidth >= WIDE_EVIDENCE_WIDTH && !shortWindow.matches);
    };
    const observer = new ResizeObserver(update);
    update();
    observer.observe(page);
    shortWindow.addEventListener("change", update);
    return () => {
      observer.disconnect();
      shortWindow.removeEventListener("change", update);
    };
  }, []);

  const loadingSuggestionCount =
    suggestionCount === 0 &&
    Boolean(suggestionsLoading || suggestionsPending || suggestionsError || batchWaiting);
  const selectReviewArea = (target: ReviewNavigationTarget) => {
    if (target === "directory" || target === "assignments")
      onNavigateReview?.({ reviewView: target });
    else selectWorkspaceView(target);
  };

  // One status line for the page's notices; the highest-priority one is shown (#315).
  const autoReviewStatus =
    navigationTarget?.autoReview &&
    autoReviewToken.current === navigationTarget.token &&
    (suggestionsLoading ||
      suggestionsPending ||
      isListLoading ||
      (!listReady && !listError) ||
      (batchWaiting && !autoReviewBudgetOver && suggestionCount === 0));
  const feedbackStatus = workflowFeedback && {
    kind: workflowFeedback.kind,
    text: workflowFeedback.message,
  };
  const reviewStatus = pickReviewStatus<ReviewStatusMessage>([
    feedbackStatus,
    isMutating && {
      kind: "saving",
      text: groupProgress
        ? `Gesichter werden geladen … ${formatCount(groupProgress.done)} von ${formatCount(groupProgress.total)} Gruppen`
        : "Änderung wird gespeichert …",
    },
    autoReviewStatus && {
      kind: "refreshing",
      text:
        listReady && suggestionCount > 0
          ? "Hinweise werden aktualisiert …"
          : "Prüfbereiche werden geladen …",
    },
  ]);
  const feedbackShown = Boolean(workflowFeedback) && reviewStatus === feedbackStatus;
  const galleryArchiveError =
    faceGallery &&
    faceGallery === lastGalleryArchiveAttempt.current &&
    workflowFeedback?.kind === "error"
      ? `${workflowFeedback.message} Schließe das Original und prüfe das Gesicht erneut.`
      : undefined;
  const suggestionPaneShown =
    workspaceView === "suggestions" && !sharedReviewActive && !profileCorrection;
  const personPaneShown = suggestionPaneShown && suggestionMode === "person" && !proposalDetail;
  const [personPaneVisited, setPersonPaneVisited] = useState(false);
  useEffect(() => {
    if (personPaneShown) setPersonPaneVisited(true);
  }, [personPaneShown]);
  const personPaneMounted = personPaneShown || personPaneVisited;
  // An opened proposal needs all its faces; the list only has its previews.
  const openProposalClusterId = proposalDetail?.kind === "person" ? proposalDetail.clusterId : null;
  const openPersonSuggestion = usePersonSuggestionDetail(
    openProposalClusterId,
    openProposalClusterId === null
      ? undefined
      : personSuggestions.find((item) => item.cluster_id === openProposalClusterId),
    suggestionRevision,
  );

  useShortcuts?.({
    enabled:
      active &&
      !sharedReviewActive &&
      detailModal === null &&
      faceGallery === null &&
      !sortOutConfirmation &&
      !wholeGroupConfirm &&
      !assignmentEditorOpen &&
      !groupAssignmentOpen,
    workspaceView,
    busy: isMutating,
    selectedClusterId,
    markedFaceIds: checkedFaceIds,
    groupIds:
      workspaceView === "open" && (selectingFaces || groupSelectionMode)
        ? NO_FACE_IDS
        : scopedClusterIds,
    selectGroup: (clusterId) =>
      selectCluster(clusterId, { source: "explicit", scrollToCluster: true }),
    setMarkedFaces: setSelectedFaceIds,
  });

  const evidenceFirst = workspaceView === "open" && showDetail;
  const queueIndex = evidenceFirst ? scopedClusterIds.indexOf(selectedClusterId ?? -1) : -1;
  const previousGroup = neighbourGroup(scopedClusterIds, selectedClusterId, -1);
  const nextGroup = neighbourGroup(scopedClusterIds, selectedClusterId, 1);
  const importScopeInQueue =
    !compactDetail && !partialImportShown && (!importJobId || importReview?.review_ready);
  const statusInQueue =
    !compact &&
    !profileCorrection &&
    showDetail &&
    (workspaceView === "open" || workspaceView === "archive") &&
    importScopeInQueue;
  const reviewStatusLine = !sharedReviewActive && (
    <ReviewStatusLine
      message={
        (assignmentEditorOpen || groupAssignmentOpen) && workflowFeedback?.kind === "error"
          ? undefined
          : reviewStatus
      }
      messageId={workflowFeedbackId}
      actions={
        feedbackShown &&
        workflowFeedback && (
          <>
            {workflowFeedback.kind === "success" &&
              workflowFeedback.undoLabel &&
              workflowFeedback.undoActionId &&
              noticeUndo && (
                <button
                  type="button"
                  className="secondary-button review-workflow-feedback__undo"
                  disabled={isMutating}
                  aria-label={workflowFeedback.undoLabel}
                  aria-keyshortcuts="Control+Z"
                  title="Strg+Z macht die letzte Änderung rückgängig."
                  onClick={noticeUndo}
                >
                  Rückgängig
                </button>
              )}
            {workflowFeedback.openUnnamed &&
              !workflowFeedback.undoActionId &&
              workspaceView === "archive" && (
                <button
                  type="button"
                  className="secondary-button"
                  disabled={isMutating}
                  onClick={() => selectWorkspaceView("open")}
                >
                  Ohne Namen öffnen
                </button>
              )}
            {workflowFeedback.openSuggestions &&
              !workflowFeedback.undoActionId &&
              workspaceView === "open" && (
                <button
                  type="button"
                  className="secondary-button"
                  disabled={isMutating}
                  aria-label="Weitere passende Gesichter prüfen"
                  onClick={() => selectWorkspaceView("suggestions")}
                >
                  Vorschläge prüfen
                </button>
              )}
          </>
        )
      }
    />
  );
  const importScope = workspaceView === "open" &&
    !sharedReviewActive &&
    !profileCorrection &&
    (importJobs.length > 0 || importJobId) && (
      <div className="review-import-scope">
        <label>
          <span>Gesichtsgruppen filtern</span>
          <select
            value={importJobId ?? ""}
            disabled={isMutating}
            onChange={(event) => {
              const jobId = event.currentTarget.value;
              setWorkflowFeedback(null);
              onNavigateReview?.({ reviewView: "open", importJobId: jobId || undefined });
            }}
          >
            <option value="">Alle offenen</option>
            {importJobId && !importJobs.some((job) => job.id === importJobId) && (
              <option value={importJobId}>Aus diesem Import</option>
            )}
            {importJobs.map((job) => (
              <option key={job.id} value={job.id}>
                Import: {importReviewLabel(job)}
              </option>
            ))}
          </select>
        </label>
      </div>
    );
  const importScopeStatus = importReview?.review_ready && !partialImportShown && (
    <p className="review-load-status" role="status">
      {importGroupsPending
        ? "Gesichtsgruppen werden geladen …"
        : openClusters.length === 0
          ? "Keine offenen Gesichter aus diesem Import."
          : countWithLabel(
              openClusters.length,
              "Gruppe aus diesem Import",
              "Gruppen aus diesem Import",
            )}
    </p>
  );

  const acceptMatchingSuggestion = matchingSuggestion
    ? () => {
        if (isMutating) return;
        confirmWholeGroup(labelOf(matchingSuggestion.person_name), () => {
          workflowFallback.set(remainingScopeAfterSelection());
          noteReviewFocus();
          void handleAcceptSelectedPeople([
            {
              cluster_id: matchingSuggestion.cluster_id,
              person_id: matchingSuggestion.person_id,
              proposal_token: matchingSuggestion.proposal_token,
              face_ids: matchingSuggestion.face_ids,
              scope: "detail",
            },
          ]).then((accepted) => {
            if (accepted) setAssignmentEditorOpen(false);
            else {
              workflowFallback.clear();
              focusNextGroupUntil.current = undefined;
            }
          });
        });
      }
    : undefined;
  const showQuickSuggestion = evidenceFirst && wholeGroupByDefault && !!acceptMatchingSuggestion;

  const personAssignmentForm = assignFaceIds.length > 0 && (
    <PersonAssignment
      key={`${selectedClusterId ?? selectedReviewGroupKey}-${actionSection?.key ?? "selection"}-${assignmentRevision}-${assignmentScopeEpoch}`}
      people={profileCorrection ? persons.filter((person) => person.id !== profileId) : persons}
      peopleStatus={peopleStatus}
      busy={isMutating}
      faceCount={assignFaceIds.length}
      wholeGroup={wholeGroupSelected || wholeGroupByDefault}
      currentPersonName={profileCorrection ? profileName : undefined}
      explicitScope
      suggestion={
        matchingSuggestion && acceptMatchingSuggestion && !showQuickSuggestion
          ? {
              personName: labelOf(matchingSuggestion.person_name),
              onAccept: acceptMatchingSuggestion,
            }
          : undefined
      }
      onRetry={() => ensurePersonsLoaded(true)}
      onCancel={() => setAssignmentEditorOpen(false)}
      onAssign={(name, id) => {
        const faceIds = assignFaceIds;
        confirmWholeGroup(
          labelOf(name),
          () => void handleBatchAction("assign_person", faceIds, { person: { name, id } }),
        );
      }}
    />
  );

  const wholeGroupSelection = canSelectWholeGroup && !hasFaceSelection && (
    <button
      className="cluster-action-button"
      type="button"
      data-select-whole-group
      disabled={isMutating}
      onClick={() => {
        setFaceGroupSelection(actionSectionFaceIds, true);
        focusAssignmentEntry();
      }}
    >
      Ganze Gruppe auswählen ({countWithLabel(actionSectionFaceIds.length, "Gesicht", "Gesichter")})
    </button>
  );
  return (
    <div
      ref={reviewPageRef}
      onPointerDownCapture={yieldAutoReview}
      onKeyDownCapture={yieldAutoReview}
      data-compact-review={compact || undefined}
      data-compact-detail={hasCompactDetail || undefined}
      data-compact-list={hasCompactList || undefined}
      data-wide-evidence={wideEvidence || undefined}
      data-evidence-first={evidenceFirst || undefined}
      data-archive-workspace={workspaceView === "archive" || undefined}
      data-profile-correction={profileCorrection || undefined}
      data-focused-proposal={proposalDetail ? true : undefined}
      className={
        workspaceView === "suggestions" || sharedReviewActive
          ? "review-page"
          : "review-page review-page--workspace"
      }
    >
      <div className="review-page__heading" hidden={!!proposalDetail}>
        <header className="review-page__header">
          <h1 tabIndex={-1} data-workspace-entry-heading>
            {partialImportShown
              ? "Verarbeitete Gesichter prüfen"
              : profileCorrection
                ? correctionHeading
                : suggestionPersonId !== undefined
                  ? suggestionHeading
                  : "Personen"}
          </h1>
        </header>
        {!sharedReviewActive && !proposalDetail && (
          <div
            ref={hasCompactDetail ? compactNavigationRef : undefined}
            className={
              hasCompactDetail ? "cluster-compact-navigation" : "cluster-workspace-navigation"
            }
          >
            {partialImportShown ? (
              <button
                type="button"
                className="secondary-button cluster-compact-back"
                onClick={() => onNavigateReview?.({ reviewView: "open" })}
              >
                <span aria-hidden="true">←</span> Zu offenen Gruppen
              </button>
            ) : (
              (hasCompactDetail ||
                (showDetail &&
                  !compact &&
                  !profileCorrection &&
                  workspaceView !== "suggestions" &&
                  selectedTarget)) && (
                <button
                  type="button"
                  className="secondary-button cluster-compact-back"
                  ref={compactBackRef}
                  onClick={() => {
                    if (hasCompactDetail) compactFocus.current = "list";
                    selectWorkspaceView(workspaceView, true);
                    if (!hasCompactDetail)
                      requestAnimationFrame(() =>
                        sidebarRef.current
                          ?.querySelector<HTMLInputElement>('input[type="search"]')
                          ?.focus({ preventScroll: true }),
                      );
                  }}
                >
                  <span aria-hidden="true">←</span>{" "}
                  {hasCompactDetail ? "Zur Gruppenliste" : "Gruppenübersicht"}
                </button>
              )
            )}
            <FaceActionHistory
              active={active}
              busy={isMutating}
              compact={compact}
              revision={assignmentRevision}
              scope={workspaceView}
              recentActionId={workflowFeedback?.undoActionId}
              recentActionDescription={workflowFeedbackId}
              onRecentUndo={handleRecentUndo}
              onBusy={setIsMutating}
              onChanged={async () => {
                // Undo and redo invalidate what earlier accepts hid, and any hint where to continue.
                batch.forgetSettled();
                workflowFallback.clear();
                setSelectedFaceIds([]);
                setWorkflowFeedback(null);
                setAssignmentRevision((value) => value + 1);
                ensurePersonsLoaded(true);
                // The replay already happened; an echo seen in the last moments is covered by this reload.
                const consumers = profileCorrection ? ["list"] : ["list", "suggestions"];
                const since = Date.now() - 3_000;
                echo.settle({ reason: "undo_face_action", startedAt: since }, consumers);
                await refreshAfterWrite(
                  { reason: "redo_face_action", startedAt: since },
                  () =>
                    Promise.all([
                      refreshAllData(),
                      profileCorrection ? undefined : loadSuggestions(),
                    ]),
                  consumers,
                );
                // Groups that came back must not keep the error from while they were used up (404);
                // the open group stays selected, others reload when they come into view.
                setClusterErrors((current) => (Object.keys(current).length ? {} : current));
              }}
            />
          </div>
        )}
      </div>

      {active &&
        !partialImportShown &&
        !profileCorrection &&
        suggestionPersonId === undefined &&
        !proposalDetail && (
          <ReviewNavigation
            current={sharedReviewActive ? "shared" : workspaceView}
            counts={{
              // Same unit as the directory, even in batch mode. Archive proposals
              // and people with batches have their own totals in the content.
              suggestions: loadingSuggestionCount ? null : personSuggestionList.total,
              open: listReady ? allOpenClusters.length : null,
              archive: listReady ? archivedFaces(reviewGroups) : null,
            }}
            sharedLibraryConfigured={sharedLibrary.configured}
            onSelect={selectReviewArea}
          />
        )}

      {sharedReviewActive && (
        <SharedLibraryReview
          controller={sharedLibrary}
          key={navigationTarget?.sharedFolderId}
          folderId={navigationTarget?.sharedFolderId}
        />
      )}
      {!statusInQueue && !partialImportShown && reviewStatusLine}
      {!sharedReviewActive &&
        !partialImportShown &&
        workspaceView !== "suggestions" &&
        listError && (
          <div className="review-load-error" role="alert">
            <p>
              {listError}
              {listReady && " Die zuletzt geladenen Gruppen bleiben sichtbar."}
            </p>
            <button
              type="button"
              className="secondary-button"
              disabled={isListLoading}
              onClick={() => void loadSidebarData(false, true)}
            >
              Gesichtsgruppen erneut laden
            </button>
          </div>
        )}

      <div ref={suggestionPane} hidden={!suggestionPaneShown}>
        {!proposalDetail && suggestionPersonId !== undefined && referenceHint && (
          <p className="review-workflow-feedback__hint" role="status">
            {referenceHint}
          </p>
        )}
        {personPaneShown && (
          <div className="review-suggestion-tools">
            <button
              type="button"
              className="secondary-button"
              onClick={() => setSuggestionModeChoice("groups")}
            >
              Zur Vorschlagsliste
            </button>
            {savedReviewFilters}
          </div>
        )}
        {/* Once opened it stays mounted, so switching tabs or to „Einzelne Gruppen“ keeps seen groups, expanded
            faces and the keyboard position (#321). Hidden, it renders no face images (#317) and loads nothing. */}
        {personPaneMounted && (
          <PersonBatchReview
            shown={personPaneShown}
            wideEvidence={wideEvidence}
            batch={batch}
            busy={isMutating}
            personScoped={suggestionPersonId !== undefined}
            onOpenFace={(faceId, token, opener) => void openSuggestionPhoto(faceId, token, opener)}
            onOpenUnnamed={() => selectWorkspaceView("open")}
          />
        )}
        <div hidden={suggestionMode === "person" && !proposalDetail}>
          <ReviewInbox
            key={suggestionPersonId ?? "all"}
            personId={suggestionPersonId}
            personLabel={suggestionPersonName ? labelOf(suggestionPersonName) : undefined}
            listTools={
              showSuggestionModes || savedReviewFilters ? (
                <>
                  {savedReviewFilters}
                  {showSuggestionModes && (
                    <button
                      type="button"
                      className="secondary-button review-queue__batch-entry"
                      onClick={() => setSuggestionModeChoice("person")}
                    >
                      Sammelprüfung nach Person
                    </button>
                  )}
                </>
              ) : undefined
            }
            openProposal={proposalDetail}
            onNavigateProposal={(proposal) =>
              onNavigateReview?.({
                reviewView: "suggestions",
                personId: suggestionPersonId,
                proposal,
              })
            }
            personSuggestions={visiblePersonSuggestions}
            personSuggestionTotal={personSuggestionList.total}
            morePersonSuggestions={personSuggestionList.nextCursor !== null}
            loadingMorePersonSuggestions={suggestionsLoadingMore}
            loadMoreError={suggestionsMoreError}
            onLoadMorePersonSuggestions={requestMoreSuggestions}
            onNeedAllPersonSuggestions={setInboxNeedsAllSuggestions}
            openPersonSuggestion={openPersonSuggestion}
            shown={suggestionPaneShown && (suggestionMode !== "person" || Boolean(proposalDetail))}
            personScoped={suggestionPersonId !== undefined}
            reviewSuggestions={reviewSuggestions}
            busy={isMutating}
            personSuggestionsBlocked={personSuggestionsBlocked}
            loading={suggestionsLoading}
            pending={suggestionsPending}
            canOpenNewFaces={
              !sharedReviewActive && suggestionPersonId === undefined && openClusters.length > 0
            }
            error={suggestionsError}
            onRetry={loadSuggestions}
            onOpenCluster={(clusterId) => {
              rememberCompactList();
              setWorkspaceView("open");
              selectCluster(clusterId, { scrollToCluster: true, source: "explicit" });
            }}
            onOpenFace={(faceId, token, opener) => void openSuggestionPhoto(faceId, token, opener)}
            onAcceptSelectedPeople={handleAcceptSelectedPeople}
            reassignment={
              suggestionLibrary.current
                ? {
                    people: persons,
                    peopleStatus,
                    onRetry: () => ensurePersonsLoaded(true),
                    assign: assignProposalElsewhere,
                  }
                : undefined
            }
            onDismissPerson={handleDismissSuggestion}
            onAcceptReview={handleAcceptReviewSuggestions}
            onDismissReview={handleDismissReviewSuggestion}
            onOpenNewFaces={() => selectWorkspaceView("open")}
          />
        </div>
      </div>
      {!partialImportShown && !compactDetail && !importScopeInQueue && importScope}
      {!importScopeInQueue &&
        (!compactDetail || importGroupsPending || openClusters.length === 0) &&
        importScopeStatus}
      {!partialImportShown && compactDetail && importJobId && (
        <p
          className="review-import-context"
          title={selectedImport ? importReviewLabel(selectedImport) : undefined}
        >
          {selectedImport ? `Import: ${importReviewLabel(selectedImport)}` : "Aus diesem Import"}
        </p>
      )}
      {importJobId && !sharedReviewActive && workspaceView === "open" && partialImportShown && (
        <div onFocus={() => setWorkingImport(importJobId)}>
          <PartialImportReview
            key={importJobId}
            jobId={importJobId}
            importLabel={selectedImport ? importReviewLabel(selectedImport) : undefined}
            complete={importReview?.review_ready === true}
            running={selectedImport?.status === "running"}
            onComplete={() => setWorkingImport(undefined)}
            onSaved={(action) => {
              setWorkflowFeedback({
                kind: "success",
                message: `${describeFaceAction(action)}.`,
                undoActionId: action.id,
                undoLabel: "Zuordnung rückgängig",
              });
            }}
          />
          {reviewStatusLine}
        </div>
      )}
      {importJobId &&
        !sharedReviewActive &&
        workspaceView === "open" &&
        !partialImportShown &&
        !importReview?.review_ready &&
        (importReviewError ? (
          <div className="review-load-error" role="alert">
            <p>{importReviewError}</p>
            <button type="button" className="secondary-button" onClick={refreshImportReview}>
              Erneut laden
            </button>
          </div>
        ) : (
          <p className="review-load-status" role="status">
            {importReview
              ? "Gesichter werden verarbeitet."
              : "Gesichter aus dem Import werden geladen …"}
          </p>
        ))}
      {workspaceView !== "suggestions" &&
        !sharedReviewActive &&
        !partialImportShown &&
        (!importJobId || importReview?.review_ready) && (
          <div
            className="cluster-workspace"
            data-overview={!showDetail || undefined}
            data-group-selection-unavailable={!canSelectGroupsFromList || undefined}
          >
            <aside
              className="cluster-workspace__sidebar"
              ref={sidebarRef}
              hidden={compactDetail || profileCorrection}
              tabIndex={-1}
              aria-label="Gesichtsgruppen und Suche"
            >
              {importScopeInQueue && importScopeStatus}
              <ClusterList
                mode={workspaceView}
                clusters={workspaceView === "open" ? listedOpenClusters : clusters}
                openSort={openSort}
                onOpenSort={(sort) => {
                  keepSelectedGroupInView();
                  setOpenSort(sort);
                }}
                openSize={openSize}
                onOpenSize={(size) => {
                  keepSelectedGroupInView();
                  setOpenSize(size);
                }}
                openTotal={openClusters.length}
                suggestedNames={suggestedNames}
                groupSelection={profileCorrection ? undefined : groupSelection}
                groupSelectionFaces={selectedGroupFaceCount}
                onToggleGroup={profileCorrection ? undefined : toggleGroupSelection}
                onSelectGroups={canSelectGroupsFromList ? selectGroups : undefined}
                groupSelecting={groupSelectionMode}
                onToggleGroupMode={
                  canSelectGroupsFromList
                    ? () => {
                        if (groupSelectionMode) clearGroupSelection();
                        else setWideOverview(true);
                        setGroupSelectionMode(!groupSelectionMode);
                      }
                    : undefined
                }
                selectionPanel={showDetail ? undefined : groupSelectionPanel}
                newFaceCounts={reviewClusterCounts}
                reviewGroups={reviewGroups}
                selected={showDetail ? selectedClusterId : null}
                selectedReviewGroupKey={selectedReviewGroupKey}
                highlightedClusterId={highlightedClusterId}
                onSelect={(clusterId) => {
                  rememberCompactList();
                  selectCluster(clusterId, { scrollToCluster: true });
                }}
                onSelectReviewGroup={(groupKey) => {
                  rememberCompactList();
                  scrollMainContentToTop();
                  selectReviewGroup(groupKey as FaceReviewGroupKey);
                }}
                archiveSections={archiveSectionSummaries}
                activeArchiveSectionKey={activeArchiveSectionKey}
                onSelectArchiveSection={selectArchiveSection}
                searchTerm={clusterSearch}
                onSearch={setClusterSearch}
                searchAction={savedReviewFilters}
                importFilter={importScopeInQueue ? importScope : undefined}
                importFiltered={Boolean(importJobId)}
                isLoading={isListLoading}
                ready={listReady}
                archiveLoading={loadingArchive !== null}
                archiveReady={reviewGroupDetails?.group_key === selectedReviewGroupKey}
                archiveError={selectedArchiveError}
                onRetryArchive={
                  showDetail ? undefined : () => void loadTargetDetails(selectedTarget, true)
                }
              />
              {statusInQueue && reviewStatusLine}
            </aside>

            {showDetail && (
              <div className="cluster-workspace__main">
                {compactRoutePending || correctionLoading || (isListLoading && !listReady) ? (
                  <div role="status" style={{ opacity: 0.7, paddingTop: 24, textAlign: "center" }}>
                    Ansicht wird geladen…
                  </div>
                ) : evidenceFirst && openSearch && listedOpenClusters.length === 0 ? (
                  <div role="status" className="cluster-nav-empty-state">
                    <p>Keine Gesichtsgruppe passt zur Suche „{clusterSearch.trim()}“.</p>
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => setClusterSearch("")}
                    >
                      Suche zurücksetzen
                    </button>
                  </div>
                ) : evidenceFirst && listedOpenClusters.length === 0 && !listError ? (
                  <div
                    className="cluster-nav-empty-state"
                    role="status"
                    tabIndex={-1}
                    data-review-empty
                  >
                    <p>
                      {openSize !== "all"
                        ? "Keine offenen Gruppen in dieser Größe."
                        : importJobId
                          ? "Keine offenen Gruppen aus diesem Import."
                          : "Keine offenen Gruppen mehr."}
                    </p>
                    {openSize !== "all" && (
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() => setOpenSize("all")}
                      >
                        Alle Größen anzeigen
                      </button>
                    )}
                  </div>
                ) : selectedTarget &&
                  (!importJobId || currentScope) &&
                  (!profileCorrection || (correctionName && currentScope)) ? (
                  <div className="cluster-detail-layout">
                    <header
                      ref={headerRef}
                      data-compact-selection={
                        (hasCompactDetail && selectingFaces && !assignmentEditorOpen) || undefined
                      }
                      data-queue-detail={evidenceFirst || undefined}
                      className={
                        selectedTarget.type === "cluster" &&
                        highlightedClusterId === selectedTarget.clusterId
                          ? "cluster-detail-topbar cluster-detail-topbar--highlighted"
                          : "cluster-detail-topbar"
                      }
                    >
                      <div className="cluster-detail-topbar__summary">
                        {selectingFaces ? (
                          <span className="cluster-detail-selection" role="status">
                            {formatCount(checkedFaceIds.length)} ausgewählt
                          </span>
                        ) : (
                          <div className="cluster-detail-topbar__identity">
                            <div className="cluster-detail-topbar__headline">
                              <div className="cluster-detail-topbar__entity">
                                <strong
                                  aria-label={
                                    workspaceView === "open" &&
                                    selectedSummary &&
                                    !selectedSummary.cluster_label?.trim()
                                      ? selectedClusterLabel
                                      : undefined
                                  }
                                  title={
                                    selectedSummary?.person_name?.trim()
                                      ? labelOf(selectedSummary.person_name.trim()) !==
                                        selectedSummary.person_name.trim()
                                        ? selectedSummary.person_name.trim()
                                        : undefined
                                      : selectedClusterId !== null &&
                                          !selectedSummary?.cluster_label?.trim()
                                        ? groupNumberLabel(selectedClusterId)
                                        : undefined
                                  }
                                >
                                  {selectedSummary?.person_name?.trim()
                                    ? labelOf(selectedSummary.person_name.trim())
                                    : workspaceView === "open" &&
                                        selectedSummary &&
                                        !selectedSummary.cluster_label?.trim()
                                      ? countWithLabel(
                                          actionSection?.faceCount ?? selectedSummary.face_count,
                                          "Gesicht",
                                          "Gesichter",
                                        )
                                      : selectedReviewGroupKey === "not_face"
                                        ? "Fehlerkennungen"
                                        : selectedClusterLabel}
                                </strong>
                                {workspaceView === "open" &&
                                  selectedSummary?.cluster_label?.trim() && (
                                    <span className="cluster-detail-topbar__group-count">
                                      {" · "}
                                      {countWithLabel(
                                        actionSection?.faceCount ?? selectedSummary.face_count,
                                        "Gesicht",
                                        "Gesichter",
                                      )}
                                    </span>
                                  )}
                              </div>
                              {selectedSummary?.person_name?.trim() && (
                                <div className="cluster-detail-topbar__entity cluster-detail-topbar__entity--secondary">
                                  <span>{selectedClusterLabel}</span>
                                </div>
                              )}
                            </div>
                          </div>
                        )}

                        {queueIndex >= 0 && !selectingFaces && (
                          <div
                            className="cluster-queue-step"
                            role="group"
                            aria-label="Gruppen wechseln"
                          >
                            <button
                              className="cluster-queue-step__button"
                              type="button"
                              aria-label="Vorherige Gruppe"
                              aria-keyshortcuts="K"
                              title="Vorherige Gruppe (K)"
                              aria-disabled={previousGroup === undefined || isMutating}
                              onClick={() => {
                                if (previousGroup !== undefined && !isMutating)
                                  selectCluster(previousGroup, { scrollToCluster: true });
                              }}
                            >
                              <svg viewBox="0 0 24 24" aria-hidden="true">
                                <path d="m15 6-6 6 6 6" />
                              </svg>
                            </button>
                            <span
                              className="cluster-queue-step__position"
                              role="status"
                              aria-label={`Gruppe ${formatCount(queueIndex + 1)} von ${formatCount(scopedClusterIds.length)}`}
                            >
                              {formatCount(queueIndex + 1)} / {formatCount(scopedClusterIds.length)}
                            </span>
                            <button
                              className="cluster-queue-step__button"
                              type="button"
                              aria-label="Nächste Gruppe"
                              aria-keyshortcuts="J"
                              title="Nächste Gruppe ohne Änderung (J)"
                              aria-disabled={nextGroup === undefined || isMutating}
                              onClick={() => {
                                if (nextGroup !== undefined && !isMutating)
                                  selectCluster(nextGroup, { scrollToCluster: true });
                              }}
                            >
                              <svg viewBox="0 0 24 24" aria-hidden="true">
                                <path d="m9 6 6 6-6 6" />
                              </svg>
                            </button>
                          </div>
                        )}
                        <div className="cluster-detail-toolbar">
                          {workspaceView === "archive" &&
                            hasFaceSelection &&
                            secondaryActions
                              .filter(({ action }) => action === "restore_to_manual_review")
                              .map((item) => renderSecondaryAction(item, true))}
                          {showQuickSuggestion && matchingSuggestion && (
                            <button
                              className="primary-button cluster-compact-assign cluster-quick-suggestion"
                              type="button"
                              data-review-primary
                              disabled={isMutating}
                              title={`Ganze Gruppe „${labelOf(matchingSuggestion.person_name)}“ zuweisen`}
                              onClick={acceptMatchingSuggestion}
                            >
                              <span>Das ist {labelOf(matchingSuggestion.person_name)}</span>
                            </button>
                          )}
                          {assignFaceIds.length > 0 && (
                            <button
                              className={
                                workspaceView === "archive" || showQuickSuggestion
                                  ? "cluster-action-button"
                                  : "primary-button cluster-compact-assign"
                              }
                              type="button"
                              data-review-primary={!showQuickSuggestion || undefined}
                              aria-haspopup="dialog"
                              aria-label={
                                showQuickSuggestion ? "Andere Person zuweisen" : undefined
                              }
                              disabled={isMutating}
                              onClick={openAssignmentEditor}
                            >
                              {showQuickSuggestion ? "Andere Person…" : "Person zuweisen"}
                            </button>
                          )}

                          {workspaceView === "open" &&
                            (hasFaceSelection || canSortOutEntireGroup) && (
                              <ActionPopover key={actionSection?.key} label="Aussortieren…">
                                <p className="cluster-secondary-actions__scope">
                                  {hasFaceSelection ? "Auswahl" : "Ganze Gruppe"} ·{" "}
                                  {countWithLabel(
                                    hasFaceSelection
                                      ? checkedFaceIds.length
                                      : entireGroupFaces.length,
                                    "Gesicht",
                                    "Gesichter",
                                  )}
                                </p>
                                {SORT_OUT_REASONS.map((action) => (
                                  <button
                                    key={action}
                                    type="button"
                                    className="cluster-action-button"
                                    disabled={isMutating}
                                    onClick={() =>
                                      hasFaceSelection
                                        ? runQuickAction(action)
                                        : confirmSortOut(action, entireGroupFaces, 1)
                                    }
                                  >
                                    {SORT_OUT_LABELS[action]}
                                  </button>
                                ))}
                              </ActionPopover>
                            )}
                          <button
                            type="button"
                            className="cluster-action-button cluster-select-control"
                            data-face-selection-toggle
                            disabled={isMutating}
                            aria-pressed={selectingFaces}
                            aria-label={!selectingFaces ? "Gesichter auswählen" : undefined}
                            title={!selectingFaces ? "Gesichter auswählen" : undefined}
                            onClick={() => {
                              if (selectingFaces) setSelectedFaceIds([]);
                              setFaceSelectionMode(!selectingFaces);
                            }}
                          >
                            <svg viewBox="0 0 24 24" aria-hidden="true">
                              <rect x="4" y="4" width="16" height="16" rx="3" />
                              <path d="m8 12 3 3 5-6" />
                            </svg>
                            <span>{selectingFaces ? "Auswahl beenden" : "Auswählen"}</span>
                          </button>
                          {!profileCorrection && selectedSummary?.person_name?.trim() && (
                            <button
                              className="cluster-action-button"
                              type="button"
                              disabled={isMutating || managementLoading}
                              onClick={() =>
                                void openPersonManagement(selectedSummary.person_name!.trim())
                              }
                            >
                              {managementLoading
                                ? "Personenprofil wird geladen …"
                                : "Person bearbeiten"}
                            </button>
                          )}
                          {secondaryActions.length > 0 &&
                            (selectedTarget.type === "cluster" || hasFaceSelection) && (
                              <ActionPopover
                                label={
                                  workspaceView === "open"
                                    ? "Weitere Gruppenaktionen"
                                    : "Weitere Aktionen"
                                }
                                triggerText={workspaceView === "open" ? "…" : undefined}
                                key={selectedClusterId ?? selectedReviewGroupKey ?? "default"}
                              >
                                {!selectingFaces && wholeGroupSelection}
                                {selectedTarget.type === "cluster" && (
                                  <button
                                    className="cluster-action-button"
                                    type="button"
                                    disabled={isMutating}
                                    onClick={() => setDetailModal({ type: "rename_cluster" })}
                                  >
                                    Gesichtsgruppe umbenennen
                                  </button>
                                )}
                                {secondaryActions
                                  .filter(
                                    ({ action }) =>
                                      action !== "restore_to_manual_review" &&
                                      (workspaceView !== "open" ||
                                        (action !== "mark_unknown_person" &&
                                          action !== "mark_not_face")),
                                  )
                                  .map((item) => renderSecondaryAction(item))}
                                {selectedTarget.type === "cluster" &&
                                  checkedFaceIds.length > removableFaceIds.length && (
                                    <p className="cluster-secondary-actions__scope">
                                      „Aus Gesichtsgruppe lösen“ betrifft nur die markierten
                                      Gesichter der geöffneten Gruppe.
                                    </p>
                                  )}
                              </ActionPopover>
                            )}
                          {selectingFaces && !hasFaceSelection && (
                            <div className="cluster-detail-toolbar__selection">
                              {wholeGroupSelection}
                              {selectingFaces &&
                                !hasFaceSelection &&
                                actionSectionNewFaceIds.length > 0 &&
                                actionSectionNewFaceIds.length < actionSectionFaceIds.length && (
                                  <button
                                    className="cluster-action-button"
                                    type="button"
                                    disabled={isMutating}
                                    onClick={() => {
                                      setFaceGroupSelection(actionSectionNewFaceIds, true);
                                      focusAssignmentEntry();
                                    }}
                                  >
                                    Nur neue auswählen (
                                    {countWithLabel(
                                      actionSectionNewFaceIds.length,
                                      "Gesicht",
                                      "Gesichter",
                                    )}
                                    )
                                  </button>
                                )}
                            </div>
                          )}
                        </div>
                      </div>
                    </header>

                    <div
                      ref={detailContentRef}
                      className="cluster-detail-layout__content"
                      data-cluster-scroll-container="true"
                    >
                      {selectedArchiveError && (
                        <div className="review-load-error" role="alert">
                          <p>
                            {selectedArchiveError}
                            {detailSections.length > 0 &&
                              " Die zuletzt geladenen Gesichter bleiben sichtbar."}
                          </p>
                          <button
                            type="button"
                            className="secondary-button"
                            disabled={isDetailsLoading}
                            onClick={() => void loadTargetDetails(selectedTarget, true)}
                          >
                            Archivgesichter erneut laden
                          </button>
                        </div>
                      )}
                      {isDetailsLoading && detailSections.length === 0 && !selectedArchiveError ? (
                        <div role="status" className="review-load-status">
                          Gesichter werden geladen…
                        </div>
                      ) : (
                        <div className="cluster-group-stack">
                          {hiddenBeforeCount > 0 && (
                            <button
                              className="cluster-nav-load-more cluster-nav-load-more--earlier"
                              type="button"
                              onClick={showEarlierSections}
                            >
                              Frühere Gruppen anzeigen
                            </button>
                          )}
                          {visibleSections.map((section) => (
                            <GroupSectionCard
                              key={section.key}
                              sectionKey={section.key}
                              clusterId={section.clusterId}
                              label={section.label}
                              faceCount={section.faceCount}
                              faces={section.faces}
                              loaded={section.loaded}
                              placementPending={section.placementPending}
                              isActive={activeSectionKey === section.key}
                              checkedFaceIds={checkedFacesOfSection(section)}
                              newFaceIds={importJobId ? newFaceIds : undefined}
                              newCount={
                                section.clusterId === null
                                  ? 0
                                  : (reviewClusterCounts?.[section.clusterId] ?? 0)
                              }
                              loadError={
                                section.clusterId === null
                                  ? undefined
                                  : clusterErrors[section.clusterId]
                              }
                              faceLoading={
                                section.clusterId !== null &&
                                loadingClusterIds.has(section.clusterId)
                              }
                              suppressRepeatedHeader={
                                evidenceFirst &&
                                section.key === activeSectionKey &&
                                section.loaded &&
                                !section.placementPending
                              }
                              selecting={selectingFaces}
                              actions={sectionActions}
                            />
                          ))}
                          {hiddenSectionCount > 0 && (
                            <button
                              className="cluster-nav-load-more"
                              type="button"
                              onClick={showLaterSections}
                            >
                              Weitere {Math.min(SECTION_BATCH_SIZE, hiddenSectionCount)} Gruppen
                              anzeigen
                            </button>
                          )}
                          {selectedTarget.type === "group" &&
                            hiddenSectionCount === 0 &&
                            archiveFacesMissing > 0 && (
                              <ArchiveLoadMore
                                loading={archiveMoreLoading}
                                loaded={reviewGroupDetails?.faces.length ?? 0}
                                missing={archiveFacesMissing}
                                onLoad={() => void loadMoreArchiveFaces()}
                              />
                            )}
                        </div>
                      )}
                    </div>
                  </div>
                ) : (
                  !listError && (
                    <div style={{ opacity: 0.5, paddingTop: 40, textAlign: "center" }}>
                      {profileCorrection ? (
                        peopleStatus === "error" ? (
                          <button
                            type="button"
                            className="secondary-button"
                            onClick={() => ensurePersonsLoaded(true)}
                          >
                            Personenliste erneut laden
                          </button>
                        ) : (
                          "Für diese Person sind keine Zuordnungen verfügbar."
                        )
                      ) : (
                        "Kein Eintrag ausgewählt."
                      )}
                    </div>
                  )
                )}
              </div>
            )}
          </div>
        )}

      {!sharedReviewActive &&
        detailModal?.type === "rename_cluster" &&
        selectedTarget?.type === "cluster" && (
          <div
            className="modal-backdrop"
            onMouseDown={() => {
              if (!isMutating) setDetailModal(null);
            }}
          >
            <section
              className="cluster-action-modal cluster-action-modal--narrow"
              ref={detailModalRef}
              role="dialog"
              aria-modal="true"
              aria-labelledby="cluster-rename-title"
              onMouseDown={(event) => event.stopPropagation()}
            >
              <header className="cluster-action-modal__header">
                <div>
                  <span className="cluster-control-card__eyebrow">Gesichtsgruppe verwalten</span>
                  <h2 id="cluster-rename-title">Gesichtsgruppe umbenennen</h2>
                  <p>
                    Gib der Gruppe bei Bedarf einen kurzen Namen, zum Beispiel „Kindheit“ oder
                    „Profil“.
                  </p>
                </div>
                <button
                  className="modal-close-button"
                  onClick={() => setDetailModal(null)}
                  disabled={isMutating}
                  aria-label="Schließen"
                  type="button"
                >
                  ×
                </button>
              </header>
              <div className="cluster-assignment-form">
                <input
                  type="text"
                  value={clusterLabelInput}
                  onChange={(event) => setClusterLabelInput(event.target.value)}
                  className="cluster-assignment-form__input"
                  autoFocus
                  data-initial-focus
                  onKeyDown={(event) => {
                    if (
                      event.key === "Enter" &&
                      !event.nativeEvent.isComposing &&
                      !isMutating &&
                      clusterLabelInput.trim()
                    ) {
                      event.preventDefault();
                      void handleRenameCluster().then((success) => {
                        if (success) setDetailModal(null);
                      });
                    }
                  }}
                  placeholder={`Gruppe ${selectedTarget.clusterId}`}
                  disabled={isMutating}
                />
              </div>
              {modalError && (
                <p className="settings-feedback settings-feedback--error" role="alert">
                  {modalError}
                </p>
              )}
              <footer className="cluster-action-modal__footer">
                <button
                  className="secondary-button"
                  onClick={() => setDetailModal(null)}
                  disabled={isMutating}
                  type="button"
                >
                  Abbrechen
                </button>
                <button
                  className="primary-button"
                  disabled={isMutating || !clusterLabelInput.trim()}
                  onClick={() =>
                    void handleRenameCluster().then((success) => {
                      if (success) setDetailModal(null);
                    })
                  }
                  type="button"
                >
                  Speichern
                </button>
              </footer>
            </section>
          </div>
        )}

      {!sharedReviewActive && managedPerson && (
        <PersonManagement
          person={managedPerson}
          onClose={() => setManagedPerson(undefined)}
          onChanged={() => {
            setManagedPerson(undefined);
            setSelectedFaceIds([]);
            setAssignmentRevision((value) => value + 1);
            ensurePersonsLoaded(true);
            void refreshAllData();
          }}
        />
      )}

      {active && <LibraryBusyNotice />}

      {active &&
        groupAssignmentOpen &&
        selectedGroupIds.length > 0 &&
        createPortal(
          <div
            className="modal-backdrop"
            onMouseDown={(event) => {
              if (event.target === event.currentTarget && !isMutating)
                setGroupAssignmentOpen(false);
            }}
          >
            <DialogFrame
              title="Person zuweisen"
              className="review-person-picker"
              busy={isMutating}
              onClose={() => setGroupAssignmentOpen(false)}
            >
              <PersonAssignment
                key={`groups-${assignmentRevision}`}
                people={persons}
                peopleStatus={peopleStatus}
                busy={isMutating}
                faceCount={selectedGroupFaceCount}
                wholeGroup={false}
                explicitScope
                inputLabel="Person für die ausgewählten Gruppen suchen oder neuen Namen eingeben"
                onRetry={() => ensurePersonsLoaded(true)}
                onCancel={() => setGroupAssignmentOpen(false)}
                onAssign={(name, id) => void assignSelectedGroups(name, id)}
              />
              {workflowFeedback?.kind === "error" && (
                <p className="review-workflow-feedback" role="alert">
                  {workflowFeedback.message}
                </p>
              )}
            </DialogFrame>
          </div>,
          document.body,
        )}

      {active &&
        assignmentEditorOpen &&
        personAssignmentForm &&
        createPortal(
          <div
            className="modal-backdrop"
            onMouseDown={(event) => {
              if (event.target === event.currentTarget && !isMutating)
                setAssignmentEditorOpen(false);
            }}
          >
            <DialogFrame
              title="Person zuweisen"
              className="review-person-picker"
              busy={isMutating}
              onClose={() => setAssignmentEditorOpen(false)}
            >
              {personAssignmentForm}
              {workflowFeedback?.kind === "error" && (
                <p className="review-workflow-feedback" role="alert">
                  {workflowFeedback.message}
                </p>
              )}
            </DialogFrame>
          </div>,
          document.body,
        )}
      {wholeGroupConfirm && (
        <ConfirmActionDialog
          title="Ganze Gruppe zuordnen?"
          confirmLabel={`Alle ${formatCount(wholeGroupConfirm.count)} Gesichter zuordnen`}
          onClose={() => setWholeGroupConfirm(undefined)}
          onConfirm={() => {
            const confirmed = wholeGroupConfirm;
            setWholeGroupConfirm(undefined);
            confirmed.run();
          }}
        >
          <p>
            Ohne Markierung gilt „{wholeGroupConfirm.personName}“ für alle{" "}
            {formatCount(wholeGroupConfirm.count)} Gesichter dieser Gruppe. Große Gruppen enthalten
            oft auch andere Personen: Markiere nur die passenden Gesichter oder ordne die ganze
            Gruppe zu. Du kannst die Zuordnung danach rückgängig machen.
          </p>
        </ConfirmActionDialog>
      )}

      {sortOutConfirmation &&
        active &&
        !sortOutConfirmation.librarySignal.aborted &&
        sortOutConfirmation.navigationToken === navigationTarget?.token &&
        sortOutConfirmation.view === workspaceView &&
        sortOutConfirmation.clusterId === selectedClusterId && (
          <ConfirmActionDialog
            title={
              sortOutConfirmation.groups === 1
                ? "Ganze Gruppe aussortieren?"
                : "Gewählte Gruppen aussortieren?"
            }
            confirmLabel={SORT_OUT_LABELS[sortOutConfirmation.action]}
            onClose={() => setSortOutConfirmation(undefined)}
            onConfirm={async () => {
              const { action, faces, librarySignal } = sortOutConfirmation;
              if (!librarySignal.aborted)
                await handleBatchAction(
                  action,
                  faces.map((face) => face.id),
                  {
                    snapshot: faces,
                    onApplied: sortOutConfirmation.clearsGroupSelection
                      ? clearGroupSelection
                      : undefined,
                  },
                );
            }}
          >
            <p>
              {countWithLabel(sortOutConfirmation.faces.length, "Gesicht", "Gesichter")} aus{" "}
              {countWithLabel(sortOutConfirmation.groups, "Gruppe", "Gruppen")} werden{" "}
              {sortOutConfirmation.action === "mark_unknown_person"
                ? "als unbekannte Personen"
                : "als Fehlerkennungen"}{" "}
              aussortiert. Die Originalfotos bleiben unverändert.
            </p>
          </ConfirmActionDialog>
        )}

      {active && !sharedReviewActive && faceGallery && (
        <FaceGroupGallery
          faces={faceGallery.faces}
          initialFaceId={faceGallery.initialFaceId}
          initialImage={faceGallery.initialImage}
          contextLabel={faceGallery.contextLabel}
          groupLabel={faceGallery.groupLabel}
          onArchiveFace={groupDetailArchivable ? archiveIndividualFace : undefined}
          onAssignFace={
            groupDetailArchivable
              ? (face) => setGalleryAssignment({ gallery: faceGallery, face })
              : undefined
          }
          assignmentDialogOpen={Boolean(activeGalleryAssignment)}
          assignmentBusy={isMutating}
          assignmentNotice={activeGalleryAssignments?.notice}
          assignmentNoticeFaceId={activeGalleryAssignments?.lastFaceId}
          assignedFaceIds={activeGalleryAssignments?.ids}
          archiveBusy={isMutating || Boolean(galleryArchiveError)}
          archiveError={galleryArchiveError}
          onClose={() => {
            setFaceGallery(null);
            if (faceGallery.opener) {
              const opener = faceGallery.opener;
              window.requestAnimationFrame(() => {
                if (opener.isConnected && opener.getClientRects().length)
                  opener.focus({ preventScroll: true });
                else focusAssignmentEntry();
              });
            }
          }}
          onNavigateToCluster={(clusterId, personName, groupKey, assignmentFaceId) => {
            setFaceGallery(null);
            if (assignmentFaceId !== undefined && onNavigateReview)
              onNavigateReview({ reviewView: "assignments", assignmentFaceId });
            else if (groupKey && onNavigateReview)
              onNavigateReview({ groupKey, archiveClusterId: clusterId });
            else if (onNavigateReview) onNavigateReview({ clusterId, personName });
            else selectCluster(clusterId, { scrollToCluster: true, source: "explicit" });
          }}
        />
      )}
      {active && activeGalleryAssignment && (
        <PersonAssignmentDialog
          overGallery
          people={persons}
          peopleStatus={peopleStatus}
          busy={isMutating}
          faceCount={1}
          wholeGroup={false}
          scopeLabel="Markiertes Gesicht im Original"
          error={activeGalleryAssignment.error}
          onClose={() => setGalleryAssignment(undefined)}
          onRetry={() => ensurePersonsLoaded(true)}
          onAssign={assignFaceFromOriginal}
        />
      )}
    </div>
  );
};

export default ClusterPage;
