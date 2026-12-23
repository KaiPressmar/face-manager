/**
 * Background regrouping gives the same faces new group ids. Selections are kept
 * as face ids; these helpers find the group that now holds most of them.
 */

export interface GroupSummaryLike {
  cluster_id: number;
  representative_face_id?: number | null;
}

/** Group whose current portrait is one of the known faces, if any. */
export function remapByRepresentative(
  knownFaceIds: Iterable<number>,
  groups: readonly GroupSummaryLike[],
) {
  const known = new Set(knownFaceIds);
  const matches = groups.filter(
    (group) => group.representative_face_id != null && known.has(group.representative_face_id),
  );
  return matches.length === 1 ? matches[0].cluster_id : null;
}

/**
 * The group that holds most of the looked-up faces. `lookups` maps a face to its
 * current group (null when the face is gone or no longer in a group). Only
 * groups in `allowed` count; ties keep the group seen first.
 */
export function majorityGroup(
  lookups: ReadonlyMap<number, number | null>,
  allowed: ReadonlySet<number>,
) {
  const counts = new Map<number, number>();
  for (const clusterId of lookups.values()) {
    if (clusterId != null && allowed.has(clusterId))
      counts.set(clusterId, (counts.get(clusterId) ?? 0) + 1);
  }
  let best: number | null = null;
  let bestCount = 0;
  for (const [clusterId, count] of counts) {
    if (count > bestCount) {
      best = clusterId;
      bestCount = count;
    }
  }
  return best;
}

/** Spread a few lookups evenly over the known faces (selected ones listed first). */
export function sampleFaces(selected: readonly number[], others: readonly number[], limit: number) {
  const unique = [...new Set([...selected, ...others])];
  if (unique.length <= limit) return unique;
  const step = unique.length / limit;
  return Array.from({ length: limit }, (_, index) => unique[Math.floor(index * step)]);
}
