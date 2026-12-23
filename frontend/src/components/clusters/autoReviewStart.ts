import { useEffect, useState } from "react";

/** How long „Gesichter prüfen“ waits for the Pro Person answer before choosing the start tab. */
export const AUTO_REVIEW_BATCH_BUDGET_MS = 3_000;

export interface AutoReviewState {
  suggestionsLoading: boolean;
  suggestionsPending: boolean;
  suggestionsError: boolean;
  listLoading: boolean;
  listReady: boolean;
  listError: boolean;
  /** The Pro Person answer has not arrived yet, or it is still being computed. */
  batchWaiting: boolean;
  /** The time budget for the Pro Person answer is used up. */
  batchBudgetOver: boolean;
  suggestionCount: number;
  openCount: number;
}

/**
 * Start tab of „Gesichter prüfen“: „Vorschläge“ once there are suggestions, otherwise „Ohne Namen“.
 * Returns null while the answer is not known yet, so the choice is made once and not corrected
 * later under the pointer. The Pro Person answer is waited for only within its time budget.
 */
export function chooseAutoReviewView(state: AutoReviewState): "suggestions" | "open" | null {
  if (
    state.suggestionsLoading ||
    state.suggestionsPending ||
    state.listLoading ||
    (!state.listReady && !state.listError)
  )
    return null;
  if (state.batchWaiting && !state.batchBudgetOver && state.suggestionCount === 0) return null;
  // Keep a failed source's retry visible unless the other source has known work.
  if (state.suggestionsError)
    return !state.listError && state.openCount > 0 ? "open" : "suggestions";
  if (state.listError) return state.suggestionCount > 0 ? "suggestions" : "open";
  return state.suggestionCount > 0 || state.openCount === 0 ? "suggestions" : "open";
}

/** True once `ms` have passed since `key` was last set; false again for a new key or no key. */
export function useTimeBudgetOver(key: unknown, ms: number) {
  const [over, setOver] = useState<{ key: unknown; over: boolean }>({ key, over: false });
  useEffect(() => {
    if (key === undefined || key === null) return;
    const timer = window.setTimeout(() => setOver({ key, over: true }), ms);
    return () => window.clearTimeout(timer);
  }, [key, ms]);
  return over.key === key && over.over;
}
