import React, { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  AppSettings,
  type FilenamePersonNameForm,
  autoTuneClusterThreshold,
  checkForUpdates,
  exportDatabase,
  fetchSettings,
  fetchImagePathCleanup,
  importDatabase,
  LibraryRecoveryRequired,
  reclusterAllFaces,
  startImagePathCleanup,
  updateSettings,
} from "../../utils/api";
import { useTheme } from "../../theme/ThemeContext";
import HolidayLookSettings from "./HolidayLookSettings";
import { ThemeMode } from "../../utils/theme";
import type { SettingsSection } from "../../utils/navigation";
import PreviewCacheSettings from "./PreviewCacheSettings";
import OpenPathFolder from "./OpenPathFolder";
import AccentSettings from "./AccentSettings";
import SharedLibrarySettings from "./SharedLibrarySettings";
import SemanticSearchSettings from "./SemanticSearchSettings";
import VisualSearchSettings from "./VisualSearchSettings";
import FaceModelSettings from "./FaceModelSettings";
import type { SharedLibraryController } from "../../hooks/useSharedLibrary";
import { useUbuntuUpdateOutcome } from "../../hooks/useUbuntuUpdateOutcome";
import { useUiPreferences } from "../../hooks/useUiPreferences";
import { countWithLabel } from "../../utils/germanFormatting";
import {
  applyImagePathCleanup,
  downloadRestoreBackup,
  fetchLibraryExportStatus,
  hasRestoreBackup,
  previewDatabaseRestore,
  reviewImagePathCleanup,
  type RestorePreview,
  type ReviewedImagePathCleanupStatus,
} from "../../utils/libraryMaintenance";
import RestoreConfirmation from "./RestoreConfirmation";
import ImagePathCleanupPreviewDialog from "./ImagePathCleanupPreviewDialog";
import { beginOperationActivity } from "../import/operationActivity";
import OperationActivityLink from "../import/OperationActivityLink";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import DialogFrame from "../shared/DialogFrame";
import GlossaryHint from "../shared/GlossaryHint";
import { REVIEW_TERMS } from "../shared/reviewTerms";
import ArchiveRepair from "./ArchiveRepair";
import UbuntuUpdateOutcome from "../shared/UbuntuUpdateOutcome";
import { publishWorkspaceLibraryId, subscribeToTopic } from "../../utils/events";
import "./settings-maintenance-navigation.css";
import "./settings-advanced-tag.css";
import "./settings-card-title-row.css";

const THEME_OPTIONS: { value: ThemeMode; label: string; description: string }[] = [
  {
    value: "system",
    label: "System",
    description: "Übernimmt automatisch die Hell-/Dunkel-Einstellung des Betriebssystems.",
  },
  {
    value: "light",
    label: "Hell",
    description: "Verwendet immer die helle Darstellung.",
  },
  {
    value: "dark",
    label: "Dunkel",
    description: "Verwendet immer die dunkle Darstellung.",
  },
];

const PERSON_NAME_JOINER_PRESETS = [
  { label: "Komma", value: ", " },
  { label: "Punkt", value: " . " },
  { label: "Und", value: " und " },
  { label: "Plus", value: " + " },
];
const FILENAME_TO_NAMES_SEPARATOR_PRESETS = [
  { label: "Leerzeichen", value: " " },
  { label: "Bindestrich", value: " - " },
  { label: "Unterstrich", value: "_" },
  { label: "Doppelter Bindestrich", value: " -- " },
];

const SAMPLE_BASENAME = "Sommerurlaub.jpg";
/** Sample persons for the live preview of the file name pattern. */
const SAMPLE_PEOPLE = [
  { name: "Anna Maria Müller", first: "Anna", nickname: "Anni" },
  { name: "Tom Schmidt", first: "Tom", nickname: null },
];
const NAME_FORM_OPTIONS: { value: FilenamePersonNameForm; label: string; description: string }[] = [
  {
    value: "full",
    label: "Vollständiger Name",
    description:
      "Der vollständige Name, wie er unter „Person verwalten“ steht. So benennt Face Manager bisher.",
  },
  {
    value: "first",
    label: "Vorname",
    description: "Nur der Rufname, also der erste Vorname ohne Zweitnamen.",
  },
  {
    value: "nickname",
    label: "Spitzname, sonst Vorname",
    description: "Der Spitzname, wenn die Person einen hat.",
  },
];

function sampleNames(form: FilenamePersonNameForm): string[] {
  return SAMPLE_PEOPLE.map((person) =>
    form === "first"
      ? person.first
      : form === "nickname"
        ? (person.nickname ?? person.first)
        : person.name,
  );
}
const LOG_LEVEL_OPTIONS = [
  {
    label: "Nur Fehler",
    value: "ERROR",
    description: "Speichert nur Fehler und Abstürze. Für die normale Nutzung empfohlen.",
  },
  {
    label: "Warnungen",
    value: "WARNING",
    description: "Speichert zusätzlich Warnungen zu möglichen Problemen.",
  },
  {
    label: "Informationen",
    value: "INFO",
    description: "Speichert zusätzlich wichtige Arbeitsschritte für die Fehlersuche.",
  },
  {
    label: "Sehr ausführlich",
    value: "DEBUG",
    description: "Speichert möglichst viele Details. Nur vorübergehend zur Fehlersuche verwenden.",
  },
] as const;

function saveDatabaseBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

type NativeBackupResult =
  | { status: "saved"; path: string }
  | { status: "cancelled" }
  | { status: "error"; message: string };

function nativeBackup() {
  return (
    window as Window & {
      pywebview?: {
        api?: {
          save_library_backup(previous: boolean): Promise<NativeBackupResult>;
        };
      };
    }
  ).pywebview?.api;
}

function buildSuffixFormatPreview(
  blockSeparator: string,
  joiner: string,
  form: FilenamePersonNameForm,
) {
  const extensionIndex = SAMPLE_BASENAME.lastIndexOf(".");
  const stem = extensionIndex >= 0 ? SAMPLE_BASENAME.slice(0, extensionIndex) : SAMPLE_BASENAME;
  const extension = extensionIndex >= 0 ? SAMPLE_BASENAME.slice(extensionIndex) : "";
  const joinedNames = sampleNames(form).join(joiner);
  const nextStem = `${stem}${blockSeparator}${joinedNames}`.trim();
  return `${nextStem}${extension}`;
}

function hasInvalidFilenameCharacters(value: string) {
  // eslint-disable-next-line no-control-regex -- File names must not contain ASCII control characters.
  return /[<>:"/\\|?*\u0000-\u001f]/.test(value);
}

function visibleSeparator(value: string) {
  if (!value) return "Kein Zeichen";
  return value.replaceAll(" ", "·");
}

const SETTINGS_NAV_ITEMS: { section: SettingsSection; label: string; advanced?: boolean }[] = [
  { section: "darstellung", label: "Darstellung" },
  { section: "dateinamen", label: "Dateinamen" },
  { section: "erkennung", label: "Erkennung und Gruppierung", advanced: true },
  { section: "updates", label: "Updates" },
  { section: "daten", label: "Daten und Wartung" },
];

const ADVANCED_LABEL = "Für Fortgeschrittene";

const MAINTENANCE_DESTINATIONS = [
  { id: "settings-sicherung", label: "Sicherung" },
  { id: "shared-library-title", label: "Gemeinsame Ordner" },
  { id: "settings-speicherorte", label: "Speicherorte und Vorschauen" },
  { id: "settings-modelle", label: "Modelle" },
  { id: "settings-archivkorrektur", label: "Aussortierte Gesichter" },
  { id: "settings-diagnostics", label: "Diagnose" },
];

const SETTINGS_TASKS: { section: SettingsSection; label: string; keywords: string }[] = [
  { section: "darstellung", label: "Darstellung", keywords: "hell dunkel akzent farbe theme" },
  { section: "dateinamen", label: "Dateinamen", keywords: "umbenennen namen trennzeichen" },
  {
    section: "erkennung",
    label: "Erkennung und Gruppierung",
    keywords: "cluster gesichter neu ordnen",
  },
  { section: "updates", label: "Updates", keywords: "version aktualisierung" },
  { section: "sicherung", label: "Sicherung", keywords: "backup export wiederherstellen restore" },
  {
    section: "speicherorte",
    label: "Speicherorte und Vorschauen",
    keywords: "originale pfade vorschau cache",
  },
  { section: "modelle", label: "Modelle", keywords: "modell gesichtserkennung bildähnlichkeit" },
  { section: "inhaltssuche", label: "Inhaltssuche", keywords: "motiv bilder suche siglip" },
  {
    section: "archivkorrektur",
    label: "Aussortierte Gesichter",
    keywords: "archiv falsch verworfen",
  },
];

type FeedbackArea = "erkennung" | "updates" | "protokoll";
type StrictnessSave = { value: number; revision: number; libraryId?: string };
type BackupStatus =
  { status: "loading" | "error" } | { status: "loaded"; generatedAt: string | null };

const maintenanceDate = new Intl.DateTimeFormat("de-DE", {
  dateStyle: "medium",
  timeStyle: "short",
});

function formatMaintenanceDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : maintenanceDate.format(date);
}

