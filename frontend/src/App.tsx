import { workspaceModules } from "./components/layout/workspaceModules";
import WorkspaceLoading from "./components/shared/WorkspaceLoading";
import LoadingStatus from "./components/shared/LoadingStatus";
import React, { Suspense, lazy, memo, useCallback, useEffect, useRef, useState } from "react";
import Layout from "./components/layout/Layout";
import type { TopbarAction } from "./components/layout/Topbar";
import type {
  HelpAdvance,
  HelpDestination,
  HelpMapAction,
  HelpTopic,
} from "./components/shared/helpTopics";
import AlbumsPage from "./components/albums/AlbumsPage";
import PeopleWorkspace from "./components/people/PeoplePage";
import ImportSourcesWorkspace from "./components/import/ImportSourcesWorkspace";
import PersonWorkspaceNavigation from "./components/clusters/PersonWorkspaceNavigation";
import ReviewNavigation, { ReviewLoading } from "./components/clusters/ReviewNavigation";
import type { PersonSort } from "./components/clusters/ReviewPersonSort";
import {
  VisualSearchNavigationContext,
  type VisualSearchOpenOptions,
} from "./components/visual-search/VisualSearchNavigation";
import type { FaceReviewGroupKey } from "./utils/api";
import { useSharedLibrary } from "./hooks/useSharedLibrary";
import { useDesktopCommands } from "./hooks/useDesktopCommands";
import { useAppNavigation } from "./hooks/useAppNavigation";
import {
  INTRODUCTION_STEP_COUNT,
  useUiPreferences,
  type IntroductionStep,
} from "./hooks/useUiPreferences";
import { usePhotoWorkInteraction } from "./hooks/usePhotoWorkInteraction";
import { useTheme } from "./theme/ThemeContext";
import { WorkspaceNavigationContext } from "./hooks/useWorkspaceNavigation";
import { startPersonStore } from "./utils/personNames";
import ErrorBoundary from "./components/shared/ErrorBoundary";
import { hasGeoPhotoSelection, type GeoPhotoSelection } from "./utils/geoPhotoSelection";
import { useReviewShortcuts } from "./utils/reviewShortcuts";
import WhatsNewModal from "./components/shared/WhatsNewModal";
import UpdateAvailableModal from "./components/shared/UpdateAvailableModal";
import InitialModelSetup from "./components/setup/InitialModelSetup";
import {
  acknowledgeCurrentReleaseNotes,
  checkForUpdates,
  fetchFullChangelog,
  fetchUnseenReleaseNotes,
  type AvailableUpdate,
  type ReleaseNotes,
} from "./utils/api";
import {
  parseNavigationHash,
  workspaceHistoryMarker,
  type AppPage,
  type AssignmentMode,
  type NavigationEntry,
  type ReviewView,
  type ReviewProposal,
  type SettingsSection,
} from "./utils/navigation";

export type { AppPage } from "./utils/navigation";

export interface ClusterNavigationTarget {
  autoReview?: boolean;
  importJobId?: string;
  clusterId?: number;
  groupKey?: FaceReviewGroupKey;
  archiveClusterId?: number;
  reviewView?: ReviewView;
  sharedFolderId?: string;
  personId?: number;
  assignmentFaceId?: number;
  assignmentMode?: AssignmentMode;
  assignmentCaseId?: string;
  proposal?: ReviewProposal;
  /** Person of the clicked face, if known — lets the review page open the
   *  matching work area without waiting for its cluster list to load. */
  personName?: string | null;
  token: number;
}

const PeoplePage = memo(PeopleWorkspace);
const ClusterPage = memo(lazy(workspaceModules.review));
const PersonDirectory = lazy(workspaceModules.directory);
const ImageRenamePage = memo(lazy(workspaceModules.renaming));
const SettingsPage = memo(lazy(workspaceModules.settings));
const MapPage = memo(lazy(workspaceModules.map));
const AssignmentReview = lazy(workspaceModules.assignments);
const PersonOutlierReview = lazy(() => import("./components/clusters/PersonOutlierReview"));
const HelpTour = lazy(() => import("./components/shared/HelpTour"));

const PAGE_ORDER: AppPage[] = ["people", "albums", "map", "renaming", "review", "settings"];
const UPDATE_CHECK_INTERVAL_MS = 60 * 60 * 1000;
const pageErrorTitles: Record<AppPage, string> = {
  albums: "Die Alben konnten nicht angezeigt werden",
  people: "Die Bilderansicht konnte nicht angezeigt werden",
  map: "Die Weltkarte konnte nicht angezeigt werden",
  renaming: "Die Dateinamen konnten nicht angezeigt werden",
  review: "„Gesichter prüfen“ konnte nicht angezeigt werden",
  settings: "Die Einstellungen konnten nicht angezeigt werden",
};

const helpTopicForPage: Record<AppPage, HelpTopic> = {
  albums: "albums",
  people: "photos",
  map: "map",
  review: "people",
  renaming: "files",
  settings: "settings",
};

function focusHelpButton() {
  window.requestAnimationFrame(() => document.getElementById("app-help-trigger")?.focus());
}

function readNavigationEntry(): NavigationEntry {
  const entry = parseNavigationHash(window.location.hash, window.history.state);
  const marker = workspaceHistoryMarker(window.history.state);
  return entry.geoSelection && (!marker?.libraryId || entry.geoSelectionEpoch !== marker.generation)
    ? { page: "people" }
    : entry;
}

