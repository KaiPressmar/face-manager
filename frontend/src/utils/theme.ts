export type ThemeMode = "system" | "light" | "dark";

export const THEME_MODES: ThemeMode[] = ["system", "light", "dark"];

const STORAGE_KEY = "fm-theme";
const SYSTEM_LIGHT_QUERY = "(prefers-color-scheme: light)";

function isThemeMode(value: unknown): value is ThemeMode {
  return value === "system" || value === "light" || value === "dark";
}

/**
 * Read the last theme the user pinned from localStorage. Used at boot to apply
 * an explicit override before the backend settings have loaded, so an explicit
 * Light/Dark choice does not flash the wrong theme. "system" needs no cache
 * because the CSS `prefers-color-scheme` media query resolves it without JS.
 */
export function readCachedTheme(): ThemeMode {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (isThemeMode(stored)) return stored;
  } catch {
    // localStorage may be unavailable (private mode); fall back to system.
  }
  return "system";
}

/**
 * Keep the saved choice separate from the resolved palette. Both explicit
 * Light and System with a light preference use the same CSS palette.
 */
export function applyTheme(mode: ThemeMode): void {
  const { dataset } = document.documentElement;
  dataset.theme = mode;
  dataset.colorScheme = mode === "system" ? (window.matchMedia(SYSTEM_LIGHT_QUERY).matches ? "light" : "dark") : mode;
  try {
    window.localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // Ignore persistence failures; the DB remains the source of truth.
  }
}

export function watchSystemTheme(): void {
  window.matchMedia(SYSTEM_LIGHT_QUERY).addEventListener("change", (event) => {
    const { dataset } = document.documentElement;
    if (dataset.theme === "system") dataset.colorScheme = event.matches ? "light" : "dark";
  });
}
