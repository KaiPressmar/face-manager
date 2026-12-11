"""Keep cluster IDs stable when a rebuild leaves a group essentially unchanged.

Open views, selections and suggestion dismissals refer to cluster IDs. A
scoped rebuild computes a fresh partition, so without this mapping every group
would receive a new ID even when its faces did not change.

Matching rule: a new group inherits an old cluster's ID only when their shared
faces are a strict majority of *both* the old cluster and the new group
(overlap * 2 > size on each side, which implies a Jaccard index above 1/3).
Because a strict majority of a set can only overlap one other disjoint set,
the rule is already one-to-one; the greedy pass by descending overlap keeps
the result deterministic. Consequences:

* unchanged membership keeps every ID;
* a split keeps the ID only for the part holding the majority of the old
  cluster (an even split keeps none);
* a merge keeps the ID of the old cluster that forms the majority of the new
  group (no ID when no single old cluster dominates).

Only clusters whose faces all belong to the rebuilt group are reused. A
cluster that also holds faces outside the group (hidden review, incomparable
embeddings) keeps those faces under its ID, exactly as before. Because the
group is one person's clusters or the unnamed pool, a reused cluster already
has the group's person and no human decision is reassigned.
"""

from collections import Counter
from collections.abc import Mapping, Sequence

Partition = tuple[Sequence[int], Sequence[int], Sequence[int]]


def load_previous_clusters(cur, face_table: str) -> tuple[dict[int, int], dict[int, int]]:
    """Read the faces' current clusters and those clusters' total sizes.

    ``face_table`` holds exactly the faces of the group being rebuilt. Must run
    in the same snapshot as the group read so the write can trust it.
    """
    previous = {
        int(row[0]): int(row[1])
        for row in cur.execute(
            f"SELECT f.id, f.cluster_id FROM face f JOIN {face_table} t ON t.id = f.id "
            "WHERE f.cluster_id IS NOT NULL"
        ).fetchall()
    }
    sizes = {
        int(row[0]): int(row[1])
        for row in cur.execute(
            f"""
            SELECT cluster_id, COUNT(*) FROM face
            WHERE cluster_id IN (
                SELECT DISTINCT f.cluster_id FROM face f JOIN {face_table} t ON t.id = f.id
                WHERE f.cluster_id IS NOT NULL
            )
            GROUP BY cluster_id
            """
        ).fetchall()
    }
    return previous, sizes


def match_cluster_identities(
    groups: Mapping[object, Sequence[int]],
    previous_cluster_by_face: Mapping[int, int],
    previous_cluster_sizes: Mapping[int, int],
) -> dict[object, int]:
    """Map new group keys to the old cluster ID each one may keep."""
    in_group = Counter(previous_cluster_by_face.values())
    reusable = {
        cluster_id for cluster_id, count in in_group.items()
        if previous_cluster_sizes.get(cluster_id) == count
    }
    candidates = []
    for order, (key, face_ids) in enumerate(groups.items()):
        overlaps = Counter(
            previous_cluster_by_face[face_id] for face_id in face_ids
            if face_id in previous_cluster_by_face
        )
        for cluster_id, overlap in overlaps.items():
            if cluster_id in reusable and 2 * overlap > len(face_ids) and 2 * overlap > in_group[cluster_id]:
                candidates.append((-overlap, cluster_id, order, key))
    candidates.sort(key=lambda item: item[:3])
    matched: dict[object, int] = {}
    taken: set[int] = set()
    for _, cluster_id, _, key in candidates:
        if key not in matched and cluster_id not in taken:
            matched[key] = cluster_id
            taken.add(cluster_id)
    return matched


def reuse_cluster_ids(
    partition: Partition | None,
    previous_cluster_by_face: Mapping[int, int],
    previous_cluster_sizes: Mapping[int, int],
) -> tuple[Partition | None, list[int]]:
    """Relabel a planned partition so matched groups carry their old IDs.

    Returns the partition and the reused IDs for ``existing_cluster_ids``.
    Unmatched groups get negative labels that cannot collide with a stored ID,
    so they still receive new clusters. Faces without usable embeddings become
    single-face groups here, which matches how they would be written anyway.
    """
    if partition is None:
        return None, []
    face_ids, labels, without_embeddings = partition
    groups: dict[object, list[int]] = {}
    for face_id, label in zip(face_ids, labels):
        groups.setdefault(("group", int(label)), []).append(int(face_id))
    for face_id in without_embeddings:
        groups[("single", int(face_id))] = [int(face_id)]
    matched = match_cluster_identities(groups, previous_cluster_by_face, previous_cluster_sizes)

    resolved = {
        key: matched.get(key, -index)
        for index, key in enumerate(groups, start=1)
    }
    new_face_ids: list[int] = []
    new_labels: list[int] = []
    for key, members in groups.items():
        new_face_ids.extend(members)
        new_labels.extend([resolved[key]] * len(members))
    return (new_face_ids, new_labels, []), sorted(matched.values())
