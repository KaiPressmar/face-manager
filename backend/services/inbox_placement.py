"""Place faces that were moved back to the unnamed pool after the review write (#300).

Moving faces out of a person or out of the hidden review queues must not hold
the library writer while the whole unnamed pool is searched. The review write
therefore only groups the moved faces among themselves and queues each one in
``face_inbox_placement``. A background pass later compares those temporary
groups with the existing unnamed groups using exact distances and moves a
temporary group into the best matching group in a short compare-and-set write.

A temporary ("pending") group is an unnamed, unlabelled group whose faces are
all queued. Once another face joins such a group, a person decides about it or
a rebuild regroups it, its queue rows are no longer pending and are dropped.
Queue rows of faces that went back to a person (for example by undo) stay
dormant so that a redo can still place them.

The placement never merges into a person's group, never puts a face back
into the group it was just taken out of (``excluded_cluster_id``), and keeps
separations, rejections, and the rule that one photo contributes at most one
face to a group.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np

from ..db.schema import FACE_REVIEW_STATUS_ACTIVE
from ..models.clustering import _capture_keys, _distinct_boxes, _independent_rows, _photo_keys
from .cluster_merge import group_merge_threshold
from .comparable_embeddings import comparable_embedding_condition

PLACEMENT_TABLE = "face_inbox_placement"
# Exact distances are computed in blocks of candidate rows to bound memory.
_DISTANCE_BLOCK = 16_384
# Units whose distances are computed together.
_UNIT_CHUNK = 64

_PENDING_GROUPS_SQL = f"""
    SELECT f.cluster_id
    FROM {PLACEMENT_TABLE} p
    JOIN face f ON f.id = p.face_id
    JOIN cluster c ON c.id = f.cluster_id
    WHERE c.person_id IS NULL AND c.label IS NULL AND f.review_status = '{FACE_REVIEW_STATUS_ACTIVE}'
    GROUP BY f.cluster_id
    HAVING COUNT(*) = (SELECT COUNT(*) FROM face member WHERE member.cluster_id = f.cluster_id)
"""


def _table_exists(cur, name: str) -> bool:
    return (
        cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (name,),
        ).fetchone()
        is not None
    )


def placement_available(cur) -> bool:
    return _table_exists(cur, PLACEMENT_TABLE)


def _ensure_placement_table(cur) -> None:
    """Keep the helpers usable on lean test schemas (same DDL as migration 6)."""
    cur.execute(f"""
        CREATE TABLE IF NOT EXISTS {PLACEMENT_TABLE} (
            face_id INTEGER PRIMARY KEY REFERENCES face(id) ON DELETE CASCADE,
            excluded_cluster_id INTEGER,
            queued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)


def queue_inbox_placement(cur, excluded_by_face: Mapping[int, int | None]) -> None:
    """Queue faces for placement; a new queue entry replaces an older one."""
    if not excluded_by_face:
        return
    _ensure_placement_table(cur)
    cur.executemany(
        f"INSERT OR REPLACE INTO {PLACEMENT_TABLE}(face_id, excluded_cluster_id) VALUES (?, ?)",
        ((int(face_id), None if excluded is None else int(excluded)) for face_id, excluded in excluded_by_face.items()),
    )


def queue_import_placement(cur, face_ids: Iterable[int]) -> None:
    """Queue freshly imported faces of a temporary import group (#294)."""
    queue_inbox_placement(cur, dict.fromkeys((int(face_id) for face_id in face_ids)))


def cluster_is_pending(cur, cluster_id: int) -> bool:
    """Tell whether a group is an unnamed, unlabelled group whose faces all wait for placement.

    A group without any face counts as pending: it is a fresh import group.
    """
    row = cur.execute("SELECT person_id, label FROM cluster WHERE id = ?", (int(cluster_id),)).fetchone()
    if row is None or row[0] is not None or row[1] is not None:
        return False
    if not placement_available(cur):
        return cur.execute("SELECT 1 FROM face WHERE cluster_id = ? LIMIT 1", (int(cluster_id),)).fetchone() is None
    return (
        cur.execute(
            f"""
        SELECT NOT EXISTS (
            SELECT 1 FROM face f
            WHERE f.cluster_id = ?
              AND NOT (f.review_status = '{FACE_REVIEW_STATUS_ACTIVE}'
                       AND EXISTS (SELECT 1 FROM {PLACEMENT_TABLE} p WHERE p.face_id = f.id))
        )
    """,
            (int(cluster_id),),
        ).fetchone()[0]
        == 1
    )


