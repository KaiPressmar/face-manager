"""Measure recognition distance thresholds locally without changing assignments."""

from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite
from time import time

import numpy as np

from ..db.schema import get_conn
from .capture_evidence import CaptureEvidence, capture_evidence, distinct_capture_indexes, same_capture
from .comparable_embeddings import comparable_embedding_condition


_INTERVAL_SECONDS = 14 * 24 * 60 * 60
_MIN_CHANGED_CAPTURES = 30
_MIN_FOLD_PAIRS = 8
_MAX_PENDING_CAPTURES = 2048
_MAX_EXAMPLES = 512
_MAX_REJECTIONS = 1024
_MAX_PERSON_CAPTURES = 8
_EMBEDDING_BYTES = 512 * 4
_CAPTURE_FIELDS = """
    i.id AS image_id, i.content_hash, i.visual_hash, i.directory,
    i.captured_at, i.captured_at_utc, i.capture_time_source
"""
_TRUSTED_FACES = """
    FROM face_assignment_metadata m JOIN face f ON f.id = m.face_id
    JOIN cluster c ON c.id = f.cluster_id JOIN image i ON i.id = f.image_id
    WHERE m.trusted_person_id = c.person_id AND f.review_status = 'active'
"""


def initialize_face_calibration(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_calibration_state (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            last_evaluated_at INTEGER NOT NULL,
            measurement TEXT
        )
    """)
    cur.execute("INSERT OR IGNORE INTO face_calibration_state VALUES (1, ?, NULL)", (int(time()),))
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_calibration_pending_capture (
            image_id INTEGER PRIMARY KEY REFERENCES image(id) ON DELETE CASCADE
        )
    """)
    for table, event, clause, face in (
        ("face_assignment_metadata", "INSERT", "NEW.trusted_person_id IS NOT NULL", "NEW.face_id"),
        (
            "face_assignment_metadata",
            "UPDATE OF trusted_person_id",
            "OLD.trusted_person_id IS NOT NEW.trusted_person_id",
            "NEW.face_id",
        ),
        ("face_assignment_metadata", "DELETE", "OLD.trusted_person_id IS NOT NULL", "OLD.face_id"),
        (
            "face_person_rejection",
            "INSERT",
            "EXISTS (SELECT 1 FROM face_assignment_metadata WHERE face_id = NEW.face_id AND trusted_person_id IS NOT NULL)",
            "NEW.face_id",
        ),
        (
            "face_person_rejection",
            "DELETE",
            "EXISTS (SELECT 1 FROM face_assignment_metadata WHERE face_id = OLD.face_id AND trusted_person_id IS NOT NULL)",
            "OLD.face_id",
        ),
    ):
        name = event.split()[0].lower()
        cur.execute(f"""
            CREATE TRIGGER IF NOT EXISTS face_calibration_{table}_{name}
            AFTER {event} ON {table} WHEN {clause}
            BEGIN
                INSERT OR IGNORE INTO face_calibration_pending_capture(image_id)
                SELECT image_id FROM face WHERE id = {face};
            END
        """)


def _changed_captures(conn):
    rows = conn.execute(
        f"""
        SELECT {_CAPTURE_FIELDS}
        FROM (
            SELECT image_id FROM face_calibration_pending_capture ORDER BY image_id DESC LIMIT ?
        ) q JOIN image i ON i.id = q.image_id
        WHERE EXISTS (
            SELECT 1 FROM face f JOIN cluster c ON c.id = f.cluster_id
            JOIN face_assignment_metadata m ON m.face_id = f.id
            WHERE f.image_id = q.image_id AND f.review_status = 'active' AND m.trusted_person_id = c.person_id
        )
        ORDER BY q.image_id DESC
    """,
        (_MAX_PENDING_CAPTURES,),
    )
    return sum(1 for _ in distinct_capture_indexes(list(map(capture_evidence, rows))))


@dataclass
class _Example:
    id: int
    person_id: int
    capture: CaptureEvidence
    box: tuple[float | None, ...]
    vector: np.ndarray


