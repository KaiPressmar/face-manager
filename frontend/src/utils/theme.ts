import { accentRoles, readAccent } from "./accentColor";

export type ThemeMode = "system" | "light" | "dark";

export const THEME_MODES: ThemeMode[] = ["system", "light", "dark"];

const STORAGE_KEY = "fm-theme";
const ACCENT_STORAGE_KEY = "fm-accent-color";

export interface Appearance {
  mode: ThemeMode;
  accent: string | null;
}

export function accentVariables(accent: string | null): Record<string, string> {
  const valid = readAccent(accent);
  if (!valid) return {};
  return Object.fromEntries(
    (["dark", "light"] as const).flatMap((scheme) =>
      Object.entries(accentRoles(valid, scheme)).map(([role, color]) => [
        `--user-accent-${scheme}-${role}`,
        color,
      ]),
    ),
  );
}

export function readCachedAccent(): string | null {
  try {
    return readAccent(window.localStorage.getItem(ACCENT_STORAGE_KEY));
  } catch {
    return null;
  }
}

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
export function applyTheme(mode: ThemeMode, accent: string | null = readCachedAccent()): void {
  const { dataset, style } = document.documentElement;
  const variables = accentVariables(accent);
  for (const property of Array.from(style)) {
    if (property.startsWith("--user-accent-") && !(property in variables))
      style.removeProperty(property);
  }
  for (const [property, value] of Object.entries(variables)) style.setProperty(property, value);
  if (readAccent(accent)) dataset.customAccent = "true";
  else delete dataset.customAccent;
  dataset.theme = mode;
  dataset.colorScheme =
    mode === "system" ? (window.matchMedia(SYSTEM_LIGHT_QUERY).matches ? "light" : "dark") : mode;
  try {
    window.localStorage.setItem(STORAGE_KEY, mode);
    if (readAccent(accent)) window.localStorage.setItem(ACCENT_STORAGE_KEY, accent!);
    else window.localStorage.removeItem(ACCENT_STORAGE_KEY);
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
