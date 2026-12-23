/**
 * Messages of the face review share one status line, so a new message never pushes the page down.
 * Pure, so the order can be tested: errors stay until handled, a fresh result with its undo comes
 * before progress, and progress before background refreshes.
 */

export type ReviewStatusKind = "error" | "success" | "saving" | "refreshing";

export interface ReviewStatusMessage {
  kind: ReviewStatusKind;
  text: string;
}

const PRIORITY: Record<ReviewStatusKind, number> = {
  error: 0,
  success: 1,
  saving: 2,
  refreshing: 3,
};

/** The one message to show; among equal kinds the first one wins. Missing entries are skipped. */
export function pickReviewStatus<T extends ReviewStatusMessage>(
  messages: ReadonlyArray<T | null | undefined | false>,
): T | undefined {
  let picked: T | undefined;
  for (const message of messages) {
    if (!message || !message.text) continue;
    if (!picked || PRIORITY[message.kind] < PRIORITY[picked.kind]) picked = message;
  }
  return picked;
}
