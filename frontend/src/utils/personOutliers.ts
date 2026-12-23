/**
 * Pure logic of the "Unsicherste zuerst" view: no React, no network. The
 * component stays thin and these rules are covered by unit tests.
 */

export type OutlierReasonCode =
  "foreign_group" | "other_person" | "closer_to_other" | "atypical" | "few_similar" | "typical";

export interface PersonOutlier {
  face_id: number;
  image_id: number;
  cluster_id: number | null;
  score: number;
  reason: string;
  reason_code: OutlierReasonCode;
  suggested_person_id: number | null;
  suggested_person_name: string | null;
  related_person_id: number | null;
  group_id?: string | number | null;
  group_face_count?: number | null;
  distance_to_core?: number | null;
  mode_distance?: number | null;
  neighbour_agreement?: number | null;
  margin?: number | null;
  provenance: string | null;
  is_manual: boolean;
  is_confirmed: boolean;
}

export interface PersonOutlierPage {
  person_id: number;
  person_name: string;
  library_id: string;
  generation: number | null;
  pending: boolean;
  total: number;
  offset: number;
  limit: number;
  /** Whole groups of the person that look like someone else, and their faces in all. */
  foreign_group_count?: number;
  foreign_face_count?: number;
  items: PersonOutlier[];
}

export interface OutlierGroupFace {
  face_id: number;
  image_id: number;
  cluster_id: number | null;
  provenance?: string | null;
  is_manual: boolean;
  is_confirmed: boolean;
}

export interface OutlierGroup {
  group_id: string | number;
  cluster_ids: number[];
  face_count: number;
  face_ids: number[];
  faces: OutlierGroupFace[];
  preview_face_ids: number[];
  distance_to_core: number | null;
  core_face_count: number;
  nearest_other_person_id: number | null;
  nearest_other_person_name: string | null;
  suggested_person_id: number | null;
  suggested_person_name: string | null;
  contains_confirmed: boolean;
  confirmed_face_count: number;
  contains_manual: boolean;
  manual_face_count: number;
  reason: string;
  reason_code: "foreign_group";
}

export interface OutlierGroupPage {
  person_id: number;
  person_name: string;
  library_id: string;
  generation: number | null;
  pending: boolean;
  items: OutlierGroup[];
}

/** The review endpoints take at most this many faces per change. */
export const REVIEW_BATCH_LIMIT = 200;

export const OUTLIER_PAGE_SIZE = 50;

/** Faces that another person is closer to; the others are merely unusual looking. */
const FLAGGED_CODES: ReadonlySet<string> = new Set([
  "foreign_group",
  "other_person",
  "closer_to_other",
]);

export const isFlagged = (item: Pick<PersonOutlier, "reason_code">) =>
  FLAGGED_CODES.has(item.reason_code);

export const countFlagged = (items: readonly Pick<PersonOutlier, "reason_code">[]) =>
  items.filter(isFlagged).length;

/** A person decided about this face, so nothing may be pre-selected or changed silently. */
export const isHumanDecided = (item: Pick<PersonOutlier, "is_manual" | "is_confirmed">) =>
  item.is_manual || item.is_confirmed;

export function outlierBadge(
  item: Pick<PersonOutlier, "is_manual" | "is_confirmed">,
): "Bestätigt" | "Manuell" | undefined {
  if (item.is_confirmed) return "Bestätigt";
  return item.is_manual ? "Manuell" : undefined;
}

/** The origin string the correction endpoints compare against the stored assignment. */
export function assignmentOrigin(
  item: Pick<PersonOutlier, "provenance">,
): "manual" | "confirmed" | "automatic" | "unknown" {
  if (item.provenance === "accepted") return "confirmed";
  return item.provenance === "manual" || item.provenance === "automatic"
    ? item.provenance
    : "unknown";
}

/** Summary sentence for the card header, e.g. "7 von 120 Gesichtern fallen auf". */
export function flaggedSummary(flagged: number, total: number): string {
  if (total === 0) return "";
  if (flagged === 0)
    return "Kein Gesicht fällt durch große Ähnlichkeit mit einer anderen Person auf.";
  return flagged === 1
    ? "1 Gesicht ähnelt eher einer anderen Person."
    : `${flagged} Gesichter ähneln eher einer anderen Person.`;
}

// ---------------------------------------------------------------- selection

export function toggleSelection(
  selected: ReadonlySet<number>,
  faceId: number,
  on = !selected.has(faceId),
): ReadonlySet<number> {
  if (selected.has(faceId) === on) return selected;
  const next = new Set(selected);
  if (on) next.add(faceId);
  else next.delete(faceId);
  return next;
}

/** Drops ids that are no longer in the list, e.g. after a move or a reload. */
export function pruneSelection(
  selected: ReadonlySet<number>,
  items: readonly Pick<PersonOutlier, "face_id">[],
): ReadonlySet<number> {
  if (selected.size === 0) return selected;
  const present = new Set(items.map((item) => item.face_id));
  const kept = [...selected].filter((id) => present.has(id));
  return kept.length === selected.size ? selected : new Set(kept);
}

