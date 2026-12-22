const STORAGE_KEY = "face-manager:workspace-zoom";
const SCALE_LEVELS = [0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2];
const DEFAULT_LEVEL = SCALE_LEVELS.indexOf(1);
const WHEEL_STEP_PIXELS = 40;
const WHEEL_IDLE_MS = 180;
export const WORKSPACE_VIEWPORT_CHANGED = "face-manager:workspace-viewport";

function desktopZoomApi() {
  return (
    window as Window & {
      pywebview?: {
        api?: {
          get_workspace_zoom?: () => Promise<number | null>;
          set_workspace_zoom?: (scale: number) => Promise<boolean>;
        };
      };
    }
  ).pywebview?.api;
}

/** Divide viewport geometry by this scale to get the layout units used by scrollTop and offsetWidth. */
export function workspaceLayoutScale() {
  const scale = Number(document.documentElement.style.getPropertyValue("--app-view-scale"));
  return Number.isFinite(scale) && scale > 0 ? scale : 1;
}

function readLevel() {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    const level = stored === null ? -1 : SCALE_LEVELS.indexOf(Number(stored));
    if (level >= 0) return level;
  } catch {
    // The shortcut remains available when the browser blocks storage.
  }
  return DEFAULT_LEVEL;
}

function maximumLevel() {
  const { innerWidth, innerHeight } = window;
  const limit = Math.max(1, Math.min(innerWidth / 320, innerHeight / 320));
  const firstAboveLimit = SCALE_LEVELS.findIndex((scale) => scale > limit);
  return firstAboveLimit < 0 ? SCALE_LEVELS.length - 1 : firstAboveLimit - 1;
}

export function installWorkspaceZoom(): void {
  const root = document.documentElement;
  const supportsZoom = CSS.supports("zoom", "1.1");
  let preferredLevel = readLevel();
  let appliedLevel = DEFAULT_LEVEL;
  let wheelDelta = 0;
  let lastWheelEvent = 0;
  let zoomChanged = false;
  let stored = Promise.resolve();

  const persistDesktopZoom = () => {
    const save = desktopZoomApi()?.set_workspace_zoom;
    if (!save) return;
    const scale = SCALE_LEVELS[preferredLevel];
    stored = stored
      .then(async () => {
        await save(scale);
      })
      .catch(() => undefined);
  };

  const restoreDesktopZoom = () => {
    const load = desktopZoomApi()?.get_workspace_zoom;
    if (!load) return;
    window.removeEventListener("pywebviewready", restoreDesktopZoom);
    if (zoomChanged) {
      persistDesktopZoom();
      return;
    }
    void load()
      .then((scale) => {
        const level = scale === null ? -1 : SCALE_LEVELS.indexOf(scale);
        if (!zoomChanged && level >= 0) {
          preferredLevel = level;
          applyScale();
        }
      })
      .catch(() => undefined);
  };

  const applyScale = () => {
    appliedLevel = supportsZoom ? Math.min(preferredLevel, maximumLevel()) : DEFAULT_LEVEL;
    const scale = SCALE_LEVELS[appliedLevel];
    const width = window.innerWidth / scale;
    root.style.zoom = String(scale);
    root.style.setProperty("--app-view-scale", String(scale));
    root.style.setProperty("--workspace-effective-width", `${width}px`);
    root.toggleAttribute("data-workspace-compact", width <= 900);
    root.toggleAttribute("data-workspace-tight", width <= 540);
    root.toggleAttribute("data-workspace-icons", width <= 360);
    window.dispatchEvent(new Event(WORKSPACE_VIEWPORT_CHANGED));
  };

  const selectLevel = (level: number) => {
    const next = Math.max(0, Math.min(level, maximumLevel()));
    if (next === appliedLevel && level !== DEFAULT_LEVEL) return;
    preferredLevel = next;
    zoomChanged = true;
    applyScale();
    persistDesktopZoom();
    try {
      window.localStorage.setItem(STORAGE_KEY, String(SCALE_LEVELS[preferredLevel]));
    } catch {
      // The in-memory choice is still active.
    }
  };

  applyScale();
  window.addEventListener("resize", applyScale);
  if (!supportsZoom) return;
  window.addEventListener("pywebviewready", restoreDesktopZoom);
  restoreDesktopZoom();
  window.addEventListener(
    "wheel",
    (event) => {
      if (
        !event.ctrlKey ||
        event.defaultPrevented ||
        !event.deltaY ||
        event
          .composedPath()
          .some((node) => node instanceof Element && node.hasAttribute("data-map-zoom"))
      )
        return;
      event.preventDefault();
      if (
        event.timeStamp - lastWheelEvent > WHEEL_IDLE_MS ||
        Math.sign(event.deltaY) !== Math.sign(wheelDelta)
      )
        wheelDelta = 0;
      lastWheelEvent = event.timeStamp;
      wheelDelta +=
        event.deltaY *
        (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? window.innerHeight : 1);
      if (Math.abs(wheelDelta) >= WHEEL_STEP_PIXELS) {
        selectLevel(appliedLevel - Math.sign(wheelDelta));
        wheelDelta = 0;
      }
    },
    { passive: false },
  );

  window.addEventListener("keydown", (event) => {
    if (
      !event.ctrlKey ||
      event.altKey ||
      event.metaKey ||
      event.isComposing ||
      event.defaultPrevented
    )
      return;
    if (event.key === "0") {
      event.preventDefault();
      selectLevel(DEFAULT_LEVEL);
    } else if (event.key === "+" || event.key === "=" || event.key === "-") {
      event.preventDefault();
      selectLevel(appliedLevel + (event.key === "-" ? -1 : 1));
    }
  });
}
