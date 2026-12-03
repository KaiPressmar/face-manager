import React, { useEffect, useRef, useState } from "react";
import { fetchRuntimeInfo, type ImportQueueState, type SharedLibraryState } from "../../utils/api";
import { useTheme } from "../../theme/ThemeContext";
import { THEME_MODES, type ThemeMode } from "../../utils/theme";
import { subscribeToTopic } from "../../utils/events";
import BackgroundTasksStatus from "../import/BackgroundTasksStatus";
import FolderPickerModal from "../shared/FolderPickerModal";
import RuntimeStatus, { type RuntimeStatusInfo } from "./RuntimeStatus";

const THEME_META: Record<ThemeMode, { icon: string; label: string }> = {
  system: { icon: "◐", label: "System" },
  light: { icon: "☀", label: "Hell" },
  dark: { icon: "☾", label: "Dunkel" },
};

export type TopbarAction = { destination: "import" | "activities"; sequence: number };

const Topbar: React.FC<{
  route: string;
  sharedLibrary?: SharedLibraryState | null;
  sharedLibraryReadError?: string | null;
  onShowHelp: () => void;
  onImportStateChange: (open: boolean) => void;
  action?: TopbarAction;
}> = ({ route, sharedLibrary, sharedLibraryReadError, onShowHelp, onImportStateChange, action }) => {
  const [runtime, setRuntime] = useState<RuntimeStatusInfo | null>(null);
  const [runtimeUnavailable, setRuntimeUnavailable] = useState(false);
  // Adding pictures is the one setup action that stays relevant forever, so it
  // lives here and is reachable from every view instead of behind a page.
  const [showImport, setShowImport] = useState(false);
  const [importNotice, setImportNotice] = useState(0);
  const [activitiesFocusRequest, setActivitiesFocusRequest] = useState(0);
  const [activitiesOpen, setActivitiesOpen] = useState(false);
  const importButton = useRef<HTMLButtonElement | null>(null);
  const { mode: themeMode, setMode: setThemeMode } = useTheme();

  useEffect(() => {
    if (action?.destination === "import") {
      importButton.current?.focus();
      setShowImport(true);
    } else if (action?.destination === "activities") {
      setActivitiesOpen(true);
      setActivitiesFocusRequest((value) => value + 1);
    }
  }, [action]);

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
        const checkpoint = job.finished_at ?? (job.stage === "loading_model" ? "model-loading"
          : job.stage === "loading_index" ? "model-ready" : null);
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

  const themeMeta = THEME_META[themeMode];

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
            onClick={() => { setShowImport(true); onImportStateChange(true); }}
            title="Bilder aus einem oder mehreren Ordnern hinzufügen"
          >
            <span className="topbar-import-button__icon" aria-hidden="true">＋</span>
            <span className="topbar-import-button__label" aria-hidden="true">
              <span className="topbar-import-button__full-label">Bilder hinzufügen</span>
              <span className="topbar-import-button__short-label">Import</span>
            </span>
          </button>
          <BackgroundTasksStatus sharedLibrary={sharedLibrary} sharedLibraryReadError={sharedLibraryReadError}
            open={activitiesOpen} focusRequest={activitiesFocusRequest} onOpenChange={setActivitiesOpen}
            diagnostics={<RuntimeStatus runtime={runtime} unavailable={runtimeUnavailable} route={route} />} />
          {importNotice > 0 && !activitiesOpen && (
            <div className="topbar-import-notice">
              <span role="status">{importNotice === 1 ? "1 Ordner eingereiht" : `${importNotice} Ordner eingereiht`}</span>
              <button type="button" className="secondary-button" onClick={() => {
                setImportNotice(0);
                setActivitiesOpen(true);
                setActivitiesFocusRequest((value) => value + 1);
              }}>Aktivitäten öffnen</button>
              <button type="button" className="modal-close-button" aria-label="Importhinweis schließen" onClick={() => {
                setImportNotice(0);
                importButton.current?.focus();
              }}>×</button>
            </div>
          )}
        </div>

        <div className="topbar__utilities" role="group" aria-label="Anwendung">
          <button id="app-help-trigger" data-help-anchor="help" className="theme-toggle" type="button" aria-haspopup="dialog" onClick={onShowHelp}>Hilfe</button>
          <label className="topbar-theme" title={`Darstellung: ${themeMeta.label}`}>
            <span className="topbar-theme__icon" aria-hidden="true">{themeMeta.icon}</span>
            <select className="topbar-theme__select" aria-label="Farbschema der Anwendung"
              value={themeMode} onChange={(event) => {
                const mode = THEME_MODES.find((value) => value === event.target.value);
                if (mode) setThemeMode(mode);
              }}>
              {THEME_MODES.map((mode) => <option key={mode} value={mode}>{THEME_META[mode].label}</option>)}
            </select>
          </label>
        </div>
      </div>

      {showImport && (
        <FolderPickerModal
          onClose={(queuedCount) => {
            setShowImport(false);
            onImportStateChange(false);
            if (queuedCount) setImportNotice(queuedCount);
          }}
        />
      )}
    </header>
  );
};

export default Topbar;
