import { useEffect, useRef } from "react";
import type { ClusterShortcutContext } from "../components/clusters/ClusterPage";

/**
 * Keyboard layer of the face review. The keys repeat the ones the batch and outlier cards already
 * use, so they mean the same everywhere:
 *   J / K            next or previous group of the list
 *   Space or X       mark the whole open group, or clear its marks
 *   Strg/Cmd+Z       undo, Strg/Cmd+Shift+Z redo
 * Plain letters never fire while the focus is in a text field or combobox, and the cards that
 * handle their own keys (`data-batch-face`) keep them.
 */
export type ReviewShortcutAction =
  { type: "group"; delta: 1 | -1 } | { type: "toggle-marks" } | { type: "undo" } | { type: "redo" };

export interface ReviewShortcutKey {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  shiftKey?: boolean;
  isComposing?: boolean;
  defaultPrevented?: boolean;
}

export interface ReviewShortcutTarget {
  /** Input, textarea, select, editable text or combobox: typing and the browser's own undo stay. */
  textField: boolean;
  /** Button, link, checkbox, summary: Space keeps its meaning there. */
  control: boolean;
  /** A card that binds its own keys (batch tiles). */
  ownKeys: boolean;
}

const GROUP_VIEWS = new Set(["open", "people"]);

export function reviewShortcutAction(
  event: ReviewShortcutKey,
  target: ReviewShortcutTarget,
  context: Pick<ClusterShortcutContext, "enabled" | "workspaceView" | "busy">,
): ReviewShortcutAction | undefined {
  if (!context.enabled || event.isComposing || event.defaultPrevented || target.textField)
    return undefined;
  const command = event.ctrlKey || event.metaKey;
  if (command) {
    if (event.altKey || event.key.toLowerCase() !== "z") return undefined;
    return context.busy ? undefined : { type: event.shiftKey ? "redo" : "undo" };
  }
  if (event.altKey || target.ownKeys || context.busy || !GROUP_VIEWS.has(context.workspaceView))
    return undefined;
  switch (event.key) {
    case "j":
    case "J":
      return { type: "group", delta: 1 };
    case "k":
    case "K":
      return { type: "group", delta: -1 };
    case "x":
    case "X":
      return { type: "toggle-marks" };
    case " ":
    case "Spacebar":
      return target.control ? undefined : { type: "toggle-marks" };
    default:
      return undefined;
  }
}

/** The neighbouring group; without an open group J starts at the first and K at the last. */
export function neighbourGroup(
  groupIds: readonly number[],
  selectedId: number | null,
  delta: 1 | -1,
): number | undefined {
  if (groupIds.length === 0) return undefined;
  const index = selectedId === null ? -1 : groupIds.indexOf(selectedId);
  if (index < 0) return delta === 1 ? groupIds[0] : groupIds[groupIds.length - 1];
  return groupIds[index + delta];
}

const TEXT_INPUT_TYPES = new Set([
  "text",
  "search",
  "email",
  "url",
  "tel",
  "password",
  "number",
  "",
]);

export function describeShortcutTarget(element: Element | null): ReviewShortcutTarget {
  const node = element instanceof HTMLElement ? element : null;
  if (!node) return { textField: false, control: false, ownKeys: false };
  const input = node instanceof HTMLInputElement ? node : null;
  const textField = Boolean(
    (input && TEXT_INPUT_TYPES.has(input.type)) ||
    node instanceof HTMLTextAreaElement ||
    node instanceof HTMLSelectElement ||
    node.isContentEditable ||
    node.closest('[role="combobox"], [role="textbox"], [role="searchbox"]'),
  );
  return {
    textField,
    control: Boolean(
      node.closest('button, a[href], summary, [role="button"], [role="checkbox"], input'),
    ),
    ownKeys: Boolean(node.closest("[data-batch-face], .review-action-popover__panel")),
  };
}

function clickEnabled(selector: string): boolean {
  const button = Array.from(document.querySelectorAll<HTMLButtonElement>(selector)).find(
    (candidate) => !candidate.disabled && candidate.getClientRects().length > 0,
  );
  button?.click();
  return Boolean(button);
}

function modalOpen(): boolean {
  return document.querySelector('dialog[open], [aria-modal="true"]') !== null;
}

/** Binds the keys above for the review page; pass it as `useShortcuts` of ClusterPage. */
export function useReviewShortcuts(context: ClusterShortcutContext): void {
  const latest = useRef(context);
  latest.current = context;
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const current = latest.current;
      if (!current.enabled || modalOpen()) return;
      const action = reviewShortcutAction(
        event,
        describeShortcutTarget(event.target as Element | null),
        current,
      );
      if (!action) return;
      switch (action.type) {
        case "group": {
          const next = neighbourGroup(current.groupIds, current.selectedClusterId, action.delta);
          if (next === undefined) return;
          current.selectGroup(next);
          break;
        }
        case "toggle-marks":
          if (current.markedFaceIds.length > 0) current.setMarkedFaces([]);
          else if (!clickEnabled("[data-select-whole-group]")) return;
          break;
        case "undo":
          if (!clickEnabled('[data-face-action="undo"]')) return;
          break;
        case "redo":
          if (!clickEnabled('[data-face-action="redo"]')) return;
          break;
      }
      event.preventDefault();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);
}