/** "Alle auswählen" never takes manual or confirmed faces along. */
export function selectableIds(items: readonly PersonOutlier[]): number[] {
  return items.filter((item) => !isHumanDecided(item)).map((item) => item.face_id);
}

/** Keyboard and batch actions work on the selection, or on the focused face if nothing is selected. */
export function actionTargets(
  items: readonly PersonOutlier[],
  selected: ReadonlySet<number>,
  focusedId?: number,
): PersonOutlier[] {
  if (selected.size > 0) return items.filter((item) => selected.has(item.face_id));
  const focused = items.find((item) => item.face_id === focusedId);
  return focused ? [focused] : [];
}

export interface SuggestionGroup {
  personId: number;
  personName: string;
  faces: PersonOutlier[];
}

/** Faces with a proposed person, grouped by that person. Faces without a proposal are skipped. */
export function groupBySuggestion(items: readonly PersonOutlier[]): SuggestionGroup[] {
  const groups = new Map<number, SuggestionGroup>();
  for (const item of items) {
    if (item.suggested_person_id === null || !item.suggested_person_name) continue;
    const group = groups.get(item.suggested_person_id) ?? {
      personId: item.suggested_person_id,
      personName: item.suggested_person_name,
      faces: [],
    };
    group.faces.push(item);
    groups.set(item.suggested_person_id, group);
  }
  return [...groups.values()];
}

// -------------------------------------------------------------------- focus

/** Moves the focus by `delta` cards and stays inside the list. */
export function moveFocus(
  items: readonly Pick<PersonOutlier, "face_id">[],
  currentId: number | undefined,
  delta: number,
): number | undefined {
  if (items.length === 0) return undefined;
  const index = items.findIndex((item) => item.face_id === currentId);
  if (index < 0) return items[delta < 0 ? items.length - 1 : 0].face_id;
  return items[Math.min(items.length - 1, Math.max(0, index + delta))].face_id;
}

/** After faces leave the list the focus goes to the next remaining card, else the previous one. */
export function focusAfterRemoval(
  items: readonly Pick<PersonOutlier, "face_id">[],
  removedIds: ReadonlySet<number>,
  currentId: number | undefined,
): number | undefined {
  const remaining = items.filter((item) => !removedIds.has(item.face_id));
  if (remaining.length === 0) return undefined;
  if (currentId !== undefined && !removedIds.has(currentId)) return currentId;
  const index = items.findIndex((item) => item.face_id === currentId);
  const start = index < 0 ? 0 : index;
  return (
    items.slice(start).find((item) => !removedIds.has(item.face_id)) ??
    [...items.slice(0, start)].reverse().find((item) => !removedIds.has(item.face_id))
  )?.face_id;
}

// ----------------------------------------------------------------- keyboard

export type OutlierKeyAction =
  | { type: "focus"; delta: 1 | -1 }
  | { type: "toggle" }
  | { type: "move" }
  | { type: "remove" }
  | { type: "open" }
  | { type: "clear" };

/**
 * J/K focus, Space select, M move to the suggestion, R remove, Enter open the
 * photo. Combinations with Strg/Alt/Cmd stay with the browser.
 */
export function outlierKeyAction(event: {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
}): OutlierKeyAction | undefined {
  if (event.ctrlKey || event.metaKey || event.altKey) return undefined;
  switch (event.key) {
    case "j":
    case "J":
      return { type: "focus", delta: 1 };
    case "k":
    case "K":
      return { type: "focus", delta: -1 };
    case " ":
    case "Spacebar":
      return { type: "toggle" };
    case "m":
    case "M":
      return { type: "move" };
    case "r":
    case "R":
      return { type: "remove" };
    case "Enter":
      return { type: "open" };
    case "Escape":
      return { type: "clear" };
    default:
      return undefined;
  }
}

/** Space and Enter keep their meaning on buttons, checkboxes and links inside a card. */
export function keyBelongsToControl(
  action: OutlierKeyAction,
  targetIsControl: boolean,
  targetIsTextInput: boolean,
): boolean {
  if (targetIsTextInput) return true;
  return targetIsControl && (action.type === "toggle" || action.type === "open");
}

// ----------------------------------------------------------------- feedback

export type OutlierMutation = "move" | "remove" | "not_face" | "assign";

const faceCount = (count: number) =>
  `${count.toLocaleString("de-DE")} ${count === 1 ? "Gesicht" : "Gesichter"}`;

/** Success notice after a change; the undo button follows it. */
export function outlierFeedback(kind: OutlierMutation, count: number, targetName?: string): string {
  const faces = faceCount(count);
  switch (kind) {
    case "remove":
      return `${faces} aus der Person entfernt. Sie liegen jetzt unter „Ohne Namen“.`;
    case "not_face":
      return `${faces} als „Kein Gesicht“ aussortiert.`;
    default:
      return `${faces} zu „${targetName ?? "Person"}“ verschoben.`;
  }
}

