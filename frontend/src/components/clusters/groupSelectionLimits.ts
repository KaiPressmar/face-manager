/** Limits of one shared action on several „Ohne Namen“ groups. Pure, so the limits can be tested. */

/** Most groups one action may change, so a mistaken click stays recoverable. */
export const MAX_GROUP_SELECTION = 500;
/** Most faces one action may change; the server checks the same faces again. */
export const MAX_GROUP_ACTION_FACES = 5_000;

export interface SelectableGroup {
  cluster_id: number;
  face_count: number;
}

export interface GroupSelectionPlan {
  /** Groups to add, in list order. */
  add: number[];
  /** Groups and faces chosen once they are added. */
  groupCount: number;
  faceCount: number;
  /** The limit that kept further groups out, if any. */
  limitedBy: "groups" | "faces" | null;
}

/**
 * Add the listed groups in order until a limit is reached. It stops at the first group that does
 * not fit, so „Die ersten N Gruppen“ are really the first ones of the list.
 */
export function planGroupSelection(
  groups: readonly SelectableGroup[],
  selected: ReadonlySet<number>,
  selectedFaces: number,
  maxGroups = MAX_GROUP_SELECTION,
  maxFaces = MAX_GROUP_ACTION_FACES,
): GroupSelectionPlan {
  const add: number[] = [];
  let groupCount = selected.size;
  let faceCount = selectedFaces;
  for (const group of groups) {
    if (selected.has(group.cluster_id)) continue;
    if (groupCount >= maxGroups) return { add, groupCount, faceCount, limitedBy: "groups" };
    if (faceCount + group.face_count > maxFaces)
      return { add, groupCount, faceCount, limitedBy: "faces" };
    add.push(group.cluster_id);
    groupCount += 1;
    faceCount += group.face_count;
  }
  return { add, groupCount, faceCount, limitedBy: null };
}

/** Why one more group cannot be chosen, or null when it can. */
export function groupSelectionBlock(
  faceCount: number,
  selectedGroups: number,
  selectedFaces: number,
  maxGroups = MAX_GROUP_SELECTION,
  maxFaces = MAX_GROUP_ACTION_FACES,
): "groups" | "faces" | null {
  if (selectedGroups >= maxGroups) return "groups";
  if (selectedFaces + faceCount > maxFaces) return "faces";
  return null;
}

const number = new Intl.NumberFormat("de-DE");

/** Explanation of a reached limit, naming it. */
export function groupLimitText(
  limit: "groups" | "faces",
  maxGroups = MAX_GROUP_SELECTION,
  maxFaces = MAX_GROUP_ACTION_FACES,
) {
  return limit === "groups"
    ? `Eine gemeinsame Aktion umfasst höchstens ${number.format(maxGroups)} Gruppen.`
    : `Eine gemeinsame Aktion umfasst höchstens ${number.format(maxFaces)} Gesichter.`;
}

/** Label of the button that chooses the listed groups. */
export function selectGroupsLabel(
  visibleCount: number,
  plan: GroupSelectionPlan,
  alreadyChosen: number,
) {
  const adding = plan.add.length;
  if (!plan.limitedBy) {
    if (alreadyChosen > 0)
      return adding === 1
        ? "Die restliche sichtbare Gruppe auswählen"
        : `Die restlichen ${number.format(adding)} sichtbaren Gruppen auswählen`;
    return visibleCount === 1
      ? "Die sichtbare Gruppe auswählen"
      : `Alle ${number.format(visibleCount)} sichtbaren Gruppen auswählen`;
  }
  if (adding === 0) return "Keine weitere Gruppe auswählbar";
  if (alreadyChosen > 0)
    return adding === 1
      ? "Die nächste Gruppe auswählen"
      : `Die nächsten ${number.format(adding)} Gruppen auswählen`;
  return adding === 1
    ? "Die erste Gruppe auswählen"
    : `Die ersten ${number.format(adding)} Gruppen auswählen`;
}
