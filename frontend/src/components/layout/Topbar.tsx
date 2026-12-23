import { Icon } from "../shared/Icon";
import React, { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { AppPage } from "../../App";
import { fetchRuntimeInfo, type ImportQueueState, type SharedLibraryState } from "../../utils/api";
import { useTheme } from "../../theme/ThemeContext";
import { THEME_MODES, type ThemeMode } from "../../utils/theme";
import { getVerifiedWorkspaceLibraryId, subscribeToTopic } from "../../utils/events";
import { fetchImportSources } from "../../utils/importSources";
import { navigationHash } from "../../utils/navigation";
import { showActivity } from "../import/activityNavigation";
import BackgroundTasksStatus from "../import/BackgroundTasksStatus";
import { topNavigationDialog } from "../../utils/navigationOverlays";
import FolderPickerModal from "../shared/FolderPickerModal";
import LanAccessButton from "./LanAccessButton";
import RuntimeStatus, { type RuntimeStatusInfo } from "./RuntimeStatus";
import { useBoundedPanel } from "./useBoundedPanel";

const svgProps = {
  width: 18,
  height: 18,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 2,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  focusable: false,
} as const;
const ThemeIcon: Record<ThemeMode, React.ReactElement> = {
  system: (
    <svg {...svgProps}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor" />
    </svg>
  ),
  light: (
    <svg {...svgProps}>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
    </svg>
  ),
  dark: (
    <svg {...svgProps}>
      <path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z" />
    </svg>
  ),
};
const THEME_META: Record<ThemeMode, { icon: React.ReactElement; label: string }> = {
  system: { icon: ThemeIcon.system, label: "System" },
  light: { icon: ThemeIcon.light, label: "Hell" },
  dark: { icon: ThemeIcon.dark, label: "Dunkel" },
};

function ThemeMenu() {
  const { mode, setMode, holidayLook, setHolidayLook } = useTheme();
  const today = new Date();
  const offerHolidayLook =
    today.getMonth() === 11 || (today.getMonth() === 0 && today.getDate() <= 6);
  const lastChoice = THEME_MODES.length - (offerHolidayLook || holidayLook ? 0 : 1);
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const choices = useRef<Array<HTMLButtonElement | null>>([]);
  const initialChoice = useRef(0);
  const meta = THEME_META[mode];
  useBoundedPanel(open, trigger, popup);

  useEffect(() => {
    if (!open) return;
    choices.current[initialChoice.current]?.focus();
    const dismiss = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [open]);

  const openMenu = (index: number) => {
    initialChoice.current = index;
    setOpen(true);
  };
  const closeMenu = () => {
    trigger.current?.focus();
    setOpen(false);
  };

  return (
    <div
      ref={root}
      className="topbar-theme"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <button
        ref={trigger}
        className="topbar-theme__trigger"
        type="button"
        aria-label={`Farbschema der Anwendung: ${meta.label}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        title={`Darstellung: ${meta.label}`}
        onClick={() => (open ? setOpen(false) : openMenu(THEME_MODES.indexOf(mode)))}
        onKeyDown={(event) => {
          if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
          event.preventDefault();
          openMenu(
            event.altKey ? THEME_MODES.indexOf(mode) : event.key === "ArrowDown" ? 0 : lastChoice,
          );
        }}
      >
        <span className="topbar-theme__icon" aria-hidden="true">
          {meta.icon}
        </span>
      </button>
      {open && (
        <div
          ref={popup}
          id={menuId}
          className="topbar-theme__menu"
          role="menu"
          aria-label="Farbschema der Anwendung"
          onKeyDown={(event) => {
            const index = choices.current.findIndex((choice) => choice === document.activeElement);
            switch (event.key) {
              case "ArrowDown":
                choices.current[index === lastChoice ? 0 : index + 1]?.focus();
                break;
              case "ArrowUp":
                choices.current[index <= 0 ? lastChoice : index - 1]?.focus();
                break;
              case "Home":
                choices.current[0]?.focus();
                break;
              case "End":
                choices.current[lastChoice]?.focus();
                break;
              case "Escape":
                closeMenu();
                break;
              case "Tab":
                setOpen(false);
                return;
              default:
                return;
            }
            event.preventDefault();
            event.stopPropagation();
          }}
        >
          {THEME_MODES.map((choice, index) => (
            <button
              key={choice}
              type="button"
              role="menuitemradio"
              tabIndex={-1}
              ref={(element) => {
                choices.current[index] = element;
              }}
              aria-checked={choice === mode}
              onClick={() => {
                setMode(choice);
                closeMenu();
              }}
            >
              <span aria-hidden="true">{THEME_META[choice].icon}</span>
              {THEME_META[choice].label}
              {choice === mode && (
                <span className="topbar-theme__check" aria-hidden="true">
                  ✓
                </span>
              )}
            </button>
          ))}
          {(offerHolidayLook || holidayLook) && (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              ref={(element) => {
                choices.current[THEME_MODES.length] = element;
              }}
              onClick={() => {
                closeMenu();
                if (holidayLook) setHolidayLook(false);
                else
                  window.location.hash = navigationHash({
                    page: "settings",
                    settingsSection: "darstellung",
                  });
              }}
            >
              <span aria-hidden="true">❄</span>
              {holidayLook ? "Weihnachtslook ausschalten" : "Weihnachtslook ausprobieren"}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export type TopbarAction = { destination: "import" | "activities"; sequence: number };
const stableImportId = /^[a-f0-9]{32}$/;

const Topbar: React.FC<{
  page: AppPage;
  route: string;
  sharedLibrary?: SharedLibraryState | null;
  sharedLibraryReadError?: string | null;
  onShowHelp: () => void;
  onImportStateChange: (open: boolean) => void;
  action?: TopbarAction;
}> = ({
  page,
  route,
  sharedLibrary,
  sharedLibraryReadError,
  onShowHelp,
  onImportStateChange,
  action,
}) => {
  const [runtime, setRuntime] = useState<RuntimeStatusInfo | null>(null);
  const [runtimeUnavailable, setRuntimeUnavailable] = useState(false);
  // Adding pictures is the one setup action that stays relevant forever, so it
  // lives here and is reachable from every view instead of behind a page.
  const [showImport, setShowImport] = useState(false);
  const [droppedFolders, setDroppedFolders] = useState<{ paths: string[]; ignored: number }>();
  const [importNotice, setImportNotice] = useState<string[]>([]);
  const [activitiesFocusRequest, setActivitiesFocusRequest] = useState(0);
  const [activitiesOpen, setActivitiesOpen] = useState(false);
  const importButton = useRef<HTMLButtonElement | null>(null);
  const importNoticeRef = useRef<HTMLDivElement>(null);
  const finishedImports = useRef(new Set<string>());
  const liveImports = useRef<{ libraryId: string | undefined; paths: Map<string, string> }>();
  const sourceLookup = useRef<AbortController>();
  const [lookingUpSource, setLookingUpSource] = useState(false);
  const showImportNotice =
    (importNotice.length > 0 || lookingUpSource) && !activitiesOpen && !showImport;
  useBoundedPanel(showImportNotice, importButton, importNoticeRef);

  useEffect(() => {
    setImportNotice([]);
  }, [page]);
  const cancelSourceLookup = () => {
    sourceLookup.current?.abort();
    sourceLookup.current = undefined;
    setLookingUpSource(false);
  };
  useEffect(() => {
    if (activitiesOpen || showImport) cancelSourceLookup();
  }, [activitiesOpen, showImport]);
  useLayoutEffect(() => {
    setLookingUpSource(false);
    return () => {
      sourceLookup.current?.abort();
      sourceLookup.current = undefined;
    };
  }, [route]);

  const exactImport = () => {
    const [id] = importNotice;
    const libraryId = getVerifiedWorkspaceLibraryId();
    const live = liveImports.current;
    if (
      importNotice.length !== 1 ||
      !stableImportId.test(id) ||
      !libraryId ||
      live?.libraryId !== libraryId
    )
      return;
    const path = live.paths.get(id);
    if (path) return { id, libraryId, path };
  };

  const openImportActivity = () => {
    const exact = exactImport();
    cancelSourceLookup();
    setImportNotice([]);
    if (exact) showActivity(`import:${exact.id}`);
    else {
      setActivitiesOpen(true);
      setActivitiesFocusRequest((value) => value + 1);
    }
  };

  const openImportSource = async () => {
    if (sourceLookup.current) return;
    const openFolders = (importSourceId?: string) => {
      setImportNotice([]);
      window.location.hash = navigationHash({
        page: "people",
        manageFolders: true,
        importSourceId,
      });
    };
    const exact = exactImport();
    if (!exact) {
      openFolders();
      return;
    }
    const lookup = new AbortController();
    const hash = window.location.hash;
    sourceLookup.current = lookup;
    setLookingUpSource(true);
    const timeout = window.setTimeout(() => lookup.abort(), 2000);
    let importSourceId: string | undefined;
    try {
      const { library_id, sources } = await fetchImportSources(lookup.signal);
      const matches = sources.filter(({ folder_path }) => folder_path === exact.path);
      if (
        library_id === exact.libraryId &&
        matches.length === 1 &&
        stableImportId.test(matches[0].id)
      ) {
        importSourceId = matches[0].id;
      }
    } catch {
      // The folder workspace can still be opened when the exact source is unavailable.
    } finally {
      window.clearTimeout(timeout);
      if (sourceLookup.current === lookup) {
        sourceLookup.current = undefined;
        setLookingUpSource(false);
        if (window.location.hash === hash && getVerifiedWorkspaceLibraryId() === exact.libraryId) {
          openFolders(importSourceId);
        }
      }
    }
  };

  useEffect(() => {
    if (action?.destination === "import") {
      importButton.current?.focus();
      setShowImport(true);
      onImportStateChange(true);
    } else if (action?.destination === "activities") {
      setActivitiesOpen(true);
      setActivitiesFocusRequest((value) => value + 1);
    }
  }, [action, onImportStateChange]);

  // Read at drop time: the dialog can be visible before an effect would re-subscribe.
  const showImportRef = useRef(showImport);
  useLayoutEffect(() => {
    showImportRef.current = showImport;
  }, [showImport]);

  useEffect(() => {
    const receiveFolders = (event: Event) => {
      const dropped = (event as CustomEvent<{ paths: string[]; ignored: number }>).detail;
      if (!dropped || !Array.isArray(dropped.paths)) return;
      const modal = topNavigationDialog();
      if (modal && (!showImportRef.current || !modal.classList.contains("folder-picker-modal")))
        return;
      if (!modal) importButton.current?.focus();
      setDroppedFolders((previous) => ({
        paths: [...new Set([...(previous?.paths ?? []), ...dropped.paths])],
        ignored: (previous?.ignored ?? 0) + dropped.ignored,
      }));
      setShowImport(true);
      onImportStateChange(true);
    };
    window.addEventListener("face-manager:folder-drop", receiveFolders);
    return () => window.removeEventListener("face-manager:folder-drop", receiveFolders);
  }, [onImportStateChange]);

  useEffect(() => {
    let cancelled = false;
    let runtimeRequest: AbortController | undefined;
    let refreshPending = false;
    let timer: number | undefined;
    let runtimePoll: number | undefined;
    const checkedCheckpoints = new Map<string, string>();

    const refreshRuntime = () => {
      if (runtimeRequest) {
        refreshPending = true;
        return;
      }
      const request = new AbortController();
      runtimeRequest = request;
      const timeout = window.setTimeout(() => request.abort(), 8000);
      void fetchRuntimeInfo(request.signal)
        .then((info) => {
          if (cancelled) return;
          setRuntime(info);
          setRuntimeUnavailable(false);
        })
        .catch(() => {
          if (!cancelled) setRuntimeUnavailable(true);
        })
        .finally(() => {
          window.clearTimeout(timeout);
          runtimeRequest = undefined;
          if (!cancelled && refreshPending) {
            refreshPending = false;
            refreshRuntime();
          }
        });
    };

    refreshRuntime();
    const unsubscribe = subscribeToTopic<ImportQueueState>("imports", ({ jobs }) => {
      const finished = new Set(
        jobs
          .filter(
            (job) =>
              job.status === "completed" || job.status === "failed" || job.status === "cancelled",
          )
          .map((job) => job.id),
      );
      finishedImports.current = finished;
      liveImports.current = {
        libraryId: getVerifiedWorkspaceLibraryId(),
        paths: new Map(
          jobs
            .filter(({ id }) => !finished.has(id))
            .map(({ id, folder_path }) => [id, folder_path]),
        ),
      };
      setImportNotice((current) =>
        current.length && current.every((id) => finished.has(id)) ? [] : current,
      );
      if (jobs.some((job) => job.status === "running")) {
        runtimePoll ??= window.setInterval(refreshRuntime, 4000);
      } else {
        window.clearInterval(runtimePoll);
        runtimePoll = undefined;
      }
      const presentIds = new Set(jobs.map((job) => job.id));
      for (const id of checkedCheckpoints.keys()) {
        if (!presentIds.has(id)) checkedCheckpoints.delete(id);
      }

      let changed = false;
      for (const job of jobs) {
        // The pipeline advances to index loading only after the face model is ready.
        // The final snapshot also catches provider fallback during inference.
        const checkpoint =
          job.finished_at ??
          (job.stage === "loading_model"
            ? "model-loading"
            : job.stage === "loading_index"
              ? "model-ready"
              : null);
        if (checkpoint && checkpoint !== checkedCheckpoints.get(job.id)) {
          checkedCheckpoints.set(job.id, checkpoint);
          changed = true;
        }
      }
      if (changed) {
        window.clearTimeout(timer);
        timer = window.setTimeout(refreshRuntime, 120);
      }
    });

    return () => {
      cancelled = true;
      runtimeRequest?.abort();
      window.clearTimeout(timer);
      window.clearInterval(runtimePoll);
      unsubscribe();
    };
  }, []);

  return (
    <header className="topbar">
      <div className="topbar__actions">
        <div className="topbar__workflow" role="group" aria-label="Fotos und Aktivitäten">
          <button
            ref={importButton}
            data-help-anchor="import"
            type="button"
            className="topbar-import-button"
            aria-label="Bilder hinzufügen"
            aria-keyshortcuts="Control+O"
            onClick={() => {
              setShowImport(true);
              onImportStateChange(true);
            }}
            title="Bilder aus einem oder mehreren Ordnern hinzufügen (Strg+O)"
          >
            <span className="topbar-import-button__icon" aria-hidden="true">
              <Icon name="plus" />
            </span>
            <span className="topbar-import-button__label" aria-hidden="true">
              <span className="topbar-import-button__full-label">Bilder hinzufügen</span>
              <span className="topbar-import-button__short-label">Import</span>
            </span>
          </button>
          <BackgroundTasksStatus
            sharedLibrary={sharedLibrary}
            sharedLibraryReadError={sharedLibraryReadError}
            open={activitiesOpen}
            focusRequest={activitiesFocusRequest}
            onOpenChange={setActivitiesOpen}
            diagnostics={
              <RuntimeStatus runtime={runtime} unavailable={runtimeUnavailable} route={route} />
            }
          />
          {showImportNotice && (
            <div className="topbar-import-notice" ref={importNoticeRef}>
              <span role="status">
                {lookingUpSource
                  ? "Bilderordner wird gesucht …"
                  : importNotice.length === 1
                    ? "1 Ordner eingereiht"
                    : `${importNotice.length} Ordner eingereiht`}
              </span>
              <button type="button" className="secondary-button" onClick={openImportActivity}>
                Aktivitäten öffnen
              </button>
              <button
                type="button"
                className="secondary-button"
                disabled={lookingUpSource}
                onClick={() => void openImportSource()}
              >
                Ordner verwalten
              </button>
              <button
                type="button"
                className="modal-close-button"
                aria-label="Importhinweis schließen"
                onClick={() => {
                  cancelSourceLookup();
                  setImportNotice([]);
                  importButton.current?.focus();
                }}
              >
                ×
              </button>
            </div>
          )}
        </div>

        <div className="topbar__utilities" role="group" aria-label="Anwendung">
          <LanAccessButton />
          <button
            id="app-help-trigger"
            data-help-anchor="help"
            className="theme-toggle"
            type="button"
            aria-haspopup="dialog"
            aria-label="Hilfe"
            title="Hilfe öffnen · Tastenkürzel mit Alt+K"
            onClick={onShowHelp}
          >
            <span className="topbar-help-icon" aria-hidden="true">
              <Icon name="help" />
            </span>
            <span className="topbar-help-label">Hilfe</span>
          </button>
          <ThemeMenu />
        </div>
      </div>

      {showImport && (
        <FolderPickerModal
          droppedFolders={droppedFolders}
          onFoldersStaged={(batch) => {
            setDroppedFolders((current) => (current === batch ? undefined : current));
          }}
          onClose={(queuedJobIds) => {
            setShowImport(false);
            setDroppedFolders(undefined);
            onImportStateChange(false);
            if (queuedJobIds.some((id) => !finishedImports.current.has(id)))
              setImportNotice(queuedJobIds);
          }}
        />
      )}
    </header>
  );
};

export default Topbar;
