/**
 * Which `clusters` events can change what a part of the review UI shows. Unknown
 * reasons count as changes, so a new backend reason never leaves a view stale.
 */

/** Reasons that neither create, rename, merge nor delete persons. */
const PERSON_LIST_NEUTRAL = new Set([
  "background_progress",
  "library_identity",
  "rename_cluster",
  "image_rename",
  "image_rename_recovery",
  "image_path_cleanup",
  "dismiss_person_suggestion",
  "dismiss_review_suggestion",
  "dismiss_person_batch_suggestions",
  "autocluster",
  "delete_image",
  "manual_face_created",
  "import_completed",
  "archive_repair",
]);

/** Reasons that cannot change a person's open suggestions, findings or outliers. */
const PERSON_REVIEW_NEUTRAL = new Set([
  "background_progress",
  "library_identity",
  "rename_cluster",
  "image_rename",
  "image_rename_recovery",
  "image_path_cleanup",
  "import_completed",
]);

/** True when the list of persons (names, labels, existence) may have changed. */
export function changesPersonList(reason: string | undefined): boolean {
  return !reason || !PERSON_LIST_NEUTRAL.has(reason);
}

/** True when one person's review previews (suggestions, findings, outliers) may have changed. */
export function changesPersonReview(reason: string | undefined): boolean {
  return !reason || !PERSON_REVIEW_NEUTRAL.has(reason);
}

/**
 * True when a `clusters` event means the person list must be reloaded. Events with
 * a revision compare it with the loaded one (it survives event coalescing); events
 * without (older server) fall back to the reason.
 */
export function personListChanged(
  event: { reason?: string; persons_revision?: string } | null | undefined,
  loadedRevision: string | undefined,
): boolean {
  if (typeof event?.persons_revision === "string") return event.persons_revision !== loadedRevision;
  return changesPersonList(event?.reason);
}