function reviewTarget(entry: NavigationEntry, token: number): ClusterNavigationTarget | null {
  if (entry.page !== "review") return null;
  const autoReview =
    !entry.groupKey &&
    entry.clusterId === undefined &&
    !entry.reviewView &&
    entry.personId === undefined &&
    !entry.proposal;
  return {
    clusterId: entry.clusterId,
    groupKey: entry.groupKey,
    archiveClusterId: entry.archiveClusterId,
    personName: entry.personName,
    personId: entry.personId,
    assignmentFaceId: entry.assignmentFaceId,
    assignmentMode: entry.assignmentMode,
    assignmentCaseId: entry.assignmentCaseId,
    proposal: entry.proposal,
    reviewView: entry.reviewView,
    sharedFolderId: entry.sharedFolderId,
    importJobId: entry.importJobId,
    autoReview,
    token,
  };
}

function photoSelection(entry: NavigationEntry): GeoPhotoSelection | undefined {
  return entry.importJobId
    ? { ...entry.geoSelection, import_job_id: entry.importJobId }
    : entry.geoSelection;
}

function photoEntry(selection?: GeoPhotoSelection): NavigationEntry {
  if (!selection?.import_job_id) {
    return {
      page: "people",
      geoSelection: hasGeoPhotoSelection(selection) ? selection : undefined,
    };
  }
  const { import_job_id, ...geoSelection } = selection;
  return {
    page: "people",
    importJobId: import_job_id,
    geoSelection: hasGeoPhotoSelection(geoSelection) ? geoSelection : undefined,
  };
}

type Changelog =
  | { status: "idle" | "loading" }
  | { status: "error"; message: string }
  | { status: "loaded"; releases: ReleaseNotes[] };

const PagePane: React.FC<{ active: boolean; page: AppPage; children: React.ReactNode }> = ({
  active,
  page,
  children,
}) => {
  // Update inert during the DOM commit, before child layout effects focus section headings.
  return (
    <div
      {...(active ? {} : { inert: "" })}
      className={`page-pane${active ? " page-pane--active" : ""}`}
      aria-hidden={!active}
      data-workspace-page={page}
    >
      <div className="page-content">{children}</div>
    </div>
  );
};

