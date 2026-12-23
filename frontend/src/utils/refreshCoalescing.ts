/**
 * Every change publishes a `clusters` event, including the change this window
 * just made itself. After its own write the page already reloads what it shows;
 * the echo of that write must not start the same reloads a second time.
 *
 * Usage: `begin(reason)` before the write, `settle(write, consumers)` once the
 * page starts its own reload, and `shouldSkip(consumer, reason)` in event
 * handlers. An echo that arrived while the write was still running is not
 * expected again: the reload that follows already includes it.
 */

/** Reasons whose events never change which faces form which groups. */
const GROUP_NEUTRAL_REASONS = new Set([
  "dismiss_person_suggestion",
  "dismiss_review_suggestion",
  "dismiss_person_batch_suggestions",
  "image_rename",
  "image_rename_recovery",
  "library_identity",
]);

/** Reasons that do not change which suggestions are open. */
const SUGGESTION_NEUTRAL_REASONS = new Set([
  "rename_cluster",
  "image_rename",
  "image_rename_recovery",
  "background_progress",
  "library_identity",
]);

export function changesGroups(reason: string | undefined) {
  return !reason || !GROUP_NEUTRAL_REASONS.has(reason);
}

export function changesSuggestions(reason: string | undefined) {
  return !reason || !SUGGESTION_NEUTRAL_REASONS.has(reason);
}

export interface OwnWrite {
  reason: string;
  startedAt: number;
}

export const ECHO_WINDOW_MS = 4_000;

export function createEchoFilter(now: () => number = () => Date.now()) {
  const lastSeen = new Map<string, number>();
  const expected = new Map<string, Map<string, number>>();

  return {
    /** Remember when an event arrived, before any consumer decides on it. */
    note(reason: string | undefined) {
      if (reason) lastSeen.set(reason, now());
    },
    begin(reason: string): OwnWrite {
      return { reason, startedAt: now() };
    },
    /** Called when the page reloads after its own write. */
    settle(write: OwnWrite, consumers: readonly string[]) {
      const seen = lastSeen.get(write.reason);
      if (seen !== undefined && seen >= write.startedAt) return;
      const deadline = now() + ECHO_WINDOW_MS;
      for (const consumer of consumers) {
        let reasons = expected.get(consumer);
        if (!reasons) expected.set(consumer, (reasons = new Map()));
        reasons.set(write.reason, deadline);
      }
    },
    /** True once for the expected echo of an own write; it is consumed. */
    shouldSkip(consumer: string, reason: string | undefined) {
      if (!reason) return false;
      const reasons = expected.get(consumer);
      const deadline = reasons?.get(reason);
      if (deadline === undefined) return false;
      reasons!.delete(reason);
      return now() <= deadline;
    },
  };
}

export type EchoFilter = ReturnType<typeof createEchoFilter>;
