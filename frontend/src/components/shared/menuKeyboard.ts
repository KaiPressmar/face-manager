import type { KeyboardEvent } from "react";

type Edge = "first" | "last";
export type MenuEntry = Edge | "selected";

const triggerSelector = "button:enabled, a[href]";

function visibleControls(root: HTMLElement, selector: string) {
  return Array.from(root.querySelectorAll<HTMLElement>(selector)).filter(
    (item) =>
      item.getClientRects().length > 0 &&
      !item.closest('[inert], [aria-hidden="true"]') &&
      getComputedStyle(item).visibility === "visible",
  );
}

function plainKey(event: KeyboardEvent) {
  return (
    !event.defaultPrevented &&
    !event.nativeEvent.isComposing &&
    !event.altKey &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.shiftKey
  );
}

/** Open from the first or last item. Enter and Space keep native button semantics. */
export function openWithArrow(event: KeyboardEvent, open: (edge: Edge) => void) {
  if (!plainKey(event) || (event.key !== "ArrowDown" && event.key !== "ArrowUp")) return;
  event.preventDefault();
  event.stopPropagation();
  open(event.key === "ArrowDown" ? "first" : "last");
}

export function focusMenuEntry(root: HTMLElement | null, entry: MenuEntry) {
  if (!root) return;
  const items = visibleControls(
    root,
    triggerSelector + ", input:enabled, select:enabled, textarea:enabled",
  );
  const target =
    entry === "last"
      ? items[items.length - 1]
      : entry === "selected"
        ? items.find((item) => item.tabIndex >= 0)
        : items[0];
  const control = target ?? items[0] ?? root;
  control.focus({ preventScroll: true });
  if (control !== root && root.scrollHeight > root.clientHeight) {
    control.scrollIntoView({ block: "nearest" });
  }
}

/** Move focus alone. Do not steal keys from fields, sliders, links with modifiers or native selects. */
export function moveMenuFocus(event: KeyboardEvent<HTMLElement>, horizontal = false) {
  if (
    !plainKey(event) ||
    !(event.target instanceof HTMLElement) ||
    !event.target.matches(triggerSelector)
  )
    return;
  const forward = horizontal ? "ArrowRight" : "ArrowDown";
  const back = horizontal ? "ArrowLeft" : "ArrowUp";
  if (![forward, back, "Home", "End"].includes(event.key)) return;
  const items = visibleControls(event.currentTarget, triggerSelector);
  const index = items.indexOf(event.target);
  if (index < 0) return;
  const next =
    event.key === "Home"
      ? 0
      : event.key === "End"
        ? items.length - 1
        : (index + (event.key === forward ? 1 : -1) + items.length) % items.length;
  event.preventDefault();
  event.stopPropagation();
  items[next].focus();
}
