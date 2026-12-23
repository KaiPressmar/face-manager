"""Merge fragments of one appearance group after a rebuild.

Incremental clustering splits one person into many small groups: near ties
start a new group, burst-heavy folders fail the support gates and peripheral
faces seed their own groups. This pass joins those fragments by their
centroids. It runs inside one rebuild group, so either within one named
person or within the unnamed pool, and never across persons.

Pairs of groups are visited from the closest centroids outward and joined
with a union-find. A join must keep the merged group coherent:

* the centroids of both merged groups stay within ``merge_threshold``;
* the robust (95th percentile) distance between members of both sides stays
  within ``max_distance``, which is the profile's outlier threshold, so a
  chain of close pairs cannot connect two distant appearances;
* no photo contributes two distinct face boxes;
* no stored separation lies between both sides;
* both sides carry the same rejections, so a group the person dismissed for
  someone keeps that decision instead of absorbing other faces;
* both sides belong to the same person, if persons are given.

The visit order and labels only depend on the input, so the result is
deterministic.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np

from ..models.clustering import _capture_keys, _distinct_boxes, _metadata, _photo_keys

# Measured on a real library: fragments of one named person lie a median
# 0.115 (75th percentile 0.17) apart and different people almost never
# below 0.7. The pool stays below 0.3 because the synthetic quality corpus
# holds look-alike strangers (siblings, children) whose centres lie 0.2-0.35
# apart; 0.3 joined some of them, 0.25 joined none. Within one named person a
# join cannot mix people, so it may reach further.
POOL_MERGE_THRESHOLD = 0.25
PERSON_MERGE_THRESHOLD = 0.35
_CANDIDATE_BLOCK = 512
# Compare at most this many members per side for the linkage check.
_LINKAGE_SAMPLE = 256
_LINKAGE_QUANTILE = 0.95


@dataclass(frozen=True)
class MergeConstraints:
    """Human decisions a merge must keep, keyed by face ID."""

    cannot_link: tuple[tuple[int, int], ...] = ()
    rejections: Mapping[int, frozenset[int]] = field(default_factory=dict)


def derive_merge_thresholds(neighbor_threshold: float) -> dict[str, float]:
    """Scale the merge thresholds with the chosen strictness, capped by the measured defaults."""
    neighbor = float(np.clip(neighbor_threshold, 0.0, 1.0))
    return {
        "merge_threshold": float(min(POOL_MERGE_THRESHOLD, neighbor * 0.6)),
        "person_merge_threshold": float(min(PERSON_MERGE_THRESHOLD, neighbor * 0.7)),
    }


def group_merge_threshold(profile: Mapping[str, float], person_id: int | None) -> float:
    """Return the merge threshold for one person's groups or for the unnamed pool."""
    derived = derive_merge_thresholds(profile["neighbor_threshold"])
    key = "merge_threshold" if person_id is None else "person_merge_threshold"
    return float(profile.get(key, derived[key]))


