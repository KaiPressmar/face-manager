import { useState } from "react";

/** Matches added to the grid per click on "Weitere Treffer anzeigen". */
export const REVEAL_STEP = 24;

export interface RevealState {
  /** The result the count belongs to; a different key starts over. */
  key: unknown;
  count: number;
  /** Index of the first match revealed by the latest click. */
  from?: number;
}

/** Next number of revealed matches: one step further, never beyond the total. */
export function nextRevealCount(current: number, total: number, step = REVEAL_STEP) {
  const safeTotal = Math.max(0, Math.floor(total));
  return Math.min(safeTotal, Math.max(0, Math.floor(current)) + Math.max(1, Math.floor(step)));
}

/** Revealed count for the current render. Only a changed key resets it. */
export function currentReveal(
  state: RevealState,
  resetKey: unknown,
  total: number,
  step = REVEAL_STEP,
) {
  const fresh = !Object.is(state.key, resetKey);
  return {
    count: Math.min(Math.max(0, total), fresh ? step : state.count),
    from: fresh ? undefined : state.from,
  };
}

/** State after one click; `total` may grow beyond the list of the previous render. */
export function revealMore(
  state: RevealState,
  resetKey: unknown,
  total: number,
  step = REVEAL_STEP,
  previousTotal = total,
): RevealState {
  const { count } = currentReveal(state, resetKey, previousTotal, step);
  const next = nextRevealCount(count, total, step);
  return next > count ? { key: resetKey, count: next, from: count } : { key: resetKey, count };
}

export function revealedCountLabel(shown: number, total: number) {
  return `${shown.toLocaleString("de-DE")} von ${total.toLocaleString("de-DE")} Treffern angezeigt`;
}

/**
 * Reveals a long, ranked match list in steps. Pass the server result as
 * `resetKey`, never a derived array: a derived list changes on every render.
 * `showMore(total)` may name a longer list that is replaced in the same update.
 */
export function useRevealedMatches<T extends { id: number }>(
  items: T[] | undefined,
  resetKey: unknown,
  step = REVEAL_STEP,
) {
  const [state, setState] = useState<RevealState>({ key: resetKey, count: step });
  const total = items?.length ?? 0;
  const { count, from } = currentReveal(state, resetKey, total, step);
  const visible = items ? items.slice(0, count) : [];
  const firstNewId = from === undefined ? undefined : items?.[from]?.id;
  const showMore = (nextTotal = total) =>
    setState(revealMore(state, resetKey, nextTotal, step, total));
  return { visible, hasMore: count < total, showMore, firstNewId };
}

/** Moves focus to a revealed match, or to the fallback when it is not rendered. */
export function focusRevealedMatch(
  root: HTMLElement | null,
  id: number,
  fallback?: HTMLElement | null,
) {
  const target = root?.querySelector<HTMLElement>(`[data-match-id="${id}"]`) ?? fallback;
  target?.focus();
}
