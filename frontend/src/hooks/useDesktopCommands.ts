import { useEffect } from "react";
import { topNavigationDialog } from "../utils/navigationOverlays";

const findSearch = () =>
  [
    ...document.querySelectorAll<HTMLInputElement>(
      '.page-pane--active input[type="search"], .page-pane--active input[role="searchbox"]',
    ),
  ].find((input) => !input.disabled && input.getClientRects().length > 0);

export function useDesktopCommands(openImport: () => void, step: (direction: -1 | 1) => boolean) {
  useEffect(() => {
    const run = (command: unknown) => {
      if (command === "back" || command === "forward") return step(command === "back" ? -1 : 1);
      if (topNavigationDialog()) return false;
      if (command === "import") {
        openImport();
        return true;
      }
      if (command === "search") {
        const input = findSearch();
        if (input) {
          input.focus();
          input.select();
          return true;
        }
      }
      return false;
    };

    const keyboard = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.repeat ||
        !event.ctrlKey ||
        event.altKey ||
        event.shiftKey ||
        event.metaKey
      )
        return;
      const key = event.key.toLowerCase();
      if (key !== "o" && key !== "f") return;
      if (run(key === "o" ? "import" : "search") || "pywebview" in window) event.preventDefault();
    };
    const nativeCommand = (event: Event) => run((event as CustomEvent<unknown>).detail);
    let mouseFallback: number | undefined;
    const cancelMouseFallback = () => window.clearTimeout(mouseFallback);
    const mouse = (event: MouseEvent) => {
      if (
        !("pywebview" in window) ||
        event.defaultPrevented ||
        (event.button !== 3 && event.button !== 4)
      )
        return;
      cancelMouseFallback();
      // Some WebViews already handle these buttons. Prefer their native
      // history movement and handle the button here only when it does not.
      const direction = event.button === 3 ? -1 : 1;
      mouseFallback = window.setTimeout(() => step(direction), 100);
    };

    window.addEventListener("keydown", keyboard);
    window.addEventListener("face-manager:command", nativeCommand);
    window.addEventListener("auxclick", mouse);
    window.addEventListener("popstate", cancelMouseFallback);
    return () => {
      window.removeEventListener("keydown", keyboard);
      window.removeEventListener("face-manager:command", nativeCommand);
      window.removeEventListener("auxclick", mouse);
      window.removeEventListener("popstate", cancelMouseFallback);
      cancelMouseFallback();
    };
  }, [openImport, step]);
}
