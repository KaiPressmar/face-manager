import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

import { fetchSettings, updateSettings, type AppSettings } from "../utils/api";
import { subscribeToTopic } from "../utils/events";
import {
  applyTheme,
  readCachedAccent,
  readCachedTheme,
  type Appearance,
  type ThemeMode,
} from "../utils/theme";
import { readAccent } from "../utils/accentColor";

type PersistedAppearance = Pick<AppSettings, "ui_theme" | "ui_accent_color" | "library_id">;

interface ThemeContextValue {
  /** The active preference: system (follow OS), light or dark. */
  mode: ThemeMode;
  accent: string | null;
  setAccent: (accent: string | null) => void;
  /** Persist a new preference (applies immediately, saves to the DB). */
  setMode: (mode: ThemeMode) => void;
  holidayLook: boolean;
  snowPaused: boolean;
  setSnowPaused: (paused: boolean) => void;
  snowmanStage: number;
  buildSnowman: () => void;
  setHolidayLook: (enabled: boolean) => void;
  saveFailed: boolean;
  retrySave: () => void;
  adoptPersistedSettings: (settings: PersistedAppearance) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);
const PAUSE_KEY = "fm-snow-paused";
const HOLIDAY_LOOK_KEY = "fm-holiday-look";

export const ThemeProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [snowmanStage, setSnowmanStage] = useState(0);
  const [snowPaused, pauseSnow] = useState(() => {
    try {
      return localStorage.getItem(PAUSE_KEY) === "on";
    } catch {
      return false;
    }
  });
  const setSnowPaused = (paused: boolean) => {
    pauseSnow(paused);
    try {
      if (paused) localStorage.setItem(PAUSE_KEY, "on");
      else localStorage.removeItem(PAUSE_KEY);
    } catch {
      /* Keep the preference for this window. */
    }
  };
  const setHolidayLook = (enabled: boolean) => {
    setEnabled(enabled);
    setSnowmanStage(0);
  };
  const [holidayLook, setEnabled] = useState(() => {
    try {
      return localStorage.getItem(HOLIDAY_LOOK_KEY) === "on";
    } catch {
      return false;
    }
  });
  useEffect(() => {
    document.documentElement.toggleAttribute("data-holiday-look", holidayLook);
    try {
      if (holidayLook) localStorage.setItem(HOLIDAY_LOOK_KEY, "on");
      else localStorage.removeItem(HOLIDAY_LOOK_KEY);
    } catch {
      // The local preference remains usable for this window.
    }
  }, [holidayLook]);
  const [appearance, setAppearance] = useState<Appearance>(() => ({
    mode: readCachedTheme(),
    accent: readCachedAccent(),
  }));
  const currentAppearance = useRef(appearance);
  const applyAppearance = useCallback((next: Appearance) => {
    currentAppearance.current = next;
    setAppearance(next);
    applyTheme(next.mode, next.accent);
  }, []);
  const [saveFailed, setSaveFailed] = useState(false);
  const revision = useRef(0);
  const libraryId = useRef<string>();
  const loadedThemeLibraryId = useRef<string>();
  const editedLibraryId = useRef<string>();
  const pendingRead = useRef<Promise<void>>();
  const pendingWrites = useRef(Promise.resolve());
  // Before the first authoritative read, cached values are only for display.
  // Keep the user's edited fields so the untouched values come from the DB.
  const unhydratedEdits = useRef<Partial<Appearance>>({});
  const hydrateAppearance = useCallback(
    (settings: PersistedAppearance, edits: Partial<Appearance> = {}) => {
      libraryId.current = settings.library_id;
      loadedThemeLibraryId.current = settings.library_id;
      unhydratedEdits.current = {};
      applyAppearance({
        mode: settings.ui_theme,
        accent: readAccent(settings.ui_accent_color),
        ...edits,
      });
    },
    [applyAppearance],
  );
  const adoptPersistedSettings = useCallback(
    (settings: PersistedAppearance) => {
      // A settings page may finish its own restore read after the user edits.
      if (
        settings.library_id &&
        settings.library_id === editedLibraryId.current &&
        settings.library_id === loadedThemeLibraryId.current
      )
        return;
      if (
        settings.library_id &&
        (!libraryId.current || settings.library_id === libraryId.current) &&
        Object.keys(unhydratedEdits.current).length
      ) {
        hydrateAppearance(settings, unhydratedEdits.current);
        return;
      }
      revision.current += 1;
      editedLibraryId.current = undefined;
      setSaveFailed(false);
      hydrateAppearance(settings);
    },
    [hydrateAppearance],
  );

  useEffect(() => {
    let cancelled = false;
    let readingLibraryId: string | undefined;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    const reload = (expectedLibraryId?: string, retry = true) => {
      if (
        expectedLibraryId &&
        (loadedThemeLibraryId.current === expectedLibraryId ||
          (pendingRead.current && readingLibraryId === expectedLibraryId))
      )
        return;
      clearTimeout(retryTimer);
      const readRevision = revision.current;
      const request = fetchSettings()
        .then((settings) => {
          if (cancelled || pendingRead.current !== request) return;
          if (expectedLibraryId && settings.library_id !== expectedLibraryId)
            throw new Error("Bibliothek gewechselt.");
          if (readRevision === revision.current) adoptPersistedSettings(settings);
          else if (
            settings.library_id &&
            (!libraryId.current || libraryId.current === settings.library_id) &&
            loadedThemeLibraryId.current !== settings.library_id
          ) {
            hydrateAppearance(settings, unhydratedEdits.current);
          }
        })
        .catch(() => {
          // A transient read failure must not mark a restored library as loaded.
          if (
            retry &&
            expectedLibraryId &&
            !cancelled &&
            pendingRead.current === request &&
            revision.current === readRevision
          ) {
            retryTimer = setTimeout(() => reload(expectedLibraryId, false), 800);
          }
        })
        .finally(() => {
          if (pendingRead.current === request) pendingRead.current = undefined;
        });
      readingLibraryId = expectedLibraryId;
      pendingRead.current = request;
    };
    reload();
    const unsubscribe = subscribeToTopic<{ reason?: string; library_id?: string }>(
      "clusters",
      (update) => {
        if (
          update.library_id &&
          update.library_id === libraryId.current &&
          (update.reason === "database_import" || update.reason === "library_identity")
        ) {
          reload(update.library_id);
          return;
        }
        if (update.reason !== "database_import") return;
        revision.current += 1;
        libraryId.current = update.library_id;
        editedLibraryId.current = undefined;
        unhydratedEdits.current = {};
        reload(update.library_id);
      },
    );
    return () => {
      cancelled = true;
      clearTimeout(retryTimer);
      unsubscribe();
    };
  }, [adoptPersistedSettings, hydrateAppearance]);

  const saveAppearance = useCallback(() => {
    const nextRevision = ++revision.current;
    const expectedLibraryId = libraryId.current;
    editedLibraryId.current = expectedLibraryId;
    const previousRead = pendingRead.current;
    setSaveFailed(false);
    pendingWrites.current = pendingWrites.current.then(async () => {
      if (!expectedLibraryId || loadedThemeLibraryId.current !== expectedLibraryId)
        await previousRead;
      if (nextRevision !== revision.current) return;
      try {
        let verifiedId = expectedLibraryId ?? libraryId.current;
        if (!verifiedId || loadedThemeLibraryId.current !== verifiedId) {
          const settings = await fetchSettings();
          if (nextRevision !== revision.current) return;
          if (!settings.library_id || (verifiedId && verifiedId !== settings.library_id)) {
            throw new Error("Bibliothek konnte nicht bestätigt werden.");
          }
          hydrateAppearance(settings, unhydratedEdits.current);
          verifiedId = settings.library_id;
        }
        editedLibraryId.current = verifiedId;
        const { mode, accent } = currentAppearance.current;
        await updateSettings({ ui_theme: mode, ui_accent_color: accent }, verifiedId);
      } catch {
        if (nextRevision === revision.current) setSaveFailed(true);
      }
    });
  }, [hydrateAppearance]);

  const changeAppearance = useCallback(
    (change: Partial<Appearance>) => {
      if (!libraryId.current || loadedThemeLibraryId.current !== libraryId.current) {
        unhydratedEdits.current = { ...unhydratedEdits.current, ...change };
      }
      applyAppearance({ ...currentAppearance.current, ...change });
      saveAppearance();
    },
    [applyAppearance, saveAppearance],
  );
  const setMode = useCallback((mode: ThemeMode) => changeAppearance({ mode }), [changeAppearance]);
  const setAccent = useCallback(
    (accent: string | null) => {
      if (accent === null || readAccent(accent)) changeAppearance({ accent: readAccent(accent) });
    },
    [changeAppearance],
  );
  const retrySave = saveAppearance;

  return (
    <ThemeContext.Provider
      value={{
        ...appearance,
        setMode,
        setAccent,
        holidayLook,
        snowPaused,
        setSnowPaused,
        snowmanStage,
        buildSnowman: () => setSnowmanStage((stage) => (stage + 1) % 4),
        setHolidayLook,
        saveFailed,
        retrySave,
        adoptPersistedSettings,
      }}
    >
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