def clear_inbox_placement(cur, face_ids: Iterable[int]) -> None:
    """Forget queued placements after a person decided about the faces."""
    selected = [int(face_id) for face_id in face_ids]
    if selected and placement_available(cur):
        cur.execute(
            f"DELETE FROM {PLACEMENT_TABLE} WHERE face_id IN (SELECT value FROM json_each(?))",
            (json.dumps(selected),),
        )


def pending_placement_cluster_ids(conn) -> set[int]:
    """Return the unnamed groups whose faces all still wait for placement."""
    if not placement_available(conn):
        return set()
    return {int(row[0]) for row in conn.execute(_PENDING_GROUPS_SQL).fetchall()}


def count_pending_inbox_placements(conn) -> int:
    """Count faces in groups that still wait for placement."""
    if not placement_available(conn):
        return 0
    return int(
        conn.execute(f"""
        SELECT COUNT(*) FROM face WHERE cluster_id IN ({_PENDING_GROUPS_SQL})
    """).fetchone()[0]
    )


def annotate_placement_pending(conn, summaries: list[dict]) -> list[dict]:
    """Mark cluster summaries whose group is still being placed."""
    pending = pending_placement_cluster_ids(conn) if summaries else set()
    for summary in summaries:
        if summary["cluster_id"] in pending:
            summary["placement_pending"] = True
    return summaries


def group_detached_faces(cur, face_ids: Iterable[int], excluded_by_face: Mapping[int, int | None]) -> int:
    """Group detached active faces only among themselves and queue their placement.

    Runs inside the review write. Its cost depends on the moved faces only,
    never on the size of the unnamed pool.
    """
    from .cluster_merge import load_merge_constraints
    from .storage import (
        _RECLUSTER_FACE_IDS_TABLE,
        _apply_inbox_partition,
        _load_recluster_target_rows,
        _plan_fresh_inbox_clusters,
        _recluster_capture_projection,
        _replace_recluster_temp_ids,
        get_clustering_profile,
    )

    normalized = sorted({int(face_id) for face_id in face_ids})
    if not normalized:
        return 0
    _replace_recluster_temp_ids(cur, _RECLUSTER_FACE_IDS_TABLE, normalized)
    projection, image_join = _recluster_capture_projection(cur)
    rows = _load_recluster_target_rows(cur, projection, image_join)
    if not rows:
        return 0
    profile = get_clustering_profile(cur)
    constraints = load_merge_constraints(cur, _RECLUSTER_FACE_IDS_TABLE, unnamed=True)
    partition = _plan_fresh_inbox_clusters(rows, profile, merge_constraints=constraints)
    _apply_inbox_partition(cur, normalized, partition, enforce_separations=True)
    queue_inbox_placement(cur, {int(row["id"]): excluded_by_face.get(int(row["id"])) for row in rows})
    return len(rows)


@dataclass(frozen=True)
class PlacementUnit:
    """One temporary group and the decision for it."""

    source_cluster_id: int
    queued: tuple[tuple[int, int | None, str], ...]
    target_cluster_id: int | None = None
    target_state: tuple | None = None

    @property
    def face_ids(self) -> list[int]:
        return [face_id for face_id, _, _ in self.queued]


@dataclass
class PlacementInputs:
    units: list[PlacementUnit]
    settled: list[tuple[int, int]]
    unit_rows: list = field(default_factory=list)
    candidate_rows: list = field(default_factory=list)
    labels: dict[int, str | None] = field(default_factory=dict)
    separations: list[tuple[int, int]] = field(default_factory=list)
    rejections: dict[int, set[int]] = field(default_factory=dict)
    suggestions: dict[int, int] = field(default_factory=dict)
    profile: dict | None = None