const ImagePathCleanupCard = React.memo(function ImagePathCleanupCard({
  active,
  pathCleanup,
  setPathCleanup,
}: {
  active: boolean;
  pathCleanup: ReviewedImagePathCleanupStatus | null;
  setPathCleanup: (next: ReviewedImagePathCleanupStatus) => void;
}) {
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [statusUnavailable, setStatusUnavailable] = useState(false);
  const [starting, setStarting] = useState(false);
  const [confirmRemoval, setConfirmRemoval] = useState(false);

  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    let timer: number | undefined;
    const refresh = async () => {
      try {
        const next = await fetchImagePathCleanup();
        if (cancelled) return;
        setPathCleanup(next);
        setStatusUnavailable(false);
        if (next.status === "queued" || next.status === "running") {
          timer = window.setTimeout(refresh, 1000);
        }
      } catch {
        if (!cancelled) {
          setStatusUnavailable(true);
          timer = window.setTimeout(refresh, 5000);
        }
      }
    };
    void refresh();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [active, revision, setPathCleanup]);

  const running = starting || pathCleanup?.status === "queued" || pathCleanup?.status === "running";
  const review = !pathCleanup?.scope ? pathCleanup?.review : null;
  const start = async (operation: "check" | "review" | { token: string }) => {
    if (running) return;
    setConfirmRemoval(operation === "review");
    setStarting(true);
    setError(null);
    try {
      const request =
        operation === "check"
          ? startImagePathCleanup(false)
          : operation === "review"
            ? reviewImagePathCleanup()
            : applyImagePathCleanup(operation.token);
      const next = await request;
      if (operation === "review" && (next.reason !== "manual_review" || next.scope)) {
        setError("Es läuft bereits eine andere Prüfung. Versuche es danach erneut.");
      }
      setPathCleanup(next);
      setStatusUnavailable(false);
      setRevision((current) => current + 1);
    } catch (cleanupError) {
      setError(
        cleanupError instanceof Error
          ? cleanupError.message
          : "Die Pfadprüfung konnte nicht gestartet werden.",
      );
    } finally {
      setStarting(false);
    }
  };

  let summary = "Der Status der letzten Prüfung wird geladen…";
  switch (pathCleanup?.status) {
    case "queued":
      summary = "Die Prüfung wartet, bis keine wichtigeren Hintergrundaufgaben laufen.";
      break;
    case "running":
      summary = `${countWithLabel(pathCleanup.scanned_paths, "Speicherort", "Speicherorte")} geprüft…`;
      break;
    case "completed":
      summary = `${countWithLabel(pathCleanup.scanned_paths, "Speicherort", "Speicherorte")} geprüft, ${pathCleanup.unavailable_paths.toLocaleString("de-DE")} nicht erreichbar.`;
      if (pathCleanup.reason === "manual") {
        summary += ` ${countWithLabel(pathCleanup.removed_paths, "Speicherort", "Speicherorte")} und ${countWithLabel(pathCleanup.removed_images, "Bild", "Bilder")} entfernt.`;
      }
      break;
    case "failed":
      summary =
        pathCleanup.reason === "manual" || pathCleanup.reason === "manual_review"
          ? "Die Bereinigung konnte nicht abgeschlossen werden. Prüfe die Auswirkungen erneut."
          : "Die letzte Pfadprüfung konnte nicht abgeschlossen werden.";
      break;
    case "idle":
      summary = "Noch keine Pfadprüfung in dieser Sitzung ausgeführt.";
      break;
  }
  if (pathCleanup?.scope) {
    summary = running
      ? "In der Ordnerverwaltung läuft eine Speicherortprüfung."
      : "Die letzte Prüfung betraf nur einen Bilderordner.";
  }

  return (
    <section className="settings-card">
      <h4 className="settings-card__title">Bildspeicherorte prüfen</h4>
      <p className="settings-card__copy">
        Prüfe, ob deine Originalfotos erreichbar sind. Verbinde dafür auch externe Laufwerke und
        gemeinsame Ordner.
      </p>
      <div className="settings-maintenance-status" aria-live="polite">
        {summary}
      </div>
      <div className="settings-actions">
        <button
          className="secondary-button"
          type="button"
          onClick={() => void start("check")}
          disabled={running}
        >
          {running ? "Pfadprüfung läuft…" : "Speicherorte prüfen"}
        </button>
        {Boolean(
          pathCleanup?.last_check?.unavailable_paths ||
          (!pathCleanup?.scope && pathCleanup?.unavailable_paths),
        ) && (
          <button
            className="secondary-button"
            type="button"
            onClick={() => void start("review")}
            disabled={running}
          >
            Bereinigung prüfen
          </button>
        )}
      </div>
      {error && (
        <p className="settings-feedback settings-feedback--error" role="alert">
          {error}
        </p>
      )}
      {statusUnavailable && !error && (
        <p className="settings-feedback settings-feedback--error" role="alert">
          Der Stand der Pfadprüfung konnte nicht geladen werden.
        </p>
      )}
      {active && confirmRemoval && (
        <ImagePathCleanupPreviewDialog
          busy={running}
          review={review}
          error={
            error ||
            (pathCleanup?.status === "failed" ? "Die Vorschau konnte nicht erstellt werden." : null)
          }
          onClose={() => setConfirmRemoval(false)}
          onConfirm={(token) => void start({ token })}
        />
      )}
    </section>
  );
});

