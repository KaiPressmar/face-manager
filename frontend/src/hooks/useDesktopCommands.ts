import { useEffect } from "react";
import { topNavigationDialog } from "../utils/navigationOverlays";

function findSearch() {
  const inputs = [
    ...document.querySelectorAll<HTMLInputElement>(
      '.page-pane--active input[type="search"], .page-pane--active input[role="searchbox"]',
    ),
  ].filter(
    (input) =>
      !input.disabled &&
      input.getClientRects().length > 0 &&
      !input.closest('[inert], [aria-hidden="true"]'),
  );
  return (
    inputs.find((input) => input.getAttribute("aria-keyshortcuts") === "Control+F") ?? inputs[0]
  );
}

export function useDesktopCommands(
  openImport: () => void,
  step: (direction: -1 | 1) => boolean,
  openShortcuts: () => void,
) {
  useEffect(() => {
    const trigger = (keys: string) => {
      const button = [
        ...document.querySelectorAll<HTMLButtonElement>(
          `button[aria-keyshortcuts="${keys}"]:enabled`,
        ),
      ].find(
        (item) =>
          !item.closest('[inert], [aria-hidden="true"]') && item.getClientRects().length > 0,
      );
      if (!button) return false;
      button.focus({ preventScroll: true });
      button.click();
      return true;
    };
    const run = (command: unknown) => {
      if (command === "back" || command === "forward") return step(command === "back" ? -1 : 1);
      if (topNavigationDialog()) return false;
      if (command === "import") {
        openImport();
        return true;
      }
      if (command === "search") {
        if (
          document.querySelector(
            '.page-pane--active .gps-page__places-button[aria-expanded="false"]',
          ) &&
          trigger("Control+F")
        )
          return true;
        const input = findSearch();
        if (input) {
          input.focus();
          if (input.dataset.helpAnchor === "map-search") input.click();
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
        event.ctrlKey === event.altKey ||
        event.metaKey
      )
        return;
      const key = event.key.toLowerCase();
      if (event.altKey || event.shiftKey) {
        if (topNavigationDialog()) return;
        if (event.altKey && !event.shiftKey && key === "k") openShortcuts();
        else if (event.altKey && !event.shiftKey && (key === "a" || key === "b")) {
          if (!trigger(key === "a" ? "Alt+A" : "Alt+B")) return;
        } else if (!(event.ctrlKey && event.shiftKey && key === "f" && trigger("Control+Shift+F")))
          return;
        event.preventDefault();
        return;
      }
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
  }, [openImport, step, openShortcuts]);
}
