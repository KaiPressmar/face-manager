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

/** Faces shown per group before „weitere anzeigen“; hidden faces keep the group's selection. */
export const FACES_PER_GROUP = 24;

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

/** Largest selection the server accepts in one call. */
export const MAX_BATCH_ACCEPT_FACES = 5000;

/**
 * Split the selected faces into calls of at most `max` faces. Groups stay
 * together where they fit, so a group is not split across two calls unless it
 * is larger than one call itself.
 */
export function planAcceptChunks(groups: readonly BatchGroupLike[], excluded: ReadonlySet<number>,
  unavailable: ReadonlySet<number> = new Set(), max = MAX_BATCH_ACCEPT_FACES): number[][] {
  const chunks: number[][] = [];
  let chunk: number[] = [];
  const seen = new Set<number>();
  for (const group of groups) {
    const faces = group.face_ids.filter((id) => !seen.has(id) && !excluded.has(id) && !unavailable.has(id));
    faces.forEach((id) => seen.add(id));
    if (!faces.length) continue;
    if (chunk.length && chunk.length + faces.length > max) {
      chunks.push(chunk);
      chunk = [];
    }
    for (let start = 0; start < faces.length; start += max) {
      const part = faces.slice(start, start + max);
      if (chunk.length + part.length > max) {
        chunks.push(chunk);
        chunk = [];
      }
      chunk.push(...part);
    }
  }
  if (chunk.length) chunks.push(chunk);
  return chunks;
}

/**
 * Faces an „accept all“ would assign: every proposed face of the person minus
 * the excluded ones and the loaded faces without a preview. Faces not loaded
 * yet count as selected; the user has not seen them to exclude them.
 */
export function selectedTotal(faceCount: number, groups: readonly BatchGroupLike[], excluded: ReadonlySet<number>,
  unavailable: ReadonlySet<number> = new Set()) {
  const loaded = new Set(groups.flatMap((group) => group.face_ids));
  let left = 0;
  left += excluded.size;
  for (const id of loaded) if (unavailable.has(id) && !excluded.has(id)) left += 1;
  return Math.max(0, faceCount - left);
}

/**
 * After an accept, the person can still be listed with faces the reviewer
 * deliberately left out until the next suggestion pass. It counts as settled
 * when every listed face is one of them.
 */
export function isSettledEntry(entry: { token: string; face_count: number; group_offset: number; group_count: number;
  groups: readonly BatchGroupLike[] }, settled: { token: string; faces: ReadonlySet<number> } | undefined) {
  if (!settled || settled.token !== entry.token) return false;
  if (entry.face_count > settled.faces.size) return false;
  return entry.groups.every((group) => group.face_ids.every((id) => settled.faces.has(id)));
}

/**
 * Faces the reviewer could actually look at: the shown part of a group that was on screen,
 * or all faces of a group that was expanded. `seenKeys` and `expandedKeys` hold group keys.
 */
export function viewedBatchFaces(groups: readonly BatchGroupLike[], seenKeys: ReadonlySet<string>,
  expandedKeys: ReadonlySet<string> = new Set(), perGroup = FACES_PER_GROUP) {
  const viewed = new Set<number>();
  for (const group of groups) {
    const key = batchGroupKey(group);
    const expanded = expandedKeys.has(key);
    if (!expanded && !seenKeys.has(key)) continue;
    (expanded ? group.face_ids : group.face_ids.slice(0, perGroup)).forEach((id) => viewed.add(id));
  }
  return viewed;
}

/**
 * Selected faces of the loaded groups the reviewer has not looked at: groups that never were on
 * screen, and faces behind „weitere anzeigen“. Faces of groups not loaded yet are counted by the caller.
 */
export function countUnseenFaces(groups: readonly BatchGroupLike[], seenKeys: ReadonlySet<string>,
  expandedKeys: ReadonlySet<string>, excluded: ReadonlySet<number>, unavailable: ReadonlySet<number> = new Set(),
  perGroup = FACES_PER_GROUP) {
  const viewed = viewedBatchFaces(groups, seenKeys, expandedKeys, perGroup);
  return selectedBatchFaces(groups, excluded, unavailable).filter((id) => !viewed.has(id)).length;
}

/** The groups reduced to the faces in `allowed`; groups without any of them disappear. */
export function restrictToFaces<T extends BatchGroupLike>(groups: readonly T[], allowed: ReadonlySet<number>): T[] {
  return groups.flatMap((group) => {
    const kept = group.face_ids.filter((id) => allowed.has(id));
    if (!kept.length) return [];
    return [kept.length === group.face_ids.length ? group : { ...group, face_ids: kept }];
  });
}

/** What `applyPartialAccept` changes of a listed person. */
export interface PartialAcceptable {
  person_id: number;
  face_count: number;
  group_count: number;
  groups: BatchGroupLike[];
  nextGroupOffset: number;
}

/**
 * Proposed faces of the person that stay open after an accept of `accepted`: neither accepted,
 * nor deliberately left out (excluded) or without a preview among the loaded faces.
 */
export function openFacesAfterAccept(person: Pick<PartialAcceptable, "face_count" | "groups">, accepted: readonly number[],
  excluded: ReadonlySet<number>, unavailable: ReadonlySet<number> = new Set()) {
  const taken = new Set(accepted);
  let leftOut = 0;
  const counted = new Set<number>();
  for (const group of person.groups) {
    for (const id of group.face_ids) {
      if (counted.has(id)) continue;
      counted.add(id);
      if (!taken.has(id) && (excluded.has(id) || unavailable.has(id))) leftOut += 1;
    }
  }
  return Math.max(0, person.face_count - taken.size - leftOut);
}

/**
 * After a partial accept the person keeps its place in the queue with fewer faces and groups.
 * Only the entry of `personId` changes; the list keeps its order.
 */
export function applyPartialAccept<T extends PartialAcceptable>(persons: readonly T[], personId: number,
  accepted: readonly number[]): T[] {
  const taken = new Set(accepted);
  return persons.map((person) => {
    if (person.person_id !== personId) return person;
    const groups = withoutFaces(person.groups, taken);
    const vanished = person.groups.length - groups.length;
    return {
      ...person, groups, face_count: Math.max(0, person.face_count - taken.size),
      group_count: Math.max(groups.length, person.group_count - vanished),
      nextGroupOffset: Math.max(0, person.nextGroupOffset - vanished),
    };
  });
}

/**
 * Keep the displayed order of persons across a reload: persons in `pinned` come first in that
 * order, all others follow in their given order.
 */
export function orderByPinned<T extends { person_id: number }>(persons: readonly T[], pinned: readonly number[] | null): T[] {
  if (!pinned?.length) return [...persons];
  const rank = new Map(pinned.map((id, index) => [id, index]));
  const known = persons.filter((person) => rank.has(person.person_id))
    .sort((left, right) => rank.get(left.person_id)! - rank.get(right.person_id)!);
  return [...known, ...persons.filter((person) => !rank.has(person.person_id))];
}