def load_merge_constraints(cur, face_table: str, *, unnamed: bool) -> MergeConstraints:
    """Read the separations and rejections that apply to the faces in ``face_table``.

    Rejections only matter in the unnamed pool: a named person's groups keep
    their person whatever their subgroups look like.
    """
    tables = {row[0] for row in cur.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    pairs: tuple[tuple[int, int], ...] = ()
    if "face_pair_separation" in tables:
        pairs = tuple(
            (int(row[0]), int(row[1]))
            for row in cur.execute(f"""
            SELECT s.first_face_id, s.second_face_id FROM face_pair_separation s
            JOIN {face_table} a ON a.id = s.first_face_id JOIN {face_table} b ON b.id = s.second_face_id
            ORDER BY s.first_face_id, s.second_face_id
        """).fetchall()
        )
    rejected: defaultdict[int, set[int]] = defaultdict(set)
    queries = []
    if unnamed and "face_person_rejection" in tables:
        queries.append(
            f"SELECT r.face_id, r.person_id FROM face_person_rejection r JOIN {face_table} t ON t.id = r.face_id"
        )
    if unnamed and "cluster_person_suggestion" in tables:
        # A dismissed suggestion is a decision about the group as it was.
        queries.append(f"""
            SELECT f.id, s.person_id FROM cluster_person_suggestion s
            JOIN face f ON f.cluster_id = s.cluster_id JOIN {face_table} t ON t.id = f.id
            WHERE s.status = 'dismissed'
        """)
    for query in queries:
        for face_id, person_id in cur.execute(query).fetchall():
            rejected[int(face_id)].add(int(person_id))
    return MergeConstraints(pairs, {face_id: frozenset(people) for face_id, people in rejected.items()})


def constraint_rows(constraints: MergeConstraints | None, stable_ids, order) -> tuple[list, list | None]:
    """Translate face-ID constraints to rows of the ordered embedding matrix."""
    if constraints is None or stable_ids is None:
        return [], None
    position = {stable_ids[row]: index for index, row in enumerate(order)}
    pairs = [
        (position[first], position[second])
        for first, second in constraints.cannot_link
        if first in position and second in position
    ]
    rejections = None
    if constraints.rejections:
        rejections = [constraints.rejections.get(stable_ids[row], frozenset()) for row in order]
    return pairs, rejections


class _Component:
    __slots__ = ("rows", "total", "photos", "partners", "signature", "person")

    def __init__(self, rows, total, photos, partners, signature, person):
        self.rows = rows
        self.total = total
        self.photos = photos
        self.partners = partners
        self.signature = signature
        self.person = person

    def centroid(self) -> np.ndarray:
        return self.total / (np.linalg.norm(self.total) + 1e-12)


def _quantile(values: np.ndarray, quantile: float) -> float:
    """Match ``np.quantile`` (linear) without its overhead for many tiny arrays."""
    if values.size == 1:
        return float(values[0])
    position = quantile * (values.size - 1)
    lower = int(position)
    ordered = np.partition(values, (lower, min(lower + 1, values.size - 1)))
    upper_value = float(ordered[min(lower + 1, values.size - 1)])
    return float(ordered[lower]) + (upper_value - float(ordered[lower])) * (position - lower)


def _sample(rows: list[int]) -> list[int]:
    if len(rows) <= _LINKAGE_SAMPLE:
        return rows
    step = -(-len(rows) // _LINKAGE_SAMPLE)
    return rows[::step]


def _candidate_pairs(centroids: np.ndarray, merge_threshold: float, check_cancelled) -> list[tuple[float, int, int]]:
    """Return every centroid pair within the threshold, closest first.

    An exact blockwise search over the upper triangle keeps the result
    independent of index randomness and thread scheduling; a matrix product
    per block keeps 34,000 groups at a few seconds.
    """
    count = len(centroids)
    # Matrix products may differ in the last bits between thread counts; the
    # margin keeps every borderline pair for the exact recomputation below.
    minimum_similarity = 1.0 - merge_threshold - 1e-3
    lefts, rights = [], []
    for start in range(0, count, _CANDIDATE_BLOCK):
        if check_cancelled is not None:
            check_cancelled()
        similarities = centroids[start : start + _CANDIDATE_BLOCK] @ centroids[start:].T
        left, right = np.divmod(np.flatnonzero(similarities >= minimum_similarity), similarities.shape[1])
        right += start
        left += start
        upper = right > left
        lefts.append(left[upper])
        rights.append(right[upper])
    left = np.concatenate(lefts) if lefts else np.empty(0, dtype=np.int64)
    right = np.concatenate(rights) if rights else np.empty(0, dtype=np.int64)
    # Row-wise products do not depend on the thread count, so the order is stable.
    exact = np.empty(len(left), dtype=np.float64)
    for start in range(0, len(left), _CANDIDATE_BLOCK * 64):
        stop = start + _CANDIDATE_BLOCK * 64
        exact[start:stop] = 1.0 - np.einsum("ij,ij->i", centroids[left[start:stop]], centroids[right[start:stop]])
    keep = exact <= merge_threshold
    left, right, exact = left[keep], right[keep], exact[keep]
    order = np.lexsort((right, left, exact))
    return list(zip(exact[order].tolist(), left[order].tolist(), right[order].tolist()))


def merge_clusters_by_centroid(
    embeddings: np.ndarray,
    cluster_ids: np.ndarray,
    merge_threshold: float,
    max_distance: float,
    *,
    capture_ids=None,
    photo_ids=None,
    boxes=None,
    person_ids=None,
    cannot_link: Iterable[tuple[int, int]] = (),
    rejections=None,
    check_cancelled: Callable[[], None] | None = None,
) -> np.ndarray:
    """Join groups whose centroids are close while every guard holds.

    ``cannot_link`` holds row pairs that must stay apart. ``rejections``
    aligns one set of rejected persons with each row. Each merged group keeps
    the label of its largest original group, so stable cluster IDs follow the
    majority of the faces.
    """
    values = np.asarray(embeddings, dtype=np.float32)
    labels = np.asarray(cluster_ids, dtype=int)
    if values.ndim != 2 or labels.shape != (values.shape[0],):
        raise ValueError("Embeddings and cluster IDs must have matching rows")
    count = values.shape[0]
    if count < 2 or merge_threshold <= 0:
        return labels.copy()
    photos = _metadata(photo_ids, count, "Photo IDs")
    captures = _capture_keys(capture_ids, photos)
    boxes = _metadata(boxes, count, "Boxes")
    people = _metadata(person_ids, count, "Person IDs")
    signatures = _metadata(rejections, count, "Rejections")
    norms = np.linalg.norm(values, axis=1, keepdims=True)
    valid = np.isfinite(norms[:, 0]) & (norms[:, 0] > 1e-12)
    values = np.divide(values, norms, out=np.zeros_like(values), where=valid[:, None])

    unique_labels, inverse = np.unique(labels, return_inverse=True)
    members: list[list[int]] = [[] for _ in unique_labels]
    for row, group in enumerate(inverse.tolist()):
        members[group].append(row)
    partners_by_row: defaultdict[int, set[int]] = defaultdict(set)
    for first, second in cannot_link:
        partners_by_row[int(first)].add(int(second))
        partners_by_row[int(second)].add(int(first))

    components: list[_Component | None] = []
    for rows in members:
        if check_cancelled is not None and len(components) % 4096 == 0:
            check_cancelled()
        person_set = {people[row] for row in rows}
        if not all(valid[row] for row in rows) or len(person_set) > 1:
            components.append(None)
            continue
        group_photos: dict[object, list] = {}
        for row in rows:
            for key in _photo_keys(photos[row], captures[row], boxes[row]):
                group_photos.setdefault(key, []).append(boxes[row])
        components.append(
            _Component(
                list(rows),
                values[rows].sum(axis=0, dtype=np.float64),
                group_photos,
                {partner for row in rows for partner in partners_by_row.get(row, ())},
                frozenset().union(*(signatures[row] or frozenset() for row in rows)),
                person_set.pop(),
            )
        )
    mergeable = [index for index, component in enumerate(components) if component is not None]
    if len(mergeable) < 2:
        return labels.copy()
    centroids = np.vstack([components[index].centroid() for index in mergeable]).astype(np.float32)
    pairs = _candidate_pairs(centroids, merge_threshold, check_cancelled)

    parent = list(range(len(components)))

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def compatible(first: _Component, second: _Component) -> bool:
        if first.person != second.person or first.signature != second.signature:
            return False
        if first.partners and not first.partners.isdisjoint(second.rows):
            return False
        if 1.0 - float(first.centroid() @ second.centroid()) > merge_threshold + 1e-9:
            return False
        small, large = (first, second) if len(first.photos) <= len(second.photos) else (second, first)
        for key, key_boxes in small.photos.items():
            other_boxes = large.photos.get(key)
            if other_boxes and any(_distinct_boxes(box, other) for box in key_boxes for other in other_boxes):
                return False
        cross = 1.0 - values[_sample(first.rows)] @ values[_sample(second.rows)].T
        return _quantile(cross.ravel(), _LINKAGE_QUANTILE) <= max_distance + 1e-9

    # Components only change by growing, so a rejected pair of unchanged
    # components needs no second check.
    rejected: set[tuple[int, int, int, int]] = set()
    for visited, (_, left, right) in enumerate(pairs):
        if check_cancelled is not None and visited % 4096 == 0:
            check_cancelled()
        first_root, second_root = sorted((find(mergeable[left]), find(mergeable[right])))
        if first_root == second_root:
            continue
        first, second = components[first_root], components[second_root]
        state = (first_root, len(first.rows), second_root, len(second.rows))
        if state in rejected:
            continue
        if not compatible(first, second):
            rejected.add(state)
            continue
        if len(first.rows) < len(second.rows) or (len(first.rows) == len(second.rows) and second_root < first_root):
            first_root, second_root, first, second = second_root, first_root, second, first
        parent[second_root] = first_root
        first.rows.extend(second.rows)
        first.total = first.total + second.total
        for key, key_boxes in second.photos.items():
            first.photos.setdefault(key, []).extend(key_boxes)
        first.partners |= second.partners
        components[second_root] = None

    roots: defaultdict[int, list[int]] = defaultdict(list)
    for index in mergeable:
        roots[find(index)].append(index)
    merged = labels.copy()
    for groups in roots.values():
        if len(groups) < 2:
            continue
        keeper = min(groups, key=lambda index: (-len(members[index]), int(unique_labels[index])))
        for index in groups:
            merged[members[index]] = unique_labels[keeper]
    return merged