@dataclass
class PlacementPlan:
    units: list[PlacementUnit]
    settled: list[tuple[int, int]]
    deferred: int = 0


def read_placement_inputs(cur) -> PlacementInputs | None:
    """Read the queue and the unnamed pool inside one read snapshot."""
    from .storage import (
        _RECLUSTER_FACE_IDS_TABLE,
        _load_recluster_candidates,
        _load_recluster_target_rows,
        _recluster_capture_projection,
        _replace_recluster_temp_ids,
        get_clustering_profile,
    )

    if not placement_available(cur):
        return None
    pending = pending_placement_cluster_ids(cur)
    rows = cur.execute(f"""
        SELECT p.face_id, p.excluded_cluster_id, p.queued_at, f.cluster_id, f.review_status, c.person_id
        FROM {PLACEMENT_TABLE} p JOIN face f ON f.id = p.face_id LEFT JOIN cluster c ON c.id = f.cluster_id
        ORDER BY p.face_id
    """).fetchall()
    queued_by_cluster: defaultdict[int, list] = defaultdict(list)
    settled = []
    for row in rows:
        cluster_id = row["cluster_id"]
        if cluster_id in pending:
            queued_by_cluster[cluster_id].append((row["face_id"], row["excluded_cluster_id"], row["queued_at"]))
        elif cluster_id is not None and row["person_id"] is None and row["review_status"] == FACE_REVIEW_STATUS_ACTIVE:
            settled.append((int(row["face_id"]), int(cluster_id)))
    units = [PlacementUnit(cluster_id, tuple(queued)) for cluster_id, queued in sorted(queued_by_cluster.items())]
    inputs = PlacementInputs(units, settled)
    if not units:
        return inputs
    unit_face_ids = [face_id for unit in units for face_id in unit.face_ids]
    projection, image_join = _recluster_capture_projection(cur)
    _replace_recluster_temp_ids(cur, _RECLUSTER_FACE_IDS_TABLE, unit_face_ids)
    inputs.unit_rows = _load_recluster_target_rows(cur, projection, image_join, unclaimed_only=False)
    inputs.candidate_rows = _load_recluster_candidates(cur, pending, projection, image_join)
    inputs.labels = dict(cur.execute("SELECT id, label FROM cluster WHERE person_id IS NULL").fetchall())
    selected = json.dumps(unit_face_ids)
    if _table_exists(cur, "face_pair_separation"):
        inputs.separations = [
            tuple(row)
            for row in cur.execute(
                """
            SELECT first_face_id, second_face_id FROM face_pair_separation
            WHERE first_face_id IN (SELECT value FROM json_each(?)) OR second_face_id IN (SELECT value FROM json_each(?))
        """,
                (selected, selected),
            ).fetchall()
        ]
    if _table_exists(cur, "face_person_rejection"):
        for face_id, person_id in cur.execute(
            """
            SELECT face_id, person_id FROM face_person_rejection WHERE face_id IN (SELECT value FROM json_each(?))
        """,
            (selected,),
        ).fetchall():
            inputs.rejections.setdefault(int(face_id), set()).add(int(person_id))
    if inputs.rejections and _table_exists(cur, "cluster_person_suggestion"):
        inputs.suggestions = dict(
            cur.execute(
                "SELECT cluster_id, person_id FROM cluster_person_suggestion WHERE status = 'pending'"
            ).fetchall()
        )
    inputs.profile = get_clustering_profile(cur)
    return inputs


def _target_state(label, count: int, id_sum: int) -> tuple:
    return label, int(count), int(id_sum)


