/**
 * Selection rules for the per-person batch review. Every proposed face starts
 * selected; the user excludes faces or whole groups. Exclusions are kept as
 * face ids, so they survive a reload of the batch and a regrouping.
 */

export interface BatchGroupLike {
  cluster_id: number | null;
  face_ids: number[];
}

export interface BatchFocus {
  group: number;
  face: number;
}

export type FocusMove = "next-face" | "previous-face" | "next-group" | "previous-group" | "first" | "last";

export function batchGroupKey(group: BatchGroupLike) {
  return group.cluster_id === null ? `faces-${group.face_ids[0] ?? "empty"}` : `group-${group.cluster_id}`;
}

export function toggleFaceExclusion(excluded: ReadonlySet<number>, faceId: number): ReadonlySet<number> {
  const next = new Set(excluded);
  if (next.has(faceId)) next.delete(faceId);
  else next.add(faceId);
  return next;
}

export function isGroupExcluded(excluded: ReadonlySet<number>, group: BatchGroupLike) {
  return group.face_ids.length > 0 && group.face_ids.every((id) => excluded.has(id));
}

/** Exclude the whole group, or include it again when it is already fully excluded. */
export function toggleGroupExclusion(excluded: ReadonlySet<number>, group: BatchGroupLike): ReadonlySet<number> {
  const next = new Set(excluded);
  if (isGroupExcluded(excluded, group)) group.face_ids.forEach((id) => next.delete(id));
  else group.face_ids.forEach((id) => next.add(id));
  return next;
}

/** Faces that would be accepted: proposed, not excluded, and with a usable preview. */
export function selectedBatchFaces(groups: readonly BatchGroupLike[], excluded: ReadonlySet<number>,
  unavailable: ReadonlySet<number> = new Set()) {
  const selected: number[] = [];
  const seen = new Set<number>();
  for (const group of groups) {
    for (const id of group.face_ids) {
      if (seen.has(id)) continue;
      seen.add(id);
      if (!excluded.has(id) && !unavailable.has(id)) selected.push(id);
    }
  }
  return selected;
}

/** Excluded faces that are still part of the loaded groups. */
export function excludedBatchFaces(groups: readonly BatchGroupLike[], excluded: ReadonlySet<number>) {
  const ids = new Set<number>();
  for (const group of groups) for (const id of group.face_ids) if (excluded.has(id)) ids.add(id);
  return [...ids];
}

/**
 * After a reload, keep the exclusions whose faces are still proposed. Faces
 * not loaded yet keep their exclusion too, so paging does not lose a choice.
 */
export function keepExclusions(excluded: ReadonlySet<number>, groups: readonly BatchGroupLike[], complete: boolean) {
  if (!complete) return excluded;
  const present = new Set(groups.flatMap((group) => group.face_ids));
  const kept = [...excluded].filter((id) => present.has(id));
  return kept.length === excluded.size ? excluded : new Set(kept);
}

/** Append a further page of groups; a group or face already shown is not repeated. */
export function appendGroups<T extends BatchGroupLike>(existing: readonly T[], page: readonly T[]): T[] {
  const keys = new Set(existing.map(batchGroupKey));
  const faces = new Set(existing.flatMap((group) => group.face_ids));
  const added: T[] = [];
  for (const group of page) {
    if (keys.has(batchGroupKey(group))) continue;
    const fresh = group.face_ids.filter((id) => !faces.has(id));
    if (!fresh.length) continue;
    fresh.forEach((id) => faces.add(id));
    keys.add(batchGroupKey(group));
    added.push(fresh.length === group.face_ids.length ? group : { ...group, face_ids: fresh });
  }
  return added.length ? [...existing, ...added] : [...existing];
}

/** Remove faces from the groups (after accepting or dismissing them); empty groups disappear. */
export function withoutFaces<T extends BatchGroupLike>(groups: readonly T[], faceIds: Iterable<number>): T[] {
  const removed = new Set(faceIds);
  return groups.flatMap((group) => {
    const left = group.face_ids.filter((id) => !removed.has(id));
    if (!left.length) return [];
    return [left.length === group.face_ids.length ? group : { ...group, face_ids: left }];
  });
}

/** Faces of a photo conflict that are all still selected; these block accepting. */
export function blockingConflictFaces(conflicts: readonly number[][] | undefined, selected: ReadonlySet<number>) {
  return new Set((conflicts ?? []).filter((ids) => ids.length > 0 && ids.every((id) => selected.has(id))).flat());
}

/**
 * Keyboard focus between faces. `visibleCounts` holds the number of rendered
 * faces per group; empty groups are skipped.
 */
export function moveBatchFocus(visibleCounts: readonly number[], focus: BatchFocus, move: FocusMove): BatchFocus {
  const groups = visibleCounts.length;
  if (!groups) return { group: 0, face: 0 };
  const clampGroup = Math.min(Math.max(focus.group, 0), groups - 1);
  const current = { group: clampGroup, face: Math.min(Math.max(focus.face, 0), Math.max(0, visibleCounts[clampGroup] - 1)) };
  const findGroup = (start: number, step: 1 | -1) => {
    for (let index = start; index >= 0 && index < groups; index += step) if (visibleCounts[index] > 0) return index;
    return -1;
  };
  switch (move) {
    case "first": {
      const group = findGroup(0, 1);
      return group < 0 ? current : { group, face: 0 };
    }
    case "last": {
      const group = findGroup(groups - 1, -1);
      return group < 0 ? current : { group, face: visibleCounts[group] - 1 };
    }
    case "next-group": {
      const group = findGroup(current.group + 1, 1);
      return group < 0 ? current : { group, face: 0 };
    }
    case "previous-group": {
      const group = findGroup(current.group - 1, -1);
      return group < 0 ? current : { group, face: 0 };
    }
    case "next-face": {
      if (current.face + 1 < visibleCounts[current.group]) return { group: current.group, face: current.face + 1 };
      const group = findGroup(current.group + 1, 1);
      return group < 0 ? current : { group, face: 0 };
    }
    case "previous-face": {
      if (current.face > 0) return { group: current.group, face: current.face - 1 };
      const group = findGroup(current.group - 1, -1);
      return group < 0 ? current : { group, face: visibleCounts[group] - 1 };
    }
  }
}
