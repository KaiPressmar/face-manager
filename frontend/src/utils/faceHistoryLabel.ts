import { countWithLabel } from "./germanFormatting";

/** The part of a history entry the labels depend on. Extra fields appear once the server sends them. */
export interface FaceHistoryLabelEntry {
  action: string;
  face_count: number;
  person_name: string | null;
  previous_name?: string | null;
  /** Names of the people the faces came from, if the server reports them. */
  source_person_names?: readonly string[] | null;
  /** A few of the affected faces, for thumbnails. */
  face_ids?: readonly number[] | null;
}

type Labeler = (name: string) => string;

/** One German sentence for a history entry. `label` shortens full names for display. */
export function describeFaceHistoryAction(action: FaceHistoryLabelEntry, label: Labeler): string {
  // Full names: after an undo the person store may not know the other name any more.
  const previous = `„${action.previous_name ?? "Person"}“`;
  const current = `„${action.person_name ?? "Person"}“`;
  if (action.action === "merge_persons")
    return `Personen zusammengeführt: ${previous} → ${current}`;
  if (action.action === "rename_person") {
    return action.previous_name === action.person_name
      ? `Namen von ${current} bearbeitet`
      : `Person umbenannt: ${previous} → ${current}`;
  }
  const count = countWithLabel(action.face_count, "Gesicht", "Gesichter");
  if (action.action === "assign_person")
    return `${count} „${action.person_name ? label(action.person_name) : "Person"}“ zugeordnet`;
  if (action.action === "accept_person_batch")
    return `${count} „${action.person_name ? label(action.person_name) : "Person"}“ aus Sammelvorschlag zugeordnet`;
  if (action.action === "accept_person_suggestions")
    return `${count} aus bestätigten Vorschlägen zugeordnet`;
  if (action.action === "accept_review_suggestions")
    return `${count} aus bestätigten Vorschlägen aussortiert`;
  if (action.action === "move_to_unnamed") return `${count} zu „Ohne Namen“ verschoben`;
  if (action.action === "restore_to_review") return `${count} erneut zur Prüfung gegeben`;
  if (action.action === "split_weak_pair") return `${count} aus einer unbenannten Gruppe getrennt`;
  if (action.action === "confirm_weak_pair") return `${count} als gemeinsame Gruppe bestätigt`;
  if (action.action === "trust_example") return `${count} als Referenz bestätigt`;
  if (action.action === "untrust_example") return `${count} als Referenz entfernt`;
  if (action.action === "reject_person")
    return `${count} von Vorschlägen für diese Person ausgeschlossen`;
  return action.action === "mark_unknown_person"
    ? `${count} als unbekannt aussortiert`
    : `${count} als „Kein Gesicht“ aussortiert`;
}

/**
 * "Von „Anna Müller“" or "Von „Anna Müller“, „Ben Beispiel“ und 2 weiteren"; empty when the source is unknown.
 *
 * The entry records full names, and so does this line: a short label is the person's name today, so a nickname
 * or a shortened first name set later would rewrite what an older entry says. `_label` is still accepted so
 * callers need not change; it is deliberately unused.
 */
export function describeHistorySource(
  names: readonly string[] | null | undefined,
  _label?: Labeler,
): string {
  const unique = [...new Set((names ?? []).filter(Boolean))];
  if (unique.length === 0) return "";
  const shown = unique.slice(0, 2).map((name) => `„${name}“`);
  const rest = unique.length - shown.length;
  if (rest > 0) return `Von ${shown.join(", ")} und ${rest} weiteren`;
  return `Von ${shown.join(" und ")}`;
}

export const HISTORY_PAGE_SIZE = 10;
export const HISTORY_MAX_ENTRIES = 50;
export const HISTORY_THUMBNAILS = 4;

/** The server returns at most `limit` entries; a full page means there may be more. */
export function canShowMoreHistory(entryCount: number, limit: number): boolean {
  return limit < HISTORY_MAX_ENTRIES && entryCount >= limit;
}

/** "Mehr anzeigen" asks for one more page of entries, never more than the server keeps. */
export function nextHistoryLimit(limit: number): number {
  return Math.min(HISTORY_MAX_ENTRIES, Math.max(HISTORY_PAGE_SIZE, limit) + HISTORY_PAGE_SIZE);
}
