import { useState } from "react";

export interface ScopeEpoch {
  narrowed: boolean;
  epoch: number;
}

/**
 * The epoch grows when the faces in scope widen from a marked selection to the whole group, never when
 * they narrow. A name typed for a few marked faces must not silently become „Alle 48 Gesichter …“
 * after „Auswahl aufheben“; a name typed first and then narrowed by marking faces stays.
 */
export function nextScopeEpoch(previous: ScopeEpoch, narrowed: boolean): ScopeEpoch {
  if (previous.narrowed === narrowed) return previous;
  return { narrowed, epoch: previous.narrowed ? previous.epoch + 1 : previous.epoch };
}

/** Key part for the name field of a group: changes only when the scope widens (see nextScopeEpoch). */
export function useAssignmentScopeEpoch(narrowed: boolean): number {
  const [state, setState] = useState<ScopeEpoch>(() => ({ narrowed, epoch: 0 }));
  const next = nextScopeEpoch(state, narrowed);
  // Adjusting state while rendering: the field remounts in this same render, without a stale frame.
  if (next !== state) setState(next);
  return next.epoch;
}
