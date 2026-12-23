import { useMemo, useRef } from "react";

/** How long a continuation hint stays valid; the same window as the keyboard focus follow-up. */
export const WORKFLOW_FALLBACK_MS = 15_000;

export interface WorkflowFallback {
  ids: readonly number[];
  at: number;
}

/** Whether a hint still applies at `now`. Pure, so expiry can be tested without timers. */
export function isLiveWorkflowFallback(
  fallback: WorkflowFallback | null,
  now: number,
  maxAge = WORKFLOW_FALLBACK_MS,
) {
  return Boolean(fallback && fallback.ids.length > 0 && now - fallback.at <= maxAge);
}

/**
 * The first of `ids` that still exists in `available`, or null. Consumes nothing; the caller clears
 * the hint once it has used it.
 */
export function continuationIn(
  fallback: WorkflowFallback | null,
  available: ReadonlyArray<{ cluster_id: number }>,
) {
  if (!fallback) return null;
  const present = new Set(available.map((cluster) => cluster.cluster_id));
  return fallback.ids.find((id) => present.has(id)) ?? null;
}

/**
 * Groups to continue with when an own action empties the open group („Ohne Namen“, „Alle
 * Zuordnungen“). The hint expires: when the reload after a successful write fails, it is still used
 * by the next successful reload within the window, but it can never block following a background
 * regrouping or keep a vanished group selected for good (#324).
 */
export function useWorkflowFallback(now: () => number = Date.now) {
  const ref = useRef<WorkflowFallback | null>(null);
  return useMemo(() => {
    const isLive = () => {
      if (isLiveWorkflowFallback(ref.current, now())) return true;
      ref.current = null;
      return false;
    };
    return {
      set(ids: readonly number[]) {
        ref.current = ids.length ? { ids: [...ids], at: now() } : null;
      },
      clear() {
        ref.current = null;
      },
      isLive,
      /** Use the hint once: the next existing group of it, or null; the hint is cleared either way. */
      take(available: ReadonlyArray<{ cluster_id: number }>) {
        const live = isLive() ? ref.current : null;
        ref.current = null;
        return continuationIn(live, available);
      },
    };
  }, [now]);
}