/** Confirmation text when a change reaches faces a person decided on before. */
export function protectedWarning(
  targets: readonly Pick<PersonOutlier, "is_manual" | "is_confirmed">[],
): string | undefined {
  const decided = targets.filter(isHumanDecided).length;
  if (decided === 0) return undefined;
  return decided === 1
    ? "Dieses Gesicht hast du selbst zugeordnet oder bestätigt."
    : `${decided} dieser Gesichter hast du selbst zugeordnet oder bestätigt.`;
}

// ------------------------------------------------------------------- groups

export function chunk<T>(items: readonly T[], size: number): T[][] {
  const parts: T[][] = [];
  for (let start = 0; start < items.length; start += size)
    parts.push(items.slice(start, start + size));
  return parts;
}

/** The group without faces that already left it; null once nothing remains. */
export function visibleGroup(
  group: OutlierGroup,
  removed: ReadonlySet<number>,
): OutlierGroup | null {
  const faces = group.faces.filter((face) => !removed.has(face.face_id));
  if (faces.length === 0) return null;
  if (faces.length === group.faces.length) return group;
  return {
    ...group,
    faces,
    face_count: faces.length,
    face_ids: faces.map((face) => face.face_id),
    preview_face_ids: group.preview_face_ids.filter((id) => !removed.has(id)),
    contains_confirmed: faces.some((face) => face.is_confirmed),
    confirmed_face_count: faces.filter((face) => face.is_confirmed).length,
    manual_face_count: faces.filter((face) => face.is_manual).length,
    contains_manual: faces.some((face) => face.is_manual),
  };
}

export const visibleGroups = (
  groups: readonly OutlierGroup[],
  removed: ReadonlySet<number>,
): OutlierGroup[] => groups.flatMap((group) => visibleGroup(group, removed) ?? []);

/** A group larger than the rest of the person may well be the right side. */
export const groupOutgrowsCore = (group: Pick<OutlierGroup, "face_count" | "core_face_count">) =>
  group.face_count > group.core_face_count;

export const GROUP_SIZE_HINT =
  "Diese Gruppe ist größer als der Rest – prüfe, welche Seite richtig ist.";

/** Every face of the group except those the person deselected. */
export function groupTargets(
  group: OutlierGroup,
  deselected: ReadonlySet<number>,
): PersonOutlier[] {
  return group.faces
    .filter((face) => !deselected.has(face.face_id))
    .map((face) => ({
      face_id: face.face_id,
      image_id: face.image_id,
      cluster_id: face.cluster_id,
      score: 1,
      reason: group.reason,
      reason_code: "foreign_group",
      suggested_person_id: group.suggested_person_id,
      suggested_person_name: group.suggested_person_name,
      related_person_id: group.nearest_other_person_id,
      group_id: group.group_id,
      group_face_count: group.face_count,
      distance_to_core: group.distance_to_core,
      provenance: face.provenance ?? (face.is_manual ? "manual" : null),
      is_manual: face.is_manual,
      is_confirmed: face.is_confirmed,
    }));
}

/** Manual faces are common in a group; only trusted examples need a second look. */
export function confirmedWarning(
  targets: readonly Pick<PersonOutlier, "is_confirmed">[],
): string | undefined {
  const confirmed = targets.filter((item) => item.is_confirmed).length;
  if (confirmed === 0) return undefined;
  return confirmed === 1
    ? "Eines dieser Gesichter hast du als Referenz der Person bestätigt."
    : `${confirmed} dieser Gesichter hast du als Referenz der Person bestätigt.`;
}

export function groupSizeLabel(count: number): string {
  return `${count.toLocaleString("de-DE")} ${count === 1 ? "Gesicht" : "Gesichter"}`;
}

/** Overview line for the profile; empty when no whole group stands out. */
export function foreignGroupSummary(
  groupCount: number,
  faceCount: number,
  personLabel: string,
): string {
  if (groupCount <= 0 || faceCount <= 0) return "";
  const faces = `${faceCount.toLocaleString("de-DE")} ${faceCount === 1 ? "Gesicht" : "Gesichtern"}`;
  return groupCount === 1
    ? `1 Gruppe mit ${faces} passt nicht zu ${personLabel}`
    : `${groupCount.toLocaleString("de-DE")} Gruppen mit ${faces} passen nicht zu ${personLabel}`;
}

/** Faces of the groups are listed in their own section, not again in the ranked grid. */
export function withoutGroupFaces<T extends Pick<PersonOutlier, "face_id">>(
  items: readonly T[],
  groups: readonly OutlierGroup[],
): T[] {
  const inGroups = new Set(groups.flatMap((group) => group.face_ids));
  return inGroups.size === 0 ? [...items] : items.filter((item) => !inGroups.has(item.face_id));
}