def plan_inbox_placement(inputs: PlacementInputs, check_cancelled=lambda: None) -> PlacementPlan:
    """Choose an existing unnamed group for each temporary group, if one fits clearly."""
    from .storage import _clustering_capture_context

    plan = PlacementPlan([], list(inputs.settled))
    if not inputs.units:
        return plan
    profile = inputs.profile
    threshold = float(profile["neighbor_threshold"])
    outlier = float(profile.get("outlier_threshold", min(1.0, threshold * 1.12)))
    tie_threshold = group_merge_threshold(profile, None)
    required_margin = max(0.01, threshold * 0.03)

    unit_rows, unit_matrix = _unit_vectors(inputs.unit_rows)
    unit_context = _clustering_capture_context(unit_rows)
    unit_position = {int(row["id"]): index for index, row in enumerate(unit_rows)}
    unit_keys = [
        _photo_keys(photo, capture, box)
        for photo, capture, box in zip(
            unit_context["photo_ids"],
            _capture_keys(unit_context["capture_ids"], unit_context["photo_ids"]),
            unit_context["boxes"],
        )
    ]

    candidate_rows, candidates = _unit_vectors(inputs.candidate_rows)
    candidate_clusters = np.fromiter(
        (row["cluster_id"] for row in candidate_rows), dtype=np.int64, count=len(candidate_rows)
    )
    candidate_ids = np.fromiter((row["id"] for row in candidate_rows), dtype=np.int64, count=len(candidate_rows))
    members_by_cluster: dict[int, np.ndarray] = {}
    if len(candidate_rows):
        order = np.argsort(candidate_clusters, kind="stable")
        clusters, starts = np.unique(candidate_clusters[order], return_index=True)
        for cluster_id, rows in zip(clusters.tolist(), np.split(order, starts[1:])):
            members_by_cluster[int(cluster_id)] = rows
    partners: defaultdict[int, set[int]] = defaultdict(set)
    for first, second in inputs.separations:
        partners[int(first)].add(int(second))
        partners[int(second)].add(int(first))
    # Photo keys and separations of faces a unit adds to a group during this plan.
    added_keys: defaultdict[int, list] = defaultdict(list)
    added_faces: defaultdict[int, set[int]] = defaultdict(set)

    def group_keys(cluster_id):
        rows = [candidate_rows[row] for row in members_by_cluster[cluster_id]]
        context = _clustering_capture_context(rows)
        captures = _capture_keys(context["capture_ids"], context["photo_ids"])
        return [
            (key, box)
            for photo, capture, box in zip(context["photo_ids"], captures, context["boxes"])
            for key in _photo_keys(photo, capture, box)
        ]

    totals: dict[int, tuple[int, int]] = {}

    def member_totals():
        # Count every comparable member, as the write-time check does, even one without a usable vector.
        if not totals:
            for row in inputs.candidate_rows:
                count, id_sum = totals.get(row["cluster_id"], (0, 0))
                totals[row["cluster_id"]] = count + 1, id_sum + int(row["id"])
        return totals

    def place_unit(unit, positions, nearest):
        vectors = unit_matrix[positions]
        close = np.flatnonzero(nearest <= threshold)
        excluded = {excluded for _, excluded, _ in unit.queued if excluded is not None}
        rejected = set().union(*(inputs.rejections.get(face_id, set()) for face_id in unit.face_ids))
        separated = set().union(*(partners.get(face_id, set()) for face_id in unit.face_ids))
        centroid = vectors.sum(axis=0)
        centroid /= np.linalg.norm(centroid) + 1e-12
        own_keys = [(key, unit_context["boxes"][position]) for position in positions for key in unit_keys[position]]
        scored = []
        for cluster_id in sorted({int(value) for value in candidate_clusters[close].tolist()}):
            if cluster_id in excluded or inputs.suggestions.get(cluster_id) in rejected:
                continue
            members = members_by_cluster[cluster_id]
            if separated & ({int(value) for value in candidate_ids[members].tolist()} | added_faces[cluster_id]):
                continue
            group_centroid = candidates[members].sum(axis=0)
            group_centroid /= np.linalg.norm(group_centroid) + 1e-12
            centroid_distance = float(1.0 - centroid @ group_centroid)
            if centroid_distance > threshold or float(np.max(1.0 - vectors @ group_centroid)) > outlier:
                continue
            supporting = [int(row) for row in members[nearest[members] <= threshold]]
            if (
                len(members) >= 3
                and len(_independent_rows(supporting, _row_captures(candidate_rows, supporting), 2)) < 2
            ):
                continue
            known = group_keys(cluster_id) + added_keys[cluster_id]
            if any(
                key == other_key and _distinct_boxes(box, other_box)
                for key, box in own_keys
                for other_key, other_box in known
            ):
                continue
            score = (float(nearest[members].min()) + centroid_distance) / 2.0
            scored.append((score, cluster_id, group_centroid))
        if not scored:
            plan.units.append(unit)
            return
        scored.sort(key=lambda item: (item[0], item[1]))
        if (
            len(scored) > 1
            and scored[1][0] - scored[0][0] < required_margin
            and float(1.0 - scored[0][2] @ scored[1][2]) > tie_threshold
        ):
            plan.units.append(unit)  # Two different appearances fit equally well.
            return
        target = scored[0][1]
        added_keys[target].extend(own_keys)
        added_faces[target].update(unit.face_ids)
        plan.units.append(
            PlacementUnit(
                unit.source_cluster_id,
                unit.queued,
                target,
                _target_state(inputs.labels.get(target), *member_totals().get(target, (0, 0))),
            )
        )

    placeable = []
    for unit in inputs.units:
        positions = [unit_position[face_id] for face_id in unit.face_ids if face_id in unit_position]
        if len(positions) == len(unit.face_ids) and len(candidate_rows):
            placeable.append((unit, positions))
        else:
            plan.units.append(unit)  # A face without a usable vector stays in its own group.
    for chunk_start in range(0, len(placeable), _UNIT_CHUNK):
        chunk = placeable[chunk_start : chunk_start + _UNIT_CHUNK]
        nearest_by_unit = _nearest_distances(
            unit_matrix, [positions for _, positions in chunk], candidates, check_cancelled
        )
        for (unit, positions), nearest in zip(chunk, nearest_by_unit):
            place_unit(unit, positions, nearest)
    return plan