def _example(row):
    blob = row["embedding"]
    if not isinstance(blob, bytes):
        return None
    vector = np.frombuffer(blob, dtype=np.float32)
    norm = np.linalg.norm(vector)
    if not isfinite(norm) or norm <= 1e-12:
        return None
    return _Example(
        row["face_id"],
        row["person_id"],
        capture_evidence(row),
        tuple(row[key] for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h")),
        vector / norm,
    )


def _split_examples(examples):
    people = sorted(
        {example.person_id for example in examples}, key=lambda person: sha256(str(person).encode("ascii")).digest()
    )
    first_people = set(people[::2])
    first, second = [], []
    for example in examples:
        (first if example.person_id in first_people else second).append(example)
    # Neither a decoded copy nor a nearby burst may leak between folds.
    first_overlap, second_overlap = set(), set()
    for left in first:
        for right in second:
            if same_capture(left.capture, right.capture):
                first_overlap.add(left.id)
                second_overlap.add(right.id)
    return (
        [example for example in first if example.id not in first_overlap],
        [example for example in second if example.id not in second_overlap],
    )


def _distance(first, second):
    return min(2.0, max(0.0, 1.0 - float(first.vector @ second.vector)))


def _separate_boxes(first, second):
    if not all(isinstance(value, (int, float)) and isfinite(value) for value in (*first, *second)):
        return False
    x, y, width, height = first
    u, v, other_width, other_height = second
    edges = x + width, y + height, u + other_width, v + other_height
    if min(width, height, other_width, other_height) <= 0 or not all(map(isfinite, edges)):
        return False
    right, bottom, other_right, other_bottom = edges
    return right <= u or other_right <= x or bottom <= v or other_bottom <= y


def _fold_distances(examples, rejections):
    by_person, by_photo = defaultdict(list), defaultdict(list)
    by_id = {example.id: example for example in examples}
    for example in examples:
        by_person[example.person_id].append(example)
        by_photo[example.capture.image_id].append(example)

    positive = []
    for person, group in by_person.items():
        indexes = list(distinct_capture_indexes([example.capture for example in group]))[:_MAX_PERSON_CAPTURES]
        independent = [group[index] for index in indexes]
        by_person[person] = independent
        if len(independent) >= 2:
            positive.append(
                max(_distance(first, second) for i, first in enumerate(independent) for second in independent[i + 1 :])
            )

    # Prefer the hardest verified negatives while keeping people and captures
    # from contributing more than once to negative evidence in one fold.
    negative_pairs = {}
    for face_id, rejected_person in rejections:
        first = by_id.get(face_id)
        if first is None or first.person_id == rejected_person:
            continue
        for second in by_person.get(rejected_person, ()):
            if not same_capture(first.capture, second.capture):
                _keep_hard_negative(negative_pairs, first, second)
    for group in by_photo.values():
        for i, first in enumerate(group):
            for second in group[i + 1 :]:
                if first.person_id != second.person_id and _separate_boxes(first.box, second.box):
                    _keep_hard_negative(negative_pairs, first, second)
    negatives, people, captures = [], set(), set()
    for distance, first, second in sorted(
        negative_pairs.values(), key=lambda value: (value[0], value[1].id, value[2].id)
    ):
        pair_people = {first.person_id, second.person_id}
        pair_captures = {first.capture, second.capture}
        if people & pair_people or any(
            same_capture(capture, existing) for capture in pair_captures for existing in captures
        ):
            continue
        negatives.append(distance)
        people.update(pair_people)
        captures.update(pair_captures)
    return np.asarray(positive), np.asarray(negatives)


def _keep_hard_negative(pairs, first, second):
    key = tuple(sorted((first.person_id, second.person_id)))
    distance = _distance(first, second)
    if key not in pairs or distance < pairs[key][0]:
        pairs[key] = (distance, first, second)


def _measure(conn):
    from .storage import get_clustering_profile

    current = get_clustering_profile(conn)["person_anchor_threshold"]
    rows = conn.execute(
        f"""
        SELECT f.id AS face_id, c.person_id, f.embedding, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h,
               {_CAPTURE_FIELDS}
        {_TRUSTED_FACES} AND length(f.embedding) = ? AND {comparable_embedding_condition()}
        ORDER BY f.id LIMIT ?
    """,
        (_EMBEDDING_BYTES, _MAX_EXAMPLES + 1),
    ).fetchall()
    measurement = {"trusted_rows": len(rows), "evaluation_complete": 0}
    if len(rows) > _MAX_EXAMPLES or not isfinite(current) or not 0 < current < 1:
        return measurement
    examples = [example for row in rows if (example := _example(row)) is not None]
    rejections = conn.execute(
        """
        SELECT face_id, person_id FROM face_person_rejection
        WHERE face_id IN (SELECT value FROM json_each(?))
        ORDER BY face_id, person_id LIMIT ?
    """,
        (json.dumps([example.id for example in examples]), _MAX_REJECTIONS + 1),
    ).fetchall()
    if len(rejections) > _MAX_REJECTIONS:
        return dict(measurement, rejection_limit=1)
    calibration, holdout = (_fold_distances(fold, rejections) for fold in _split_examples(examples))
    measurement.update(
        calibration_positive=len(calibration[0]),
        calibration_negative=len(calibration[1]),
        holdout_positive=len(holdout[0]),
        holdout_negative=len(holdout[1]),
    )
    if min(map(len, (*calibration, *holdout))) < _MIN_FOLD_PAIRS:
        return measurement

    def counts(distances, threshold):
        return tuple(int(np.count_nonzero(group <= threshold)) for group in distances)

    candidates = [threshold for threshold in (current - 0.02, current, current + 0.02) if 0 < threshold < 1]
    scores = [(threshold, *counts(calibration, threshold)) for threshold in candidates]
    baseline_true, baseline_false = counts(calibration, current)
    threshold, _, _ = min(
        (row for row in scores if row[1] >= baseline_true and row[2] <= baseline_false),
        key=lambda row: (row[2], -row[1], abs(current - row[0])),
    )
    holdout_true, holdout_false = counts(holdout, current)
    candidate_true, candidate_false = counts(holdout, threshold)
    return dict(
        measurement,
        evaluation_complete=1,
        current_threshold=current,
        tested_threshold=threshold,
        holdout_true_matches=holdout_true,
        holdout_false_matches=holdout_false,
        candidate_true_matches=candidate_true,
        candidate_false_matches=candidate_false,
        holdout_signal=int(
            candidate_true >= holdout_true
            and candidate_false <= holdout_false
            and max(candidate_true - holdout_true, holdout_false - candidate_false) >= 6
        ),
    )


def refresh_face_calibration(can_continue, *, now=None):
    """Complete one due shadow evaluation without persisting face evidence."""
    from .library_epoch import get_library_epoch, library_epoch_guard

    if not can_continue():
        return False
    library = get_library_epoch()
    now = int(time() if now is None else now)
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        last_evaluated = conn.execute("SELECT last_evaluated_at FROM face_calibration_state WHERE id = 1").fetchone()[0]
        if now - last_evaluated < _INTERVAL_SECONDS:
            return False
        changed = _changed_captures(conn)
        if changed < _MIN_CHANGED_CAPTURES or not can_continue():
            return False
        generation = conn.execute("SELECT generation FROM person_suggestion_state WHERE id = 1").fetchone()[0]
        measurement = _measure(conn)
    if not can_continue():
        return False

    # can_continue takes scheduler and queue locks: never call it under the epoch lock.
    with library_epoch_guard() as current_library:
        if library != current_library:
            return False
        with closing(get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if generation != conn.execute("SELECT generation FROM person_suggestion_state WHERE id = 1").fetchone()[0]:
                return False
            updated = conn.execute(
                """
                UPDATE face_calibration_state SET last_evaluated_at = ?, measurement = ?
                WHERE id = 1 AND last_evaluated_at = ?
            """,
                (now, json.dumps(dict(measurement, changed_captures=changed), allow_nan=False), last_evaluated),
            )
            if updated.rowcount != 1:
                return False
            conn.execute("DELETE FROM face_calibration_pending_capture")
    return True