const App: React.FC = () => {
  // Loads the person names (short display names) once; later changes arrive via `clusters` events.
  useEffect(() => {
    startPersonStore();
  }, []);
  const sharedLibrary = useSharedLibrary();
  const { saveFailed: themeSaveFailed, retrySave: retryThemeSave } = useTheme();
  const [initialEntry] = useState(readNavigationEntry);
  const [page, setPage] = useState<AppPage>(() => initialEntry.page);
  const [geoSelection, setGeoSelection] = useState(() => photoSelection(initialEntry));
  const [folderRoute, setFolderRoute] = useState<{ sourceId?: string } | undefined>(() =>
    initialEntry.manageFolders ? { sourceId: initialEntry.importSourceId } : undefined,
  );
  const folderOrigin = useRef<{ folderEntry: string; photoEntry: string }>();
  const [showAlbumSuggestions, setShowAlbumSuggestions] = useState(
    Boolean(initialEntry.albumSuggestions),
  );
  const [mapAlbumId, setMapAlbumId] = useState(initialEntry.mapAlbumId);
  const [mapPhotoId, setMapPhotoId] = useState(initialEntry.mapPhotoId);
  type PhotoOrigin = { selection?: GeoPhotoSelection; historyId: string; generation?: number };
  const [photoMapOrigin, setPhotoMapOrigin] = useState<PhotoOrigin & { id: number }>();
  const [albumMapOrigin, setAlbumMapOrigin] = useState<PhotoOrigin & { id: string }>();
  const reviewPhotoOrigins = useRef(new Map<string, PhotoOrigin & { photoId?: number }>());
  const albumDraftSequence = useRef(0);
  const [openAlbumDraft, setOpenAlbumDraft] = useState<
    { id: string; sequence: number } | undefined
  >(() =>
    initialEntry.mapAlbumDraft && initialEntry.mapAlbumId
      ? { id: initialEntry.mapAlbumId, sequence: 0 }
      : undefined,
  );
  const [clusterNavigationTarget, setClusterNavigationTarget] =
    useState<ClusterNavigationTarget | null>(() => reviewTarget(initialEntry, 0));
  const [assignmentPersonSort, setAssignmentPersonSort] = useState<PersonSort>("default");
  const [settingsSection, setSettingsSection] = useState<SettingsSection | undefined>(
    () => initialEntry.settingsSection,
  );
  const [unseenReleases, setUnseenReleases] = useState<ReleaseNotes[]>([]);
  const [showReleaseNotes, setShowReleaseNotes] = useState(false);
  const [releaseNotesSaveError, setReleaseNotesSaveError] = useState<string>();
  const [releaseNotesSaving, setReleaseNotesSaving] = useState(false);
  const releaseNotesSaveInFlight = useRef(false);
  const [changelog, setChangelog] = useState<Changelog>({ status: "idle" });
  const changelogInFlight = useRef(false);
  const changelogFromRelease = useRef(false);
  const [showChangelog, setShowChangelog] = useState(false);
  const [availableUpdate, setAvailableUpdate] = useState<AvailableUpdate | null>(null);
  const [showUpdate, setShowUpdate] = useState(false);
  const updateRequest = useRef(0);
  const [initialNotesChecked, setInitialNotesChecked] = useState(false);
  const {
    values: {
      help_introduction_seen: introSeen,
      help_introduction_v2: introProgress,
      photo_work_idle_acceleration: idleAcceleration,
      model_setup_v1_dismissed: modelSetupDismissed,
    },
    loading: preferencesLoading,
    failure: preferenceFailure,
    setPreference,
    retry: retryPreferences,
  } = useUiPreferences();
  usePhotoWorkInteraction(idleAcceleration);
  const libraryNeedsRecovery = preferenceFailure === "library-recovery";
  const [helpView, setHelpView] = useState<"menu" | "introduction" | "shortcuts" | null>(null);
  const [emptyPhotoLibrary, setEmptyPhotoLibrary] = useState(false);
  const [helpMapAction, setHelpMapAction] = useState<HelpMapAction>();
  const [choosingHelpTrip, setChoosingHelpTrip] = useState(false);
  const helpTripContinuation = useRef<(() => void) | null>(null);
  const [importDialogOpen, setImportDialogOpen] = useState(false);
  const [topbarAction, setTopbarAction] = useState<TopbarAction>();
  const helpSequence = useRef(0);
  // The invitation can be closed for this session with "×" without recording a decision.
  const [invitationClosed, setInvitationClosed] = useState(false);
  const introStep = /^step_([1-7])$/.exec(introProgress);
  const introResumable = Boolean(introStep);
  const introIndex = introStep ? Number(introStep[1]) - 1 : 0;
  const setIntroStep = (index: number) => {
    setPreference(
      "help_introduction_v2",
      `step_${Math.max(1, Math.min(INTRODUCTION_STEP_COUNT, index + 1))}` as IntroductionStep,
    );
  };

  const dismissIntroduction = () => {
    if (!introSeen) setPreference("help_introduction_seen", true);
  };
  const showHelp = (view: "menu" | "introduction") => {
    dismissIntroduction();
    setHelpView(view);
  };
  const queuedDialog = showReleaseNotes || showChangelog || showUpdate;
  const cancelHelpTripChoice = useCallback(() => {
    helpTripContinuation.current = null;
    setChoosingHelpTrip(false);
    setHelpMapAction(undefined);
  }, []);
  const finishHelpTripChoice = useCallback(() => {
    const next = helpTripContinuation.current;
    if (!next) return;
    helpTripContinuation.current = null;
    setChoosingHelpTrip(false);
    next();
  }, []);
  const closeHelp = () => {
    cancelHelpTripChoice();
    setHelpView(null);
    if (!queuedDialog) focusHelpButton();
  };
  useEffect(() => {
    if (choosingHelpTrip && page !== "map") {
      cancelHelpTripChoice();
      setHelpView(null);
    }
  }, [cancelHelpTripChoice, choosingHelpTrip, page]);

  // Keep visited pages mounted so navigation can capture and restore their
  // view state without remounting background work or pending settings saves.
  const visitedRef = useRef<Set<AppPage>>(new Set([page]));
  const reviewWorkspaceVisited = useRef(false);
  const personDirectoryVisited = useRef(false);
  visitedRef.current.add(page);

  const reviewToken = useRef(0);
  const applyEntry = useCallback((entry: NavigationEntry) => {
    if (entry.page === "review")
      setClusterNavigationTarget(reviewTarget(entry, ++reviewToken.current));
    if (entry.page === "settings") setSettingsSection(entry.settingsSection);
    if (entry.page === "albums") setShowAlbumSuggestions(Boolean(entry.albumSuggestions));
    if (entry.page === "people") {
      setFolderRoute(entry.manageFolders ? { sourceId: entry.importSourceId } : undefined);
      if (!entry.manageFolders) setGeoSelection(photoSelection(entry));
    }
    if (entry.page === "map") {
      setMapAlbumId(entry.mapAlbumId);
      setMapPhotoId(entry.mapPhotoId);
    }
    setOpenAlbumDraft(
      entry.page === "map" && entry.mapAlbumDraft && entry.mapAlbumId
        ? { id: entry.mapAlbumId, sequence: ++albumDraftSequence.current }
        : undefined,
    );
    setPage(entry.page);
  }, []);
  const clearLibraryTargets = useCallback(() => {
    setGeoSelection(undefined);
    folderOrigin.current = undefined;
    setMapAlbumId(undefined);
    setMapPhotoId(undefined);
    setPhotoMapOrigin(undefined);
    setAlbumMapOrigin(undefined);
    reviewPhotoOrigins.current.clear();
    setOpenAlbumDraft(undefined);
    setClusterNavigationTarget(null);
  }, []);
  const navigation = useAppNavigation(initialEntry, applyEntry, clearLibraryTargets);
  const { navigate } = navigation;
  const manageFolders = useCallback(() => {
    const folderEntry = navigate({ page: "people", manageFolders: true });
    if (folderEntry) folderOrigin.current = { folderEntry, photoEntry: navigation.id };
  }, [navigate, navigation.id]);
  const returnToImages = useCallback(() => {
    const origin = folderOrigin.current;
    if (origin?.folderEntry === navigation.id && navigation.returnToEntry(origin.photoEntry))
      return;
    navigate({ page: "people" }, { replace: true });
  }, [navigate, navigation.id, navigation.returnToEntry]);
  const openImportFromCommand = useCallback(() => {
    setTopbarAction({ destination: "import", sequence: ++helpSequence.current });
  }, []);
  const openShortcuts = useCallback(() => setHelpView("shortcuts"), []);
  useDesktopCommands(openImportFromCommand, navigation.step, openShortcuts);

  const reviewPhotoOrigin = reviewPhotoOrigins.current.get(navigation.id);
  const originContext = () => ({
    selection: geoSelection,
    historyId: navigation.id,
    generation: workspaceHistoryMarker(window.history.state)?.generation,
  });
  const canReturnToOrigin = (origin: PhotoOrigin) =>
    (navigation.backPage === "people" || navigation.backPage === "albums") &&
    navigation.backId === origin.historyId &&
    workspaceHistoryMarker(window.history.state)?.generation === origin.generation;

  useEffect(() => {
    const check = (force = false) => {
      const request = ++updateRequest.current;
      void checkForUpdates(force)
        .then((update) => {
          if (request !== updateRequest.current || !update.update_available || update.skipped)
            return;
          setAvailableUpdate(update);
          setShowUpdate(true);
        })
        .catch(() => {
          // An offline or rate-limited check must never interrupt local work.
        });
    };
    const handleSetting = (event: Event) => {
      if ((event as CustomEvent<boolean>).detail) {
        check(true);
      } else {
        updateRequest.current += 1;
        setAvailableUpdate(null);
        setShowUpdate(false);
      }
    };
    const handleAvailableUpdate = (event: Event) => {
      const update = (event as CustomEvent<AvailableUpdate>).detail;
      if (!update?.update_available) return;
      updateRequest.current += 1;
      setAvailableUpdate(update);
      setShowUpdate(true);
    };
    window.addEventListener("face-manager:update-check-setting", handleSetting);
    window.addEventListener("face-manager:update-available", handleAvailableUpdate);
    check();
    const timer = window.setInterval(() => check(), UPDATE_CHECK_INTERVAL_MS);
    return () => {
      updateRequest.current += 1;
      window.clearInterval(timer);
      window.removeEventListener("face-manager:update-check-setting", handleSetting);
      window.removeEventListener("face-manager:update-available", handleAvailableUpdate);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchUnseenReleaseNotes()
      .then((result) => {
        if (cancelled) return;
        const versions = result.versions.filter((release) =>
          release.sections.some((section) => section.items.length > 0),
        );
        if (result.fresh_install) {
          void acknowledgeCurrentReleaseNotes().catch(() => undefined);
        } else if (!result.seen) {
          setUnseenReleases(versions);
        }
      })
      .catch(() => {
        // Release notes must never prevent the application from starting.
      })
      .finally(() => {
        if (!cancelled) setInitialNotesChecked(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const closeReleaseNotes = useCallback(
    (restoreFocus = true) => {
      if (unseenReleases.length > 0 && !releaseNotesSaveInFlight.current) {
        releaseNotesSaveInFlight.current = true;
        setReleaseNotesSaveError(undefined);
        setReleaseNotesSaving(true);
        void acknowledgeCurrentReleaseNotes()
          .then(() => setUnseenReleases([]))
          .catch((error: unknown) =>
            setReleaseNotesSaveError(
              error instanceof Error
                ? error.message
                : "Die Versionshinweise konnten nicht bestätigt werden.",
            ),
          )
          .finally(() => {
            releaseNotesSaveInFlight.current = false;
            setReleaseNotesSaving(false);
          });
      }
      setShowReleaseNotes(false);
      if (restoreFocus) {
        window.requestAnimationFrame(() =>
          document.getElementById("app-workspace")?.focus({ preventScroll: true }),
        );
      }
    },
    [unseenReleases.length],
  );

  const loadFullChangelog = useCallback(() => {
    if (changelogInFlight.current) return;
    changelogInFlight.current = true;
    setChangelog({ status: "loading" });
    void fetchFullChangelog()
      .then((releases) => setChangelog({ status: "loaded", releases }))
      .catch((error) =>
        setChangelog({
          status: "error",
          message:
            error instanceof Error ? error.message : "Das Änderungsprotokoll ist nicht verfügbar.",
        }),
      )
      .finally(() => {
        changelogInFlight.current = false;
      });
  }, []);

  const openFullChangelog = useCallback(() => {
    setShowChangelog(true);
    if (changelog.status === "idle" || changelog.status === "error") loadFullChangelog();
  }, [changelog.status, loadFullChangelog]);

  const handleOpenPeople = useCallback(
    () => navigate({ page: "review", reviewView: "open" }),
    [navigate],
  );

  const handleOpenImages = useCallback(
    (selection: GeoPhotoSelection) => {
      navigate(photoEntry(selection));
    },
    [navigate],
  );
  const openVisualMatches = useCallback(
    (imageIds: number[], kind?: "semantic", options?: VisualSearchOpenOptions) => {
      handleOpenImages({
        image_ids: imageIds,
        visual_search: kind ?? true,
        ...(options?.favoritesOnly && { favorites_only: true as const }),
      });
    },
    [handleOpenImages],
  );

  const handleChangeGeoSelection = useCallback(
    (selection?: GeoPhotoSelection) => {
      navigate(photoEntry(selection), { replace: true, preserveWorkspace: true });
    },
    [navigate],
  );

  const handleNavigateToCluster = useCallback(
    (
      clusterId: number,
      personName?: string | null,
      groupKey?: FaceReviewGroupKey,
      assignmentFaceId?: number,
      originPhotoId?: number,
    ) => {
      const destinationId = navigate(
        assignmentFaceId !== undefined
          ? { page: "review", reviewView: "assignments", assignmentFaceId }
          : groupKey
            ? { page: "review", groupKey, archiveClusterId: clusterId }
            : { page: "review", clusterId, personName },
      );
      const origin =
        page === "people" ? { ...originContext(), photoId: originPhotoId } : reviewPhotoOrigin;
      if (destinationId && origin) reviewPhotoOrigins.current.set(destinationId, origin);
    },
    [geoSelection, navigation.id, navigate, page, reviewPhotoOrigin],
  );

  const handleOpenFilenameSettings = useCallback(() => {
    navigate({ page: "settings", settingsSection: "dateinamen" });
  }, [navigate]);

  const handleNavigateSettingsSection = useCallback(
    (section: SettingsSection) =>
      navigate({ page: "settings", settingsSection: section }, { preserveWorkspace: true }),
    [navigate],
  );

  const handleNavigateReview = useCallback(
    (target: Omit<ClusterNavigationTarget, "token">) => {
      const destinationId = navigate({ page: "review", ...target }, { preserveWorkspace: true });
      if (destinationId && reviewPhotoOrigin)
        reviewPhotoOrigins.current.set(destinationId, reviewPhotoOrigin);
    },
    [navigate, reviewPhotoOrigin],
  );
  const handleMapAlbumChange = useCallback(
    (id?: string, options?: { replace?: boolean }) => {
      navigate(
        { page: "map", mapAlbumId: id },
        { replace: options?.replace, preserveWorkspace: true },
      );
    },
    [navigate],
  );

  const handleOpenAlbumMap = useCallback(
    (id: string, openDraft = false) => {
      setAlbumMapOrigin({
        ...originContext(),
        selection: page === "albums" ? undefined : geoSelection,
        id,
      });
      navigate({ page: "map", mapAlbumId: id, mapAlbumDraft: openDraft ? true : undefined });
    },
    [geoSelection, navigation.id, navigate, page],
  );
  const handleOpenPhotoMap = useCallback(
    (id: number) => {
      setPhotoMapOrigin({ ...originContext(), id });
      navigate({ page: "map", mapPhotoId: id });
    },
    [geoSelection, navigation.id, navigate],
  );
  const returnFromPhotoMap = useCallback(() => {
    if (mapAlbumId) {
      const source = albumMapOrigin?.id === mapAlbumId ? albumMapOrigin : undefined;
      if (source && canReturnToOrigin(source) && navigation.step(-1)) return;
      navigate(photoEntry({ ...source?.selection, album_id: mapAlbumId }));
      return;
    }
    if (photoMapOrigin && photoMapOrigin.id === mapPhotoId) {
      if (canReturnToOrigin(photoMapOrigin) && navigation.step(-1)) return;
      navigate(photoEntry(photoMapOrigin.selection));
    } else navigate({ page: "people" });
  }, [
    albumMapOrigin,
    mapAlbumId,
    mapPhotoId,
    navigate,
    navigation.backId,
    navigation.backPage,
    navigation.step,
    photoMapOrigin,
  ]);
  const returnFromReviewPhoto = () => {
    const origin = reviewPhotoOrigin;
    if (!origin) return;
    if (navigation.returnToEntry(origin.historyId)) return;
    navigate(photoEntry(origin.selection));
  };
  const handleAssignmentRoute = useCallback(
    (mode: AssignmentMode, caseId?: string) => {
      navigate(
        {
          page: "review",
          reviewView: "assignments",
          personId: clusterNavigationTarget?.personId,
          assignmentFaceId: clusterNavigationTarget?.assignmentFaceId,
          assignmentMode: mode,
          assignmentCaseId: caseId,
        },
        { replace: true, preserveWorkspace: true },
      );
    },
    [navigate, clusterNavigationTarget?.assignmentFaceId, clusterNavigationTarget?.personId],
  );
  const handleLeaveSharedReview = useCallback(() => navigate({ page: "review" }), [navigate]);

  const openHelpDestination = (destination: HelpDestination) => {
    cancelHelpTripChoice();
    setHelpView(null);
    if (destination === "import" || destination === "activities") {
      if (destination === "import") setImportDialogOpen(true);
      setTopbarAction({ destination, sequence: ++helpSequence.current });
      return;
    }
    if (destination === "map") navigation.openOverview("map");
    else navigate({ page: "review", reviewView: "open" });
    if (queuedDialog) return;
    window.requestAnimationFrame(() => {
      const content = document.querySelector<HTMLElement>(".page-pane--active .page-content");
      const target = content?.querySelector<HTMLElement>("h1") ?? content;
      if (target) {
        target.tabIndex = -1;
        target.focus();
      }
    });
  };

  const advanceHelp = (destination: HelpAdvance, next: () => void) => {
    if (destination === "journey" || destination === "choose-trip") {
      setHelpMapAction({ type: destination, sequence: ++helpSequence.current });
      if (destination === "choose-trip") {
        helpTripContinuation.current = next;
        setChoosingHelpTrip(true);
        return;
      }
    } else if (destination === "maintenance") {
      handleNavigateSettingsSection("daten");
    } else {
      handleNavigateReview({ reviewView: destination === "suggestions" ? "suggestions" : "open" });
    }
    next();
  };

  const renderPage = (target: AppPage, active: boolean): React.ReactNode => {
    switch (target) {
      case "albums":
        return (
          <AlbumsPage
            active={active}
            showSuggestions={showAlbumSuggestions}
            onOpenSuggestion={(_id, label, imageIds) =>
              handleOpenImages({ image_ids: [...imageIds], album_suggestion_label: label })
            }
            onOpen={(id) => handleOpenImages({ album_id: id })}
            onMap={handleOpenAlbumMap}
            onDraft={(id) => handleOpenAlbumMap(id, true)}
          />
        );
      case "people":
        return (
          <>
            <PeoplePage
              active={active && !folderRoute}
              suspended={Boolean(folderRoute)}
              onLibraryEmptyChange={setEmptyPhotoLibrary}
              onNavigateToCluster={handleNavigateToCluster}
              onOpenPeople={handleOpenPeople}
              geoSelection={geoSelection}
              onChangeGeoSelection={handleChangeGeoSelection}
              onOpenAlbumMap={handleOpenAlbumMap}
              onOpenPhotoMap={handleOpenPhotoMap}
              onManageFolders={manageFolders}
            />
            {active && folderRoute && (
              <ImportSourcesWorkspace sourceId={folderRoute.sourceId} onBack={returnToImages} />
            )}
          </>
        );
      case "map":
        return (
          <Suspense fallback={<WorkspaceLoading page="map" />}>
            <MapPage
              active={active}
              openAlbumId={mapAlbumId}
              openAlbumDraft={openAlbumDraft}
              onAlbumChange={handleMapAlbumChange}
              helpAction={helpMapAction}
              choosingHelpTrip={choosingHelpTrip}
              onHelpTripSelected={finishHelpTripChoice}
              openPhotoId={mapPhotoId}
              onReturnToPhoto={returnFromPhotoMap}
              returnToPhotoLabel={
                mapAlbumId
                  ? navigation.backPage === "albums" &&
                    albumMapOrigin?.id === mapAlbumId &&
                    canReturnToOrigin(albumMapOrigin)
                    ? "Zurück zu Alben"
                    : "Zurück zum Album"
                  : photoMapOrigin?.id === mapPhotoId
                    ? "Zurück zum Foto"
                    : "Zu den Bildern"
              }
              onNavigateToCluster={handleNavigateToCluster}
              onOpenImages={handleOpenImages}
            />
          </Suspense>
        );
      case "review": {
        const view = clusterNavigationTarget?.reviewView;
        const personId = clusterNavigationTarget?.personId;
        const directory = view === "directory";
        const assignments = view === "assignments";
        const outliers =
          assignments &&
          personId !== undefined &&
          clusterNavigationTarget?.assignmentMode === "outliers";
        const personSection = outliers
          ? ("outliers" as const)
          : view === "directory" ||
              view === "suggestions" ||
              view === "assignments" ||
              view === "people"
            ? view
            : undefined;
        const personWorkspaceClass =
          personId !== undefined && view === "people"
            ? "person-review-workspace--correction"
            : "person-review-workspace";
        const personNavigation = active && personId !== undefined && personSection && (
          <PersonWorkspaceNavigation
            personId={personId}
            section={personSection}
            onNavigate={handleNavigateReview}
          />
        );
        const loading =
          personId !== undefined || !view ? (
            <LoadingStatus>Gesichter werden geladen …</LoadingStatus>
          ) : (
            <ReviewLoading
              current={view}
              sharedLibraryConfigured={sharedLibrary.configured}
              onSelect={(reviewView) => handleNavigateReview({ reviewView })}
            />
          );
        if (active && directory) personDirectoryVisited.current = true;
        if (active && !directory && !assignments) reviewWorkspaceVisited.current = true;
        return (
          <div className={personWorkspaceClass}>
            {active && reviewPhotoOrigin && (
              <div className="person-review-return">
                <button type="button" className="secondary-button" onClick={returnFromReviewPhoto}>
                  {reviewPhotoOrigin.photoId ? "Zurück zum Foto" : "Zurück zu den Bildern"}
                </button>
              </div>
            )}
            {!directory && personNavigation}
            {personDirectoryVisited.current && (
              <div hidden={!directory}>
                <Suspense fallback={loading}>
                  <PersonDirectory
                    active={active && directory}
                    personId={directory ? clusterNavigationTarget?.personId : undefined}
                    onOpenPerson={(personId) =>
                      handleNavigateReview({ reviewView: "directory", personId })
                    }
                    onBack={() => handleNavigateReview({ reviewView: "directory" })}
                    navigation={directory ? personNavigation : undefined}
                    onOpenReviewArea={(reviewView) => handleNavigateReview({ reviewView })}
                    sharedLibraryConfigured={sharedLibrary.configured}
                    onNavigateToCluster={handleNavigateToCluster}
                  />
                </Suspense>
              </div>
            )}
            {active && outliers && personId !== undefined && (
              <Suspense fallback={loading}>
                <PersonOutlierReview
                  key={personId}
                  personId={personId}
                  onNavigateReview={handleNavigateReview}
                  onNavigateToCluster={handleNavigateToCluster}
                />
              </Suspense>
            )}
            {active && assignments && !outliers && (
              <Suspense fallback={loading}>
                <AssignmentReview
                  key={`${clusterNavigationTarget?.personId ?? "all"}/${clusterNavigationTarget?.assignmentFaceId ?? "all"}`}
                  personId={clusterNavigationTarget?.personId}
                  navigation={
                    personId === undefined && (
                      <ReviewNavigation
                        current="assignments"
                        sharedLibraryConfigured={sharedLibrary.configured}
                        onSelect={(target) => handleNavigateReview({ reviewView: target })}
                      />
                    )
                  }
                  faceId={clusterNavigationTarget?.assignmentFaceId}
                  routeMode={
                    clusterNavigationTarget?.assignmentMode === "outliers"
                      ? undefined
                      : clusterNavigationTarget?.assignmentMode
                  }
                  routeCaseId={clusterNavigationTarget?.assignmentCaseId}
                  personSort={assignmentPersonSort}
                  onPersonSortChange={setAssignmentPersonSort}
                  onRouteChange={handleAssignmentRoute}
                  onNavigateReview={handleNavigateReview}
                  onNavigateToCluster={handleNavigateToCluster}
                />
              </Suspense>
            )}
            {reviewWorkspaceVisited.current && (
              <div hidden={directory || assignments} className="review-workspace-slot">
                <Suspense fallback={loading}>
                  <ClusterPage
                    navigationTarget={clusterNavigationTarget}
                    active={active && !directory && !assignments}
                    sharedLibrary={sharedLibrary}
                    useShortcuts={useReviewShortcuts}
                    onNavigateReview={handleNavigateReview}
                    onLeaveSharedReview={handleLeaveSharedReview}
                  />
                </Suspense>
              </div>
            )}
          </div>
        );
      }
      case "renaming":
        return (
          <Suspense fallback={<WorkspaceLoading page="renaming" />}>
            <ImageRenamePage active={active} onOpenFilenameSettings={handleOpenFilenameSettings} />
          </Suspense>
        );
      case "settings":
        return (
          <Suspense fallback={<WorkspaceLoading page="settings" />}>
            <SettingsPage
              active={active}
              activeSection={settingsSection}
              onNavigateSection={handleNavigateSettingsSection}
              sharedLibrary={sharedLibrary}
            />
          </Suspense>
        );
    }
  };

  return (
    <WorkspaceNavigationContext.Provider value={navigation.workspace}>
      <VisualSearchNavigationContext.Provider value={openVisualMatches}>
        <Layout
          page={page}
          navigation={navigation}
          sharedLibrary={sharedLibrary.resource}
          sharedLibraryReadError={sharedLibrary.readError}
          onChangePage={navigation.openOverview}
          onShowReleaseNotes={openFullChangelog}
          onShowHelp={choosingHelpTrip ? cancelHelpTripChoice : () => showHelp("menu")}
          onImportStateChange={setImportDialogOpen}
          topbarAction={topbarAction}
          onShowUpdate={availableUpdate ? () => setShowUpdate(true) : undefined}
          preferenceNotice={
            <>
              {choosingHelpTrip && page === "map" && (
                <aside
                  className="help-invitation help-trip-invitation"
                  role="region"
                  aria-labelledby="help-trip-selection-title"
                >
                  <div>
                    <strong id="help-trip-selection-title">Reise als Album sammeln</strong>
                    <p>
                      Wähle unter „Reisen entdecken“ eine Reise. Die Hilfe zeigt dir danach, wo du
                      sie als Album speichern kannst.
                    </p>
                  </div>
                  <div className="help-invitation__actions">
                    <button type="button" onClick={cancelHelpTripChoice}>
                      Zurück zur Tour
                    </button>
                    <button type="button" onClick={closeHelp}>
                      Tour beenden
                    </button>
                  </div>
                </aside>
              )}
              {navigation.ready &&
                unseenReleases.length > 0 &&
                !releaseNotesSaving &&
                !showReleaseNotes &&
                !helpView &&
                !importDialogOpen &&
                !showChangelog &&
                !showUpdate && (
                  <aside className="release-notice" aria-label="Neue Version">
                    {releaseNotesSaveError ? (
                      <span role="alert">{releaseNotesSaveError}</span>
                    ) : (
                      <span role="status">Face Manager wurde aktualisiert.</span>
                    )}
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => setShowReleaseNotes(true)}
                    >
                      Was ist neu?
                    </button>
                    {releaseNotesSaveError ? (
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() => closeReleaseNotes()}
                      >
                        Erneut versuchen
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="release-notice__dismiss"
                        aria-label="Versionshinweis schließen"
                        onClick={() => closeReleaseNotes()}
                      >
                        ×
                      </button>
                    )}
                  </aside>
                )}
              {libraryNeedsRecovery && page !== "settings" && (
                <div className="workspace-history__notice" role="alert">
                  Die Bibliothek kann gerade nicht geöffnet werden. Den Grund findest du in den
                  Einstellungen.{" "}
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => handleNavigateSettingsSection("daten")}
                  >
                    Wiederherstellung öffnen
                  </button>
                </div>
              )}
              {preferenceFailure && !libraryNeedsRecovery && (
                <div className="workspace-history__notice" role="alert">
                  {preferenceFailure === "load"
                    ? "Die Ansichts- und Hilfeeinstellungen konnten nicht geladen werden."
                    : "Die Ansichts- und Hilfeeinstellungen konnten nicht gespeichert werden."}{" "}
                  <button type="button" className="secondary-button" onClick={retryPreferences}>
                    Erneut versuchen
                  </button>
                </div>
              )}
              {themeSaveFailed && (
                <div className="workspace-history__notice" role="alert">
                  Die Darstellung wurde geändert. Die Auswahl konnte nicht gespeichert werden.{" "}
                  <button type="button" className="secondary-button" onClick={retryThemeSave}>
                    Darstellung erneut speichern
                  </button>
                </div>
              )}
            </>
          }
        >
          {!navigation.ready && !libraryNeedsRecovery && (
            <div className="workspace-history__notice">
              {navigation.libraryCheckDelayed ? (
                <>
                  <span role="status">
                    Die Bibliothek hat noch nicht geantwortet. Face Manager versucht es erneut.
                  </span>{" "}
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={navigation.retryLibraryCheck}
                  >
                    Jetzt erneut prüfen
                  </button>
                </>
              ) : (
                <LoadingStatus>Bibliothek wird geprüft …</LoadingStatus>
              )}
            </div>
          )}
          {PAGE_ORDER.filter(
            (target) =>
              visitedRef.current.has(target) &&
              (navigation.ready || (libraryNeedsRecovery && target === "settings")),
          ).map((target) => {
            const active = target === page;
            return (
              <PagePane key={target} page={target} active={active}>
                {active &&
                  target === "people" &&
                  !folderRoute &&
                  initialNotesChecked &&
                  !preferencesLoading &&
                  (introResumable || (!introSeen && introProgress === "not_started")) &&
                  !invitationClosed &&
                  !queuedDialog &&
                  !helpView &&
                  !importDialogOpen && (
                    <aside className="help-invitation" aria-labelledby="help-invitation-title">
                      <div>
                        <strong id="help-invitation-title">
                          {introResumable
                            ? "Einführung fortsetzen?"
                            : "Möchtest du Face Manager kennenlernen?"}
                        </strong>
                        <p>
                          {introResumable
                            ? `Du kannst bei Schritt ${introIndex + 1} weitermachen.`
                            : "Die Rundtour zeigt dir die wichtigsten Bereiche direkt in der Anwendung. Du findest sie jederzeit unter „Hilfe“."}
                        </p>
                      </div>
                      <div className="help-invitation__actions">
                        <button
                          type="button"
                          aria-haspopup="dialog"
                          onClick={() => {
                            if (!introResumable) setIntroStep(0);
                            showHelp("introduction");
                          }}
                        >
                          {introResumable ? "Einführung fortsetzen" : "Einführung starten"}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            dismissIntroduction();
                            setPreference("help_introduction_v2", "skipped");
                            focusHelpButton();
                          }}
                        >
                          {introResumable ? "Einführung überspringen" : "Später"}
                        </button>
                      </div>
                      <button
                        type="button"
                        className="help-invitation__close"
                        aria-label="Hinweis für diese Sitzung schließen"
                        onClick={() => {
                          setInvitationClosed(true);
                          focusHelpButton();
                        }}
                      >
                        ×
                      </button>
                    </aside>
                  )}
                <ErrorBoundary title={pageErrorTitles[target]}>
                  {renderPage(target, active)}
                </ErrorBoundary>
              </PagePane>
            );
          })}
        </Layout>
        {navigation.ready &&
          initialNotesChecked &&
          page === "people" &&
          emptyPhotoLibrary &&
          !folderRoute &&
          !preferencesLoading &&
          !preferenceFailure &&
          !modelSetupDismissed &&
          !queuedDialog &&
          !helpView &&
          !importDialogOpen && (
            <InitialModelSetup onClose={() => setPreference("model_setup_v1_dismissed", true)} />
          )}
        {helpView && (
          <Suspense fallback={null}>
            <HelpTour
              currentTopic={helpTopicForPage[page]}
              startShortcuts={helpView === "shortcuts"}
              startIntroduction={helpView === "introduction"}
              choosingTrip={choosingHelpTrip}
              emptyPhotoLibrary={page === "people" && emptyPhotoLibrary}
              onClose={closeHelp}
              onOpenPage={openHelpDestination}
              onAdvance={advanceHelp}
              onReturnToTopics={cancelHelpTripChoice}
              onShowWorkspace={(target) => {
                if (target !== page) navigation.openOverview(target);
              }}
              introductionStep={introIndex}
              introductionResumable={introResumable}
              introductionDone={introProgress === "completed" || introProgress === "skipped"}
              onIntroductionStep={setIntroStep}
              onIntroductionCompleted={() => setPreference("help_introduction_v2", "completed")}
              onIntroductionSkipped={() => setPreference("help_introduction_v2", "skipped")}
            />
          </Suspense>
        )}
        {!helpView && !importDialogOpen && showReleaseNotes && unseenReleases.length > 0 && (
          <WhatsNewModal
            releases={unseenReleases}
            variant="whats-new"
            onClose={() => closeReleaseNotes()}
            onShowFullChangelog={() => {
              changelogFromRelease.current = true;
              closeReleaseNotes(false);
              openFullChangelog();
            }}
          />
        )}
        {!helpView && !importDialogOpen && showChangelog && (
          <WhatsNewModal
            releases={changelog.status === "loaded" ? changelog.releases : []}
            variant="history"
            loading={changelog.status === "idle" || changelog.status === "loading"}
            error={changelog.status === "error" ? changelog.message : undefined}
            onRetry={loadFullChangelog}
            onClose={() => {
              setShowChangelog(false);
              if (changelogFromRelease.current) {
                changelogFromRelease.current = false;
                window.requestAnimationFrame(() =>
                  document.getElementById("app-workspace")?.focus({ preventScroll: true }),
                );
              }
            }}
          />
        )}
        {!helpView &&
          !importDialogOpen &&
          showUpdate &&
          availableUpdate &&
          !showReleaseNotes &&
          !showChangelog && (
            <UpdateAvailableModal
              key={availableUpdate.latest_version}
              update={availableUpdate}
              onClose={() => setShowUpdate(false)}
              onSkip={() => {
                updateRequest.current += 1;
                setShowUpdate(false);
                setAvailableUpdate(null);
              }}
            />
          )}
      </VisualSearchNavigationContext.Provider>
    </WorkspaceNavigationContext.Provider>
  );
};

export default App;