def _unit_vectors(rows):
    """Return the rows with a usable 512-dimensional vector and their unit vectors.

    Same result as ``storage._valid_face_vectors``, vectorized for the whole pool.
    """
    sized = [row for row in rows if isinstance(row["embedding"], bytes) and len(row["embedding"]) == 512 * 4]
    if not sized:
        return [], np.empty((0, 512), dtype=np.float32)
    matrix = np.frombuffer(b"".join(row["embedding"] for row in sized), dtype=np.float32).reshape(-1, 512)
    norms = np.linalg.norm(matrix, axis=1)
    usable = np.isfinite(norms) & (norms > 1e-12)
    keep = np.flatnonzero(usable)
    return [sized[index] for index in keep.tolist()], matrix[keep] / norms[keep, None]


def _nearest_distances(unit_matrix, unit_positions, candidates, check_cancelled):
    """Exact distance from each candidate face to the closest face of each unit."""
    rows = [position for positions in unit_positions for position in positions]
    starts = np.cumsum([0, *(len(positions) for positions in unit_positions[:-1])])
    vectors = unit_matrix[rows]
    nearest = np.empty((len(unit_positions), len(candidates)), dtype=np.float32)
    for start in range(0, len(candidates), _DISTANCE_BLOCK):
        check_cancelled()
        similarities = vectors @ candidates[start : start + _DISTANCE_BLOCK].T
        nearest[:, start : start + similarities.shape[1]] = 1.0 - np.maximum.reduceat(similarities, starts, axis=0)
    return nearest


def _row_captures(candidate_rows, rows):
    from .storage import _clustering_capture_context

    selected = [candidate_rows[row] for row in rows]
    context = _clustering_capture_context(selected)
    captures = _capture_keys(context["capture_ids"], context["photo_ids"])
    return dict(zip(rows, captures))