const SettingsPage: React.FC<{
  active: boolean;
  activeSection?: SettingsSection;
  sharedLibrary: SharedLibraryController;
  onNavigateSection: (section: SettingsSection) => void;
}> = ({ active, activeSection, sharedLibrary, onNavigateSection }) => {
  const {
    mode: themeMode,
    setMode: setThemeMode,
    saveFailed: themeSaveFailed,
    retrySave: retryThemeSave,
    adoptPersistedSettings,
  } = useTheme();
  const { retry: retryPreferences } = useUiPreferences();
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const settingsEpoch = useRef(0);
  const settingsLibraryId = useRef<string>();
  const expectedSettingsLibraryId = useRef<string>();
  const hydrateThemeOnLoad = useRef(false);
  const localRestoreInFlight = useRef(false);
  const recoveredLibraryPending = useRef(false);
  const [cachePolicyRevision, setCachePolicyRevision] = useState(0);
  const [cachePolicySaving, setCachePolicySaving] = useState(false);
  const [strictnessInput, setStrictnessInput] = useState("0.50");
  const [filenameBlockSeparatorInput, setFilenameBlockSeparatorInput] = useState(" ");
  const [personJoinerInput, setPersonJoinerInput] = useState(", ");
  const [nameFormInput, setNameFormInput] = useState<FilenamePersonNameForm>("full");
  const [fileLogLevelInput, setFileLogLevelInput] =
    useState<AppSettings["file_log_level"]>("ERROR");
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [isSavingClustering, setIsSavingClustering] = useState(false);
  const [clusteringSaveState, setClusteringSaveState] = useState<"saved" | "pending" | "error">(
    "saved",
  );
  const [isAutoTuning, setIsAutoTuning] = useState(false);
  const [isReclustering, setIsReclustering] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [isImporting, setIsImporting] = useState(false);
  const [isInspectingBackup, setIsInspectingBackup] = useState(false);
  const [pendingRestore, setPendingRestore] = useState<{
    file: File;
    preview: RestorePreview;
    activity: ReturnType<typeof beginOperationActivity>;
  } | null>(null);
  const [restoreBackupAvailable, setRestoreBackupAvailable] = useState(false);
  const [backupStatus, setBackupStatus] = useState<BackupStatus>({ status: "loading" });
  const [backupStatusRevision, setBackupStatusRevision] = useState(0);
  const [backupFeedback, setBackupFeedback] = useState<{
    text: string;
    error?: boolean;
    path?: string;
    activityId?: string;
  } | null>(null);
  const [pathCleanup, setPathCleanup] = useState<ReviewedImagePathCleanupStatus | null>(null);
  const backupInFlight = useRef(false);
  const backupActionDisabled =
    isExporting ||
    isImporting ||
    isInspectingBackup ||
    isSaving ||
    isSavingClustering ||
    isAutoTuning ||
    cachePolicySaving ||
    pendingRestore !== null;
  const [isCheckingUpdates, setIsCheckingUpdates] = useState(false);
  const lastUbuntuUpdate = useUbuntuUpdateOutcome(active);
  const [feedback, setFeedback] = useState<
    Partial<Record<FeedbackArea, { text: string; error: boolean }>>
  >({});
  const [filenameFeedback, setFilenameFeedback] = useState<{ text: string; error: boolean } | null>(
    null,
  );
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const focusSection = useRef<SettingsSection>();
  const strictnessSaveTimerRef = useRef<number | null>(null);
  const strictnessRevisionRef = useRef(0);
  const pendingStrictnessRef = useRef<StrictnessSave | null>(null);
  const strictnessSaveInFlightRef = useRef(false);
  const queuedStrictnessRef = useRef<StrictnessSave | null>(null);
  const suffixPreview = buildSuffixFormatPreview(
    filenameBlockSeparatorInput,
    personJoinerInput,
    nameFormInput,
  );
  const [sampleFirst, sampleSecond] = sampleNames(nameFormInput);
  const missingBlockSeparator = filenameBlockSeparatorInput.length === 0;
  const invalidBlockSeparator =
    missingBlockSeparator || hasInvalidFilenameCharacters(filenameBlockSeparatorInput);
  const invalidPersonJoiner = hasInvalidFilenameCharacters(personJoinerInput);
  const filenameFormatChanged =
    settings !== null &&
    (filenameBlockSeparatorInput !== settings.filename_person_block_separator ||
      personJoinerInput !== settings.filename_person_joiner ||
      nameFormInput !== (settings.filename_person_name_form ?? "full"));
  const canSaveFilenameFormat =
    filenameFormatChanged && !invalidBlockSeparator && !invalidPersonJoiner && !isSaving;
  const [settingsLoadError, setSettingsLoadError] = useState<{
    text: string;
    recoveryRequired: boolean;
  } | null>(null);
  const [settingsLoadAttempt, setSettingsLoadAttempt] = useState(0);
  const settingsPageRef = useRef<HTMLDivElement>(null);
  const [confirmRecluster, setConfirmRecluster] = useState(false);
  const reclusterButtonRef = useRef<HTMLButtonElement>(null);
  const [selectedSection, setSelectedSection] = useState<SettingsSection>(
    activeSection ?? "darstellung",
  );
  const [taskSearch, setTaskSearch] = useState("");
  const [taskSearchOpen, setTaskSearchOpen] = useState(false);
  const taskWords = taskSearch.toLocaleLowerCase("de").trim().split(/\s+/).filter(Boolean);
  const taskMatches = SETTINGS_TASKS.filter(({ label, keywords }) =>
    taskWords.every((word) => `${label.toLocaleLowerCase("de")} ${keywords}`.includes(word)),
  );
  const sharedMaintenanceAvailable =
    sharedLibrary.resource?.available !== false &&
    Boolean(sharedLibrary.resource || sharedLibrary.readError);
  const logLevelChanged = settings !== null && fileLogLevelInput !== settings.file_log_level;

  const applyLoadedSettings = useCallback(
    (data: AppSettings) => {
      if (recoveredLibraryPending.current) {
        recoveredLibraryPending.current = false;
        publishWorkspaceLibraryId(data.library_id);
        retryPreferences();
      }
      settingsLibraryId.current = data.library_id;
      setSettings(data);
      setStrictnessInput(data.clustering_strictness.toFixed(2));
      setFilenameBlockSeparatorInput(data.filename_person_block_separator);
      setPersonJoinerInput(data.filename_person_joiner);
      setNameFormInput(data.filename_person_name_form ?? "full");
      setFileLogLevelInput(data.file_log_level);
    },
    [retryPreferences],
  );

  const invalidateSettingsDrafts = useCallback(() => {
    settingsEpoch.current += 1;
    setPathCleanup(null);
    strictnessRevisionRef.current += 1;
    if (strictnessSaveTimerRef.current !== null)
      window.clearTimeout(strictnessSaveTimerRef.current);
    strictnessSaveTimerRef.current = null;
    pendingStrictnessRef.current = null;
    queuedStrictnessRef.current = null;
    setClusteringSaveState("saved");
    setIsSavingClustering(false);
    setIsSaving(false);
    setIsAutoTuning(false);
    setFeedback({});
    setFilenameFeedback(null);
  }, []);

  const goToSection = (section: SettingsSection, focusHeading: boolean) => {
    if (activeSection === section) {
      const group = document.getElementById(`settings-${section}`);
      group?.scrollIntoView({ block: "start" });
      if (focusHeading) {
        const heading = group?.matches("h2, h3, h4")
          ? group
          : group?.querySelector<HTMLElement>("h2, h3, h4");
        heading?.focus({ preventScroll: true });
      }
      return;
    }
    focusSection.current = focusHeading ? section : undefined;
    onNavigateSection(section);
  };

  const closeTaskSearch = () => {
    setTaskSearch("");
    setTaskSearchOpen(false);
  };
  const openTaskMatch = (section: SettingsSection) => {
    closeTaskSearch();
    window.requestAnimationFrame(() => goToSection(section, true));
  };

  const report = (area: FeedbackArea, text?: string, error = false) => {
    setFeedback((current) => ({ ...current, [area]: text ? { text, error } : undefined }));
  };

  const sectionFeedback = (area: FeedbackArea) => {
    const result = feedback[area];
    return (
      result && (
        <p
          className={
            result.error ? "settings-feedback settings-feedback--error" : "settings-feedback"
          }
          role={result.error ? "alert" : "status"}
        >
          {result.text}
        </p>
      )
    );
  };

  useEffect(() => {
    let active = true;
    void hasRestoreBackup()
      .then((available) => {
        if (active) setRestoreBackupAvailable(available);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    void fetchLibraryExportStatus()
      .then(({ generated_at }) => {
        if (!cancelled) setBackupStatus({ status: "loaded", generatedAt: generated_at });
      })
      .catch(() => {
        if (!cancelled) setBackupStatus({ status: "error" });
      });
    return () => {
      cancelled = true;
    };
  }, [active, backupStatusRevision]);

  useEffect(() => {
    let cancelled = false;
    const epoch = settingsEpoch.current;
    setIsLoading(true);
    setSettingsLoadError(null);

    fetchSettings()
      .then((data) => {
        if (cancelled || epoch !== settingsEpoch.current) return;
        if (
          expectedSettingsLibraryId.current &&
          data.library_id !== expectedSettingsLibraryId.current
        ) {
          throw new Error("Die Bibliothek wurde erneut gewechselt. Lade die Einstellungen neu.");
        }
        applyLoadedSettings(data);
        if (hydrateThemeOnLoad.current) {
          hydrateThemeOnLoad.current = false;
          adoptPersistedSettings(data);
        }
      })
      .catch((loadError) => {
        if (cancelled || epoch !== settingsEpoch.current) return;
        setSettingsLoadError({
          text:
            loadError instanceof Error
              ? loadError.message
              : "Die Einstellungen konnten nicht geladen werden.",
          recoveryRequired: loadError instanceof LibraryRecoveryRequired,
        });
      })
      .finally(() => {
        if (!cancelled && epoch === settingsEpoch.current) setIsLoading(false);
      });

    return () => {
      cancelled = true;
      if (strictnessSaveTimerRef.current !== null) {
        window.clearTimeout(strictnessSaveTimerRef.current);
      }
    };
  }, [settingsLoadAttempt, applyLoadedSettings, adoptPersistedSettings]);

  useEffect(
    () =>
      subscribeToTopic<{ reason?: string; library_id?: string }>("clusters", (update) => {
        if (
          update.reason !== "database_import" ||
          localRestoreInFlight.current ||
          (update.library_id && update.library_id === settingsLibraryId.current)
        )
          return;
        expectedSettingsLibraryId.current = update.library_id;
        hydrateThemeOnLoad.current = true;
        invalidateSettingsDrafts();
        setPendingRestore(null);
        setBackupFeedback(null);
        setSettingsLoadAttempt((attempt) => attempt + 1);
        void hasRestoreBackup()
          .then(setRestoreBackupAvailable)
          .catch(() => {});
      }),
    [invalidateSettingsDrafts],
  );

  useEffect(() => {
    if (isLoading) return;
    const animationFrame = window.requestAnimationFrame(() => {
      const targetId = activeSection ? `settings-${activeSection}` : "settings-start";
      const target = document.getElementById(targetId);
      if (!target || target.closest("[inert]")) return;
      target.scrollIntoView({ block: "start" });
      if (
        activeSection &&
        (focusSection.current === activeSection ||
          ["speicherorte", "inhaltssuche", "modelle", "sicherung", "archivkorrektur"].includes(
            activeSection,
          ))
      ) {
        focusSection.current = undefined;
        (target.matches("h2, h3, h4")
          ? target
          : target.querySelector<HTMLElement>("h2, h3, h4")
        )?.focus({
          preventScroll: true,
        });
      }
    });
    return () => window.cancelAnimationFrame(animationFrame);
  }, [activeSection, isLoading]);

  useEffect(() => {
    const page = settingsPageRef.current;
    const scroller = page?.closest<HTMLElement>(".page-content");
    if (!active || isLoading || !page || !scroller) return;
    const sections = SETTINGS_NAV_ITEMS.flatMap(({ section }) => {
      const element = page.querySelector<HTMLElement>(`#settings-${section}`);
      return element ? [{ section, element }] : [];
    });
    let frame: number | undefined;
    const update = () => {
      frame = undefined;
      const scrollerTop = scroller.getBoundingClientRect().top;
      let visible: SettingsSection = "darstellung";
      for (const { section, element } of sections) {
        // A section scrolled into view rests below the sticky switcher (its scroll margin), so that
        // resting place counts as "reached" even when it lies further down than the default band.
        const margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0;
        const threshold =
          scrollerTop + Math.max(Math.min(96, scroller.clientHeight / 4), margin + 8);
        if (element.getBoundingClientRect().top > threshold) break;
        visible = section;
      }
      const scrollRange = scroller.scrollHeight - scroller.clientHeight;
      if (scrollRange > 2 && scroller.scrollTop >= scrollRange - 2) {
        visible = sections[sections.length - 1]?.section ?? visible;
      }
      setSelectedSection(visible);
    };
    const measure = () => {
      frame ??= window.requestAnimationFrame(update);
    };
    const resize = new ResizeObserver(measure);
    resize.observe(page);
    resize.observe(scroller);
    scroller.addEventListener("scroll", measure, { passive: true });
    measure();
    return () => {
      if (frame !== undefined) window.cancelAnimationFrame(frame);
      resize.disconnect();
      scroller.removeEventListener("scroll", measure);
    };
  }, [active, isLoading]);

  const persistStrictness = async (save: StrictnessSave) => {
    if (strictnessSaveInFlightRef.current) {
      queuedStrictnessRef.current = save;
      return;
    }
    const { value, revision, libraryId } = save;
    strictnessSaveInFlightRef.current = true;
    setIsSavingClustering(true);
    setClusteringSaveState("pending");
    try {
      const next = await updateSettings(
        {
          clustering_strictness: value,
        },
        libraryId,
      );
      if (strictnessRevisionRef.current === revision) {
        setSettings(next);
        setClusteringSaveState("saved");
      }
    } catch (saveError) {
      if (strictnessRevisionRef.current === revision) {
        setClusteringSaveState("error");
        report(
          "erkennung",
          saveError instanceof Error
            ? saveError.message
            : "Die Einstellung für die Gruppierung konnte nicht gespeichert werden.",
          true,
        );
      }
    } finally {
      strictnessSaveInFlightRef.current = false;
      const queued = queuedStrictnessRef.current;
      queuedStrictnessRef.current = null;
      if (queued) {
        void persistStrictness(queued);
      } else if (strictnessRevisionRef.current === revision) {
        setIsSavingClustering(false);
      }
    }
  };

  const scheduleStrictnessSave = (value: string) => {
    if (localRestoreInFlight.current) return;
    setStrictnessInput(value);
    report("erkennung");
    setClusteringSaveState("pending");
    strictnessRevisionRef.current += 1;
    const revision = strictnessRevisionRef.current;
    const save = { value: Number(value), revision, libraryId: settingsLibraryId.current };
    pendingStrictnessRef.current = save;
    if (strictnessSaveTimerRef.current !== null) {
      window.clearTimeout(strictnessSaveTimerRef.current);
    }
    strictnessSaveTimerRef.current = window.setTimeout(() => {
      strictnessSaveTimerRef.current = null;
      pendingStrictnessRef.current = null;
      void persistStrictness(save);
    }, 300);
  };

  const flushStrictnessSave = () => {
    const pending = pendingStrictnessRef.current;
    if (!pending) return;
    if (strictnessSaveTimerRef.current !== null) {
      window.clearTimeout(strictnessSaveTimerRef.current);
      strictnessSaveTimerRef.current = null;
    }
    pendingStrictnessRef.current = null;
    void persistStrictness(pending);
  };

  const handleResetStrictness = () => {
    if (!settings || localRestoreInFlight.current) return;
    const value = settings.clustering_strictness_default;
    if (strictnessSaveTimerRef.current !== null) {
      window.clearTimeout(strictnessSaveTimerRef.current);
      strictnessSaveTimerRef.current = null;
    }
    pendingStrictnessRef.current = null;
    strictnessRevisionRef.current += 1;
    const revision = strictnessRevisionRef.current;
    setStrictnessInput(value.toFixed(2));
    report("erkennung");
    void persistStrictness({ value, revision, libraryId: settingsLibraryId.current });
  };

  const handleAutoTuneThreshold = async () => {
    if (localRestoreInFlight.current) return;
    const epoch = settingsEpoch.current;
    if (strictnessSaveTimerRef.current !== null) {
      window.clearTimeout(strictnessSaveTimerRef.current);
      strictnessSaveTimerRef.current = null;
    }
    pendingStrictnessRef.current = null;
    strictnessRevisionRef.current += 1;
    setIsAutoTuning(true);
    report("erkennung");
    try {
      const result = await autoTuneClusterThreshold(settingsLibraryId.current);
      if (epoch !== settingsEpoch.current) return;
      setStrictnessInput(result.strictness.toFixed(2));
      setSettings((current) =>
        current
          ? {
              ...current,
              cluster_distance_threshold: result.threshold,
              clustering_strictness: result.strictness,
              clustering_profile: result.profile,
            }
          : current,
      );
      setClusteringSaveState("saved");
      report(
        "erkennung",
        `Die passende Einstellung wurde aus ${result.person_count} bestätigten Personen ermittelt und gespeichert. ` +
          "Mit „Gesichtsgruppen jetzt neu ordnen“ wendest du sie auch auf vorhandene Gesichter an.",
      );
    } catch (tuneError) {
      if (epoch !== settingsEpoch.current) return;
      report(
        "erkennung",
        tuneError instanceof Error
          ? tuneError.message
          : "Die Einstellung für die Gruppierung konnte nicht automatisch optimiert werden.",
        true,
      );
    } finally {
      if (epoch === settingsEpoch.current) setIsAutoTuning(false);
    }
  };

  const handleRecluster = async () => {
    setIsReclustering(true);
    report("erkennung");
    try {
      const { scheduled, status } = await reclusterAllFaces();
      report(
        "erkennung",
        !scheduled
          ? "Es sind keine Gesichter vorhanden, die neu geordnet werden könnten."
          : status === "queued"
            ? "Das Neu-Ordnen ist eingeplant und startet automatisch, sobald der laufende Import abgeschlossen ist."
            : "Die Gesichtsgruppen werden jetzt neu geordnet.",
      );
    } catch (reclusterError) {
      report(
        "erkennung",
        reclusterError instanceof Error
          ? reclusterError.message
          : "Die Gesichtsgruppen konnten nicht neu geordnet werden.",
        true,
      );
    } finally {
      setIsReclustering(false);
    }
  };

  const handleSaveSuffixFormat = async () => {
    if (!canSaveFilenameFormat || localRestoreInFlight.current) return;
    const epoch = settingsEpoch.current;
    setIsSaving(true);
    setFilenameFeedback(null);
    try {
      const next = await updateSettings(
        {
          filename_person_block_separator: filenameBlockSeparatorInput,
          filename_person_joiner: personJoinerInput,
          filename_person_name_form: nameFormInput,
        },
        settingsLibraryId.current,
      );
      if (epoch !== settingsEpoch.current) return;
      setSettings(next);
      setFilenameBlockSeparatorInput(next.filename_person_block_separator);
      setPersonJoinerInput(next.filename_person_joiner);
      setNameFormInput(next.filename_person_name_form ?? "full");
      setFilenameFeedback({
        text: "Einstellungen für Personennamen im Dateinamen gespeichert.",
        error: false,
      });
    } catch (saveError) {
      if (epoch !== settingsEpoch.current) return;
      setFilenameFeedback({
        text:
          saveError instanceof Error
            ? saveError.message
            : "Die Dateinamen-Einstellungen konnten nicht gespeichert werden.",
        error: true,
      });
    } finally {
      if (epoch === settingsEpoch.current) setIsSaving(false);
    }
  };

  const handleSaveLogLevel = async () => {
    if (localRestoreInFlight.current) return;
    const epoch = settingsEpoch.current;
    setIsSaving(true);
    report("protokoll");
    try {
      const next = await updateSettings(
        {
          file_log_level: fileLogLevelInput,
        },
        settingsLibraryId.current,
      );
      if (epoch !== settingsEpoch.current) return;
      setSettings(next);
      setFileLogLevelInput(next.file_log_level);
      report("protokoll", "Detailgrad des Fehlerprotokolls gespeichert.");
    } catch (saveError) {
      if (epoch !== settingsEpoch.current) return;
      report(
        "protokoll",
        saveError instanceof Error
          ? saveError.message
          : "Der Detailgrad des Fehlerprotokolls konnte nicht gespeichert werden.",
        true,
      );
    } finally {
      if (epoch === settingsEpoch.current) setIsSaving(false);
    }
  };

  const handleAutomaticUpdateChecks = async (enabled: boolean) => {
    if (localRestoreInFlight.current) return;
    const epoch = settingsEpoch.current;
    setIsSaving(true);
    report("updates");
    try {
      const next = await updateSettings(
        { automatic_update_checks: enabled },
        settingsLibraryId.current,
      );
      if (epoch !== settingsEpoch.current) return;
      setSettings(next);
      window.dispatchEvent(
        new CustomEvent("face-manager:update-check-setting", { detail: enabled }),
      );
      report(
        "updates",
        enabled
          ? "Die stündliche Update-Prüfung ist aktiviert."
          : "Die automatische Update-Prüfung ist deaktiviert.",
      );
    } catch (saveError) {
      if (epoch !== settingsEpoch.current) return;
      report(
        "updates",
        saveError instanceof Error
          ? saveError.message
          : "Update-Einstellung konnte nicht gespeichert werden.",
        true,
      );
    } finally {
      if (epoch === settingsEpoch.current) setIsSaving(false);
    }
  };

  const handleManualUpdateCheck = async () => {
    setIsCheckingUpdates(true);
    report("updates");
    try {
      const update = await checkForUpdates(true);
      if (update.update_available) {
        window.dispatchEvent(new CustomEvent("face-manager:update-available", { detail: update }));
      }
      report(
        "updates",
        update.update_available
          ? `Face Manager ${update.latest_version} ist verfügbar. Der Hinweis erscheint oben in der Anwendung.`
          : `Face Manager ${update.current_version} ist aktuell.`,
      );
    } catch (checkError) {
      report(
        "updates",
        checkError instanceof Error ? checkError.message : "Update-Prüfung fehlgeschlagen.",
        true,
      );
    } finally {
      setIsCheckingUpdates(false);
    }
  };

  const handleExport = async (previous = false) => {
    if (backupInFlight.current || pendingRestore) return;
    backupInFlight.current = true;
    setIsExporting(true);
    const desktop = nativeBackup();
    const preparation = previous
      ? "Die vorherige Bibliothek wird zum Download vorbereitet …"
      : "Eine Kopie der Bibliothek wird erstellt …";
    const activity = beginOperationActivity({
      title: previous ? "Vorherige Bibliothek exportieren" : "Bibliothek sichern",
      summary: desktop?.save_library_backup ? undefined : preparation,
      target: { page: "settings", settingsSection: "sicherung" },
      linkLabel: "Sicherung ansehen",
    });
    setBackupFeedback({
      text: desktop?.save_library_backup
        ? "Speicherort im Desktopdialog auswählen. Danach wird die Sicherung gespeichert."
        : preparation,
      activityId: desktop?.save_library_backup ? undefined : activity.id,
    });
    try {
      if (desktop?.save_library_backup) {
        const result = await desktop.save_library_backup(previous);
        if (result.status === "error") throw new Error(result.message);
        if (result.status === "cancelled") {
          activity.dismiss();
          setBackupFeedback({ text: "Speichern abgebrochen." });
          return;
        }
        const subject = previous ? "Die vorherige Bibliothek" : "Die Sicherung";
        activity.complete(`${subject} wurde gespeichert.`);
        setBackupFeedback({
          text: `${subject} wurde gespeichert unter „${result.path}“.`,
          path: result.path,
          activityId: activity.id,
        });
      } else if (previous) {
        saveDatabaseBlob(await downloadRestoreBackup(), "face-manager-vorherige-bibliothek.sqlite");
        activity.complete("Der Download der vorherigen Bibliothek wurde gestartet.");
        setBackupFeedback({
          text: "Der Download der vorherigen Bibliothek wurde gestartet.",
          activityId: activity.id,
        });
      } else {
        saveDatabaseBlob(await exportDatabase(), "face-manager-database.sqlite");
        activity.complete("Der Download der Sicherung wurde gestartet.");
        setBackupFeedback({
          text: "Der Sicherungsexport wurde erstellt. Der Download wurde gestartet.",
          activityId: activity.id,
        });
      }
      if (!previous) setBackupStatusRevision((revision) => revision + 1);
    } catch (exportError) {
      activity.fail("Die Sicherungsdatei konnte nicht bereitgestellt werden.");
      setBackupFeedback({
        error: true,
        activityId: activity.id,
        text:
          exportError instanceof Error
            ? exportError.message
            : previous
              ? "Die vorherige Bibliothek konnte nicht heruntergeladen werden."
              : "Die Sicherung konnte nicht erstellt werden.",
      });
    } finally {
      backupInFlight.current = false;
      setIsExporting(false);
    }
  };

  const handleImportClick = () => {
    if (!backupInFlight.current) fileInputRef.current?.click();
  };

  const handleImportChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file || backupInFlight.current) return;
    const epoch = settingsEpoch.current;

    backupInFlight.current = true;
    setIsInspectingBackup(true);
    const activity = beginOperationActivity({
      title: "Sicherung prüfen",
      summary: "Die ausgewählte Sicherung wird geprüft …",
      target: { page: "settings", settingsSection: "sicherung" },
      linkLabel: "Sicherung ansehen",
    });
    setBackupFeedback({
      text: "Die ausgewählte Sicherung wird geprüft …",
      activityId: activity.id,
    });
    try {
      const preview = await previewDatabaseRestore(file);
      if (epoch !== settingsEpoch.current) {
        activity.dismiss();
        return;
      }
      activity.attention(
        "Die Sicherung ist geprüft. Die Wiederherstellung muss noch bestätigt werden.",
      );
      setPendingRestore({ file, preview, activity });
      setBackupFeedback(null);
    } catch (previewError) {
      if (epoch !== settingsEpoch.current) {
        activity.dismiss();
        return;
      }
      activity.fail("Die ausgewählte Sicherung konnte nicht geprüft werden.");
      setBackupFeedback({
        error: true,
        activityId: activity.id,
        text:
          previewError instanceof Error
            ? previewError.message
            : "Die Sicherung konnte nicht geprüft werden.",
      });
    } finally {
      backupInFlight.current = false;
      setIsInspectingBackup(false);
    }
  };

  const confirmRestore = async () => {
    if (!pendingRestore || backupInFlight.current) return;
    const { file, preview } = pendingRestore;
    pendingRestore.activity.dismiss();
    backupInFlight.current = true;
    localRestoreInFlight.current = true;
    setPendingRestore(null);
    setIsImporting(true);
    const activity = beginOperationActivity({
      title: "Bibliothek wiederherstellen",
      summary: "Die Bibliothek wird wiederhergestellt …",
      target: { page: "settings", settingsSection: "sicherung" },
      linkLabel: "Wiederherstellung ansehen",
    });
    setBackupFeedback({ text: "Die Bibliothek wird wiederhergestellt …", activityId: activity.id });
    try {
      const result = await importDatabase(file, preview.checksum);
      activity.complete("Die Sicherung wurde wiederhergestellt.");
      recoveredLibraryPending.current = Boolean(settingsLoadError?.recoveryRequired);
      const renameCount = result.rename_quarantined_count ?? 0;
      const restoredFeedback =
        renameCount > 0
          ? `Die Sicherung wurde wiederhergestellt. Unter Dateinamen findest du ${countWithLabel(renameCount, "offene Umbenennung", "offene Umbenennungen")} zur manuellen Prüfung.`
          : "Die Sicherung wurde wiederhergestellt.";
      setBackupFeedback({
        text: "Die Sicherung ist wiederhergestellt. Die Bibliothek wird neu geöffnet …",
        activityId: activity.id,
      });
      void hasRestoreBackup()
        .then(setRestoreBackupAvailable)
        .catch(() => {});
      invalidateSettingsDrafts();
      expectedSettingsLibraryId.current = undefined;
      try {
        const next = await fetchSettings();
        setSettingsLoadError(null);
        applyLoadedSettings(next);
        adoptPersistedSettings(next);
        setCachePolicyRevision((value) => value + 1);
        setBackupFeedback({ text: restoredFeedback, activityId: activity.id });
      } catch {
        setBackupFeedback({
          text: `${restoredFeedback} Die Bibliothek konnte noch nicht neu geöffnet werden.`,
        });
        hydrateThemeOnLoad.current = true;
        setSettingsLoadAttempt((attempt) => attempt + 1);
      }
    } catch (importError) {
      // A broken connection can lose the response after the library has already changed.
      const unknown = importError instanceof TypeError || importError instanceof SyntaxError;
      const explanation =
        "Die Verbindung wurde unterbrochen. Der Ausgang ist noch unklar. Prüfe den Bibliotheksstand, bevor du die Wiederherstellung erneut startest.";
      if (unknown) {
        activity.attention(explanation);
        setSettingsLoadAttempt((attempt) => attempt + 1);
      } else {
        activity.fail("Die Wiederherstellung konnte nicht bestätigt werden.");
      }
      setBackupFeedback({
        error: true,
        activityId: activity.id,
        text: unknown
          ? explanation
          : importError instanceof Error
            ? importError.message
            : "Die Sicherung konnte nicht wiederhergestellt werden.",
      });
    } finally {
      localRestoreInFlight.current = false;
      backupInFlight.current = false;
      setIsImporting(false);
    }
  };

  const restoreButton = (
    <button
      className="secondary-button"
      type="button"
      onClick={handleImportClick}
      disabled={backupActionDisabled}
    >
      {isImporting ? "Wird wiederhergestellt…" : "Sicherung wiederherstellen"}
    </button>
  );
  const restoreInput = (
    <input
      ref={fileInputRef}
      type="file"
      accept=".sqlite,.db,application/octet-stream"
      hidden
      onChange={handleImportChange}
    />
  );
  const restoreFeedback = backupFeedback && (
    <>
      <p
        className={
          backupFeedback.error ? "settings-feedback settings-feedback--error" : "settings-feedback"
        }
        role={backupFeedback.error ? "alert" : "status"}
      >
        {backupFeedback.text}
      </p>
      <OpenPathFolder path={backupFeedback.path} isFile label="Sicherungsordner öffnen" />
      <OperationActivityLink activityId={backupFeedback.activityId} />
    </>
  );

  return (
    <div className="settings-page" ref={settingsPageRef}>
      <div className="settings-page__header" id="settings-start">
        <div>
          <h1 className="settings-page__title">Einstellungen</h1>
        </div>
      </div>
      {active &&
        taskSearchOpen &&
        createPortal(
          <div
            className="modal-backdrop"
            onMouseDown={(event) => {
              if (event.currentTarget === event.target) closeTaskSearch();
            }}
          >
            <DialogFrame
              title="Einstellungen finden"
              className="settings-task-search"
              onClose={closeTaskSearch}
            >
              <input
                type="search"
                aria-label="Einstellungen finden"
                placeholder="z. B. Sicherung oder Vorschau"
                value={taskSearch}
                data-initial-focus
                onChange={(event) => setTaskSearch(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && taskWords.length && taskMatches.length === 1) {
                    event.preventDefault();
                    openTaskMatch(taskMatches[0].section);
                  }
                }}
              />
              {taskWords.length > 0 &&
                (taskMatches.length ? (
                  <ul aria-label="Passende Einstellungen">
                    {taskMatches.map(({ section, label }) => (
                      <li key={section}>
                        <button
                          className="settings-nav__link"
                          type="button"
                          onClick={() => openTaskMatch(section)}
                        >
                          {label}
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p role="status">Keine passende Einstellung gefunden.</p>
                ))}
              <footer>
                <button type="button" className="secondary-button" onClick={closeTaskSearch}>
                  Schließen
                </button>
              </footer>
            </DialogFrame>
          </div>,
          document.body,
        )}

      {isLoading ? (
        <div className="settings-card" role="status">
          Lade Einstellungen…
        </div>
      ) : settingsLoadError ? (
        <div className="settings-card">
          <p role="alert">{settingsLoadError.text}</p>
          {settingsLoadError.recoveryRequired && (
            <p className="settings-card__copy">
              Wähle eine intakte Bibliothekssicherung und prüfe die Vorschau, um die Bibliothek
              wieder zu öffnen.
            </p>
          )}
          <div className="settings-actions">
            {settingsLoadError.recoveryRequired && restoreButton}
            <button
              className="primary-button"
              type="button"
              onClick={() => setSettingsLoadAttempt((value) => value + 1)}
            >
              Erneut versuchen
            </button>
          </div>
          {restoreFeedback}
          {settingsLoadError.recoveryRequired && restoreInput}
        </div>
      ) : (
        <div className="settings-layout">
          <div className="settings-navigation">
            <button
              type="button"
              className="secondary-button settings-navigation__search"
              aria-label="Einstellungen finden"
              aria-haspopup="dialog"
              title="Einstellungen finden"
              onClick={() => setTaskSearchOpen(true)}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.7"
                aria-hidden="true"
              >
                <circle cx="10.5" cy="10.5" r="6.25" />
                <path d="m15 15 4.5 4.5" strokeLinecap="round" />
              </svg>
              <span>Einstellungen finden</span>
            </button>
            <label className="settings-compact-navigation">
              <span>Einstellungsbereich</span>
              <select
                className="app-select settings-select-input"
                data-help-anchor="maintenance"
                value={selectedSection}
                onChange={(event) => {
                  const item = SETTINGS_NAV_ITEMS.find(
                    ({ section }) => section === event.target.value,
                  );
                  if (item) goToSection(item.section, false);
                }}
              >
                {SETTINGS_NAV_ITEMS.map(({ section, label, advanced }) => (
                  <option key={section} value={section}>
                    {advanced ? `${label} (${ADVANCED_LABEL.toLowerCase()})` : label}
                  </option>
                ))}
              </select>
            </label>
            <nav className="settings-nav" aria-label="Bereiche">
              {SETTINGS_NAV_ITEMS.map((item) => (
                <button
                  key={item.section}
                  data-help-anchor={item.section === "daten" ? "maintenance" : undefined}
                  type="button"
                  className="settings-nav__link"
                  aria-current={selectedSection === item.section ? "location" : undefined}
                  onClick={() => goToSection(item.section, true)}
                >
                  {item.label}
                  {item.advanced && <span className="settings-advanced-tag">{ADVANCED_LABEL}</span>}
                </button>
              ))}
            </nav>
          </div>

          <div className="settings-sections">
            <section className="settings-group" id="settings-darstellung">
              <header className="settings-group__header">
                <h2 tabIndex={-1}>Darstellung</h2>
              </header>
              <div className="settings-group__cards">
                <section className="settings-card">
                  <h2 className="settings-card__title">Darstellung auswählen</h2>
                  <p className="settings-card__copy">
                    Wähle das Erscheinungsbild. Im Modus „System“ übernimmt Face Manager automatisch
                    die Einstellung des Betriebssystems.
                  </p>

                  <div
                    className="settings-theme-options"
                    role="radiogroup"
                    aria-label="Darstellung"
                  >
                    {THEME_OPTIONS.map((option) => (
                      <label
                        key={option.value}
                        className={
                          themeMode === option.value
                            ? "settings-theme-option settings-theme-option--active"
                            : "settings-theme-option"
                        }
                      >
                        <input
                          type="radio"
                          name="settings-theme"
                          checked={themeMode === option.value}
                          aria-label={option.label}
                          aria-describedby={`settings-theme-${option.value}-description`}
                          onChange={() => setThemeMode(option.value)}
                        />
                        <strong>{option.label}</strong>
                        <span id={`settings-theme-${option.value}-description`}>
                          {option.description}
                        </span>
                      </label>
                    ))}
                  </div>
                  <HolidayLookSettings />
                  <AccentSettings />
                  {themeSaveFailed ? (
                    <div className="settings-feedback settings-feedback--error">
                      <p role="alert">
                        Die Darstellung wurde geändert. Die Auswahl konnte nicht gespeichert werden.
                      </p>
                      <button className="secondary-button" type="button" onClick={retryThemeSave}>
                        Erneut speichern
                      </button>
                    </div>
                  ) : (
                    <p className="settings-card__copy">
                      Die Auswahl gilt sofort und wird automatisch gespeichert.
                    </p>
                  )}
                </section>
              </div>
            </section>

            <section className="settings-group" id="settings-dateinamen">
              <header className="settings-group__header">
                <h2 tabIndex={-1}>Dateinamen</h2>
                <p>
                  Lege fest, wie zugeordnete Personennamen in den Dateinamenvorschlägen erscheinen.
                </p>
              </header>
              <div className="settings-group__cards">
                <section className="settings-card">
                  <h2 className="settings-card__title">Benennungsschema</h2>
                  <p className="settings-card__copy">
                    Speichere die Regel für künftige Vorschläge. Welche Fotos du umbenennst,
                    entscheidest du anschließend in der Dateinamen-Ansicht.
                  </p>

                  <section
                    className="filename-rule-card filename-rule-card--name"
                    aria-labelledby="filename-rule-name"
                  >
                    <header className="filename-rule-card__header">
                      <div>
                        <h3 id="filename-rule-name">Welcher Name?</h3>
                        <p>
                          Wähle, welche Namensform in den Dateinamen steht. Jede Person behält dabei
                          ihren vollständigen Namen.
                        </p>
                      </div>
                    </header>
                    <div
                      className="settings-format-presets"
                      role="group"
                      aria-label="Namensform im Dateinamen"
                    >
                      {NAME_FORM_OPTIONS.map((option) => (
                        <button
                          key={option.value}
                          className={
                            nameFormInput === option.value
                              ? "settings-format-preset settings-format-preset--active"
                              : "settings-format-preset"
                          }
                          type="button"
                          disabled={isSaving}
                          aria-pressed={nameFormInput === option.value}
                          aria-describedby={`filename-name-form-${option.value}`}
                          onClick={() => {
                            setNameFormInput(option.value);
                            setFilenameFeedback(null);
                          }}
                        >
                          <strong>{option.label}</strong>
                          <code id={`filename-name-form-${option.value}`}>
                            {sampleNames(option.value)[0]}
                          </code>
                        </button>
                      ))}
                    </div>
                    <small>
                      {
                        NAME_FORM_OPTIONS.find((option) => option.value === nameFormInput)
                          ?.description
                      }
                      {nameFormInput !== "full" &&
                        " Gleiche Namen im selben Foto werden mit dem Nachnamen unterschieden."}
                    </small>
                  </section>

                  <div className="filename-rule-grid">
                    <section className="filename-rule-card" aria-labelledby="filename-rule-start">
                      <header className="filename-rule-card__header">
                        <div>
                          <h3 id="filename-rule-start">Zwischen Dateiname und Namen</h3>
                          <p>Wähle die Trennung zwischen dem Dateinamen und der ersten Person.</p>
                        </div>
                      </header>
                      <div
                        className="filename-rule-card__formula"
                        aria-label="Position der Einstellung"
                      >
                        <span>Originalname</span>
                        <strong title="Verwendete Trennung">
                          {visibleSeparator(filenameBlockSeparatorInput)}
                        </strong>
                        <span>{sampleFirst}</span>
                      </div>
                      <div
                        className="settings-format-presets"
                        aria-label="Beginn des Personen-Anhangs"
                      >
                        {FILENAME_TO_NAMES_SEPARATOR_PRESETS.map((preset) => (
                          <button
                            key={`${preset.label}-${preset.value}`}
                            className={
                              filenameBlockSeparatorInput === preset.value
                                ? "settings-format-preset settings-format-preset--active"
                                : "settings-format-preset"
                            }
                            type="button"
                            disabled={isSaving}
                            aria-pressed={filenameBlockSeparatorInput === preset.value}
                            onClick={() => {
                              setFilenameBlockSeparatorInput(preset.value);
                              setFilenameFeedback(null);
                            }}
                          >
                            <strong>{preset.label}</strong>
                            <code>{`Datei${preset.value}${sampleFirst}.jpg`}</code>
                          </button>
                        ))}
                      </div>
                      <label className="settings-field filename-rule-card__custom">
                        <span>Eigenes Zeichen oder eigener Text</span>
                        <input
                          className="settings-number-input settings-text-input"
                          type="text"
                          value={filenameBlockSeparatorInput}
                          disabled={isSaving}
                          aria-invalid={invalidBlockSeparator}
                          aria-describedby={
                            invalidBlockSeparator ? "filename-rule-start-error" : undefined
                          }
                          onChange={(event) => {
                            setFilenameBlockSeparatorInput(event.target.value);
                            setFilenameFeedback(null);
                          }}
                          onKeyDown={(event) => {
                            if (
                              event.key === "Enter" &&
                              !event.nativeEvent.isComposing &&
                              !isSaving
                            ) {
                              event.preventDefault();
                              void handleSaveSuffixFormat();
                            }
                          }}
                          placeholder="z. B.  - "
                        />
                        {invalidBlockSeparator && (
                          <small
                            id="filename-rule-start-error"
                            className="settings-save-state--error"
                          >
                            {missingBlockSeparator
                              ? "Wähle mindestens ein Trennzeichen, etwa ein Leerzeichen."
                              : "Verwende gültige Zeichen für einen Dateinamen, etwa einen Bindestrich."}
                          </small>
                        )}
                      </label>
                    </section>

                    <section className="filename-rule-card" aria-labelledby="filename-rule-people">
                      <header className="filename-rule-card__header">
                        <div>
                          <h3 id="filename-rule-people">Mehrere Personen verbinden</h3>
                          <p>
                            Diese Verbindung steht zwischen den Namen, wenn mehrere Personen
                            zugeordnet sind.
                          </p>
                        </div>
                      </header>
                      <div
                        className="filename-rule-card__formula"
                        aria-label="Position der Einstellung"
                      >
                        <span>{sampleFirst}</span>
                        <strong title="Verwendete Verbindung">
                          {visibleSeparator(personJoinerInput)}
                        </strong>
                        <span>{sampleSecond}</span>
                      </div>
                      <div
                        className="settings-format-presets"
                        aria-label="Verbindung zwischen Personennamen"
                      >
                        {PERSON_NAME_JOINER_PRESETS.map((preset) => (
                          <button
                            key={`${preset.label}-${preset.value}`}
                            className={
                              personJoinerInput === preset.value
                                ? "settings-format-preset settings-format-preset--active"
                                : "settings-format-preset"
                            }
                            type="button"
                            disabled={isSaving}
                            aria-pressed={personJoinerInput === preset.value}
                            onClick={() => {
                              setPersonJoinerInput(preset.value);
                              setFilenameFeedback(null);
                            }}
                          >
                            <strong>{preset.label}</strong>
                            <code>{sampleNames(nameFormInput).join(preset.value)}</code>
                          </button>
                        ))}
                      </div>
                      <label className="settings-field filename-rule-card__custom">
                        <span>Eigenes Zeichen oder eigener Text</span>
                        <input
                          className="settings-number-input settings-text-input"
                          type="text"
                          value={personJoinerInput}
                          disabled={isSaving}
                          aria-invalid={invalidPersonJoiner}
                          aria-describedby={
                            invalidPersonJoiner ? "filename-rule-people-error" : undefined
                          }
                          onChange={(event) => {
                            setPersonJoinerInput(event.target.value);
                            setFilenameFeedback(null);
                          }}
                          onKeyDown={(event) => {
                            if (
                              event.key === "Enter" &&
                              !event.nativeEvent.isComposing &&
                              !isSaving
                            ) {
                              event.preventDefault();
                              void handleSaveSuffixFormat();
                            }
                          }}
                          placeholder="z. B. ,  oder und"
                        />
                        {invalidPersonJoiner && (
                          <small
                            id="filename-rule-people-error"
                            className="settings-save-state--error"
                          >
                            Wähle ein erlaubtes Zeichen oder Wort, etwa ein Komma oder „und“.
                          </small>
                        )}
                      </label>
                    </section>
                  </div>

                  <div className="settings-format-preview filename-format-result">
                    <span className="settings-format-preview__label">
                      Vorgeschlagener Dateiname
                    </span>
                    <code>{suffixPreview}</code>
                    <small>
                      Vorschau für den ursprünglichen Namen <code>{SAMPLE_BASENAME}</code>
                    </small>
                  </div>

                  <div className="settings-actions">
                    <button
                      className="primary-button"
                      onClick={handleSaveSuffixFormat}
                      disabled={!canSaveFilenameFormat}
                    >
                      {isSaving ? "Speichern…" : "Dateinamen-Regeln speichern"}
                    </button>
                    <button
                      className="secondary-button"
                      disabled={isSaving}
                      onClick={() => {
                        if (!settings) return;
                        setFilenameBlockSeparatorInput(
                          settings.filename_person_block_separator_default,
                        );
                        setPersonJoinerInput(settings.filename_person_joiner_default);
                        setNameFormInput(settings.filename_person_name_form_default ?? "full");
                        setFilenameFeedback(null);
                      }}
                    >
                      Standardwerte in der Vorschau
                    </button>
                  </div>
                  {filenameFormatChanged && !filenameFeedback && (
                    <small
                      className="settings-save-state settings-save-state--pending"
                      role="status"
                    >
                      Ungespeicherte Änderung
                    </small>
                  )}
                  {filenameFeedback && (
                    <p
                      className={
                        filenameFeedback.error
                          ? "settings-feedback settings-feedback--error"
                          : "settings-feedback"
                      }
                      role={filenameFeedback.error ? "alert" : "status"}
                    >
                      {filenameFeedback.text}
                    </p>
                  )}
                  <a className="rename-settings-link" href="#/dateinamen">
                    Zu den Dateinamenvorschlägen <span aria-hidden="true">→</span>
                  </a>
                </section>
              </div>
            </section>

            <section className="settings-group" id="settings-erkennung">
              <header className="settings-group__header">
                <h2 tabIndex={-1}>Erkennung und Gruppierung</h2>
                <span className="settings-advanced-tag">{ADVANCED_LABEL}</span>
                <p>Wie vorsichtig Gesichter automatisch zu Gruppen zusammengefasst werden.</p>
              </header>
              <div className="settings-group__cards">
                <section className="settings-card settings-card--clustering">
                  <div className="settings-card__title-row">
                    <h2 className="settings-card__title">{REVIEW_TERMS.groupingPrecision.label}</h2>
                    <GlossaryHint term="groupingPrecision" />
                  </div>
                  <p className="settings-card__copy">
                    Genauer trennen vermeidet falsche Zuordnungen, erzeugt aber mehr kleine
                    Gesichtsgruppen. Im Zweifel empfehlen wir die automatische Optimierung.
                  </p>

                  <div className="settings-clustering-control">
                    <label className="settings-field">
                      <span className="settings-clustering-control__label">
                        <strong>Genauigkeit</strong>
                        <output>{Math.round(Number(strictnessInput) * 100)} %</output>
                      </span>
                      <input
                        className="settings-clustering-slider"
                        type="range"
                        min="0"
                        max="1"
                        step="0.01"
                        value={strictnessInput}
                        onChange={(event) => scheduleStrictnessSave(event.target.value)}
                        onPointerUp={flushStrictnessSave}
                        onBlur={flushStrictnessSave}
                        aria-label="Genauigkeit der Gruppierung"
                        disabled={isAutoTuning}
                      />
                      <span className="settings-clustering-scale">
                        <span>Mehr zusammenfassen</span>
                        <span>Vorsichtiger trennen</span>
                      </span>
                    </label>

                    <div className="settings-clustering-actions">
                      <button
                        className="primary-button settings-auto-tune-button"
                        type="button"
                        onClick={handleAutoTuneThreshold}
                        disabled={isAutoTuning || isSavingClustering}
                        title="Passende Einstellung aus deinen bestätigten Personen und stabilen Gesichtsgruppen bestimmen"
                      >
                        {isAutoTuning ? "Optimiere…" : "Automatisch optimieren"}
                      </button>
                      <button
                        className="settings-text-button"
                        type="button"
                        onClick={handleResetStrictness}
                        disabled={isAutoTuning || isSavingClustering}
                      >
                        Standard wiederherstellen
                      </button>
                    </div>

                    <span
                      className={`settings-save-state settings-save-state--${clusteringSaveState}`}
                      role="status"
                    >
                      {clusteringSaveState === "pending"
                        ? "Änderung wird gespeichert…"
                        : clusteringSaveState === "error"
                          ? "Speichern fehlgeschlagen"
                          : "Gespeichert · Änderungen werden automatisch übernommen"}
                    </span>
                  </div>

                  {settings && (
                    <details className="settings-clustering-details">
                      <summary>Was wird dabei angepasst?</summary>
                      <p>
                        Face Manager stimmt mehrere Sicherheitsregeln gemeinsam ab: wie ähnlich
                        Gesichter sein müssen, wann eine Gesichtsgruppe zu uneinheitlich ist und
                        wann eine vorhandene Person vorgeschlagen werden darf. Unsichere Gesichter
                        bleiben weiterhin nicht zugewiesen.
                      </p>
                      <div className="settings-clustering-details__values">
                        <span>
                          Ähnlichkeit {settings.clustering_profile.neighbor_threshold.toFixed(2)}
                        </span>
                        <span>
                          Einheitlichkeit der Gruppe{" "}
                          {settings.clustering_profile.cohesion_threshold.toFixed(2)}
                        </span>
                        <span>
                          Zuordnung zu Personen{" "}
                          {settings.clustering_profile.person_anchor_threshold.toFixed(2)}
                        </span>
                        <span>
                          {Math.round(settings.clustering_profile.cluster_support_ratio * 100)} %
                          erforderliche Übereinstimmung
                        </span>
                      </div>
                    </details>
                  )}

                  <div className="settings-clustering-recluster">
                    <div>
                      <h3>Bestehende Gesichtsgruppen neu ordnen</h3>
                      <p>
                        Die Einstellung oben gilt sofort für neue Gesichter. Bereits vorhandene
                        Gruppen ändern sich erst bei einer neuen Sortierung.
                      </p>
                    </div>
                    <button
                      ref={reclusterButtonRef}
                      className="secondary-button"
                      type="button"
                      onClick={() => setConfirmRecluster(true)}
                      disabled={isReclustering || isAutoTuning || isSavingClustering}
                    >
                      {isReclustering ? "Wird gestartet…" : "Gesichtsgruppen jetzt neu ordnen"}
                    </button>
                  </div>
                  <p className="settings-clustering-recluster__note">
                    Dabei werden nicht zugewiesene Gesichter und die Untergruppen bestätigter
                    Personen geprüft. Bestätigte Personen bleiben geschützt. Nach manuellen
                    Zuordnungen läuft diese Prüfung ansonsten automatisch, sobald Face Manager
                    gerade nichts anderes verarbeitet.
                  </p>
                  {sectionFeedback("erkennung")}
                  {confirmRecluster && (
                    <ConfirmActionDialog
                      title="Gesichtsgruppen jetzt neu ordnen?"
                      confirmLabel="Jetzt neu ordnen"
                      returnFocusRef={reclusterButtonRef}
                      onClose={() => setConfirmRecluster(false)}
                      onConfirm={handleRecluster}
                    >
                      <p>
                        Das kann bei großen Bibliotheken (mehrere zehntausend Fotos) mehrere Minuten
                        bis Stunden dauern. Du kannst währenddessen weiterarbeiten. Bestätigte
                        Personen bleiben geschützt.
                      </p>
                      <p>
                        Wenn du die Neuordnung unterbrichst, indem du Gesichter zuordnest, wird sie
                        nicht von selbst neu gestartet.
                      </p>
                    </ConfirmActionDialog>
                  )}
                </section>
              </div>
            </section>

            <section className="settings-group" id="settings-updates">
              <header className="settings-group__header">
                <h2 tabIndex={-1}>Updates</h2>
              </header>
              <div className="settings-group__cards">
                <section className="settings-card">
                  <h2 className="settings-card__title">Automatisch nach Updates suchen</h2>
                  <p className="settings-card__copy">
                    Face Manager prüft höchstens einmal pro Stunde auf GitHub, ob eine neue Version
                    verfügbar ist. Es werden keine Bild- oder Personendaten übertragen.
                  </p>
                  <label className="settings-toggle-row">
                    <input
                      type="checkbox"
                      checked={settings?.automatic_update_checks ?? true}
                      onChange={(event) => void handleAutomaticUpdateChecks(event.target.checked)}
                      disabled={isSaving}
                    />
                    <span>
                      <strong>Stündliche Prüfung aktivieren</strong>
                      <small>Bei einer neuen Version erscheint automatisch ein Hinweis.</small>
                    </span>
                  </label>
                  <div className="settings-actions">
                    <button
                      className="secondary-button"
                      type="button"
                      onClick={handleManualUpdateCheck}
                      disabled={isCheckingUpdates}
                    >
                      {isCheckingUpdates ? "Prüfe…" : "Jetzt nach Updates suchen"}
                    </button>
                  </div>
                  {sectionFeedback("updates")}
                  <UbuntuUpdateOutcome result={lastUbuntuUpdate} />
                </section>
              </div>
            </section>

            <section className="settings-group" id="settings-daten">
              <header className="settings-group__header">
                <h2 tabIndex={-1}>Daten und Wartung</h2>
              </header>
              <section
                className="settings-card settings-maintenance-overview"
                aria-labelledby="library-maintenance-overview"
              >
                <h3 id="library-maintenance-overview" className="settings-card__title">
                  Bibliotheksstatus
                </h3>
                <dl>
                  <dt>
                    <strong>Letzter Sicherungsexport</strong>
                  </dt>
                  <dd>
                    {backupStatus.status === "loaded" ? (
                      backupStatus.generatedAt ? (
                        <time dateTime={backupStatus.generatedAt}>
                          {formatMaintenanceDate(backupStatus.generatedAt)}
                        </time>
                      ) : (
                        "Auf diesem Gerät ist noch kein Sicherungsexport vermerkt."
                      )
                    ) : backupStatus.status === "error" ? (
                      "Der Zeitpunkt ist nicht verfügbar."
                    ) : (
                      "Der Zeitpunkt wird geladen…"
                    )}
                  </dd>
                  <dt>
                    <strong>Letzte Prüfung der Originale</strong>
                  </dt>
                  <dd>
                    {pathCleanup?.last_check ? (
                      <>
                        <time dateTime={pathCleanup.last_check.completed_at}>
                          {formatMaintenanceDate(pathCleanup.last_check.completed_at)}
                        </time>
                        {" · "}
                        {pathCleanup.last_check.unavailable_paths.toLocaleString("de-DE")} von{" "}
                        {countWithLabel(
                          pathCleanup.last_check.scanned_paths,
                          "Speicherort",
                          "Speicherorten",
                        )}{" "}
                        waren nicht erreichbar.
                      </>
                    ) : (
                      "In dieser Sitzung wurden die Speicherorte noch nicht geprüft."
                    )}
                  </dd>
                </dl>
                <p className="settings-card__copy">
                  Der Sicherungsexport enthält Bibliotheksdaten wie Zuordnungen und Alben. Bewahre
                  die Sicherungsdatei an einem Ort auf, den du wiederfindest. Sichere die
                  Originalfotos separat. Vorschauen sind lokale Zwischendaten.
                </p>
              </section>
              <nav className="settings-maintenance-nav" aria-label="Daten und Wartung">
                {MAINTENANCE_DESTINATIONS.filter(
                  ({ id }) => id !== "shared-library-title" || sharedMaintenanceAvailable,
                ).map(({ id, label }) => (
                  <button
                    className="settings-nav__link"
                    key={id}
                    type="button"
                    onClick={() => {
                      const heading = document.getElementById(id);
                      heading?.scrollIntoView({ block: "start" });
                      heading?.focus({ preventScroll: true });
                    }}
                  >
                    {label}
                  </button>
                ))}
              </nav>
              <div className="settings-group__cards">
                <section className="settings-card">
                  <h3 id="settings-sicherung" tabIndex={-1} className="settings-card__title">
                    Daten sichern und wiederherstellen
                  </h3>
                  <p className="settings-card__copy">
                    Erstelle eine Sicherung deiner Face-Manager-Daten oder stelle eine zuvor
                    gespeicherte Sicherung wieder her.
                  </p>

                  <details className="settings-meta settings-meta--details">
                    <summary>Speicherort der Bibliothek</summary>
                    <code>{settings?.database_path}</code>
                  </details>
                  <OpenPathFolder
                    path={settings?.database_path}
                    isFile
                    label="Bibliotheksordner öffnen"
                  />

                  <div className="settings-actions">
                    <button
                      className="primary-button"
                      data-help-anchor="backup"
                      type="button"
                      onClick={() => void handleExport()}
                      disabled={backupActionDisabled}
                    >
                      Sicherung erstellen
                    </button>
                    {restoreButton}
                    {restoreBackupAvailable && (
                      <button
                        className="secondary-button"
                        type="button"
                        onClick={() => void handleExport(true)}
                        disabled={backupActionDisabled}
                      >
                        {nativeBackup()?.save_library_backup
                          ? "Vorherige Bibliothek speichern"
                          : "Vorherige Bibliothek herunterladen"}
                      </button>
                    )}
                  </div>
                  {restoreFeedback}
                  {restoreInput}
                </section>

                <SharedLibrarySettings controller={sharedLibrary} />

                <div className="settings-maintenance-group">
                  <h3 id="settings-speicherorte" tabIndex={-1}>
                    Speicherorte und Vorschauen
                  </h3>
                  <ImagePathCleanupCard
                    key={settings?.library_id}
                    active={active}
                    pathCleanup={pathCleanup}
                    setPathCleanup={setPathCleanup}
                  />
                  {settings && (
                    <PreviewCacheSettings
                      key={cachePolicyRevision}
                      settings={settings}
                      disabled={isImporting || cachePolicySaving}
                      onSavingChange={setCachePolicySaving}
                    />
                  )}
                </div>

                {active && (
                  <div className="settings-maintenance-group">
                    <h3 id="settings-modelle" tabIndex={-1}>
                      Modelle
                    </h3>
                    <FaceModelSettings />
                    <VisualSearchSettings key={`${settings?.library_id}-visual`} />
                    <SemanticSearchSettings key={`${settings?.library_id}-semantic`} />
                  </div>
                )}

                <ArchiveRepair active={active} />

                <section className="settings-card">
                  <h3 id="settings-diagnostics" tabIndex={-1} className="settings-card__title">
                    Fehlerprotokoll
                  </h3>
                  <p className="settings-card__copy">
                    Lege fest, wie ausführlich Face Manager technische Ereignisse protokolliert. Für
                    die normale Nutzung reicht „Nur Fehler“. Bei Problemen kann ein ausführlicherer
                    Wert die Fehlersuche erleichtern.
                  </p>

                  <label className="settings-field">
                    <span>Detailgrad</span>
                    <select
                      className="app-select settings-select-input"
                      value={fileLogLevelInput}
                      disabled={isSaving}
                      aria-describedby="settings-log-save-policy"
                      onChange={(event) => {
                        setFileLogLevelInput(event.target.value as AppSettings["file_log_level"]);
                        report("protokoll");
                      }}
                    >
                      {LOG_LEVEL_OPTIONS.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </label>

                  <div className="settings-format-help">
                    <span>
                      {
                        LOG_LEVEL_OPTIONS.find((option) => option.value === fileLogLevelInput)
                          ?.description
                      }
                    </span>
                  </div>

                  <details className="settings-meta settings-meta--details">
                    <summary>Speicherort des Fehlerprotokolls</summary>
                    <code>{settings?.error_log_path}</code>
                  </details>
                  <OpenPathFolder
                    path={settings?.error_log_path}
                    isFile
                    label="Protokollordner öffnen"
                  />

                  <div className="settings-actions">
                    <button
                      className="primary-button"
                      onClick={handleSaveLogLevel}
                      disabled={isSaving || !logLevelChanged}
                    >
                      {isSaving ? "Speichern…" : "Detailgrad speichern"}
                    </button>
                    <button
                      className="secondary-button"
                      disabled={isSaving || fileLogLevelInput === settings?.file_log_level_default}
                      onClick={() => {
                        if (!settings) return;
                        setFileLogLevelInput(settings.file_log_level_default);
                        report("protokoll");
                      }}
                    >
                      Auf Standard zurücksetzen
                    </button>
                  </div>
                  <p id="settings-log-save-policy" className="settings-card__copy">
                    {logLevelChanged
                      ? "Ungespeicherte Änderung. Wähle „Detailgrad speichern“, um sie zu übernehmen."
                      : "Änderungen gelten nach dem Speichern."}
                  </p>
                  {sectionFeedback("protokoll")}
                </section>
              </div>
            </section>
          </div>
        </div>
      )}
      {active && pendingRestore && (
        <RestoreConfirmation
          file={pendingRestore.file}
          preview={pendingRestore.preview}
          recovering={settingsLoadError?.recoveryRequired ?? false}
          onClose={() => {
            pendingRestore.activity.dismiss();
            setPendingRestore(null);
          }}
          onConfirm={() => void confirmRestore()}
        />
      )}
    </div>
  );
};

export default SettingsPage;
