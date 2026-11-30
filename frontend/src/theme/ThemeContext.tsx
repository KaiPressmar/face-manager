import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";

import { fetchSettings, updateSettings, type AppSettings } from "../utils/api";
import { subscribeToTopic } from "../utils/events";
import { applyTheme, readCachedTheme, ThemeMode } from "../utils/theme";

interface ThemeContextValue {
  /** The active preference: system (follow OS), light or dark. */
  mode: ThemeMode;
  /** Persist a new preference (applies immediately, saves to the DB). */
  setMode: (mode: ThemeMode) => void;
  saveFailed: boolean;
  retrySave: () => void;
  adoptPersistedSettings: (settings: Pick<AppSettings, "ui_theme" | "library_id">) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export const ThemeProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [mode, setModeState] = useState<ThemeMode>(() => readCachedTheme());
  const [saveFailed, setSaveFailed] = useState(false);
  const revision = useRef(0);
  const libraryId = useRef<string>();
  const loadedThemeLibraryId = useRef<string>();
  const editedLibraryId = useRef<string>();
  const pendingRead = useRef<Promise<void>>();
  const pendingWrites = useRef(Promise.resolve());
  const adoptPersistedSettings = useCallback((settings: Pick<AppSettings, "ui_theme" | "library_id">) => {
    // A settings page may finish its own restore read after the user picks a theme.
    if (settings.library_id && settings.library_id === editedLibraryId.current
        && settings.library_id === libraryId.current) return;
    revision.current += 1;
    libraryId.current = settings.library_id;
    loadedThemeLibraryId.current = settings.library_id;
    editedLibraryId.current = undefined;
    setModeState(settings.ui_theme);
    setSaveFailed(false);
    applyTheme(settings.ui_theme);
  }, []);

  useEffect(() => {
    let cancelled = false;
    let readingLibraryId: string | undefined;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    const reload = (expectedLibraryId?: string, retry = true) => {
      if (expectedLibraryId && (loadedThemeLibraryId.current === expectedLibraryId
          || editedLibraryId.current === expectedLibraryId
          || (pendingRead.current && readingLibraryId === expectedLibraryId))) return;
      clearTimeout(retryTimer);
      const readRevision = revision.current;
      const request = fetchSettings().then((settings) => {
        if (cancelled || pendingRead.current !== request) return;
        if (expectedLibraryId && settings.library_id !== expectedLibraryId) throw new Error("Bibliothek gewechselt.");
        if (readRevision === revision.current) adoptPersistedSettings(settings);
        else if (!libraryId.current) libraryId.current = settings.library_id;
      }).catch(() => {
        // A transient read failure must not mark a restored library as loaded.
        if (retry && expectedLibraryId && !cancelled && pendingRead.current === request
            && revision.current === readRevision) {
          retryTimer = setTimeout(() => reload(expectedLibraryId, false), 800);
        }
      }).finally(() => {
        if (pendingRead.current === request) pendingRead.current = undefined;
      });
      readingLibraryId = expectedLibraryId;
      pendingRead.current = request;
    };
    reload();
    const unsubscribe = subscribeToTopic<{ reason?: string; library_id?: string }>("clusters", (update) => {
      if (update.library_id && update.library_id === libraryId.current
          && (update.reason === "database_import" || update.reason === "library_identity")) {
        reload(update.library_id);
        return;
      }
      if (update.reason !== "database_import") return;
      revision.current += 1;
      libraryId.current = update.library_id;
      editedLibraryId.current = undefined;
      reload(update.library_id);
    });
    return () => {
      cancelled = true;
      clearTimeout(retryTimer);
      unsubscribe();
    };
  }, [adoptPersistedSettings]);

  const saveMode = useCallback((next: ThemeMode) => {
    const nextRevision = ++revision.current;
    const expectedLibraryId = libraryId.current;
    editedLibraryId.current = expectedLibraryId;
    const previousRead = pendingRead.current;
    setSaveFailed(false);
    pendingWrites.current = pendingWrites.current.then(async () => {
      if (!expectedLibraryId) await previousRead;
      if (nextRevision !== revision.current) return;
      try {
        const verifiedId = expectedLibraryId ?? libraryId.current ?? (await fetchSettings()).library_id;
        if (!verifiedId) throw new Error("Bibliothek konnte nicht bestätigt werden.");
        if (nextRevision !== revision.current) return;
        libraryId.current = editedLibraryId.current = verifiedId;
        await updateSettings({ ui_theme: next }, verifiedId);
      } catch {
        if (nextRevision === revision.current) setSaveFailed(true);
      }
    });
  }, []);

  const setMode = useCallback((next: ThemeMode) => {
    setModeState(next);
    applyTheme(next);
    saveMode(next);
  }, [saveMode]);

  const retrySave = useCallback(() => saveMode(mode), [mode, saveMode]);

  return (
    <ThemeContext.Provider value={{ mode, setMode, saveFailed, retrySave, adoptPersistedSettings }}>
      {children}
    </ThemeContext.Provider>
  );
};

export function useTheme(): ThemeContextValue {
  const value = useContext(ThemeContext);
  if (!value) {
    throw new Error("useTheme must be used within a ThemeProvider");
  }
  return value;
}