def apply_inbox_placement(cur, plan: PlacementPlan) -> tuple[int, int]:
    """Apply a plan inside a write transaction with a check per temporary group.

    Returns the number of faces whose queue entry was resolved and the number
    left pending because the library changed after planning.
    """
    from .storage import _delete_empty_clusters

    resolved = conflicts = 0
    emptied = set()
    for face_id, cluster_id in plan.settled:
        if cur.execute(
            f"""
            SELECT 1 FROM face f JOIN cluster c ON c.id = f.cluster_id
            WHERE f.id = ? AND f.cluster_id = ? AND c.person_id IS NULL AND f.review_status = ?
              AND f.cluster_id NOT IN ({_PENDING_GROUPS_SQL})
        """,
            (face_id, cluster_id, FACE_REVIEW_STATUS_ACTIVE),
        ).fetchone():
            cur.execute(f"DELETE FROM {PLACEMENT_TABLE} WHERE face_id = ?", (face_id,))
    for unit in plan.units:
        selected = json.dumps(unit.face_ids)
        current = cur.execute(
            f"""
            SELECT f.id, f.cluster_id, f.review_status, p.excluded_cluster_id, p.queued_at
            FROM face f JOIN {PLACEMENT_TABLE} p ON p.face_id = f.id
            WHERE f.id IN (SELECT value FROM json_each(?)) ORDER BY f.id
        """,
            (selected,),
        ).fetchall()
        source = cur.execute(
            "SELECT person_id, label, (SELECT COUNT(*) FROM face WHERE cluster_id = cluster.id) FROM cluster WHERE id = ?",
            (unit.source_cluster_id,),
        ).fetchone()
        unchanged = (
            [tuple(row) for row in current]
            == [
                (face_id, unit.source_cluster_id, FACE_REVIEW_STATUS_ACTIVE, excluded, queued_at)
                for face_id, excluded, queued_at in sorted(unit.queued)
            ]
            and source is not None
            and tuple(source) == (None, None, len(unit.queued))
        )
        if unchanged and unit.target_cluster_id is not None:
            unchanged = _target_unchanged(cur, unit, selected)
        if not unchanged:
            conflicts += len(unit.queued)
            continue
        if unit.target_cluster_id is not None:
            cur.execute(
                "UPDATE face SET cluster_id = ? WHERE cluster_id = ? AND id IN (SELECT value FROM json_each(?))",
                (unit.target_cluster_id, unit.source_cluster_id, selected),
            )
            emptied.add(unit.source_cluster_id)
        cur.execute(f"DELETE FROM {PLACEMENT_TABLE} WHERE face_id IN (SELECT value FROM json_each(?))", (selected,))
        resolved += len(unit.queued)
    if emptied:
        _delete_empty_clusters(cur, emptied)
    return resolved, conflicts


def _target_unchanged(cur, unit: PlacementUnit, selected: str) -> bool:
    target = cur.execute("SELECT person_id, label FROM cluster WHERE id = ?", (unit.target_cluster_id,)).fetchone()
    if target is None or target[0] is not None:
        return False
    members = cur.execute(
        f"""
        SELECT COUNT(*), COALESCE(SUM(f.id), 0) FROM face f
        WHERE f.cluster_id = ? AND f.review_status = ? AND {comparable_embedding_condition()}
    """,
        (unit.target_cluster_id, FACE_REVIEW_STATUS_ACTIVE),
    ).fetchone()
    if (target[1], int(members[0]), int(members[1])) != unit.target_state:
        return False
    if (
        _table_exists(cur, "face_pair_separation")
        and cur.execute(
            """
        SELECT 1 FROM face_pair_separation s JOIN face f ON f.id IN (s.first_face_id, s.second_face_id)
        WHERE f.cluster_id = ?
          AND (s.first_face_id IN (SELECT value FROM json_each(?)) OR s.second_face_id IN (SELECT value FROM json_each(?)))
        LIMIT 1
    """,
            (unit.target_cluster_id, selected, selected),
        ).fetchone()
    ):
        return False
    return True
