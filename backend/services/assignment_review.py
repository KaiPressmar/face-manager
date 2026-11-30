"""Evidence for reviewing face assignments and unnamed groups."""

from collections import defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property, lru_cache
from hashlib import sha256
import json
from math import isfinite
import unicodedata

import numpy as np

from ..db.schema import get_conn
from .face_action_history import record_face_action
from .face_geometry import face_boxes_overlap
from .storage import get_clustering_profile, invalidate_image_query_cache


_MAX_SCAN = 1000
_MAX_NAMES = 4000
_MAX_PEERS = 3500
_MAX_REFS = 36
_MAX_PROFILE_REFS = 256
_MAX_SIMILAR_NAMES = 8
_MAX_SELECTION = 100
_MAX_PHOTO_FACES = 12
_MAX_CLUSTER_FACES = 16
_WEAK_PAIR_SCAN = 200
_EMBEDDING_BYTES = 512 * 4
_BURST_SECONDS = 4
_KINDS = {name: i for i, name in enumerate(("recurrence", "same_photo", "similar_name", "outlier"))}
_ORIGIN = {"manual": "manual", "accepted": "confirmed", "automatic": "automatic"}

_TABLES = ("face_assignment_metadata", "face_person_rejection", "assignment_review_dismissal")
_FACES = """
    SELECT f.id AS face_id, f.image_id, f.cluster_id, c.label AS cluster_label, f.review_status, f.embedding,
           f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, p.id AS person_id, p.name AS person_name,
           i.filename, i.directory, i.captured_at, i.captured_at_utc, i.content_hash, i.visual_hash,
           {origin} AS provenance, {trusted} AS is_trusted
    FROM face f JOIN cluster c ON c.id = f.cluster_id {person_join} person p ON p.id = c.person_id
    JOIN image i ON i.id = f.image_id {metadata}
    WHERE f.review_status = 'active'
"""


@contextmanager
def _snapshot(connection):
    if connection is not None:
        yield connection
        return
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        yield conn


def _table_names(conn):
    return {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN (?, ?, ?)", _TABLES,
    )}


def _face_query(tables, *, unnamed=False):
    person_join = "LEFT JOIN" if unnamed else "JOIN"
    if _TABLES[0] in tables:
        return _FACES.format(person_join=person_join, origin="m.provenance", trusted="COALESCE(m.trusted_person_id = p.id, 0)",
                             metadata="LEFT JOIN face_assignment_metadata m ON m.face_id = f.id")
    return _FACES.format(person_join=person_join, origin="NULL", trusted="0", metadata="")


def _capture_time(value):
    if not isinstance(value, str) or len(value) < 19:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _box(row):
    values = tuple(row[key] for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h"))
    if not all(isinstance(value, (int, float)) and isfinite(value) for value in values):
        return None
    x, y, width, height = values
    if width > 0 and height > 0 and isfinite(x + width) and isfinite(y + height):
        return x, y, x + width, y + height
    return None


def _vector(blob):
    if not isinstance(blob, bytes) or len(blob) != _EMBEDDING_BYTES:
        return None
    value = np.frombuffer(blob, dtype=np.float32)
    norm = np.linalg.norm(value)
    return value / norm if np.isfinite(norm) and norm > 1e-12 else None


@dataclass(eq=False)
class _Face:
    row: object

    def __post_init__(self):
        self.id = self.row["face_id"]
        self.person_id = self.row["person_id"]
        self.image_id = self.row["image_id"]
        self.cluster_id = self.row["cluster_id"]
        self.trusted = bool(self.row["is_trusted"])
        self.box = _box(self.row)

    @cached_property
    def vector(self):
        return _vector(self.row["embedding"])

    @cached_property
    def time(self):
        return _capture_time(self.row["captured_at_utc"] or self.row["captured_at"])

    def public(self):
        fields = ("face_id", "image_id", "cluster_id", "person_id", "person_name", "review_status", "filename")
        return {**{key: self.row[key] for key in fields},
                "assignment_origin": _ORIGIN.get(self.row["provenance"], "unknown"), "is_trusted": self.trusted}

    def evidence(self, *, uses_embedding):
        # Cluster IDs can change when faces are regrouped under the same person.
        # Group membership and chosen reference faces are fingerprinted separately.
        fields = ("face_id", "image_id", "person_id", "person_name", "review_status", "provenance",
                  "content_hash", "visual_hash")
        values = [self.row[key] for key in fields] + [self.trusted, self.box]
        if uses_embedding:
            blob = self.row["embedding"]
            values.extend(self.row[key] for key in ("captured_at", "captured_at_utc", "directory"))
            values.append(sha256(blob).hexdigest() if isinstance(blob, bytes) else None)
        return values


def _same_photo(first, second):
    if first.image_id == second.image_id:
        return True
    return any(first.row[key] and first.row[key] == second.row[key] for key in ("content_hash", "visual_hash"))


def _same_capture(first, second):
    if _same_photo(first, second):
        return True
    if first.time is None or second.time is None:
        return False
    if first.time.tzinfo is None or second.time.tzinfo is None:
        if first.row["directory"] != second.row["directory"]:
            return False
        # A verified timestamp cannot be compared directly to an unknown local offset.
        left = _capture_time(first.row["captured_at"])
        right = _capture_time(second.row["captured_at"])
        if left is None or right is None:
            return False
        return abs((left.replace(tzinfo=None) - right.replace(tzinfo=None)).total_seconds()) <= _BURST_SECONDS
    return abs((first.time - second.time).total_seconds()) <= _BURST_SECONDS


def _display_name_key(name):
    decomposed = unicodedata.normalize("NFKD", name.casefold())
    return "".join(character for character in decomposed if character.isalnum())


def _deletions(name):
    return {name, *(name[:i] + name[i + 1:] for i in range(len(name)))} if 2 <= len(name) <= 120 else {name}


def _similar_names(first, second):
    if first == second:
        return bool(first)
    if len(first) != len(second):
        small, large = sorted((first, second), key=len)
        return len(small) >= 3 and len(large) == len(small) + 1 and small in _deletions(large)
    different = [i for i, (left, right) in enumerate(zip(first, second)) if left != right]
    if len(different) == 1:
        return len(first) >= 3
    if len(different) == 2:
        i, j = different
        return j == i + 1 and first[i] == second[j] and first[j] == second[i]
    return False


def _name_index(rows):
    names = {row["id"]: (row["name"], _display_name_key(row["name"])) for row in rows}
    forms = defaultdict(set)
    for person_id, (_, name) in names.items():
        for signature in _deletions(name):
            forms[signature].add(person_id)
    return names, forms


def _other_people(person_id, display_name, names, forms):
    name = _display_name_key(display_name)
    candidates = set().union(*(forms.get(form, ()) for form in _deletions(name)))
    people = sorted(other for other in candidates if other != person_id and _similar_names(name, names[other][1]))
    return people if len(people) <= _MAX_SIMILAR_NAMES else []


def _overlap_smaller(left, right):
    x, y, end_x, end_y = left
    u, v, end_u, end_v = right
    intersection = max(0, min(end_x, end_u) - max(x, u)) * max(0, min(end_y, end_v) - max(y, v))
    smaller = min((end_x - x) * (end_y - y), (end_u - u) * (end_v - v))
    return intersection / smaller if smaller > 0 and isfinite(smaller) else 1.0


def _distinct_boxes(faces):
    distinct = []
    for face in sorted(faces, key=lambda value: (not value.trusted, value.id)):
        if face.box is not None and all(_overlap_smaller(face.box, other.box) < .20 for other in distinct):
            distinct.append(face)
        if len(distinct) == _MAX_PHOTO_FACES:
            break
    return sorted(distinct, key=lambda face: face.id)


def _distance(first, second):
    return min(2.0, max(0.0, 1.0 - float(first.vector @ second.vector)))


def _trusted_duplicate(face, references, threshold):
    if face.box is None:
        return False
    keys = ("bbox_x", "bbox_y", "bbox_w", "bbox_h")
    box = tuple(face.row[key] for key in keys)
    return any(
        ref.trusted and ref.id != face.id and ref.box is not None and _same_photo(face, ref)
        and face_boxes_overlap(box, tuple(ref.row[key] for key in keys))
        and _distance(face, ref) <= threshold
        for ref in references
    )


def _other_person_in_photo(conn, face, person_id):
    if face.box is None:
        return False
    rows = conn.execute("""
        SELECT f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h
        FROM cluster c JOIN face f ON f.cluster_id = c.id JOIN image i ON i.id = f.image_id
        WHERE c.person_id = ? AND f.review_status = 'active'
          AND (f.image_id = ? OR i.content_hash = ? OR i.visual_hash = ?)
    """, (person_id, face.image_id, face.row["content_hash"] or None, face.row["visual_hash"] or None))
    return any(box is not None and _overlap_smaller(face.box, box) < .20 for box in map(_box, rows))


def _independent(faces, *, minimum=3, cohesion=None):
    selected = []
    for face in faces:
        if any(_same_capture(face, match) or (cohesion is not None and _distance(face, match) > cohesion) for match in selected):
            continue
        selected.append(face)
        if len(selected) == minimum:
            break
    return selected


def _ranked_matches(target, references):
    return sorted(((face, _distance(target, face)) for face in references if not _same_capture(target, face)),
                  key=lambda item: (item[1], not item[0].trusted, item[0].id))


def _name_match(target, own, other_references, threshold, margin):
    if not own:
        return None
    scores = []
    closest = {}
    for person_id, references in other_references:
        ranked = _ranked_matches(target, references)
        if ranked:
            closest[person_id] = ranked[0]
        supported = sorted((face for face, distance in ranked if distance <= threshold),
                           key=lambda face: (not face.trusted, _distance(target, face), face.id))
        independent = _independent(supported, minimum=2, cohesion=threshold)
        if len(independent) == 2:
            scores.append((max(_distance(target, face) for face in independent), person_id, independent))
    scores.sort(key=lambda item: (item[0], item[1]))
    if not scores:
        return None
    distance, person_id, references = scores[0]
    rivals = sorted((pair for contender, pair in closest.items() if contender != person_id), key=lambda pair: (pair[1], pair[0].id))
    competing_distance = rivals[0][1] if rivals else 2.0
    if min(own[0][1], competing_distance) - distance < margin:
        return None
    return person_id, references, [own[0][0], *([rivals[0][0]] if rivals else [])]


def _coherent_baseline(references, threshold):
    for anchor in references:
        matching = [face for face in references if face is not anchor and _distance(anchor, face) <= threshold]
        cohort = _independent([anchor, *matching], cohesion=threshold)
        if len(cohort) == 3:
            return cohort
    return []


def _item(kind, faces, references=(), *, target=None, comparison=(), reason=None, profile=()):
    uses_embedding = kind in ("similar_name", "outlier", "weak_pair")
    supporting_groups = [[face.evidence(uses_embedding=uses_embedding) for face in group] for group in (faces, references, comparison)]
    evidence = [kind, reason, target, profile, *supporting_groups]
    fingerprint = sha256(json.dumps(evidence, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
    item = {"id": fingerprint, "kind": kind, "person_id": faces[0].person_id, "person_name": faces[0].row["person_name"],
            "faces": [face.public() for face in faces], "reference_face_ids": [face.id for face in references],
            "support_count": len(references)}
    if reason:
        item["reason_code"] = reason
    if target:
        item.update(target_person_id=target[0], target_person_name=target[1])
        item["comparison_face_ids"] = [face.id for face in comparison if face.person_id == faces[0].person_id]
    return item


def _photo_items(conn, query, targets, person_id):
    photos = sorted({face.image_id for face in targets})
    groups = {(face.image_id, face.person_id): [] for face in targets}
    sql = query + " AND f.image_id IN (SELECT value FROM json_each(?))"
    parameters = [json.dumps(photos)]
    if person_id is not None:
        sql += " AND p.id = ?"
        parameters.append(person_id)
    peers = conn.execute(sql + " ORDER BY f.id LIMIT ?", (*parameters, _MAX_PEERS + 1)).fetchall()
    for row in peers[:_MAX_PEERS]:
        key = row["image_id"], row["person_id"]
        if key in groups:
            groups[key].append(_Face(row))
    items = []
    for group in groups.values():
        boxes = _distinct_boxes(group)
        if len(boxes) > 1:
            items.append(_item("same_photo", boxes, reason="distinct_faces_same_person"))
    return items, len(peers) <= _MAX_PEERS


def _cap(limit):
    return max(1, min(limit, _MAX_SELECTION))


def _named_face_rows(conn, query, person_id, face_id, scan_after, scan_size):
    filters = [("p.id =", person_id), ("f.id =", face_id), ("f.id >", scan_after)]
    values = [value for _, value in filters if value is not None]
    where = "".join(f" AND {operator} ?" for operator, value in filters if value is not None)
    return conn.execute(query + where + " ORDER BY f.id LIMIT ?", (*values, scan_size + 1)).fetchall()


def get_assignment_review_face(face_id, connection=None):
    """Return a named active face for explicit review, even without a flagged issue."""
    with _snapshot(connection) as conn:
        row = conn.execute(_face_query(_table_names(conn)) + " AND f.id = ?", (face_id,)).fetchone()
        return _Face(row).public() if row else None


def list_assignment_review_references(*, person_id, offset=0, limit=40, connection=None):
    """Return current named faces, preferring explicitly trusted examples."""
    offset, limit = max(0, offset), _cap(limit)
    with _snapshot(connection) as conn:
        query = _face_query(_table_names(conn)) + " AND p.id = ?"
        total = conn.execute(f"SELECT COUNT(*) FROM ({query})", (person_id,)).fetchone()[0]
        rows = conn.execute(query + " ORDER BY is_trusted DESC, f.id LIMIT ? OFFSET ?",
                            (person_id, limit, offset)).fetchall()
        return {"items": [_Face(row).public() for row in rows], "total": total, "has_more": offset + limit < total}


def _cluster_comparisons(members, references):
    cluster_id = members[0].cluster_id
    return [face for face in references if face.cluster_id != cluster_id
            and all(not _same_capture(face, member) for member in members)]


def _unusual_cluster(conn, query, cluster_id, references, cohesion, outlier):
    rows = conn.execute(query + " AND f.cluster_id = ? ORDER BY f.id LIMIT ?", (cluster_id, _MAX_CLUSTER_FACES + 1)).fetchall()
    if not 2 <= len(rows) <= _MAX_CLUSTER_FACES:
        return None
    members = [_Face(row) for row in rows]
    if any(face.trusted or face.vector is None for face in members):
        return None
    independent = _independent(members, minimum=len(members), cohesion=cohesion)
    if len(independent) < 2 or any(
        _distance(member, anchor) > cohesion for member in members for anchor in independent if member is not anchor
    ):
        return None
    outside = _cluster_comparisons(members, references)
    comparison_count = max(3, len(independent) + 1)
    if len(_independent(outside, minimum=comparison_count)) < comparison_count:
        return None
    cohort = _coherent_baseline(outside, cohesion)
    if not cohort or any(_distance(member, face) < outlier for member in members for face in outside):
        return None
    return members, cohort


def _pair_partner(face, ranked_own, cohesion, outlier):
    if len(ranked_own) < 4:
        return None
    partner, distance = ranked_own[0]
    if partner.trusted or partner.cluster_id != face.cluster_id or distance > cohesion or ranked_own[1][1] < outlier:
        return None
    return partner


def _mixed_cluster_pair(face, own, ranked_own, cohesion, outlier):
    """Find a supported minority of two in an otherwise well-documented profile."""
    partner = _pair_partner(face, ranked_own, cohesion, outlier)
    if partner is None:
        return None
    first, second = sorted((face, partner), key=lambda member: member.id)
    if any(_trusted_duplicate(member, own, cohesion) for member in (first, second)):
        return None
    outside = [ref for ref in own if all(not _same_capture(ref, member) for member in (first, second))]
    if any(_distance(second, ref) < outlier or _distance(first, ref) < outlier for ref in outside):
        return None
    cohort = _coherent_baseline([ref for ref in outside if ref.trusted], cohesion)
    if not cohort:
        return None
    return _item("outlier", [first, second], cohort, reason="mixed_cluster_pair", profile=(cohesion, outlier))


def _embedding_items(conn, query, targets, exclusions, rejected, reject_refs):
    eligible = [face for face in targets if not face.trusted and face.id not in exclusions and face.vector is not None]
    if not eligible:
        return [], True
    profile = get_clustering_profile(conn)
    threshold = profile["person_anchor_threshold"]
    margin = profile["ambiguity_margin"]
    cohesion = min(profile["cohesion_threshold"], threshold)
    outlier = max(profile["outlier_threshold"], cohesion + margin)
    name_rows = conn.execute("SELECT id, name FROM person ORDER BY id LIMIT ?", (_MAX_NAMES + 1,)).fetchall()
    names, forms = _name_index(name_rows[:_MAX_NAMES])
    nearby_names = {}
    reviewed_clusters = {}
    items = {}
    complete = len(name_rows) <= _MAX_NAMES
    no_rejected_refs = """ AND NOT EXISTS (SELECT 1 FROM face_person_rejection r
                                            WHERE r.face_id = f.id AND r.person_id = p.id)""" if reject_refs else ""
    reference_query = query + " AND p.id = ? AND length(f.embedding) = ?" + no_rejected_refs
    reference_query += " ORDER BY is_trusted DESC, f.id LIMIT ? OFFSET ?"

    @lru_cache(maxsize=64)
    def ref_pool(person_id):
        rows = conn.execute(reference_query, (person_id, _EMBEDDING_BYTES, _MAX_REFS + 1, 0)).fetchall()
        return _valid_references(rows[:_MAX_REFS]), len(rows) <= _MAX_REFS

    @lru_cache(maxsize=24)
    def exact_references(person_id):
        # The short list provides examples. A warning based on a missing match
        # also needs to rule out support in later captures and other appearances.
        nonlocal complete
        examples, short_list_complete = ref_pool(person_id)
        if short_list_complete:
            return examples
        remaining = _MAX_PROFILE_REFS - _MAX_REFS
        rows = conn.execute(reference_query, (person_id, _EMBEDDING_BYTES, remaining + 1, _MAX_REFS)).fetchall()
        if len(rows) > remaining:
            complete = False
            return None
        return [*examples, *_valid_references(rows)]

    @lru_cache(maxsize=64)
    def baseline(candidates):
        return _coherent_baseline(candidates, cohesion)

    for face in sorted(eligible, key=lambda target: (target.person_id, target.id)):
        own, own_complete = ref_pool(face.person_id)
        if _trusted_duplicate(face, own, cohesion):
            continue
        ranked_own = _ranked_matches(face, own)
        if not ranked_own:
            continue
        if face.person_id not in nearby_names:
            nearby_names[face.person_id] = _other_people(face.person_id, face.row["person_name"], names, forms)
        others = [(person_id, ref_pool(person_id)[0]) for person_id in nearby_names[face.person_id]]
        detected = _name_match(face, ranked_own, others, threshold, margin)
        if detected and (not own_complete or any(not ref_pool(person_id)[1] for person_id, _ in others)):
            exact_own = exact_references(face.person_id)
            exact_others = [(person_id, exact_references(person_id)) for person_id, _ in others]
            if exact_own is None or any(references is None for _, references in exact_others):
                detected = None
            else:
                confirmed = None if _trusted_duplicate(face, exact_own, cohesion) else _name_match(
                    face, _ranked_matches(face, exact_own), exact_others, threshold, margin,
                )
                detected = confirmed if confirmed and confirmed[0] == detected[0] else None
        # Keep rejected and co-occurring people in the visual comparison. If
        # they win, withholding the hint is safer than promoting a weaker name.
        if detected and (face.id, detected[0]) not in rejected and not _other_person_in_photo(conn, face, detected[0]):
            person_id, examples, comparison = detected
            item = _item("similar_name", [face], examples, target=(person_id, names[person_id][0]),
                         comparison=comparison, reason="corroborated_similar_name", profile=(threshold, margin))
            items[item["id"]] = item
            continue
        if face.cluster_id not in reviewed_clusters:
            unusual = _unusual_cluster(conn, query, face.cluster_id, own, cohesion, outlier)
            group_item = None
            if unusual:
                members, cohort = unusual
                full_profile = exact_references(face.person_id)
                if full_profile is not None and not any(
                    _trusted_duplicate(member, full_profile, cohesion) for member in members
                ) and (own_complete or all(
                    _distance(member, ref) >= outlier
                    for member in members for ref in _cluster_comparisons(members, full_profile)
                )):
                    group_item = _item("outlier", members, cohort, reason="unusual_cluster", profile=(cohesion, outlier))
            reviewed_clusters[face.cluster_id] = group_item
        group_item = reviewed_clusters[face.cluster_id]
        if group_item:
            items[group_item["id"]] = group_item
            continue
        if ranked_own[0][1] < outlier and _pair_partner(face, ranked_own, cohesion, outlier) is None:
            continue
        full_profile = exact_references(face.person_id)
        if full_profile is None or _trusted_duplicate(face, full_profile, cohesion):
            continue
        ranked = ranked_own if own_complete else _ranked_matches(face, full_profile)
        if ranked[0][1] <= cohesion:
            pair = _mixed_cluster_pair(face, full_profile, ranked, cohesion, outlier)
            if pair:
                items[pair["id"]] = pair
        elif ranked[0][1] >= outlier:
            candidates = tuple(sorted((ref for ref, _ in ranked_own), key=lambda ref: (not ref.trusted, ref.id)))
            cohort = baseline(candidates)
            if cohort:
                item = _item("outlier", [face], cohort, comparison=[ranked[0][0]],
                             reason="isolated_face", profile=(cohesion, outlier))
                items[item["id"]] = item
    return list(items.values()), complete


def _valid_references(rows):
    references = [_Face(row) for row in rows]
    return [face for face in references if face.vector is not None]


def review_hint_rank(kind):
    return _KINDS[kind]


def assignment_review_window(*, person_id=None, face_id=None, scan_after=None, scan_size=None,
                             include_dismissed=False, connection=None):
    """Check a bounded range of one library snapshot."""
    scan_size = max(1, min(scan_size or _MAX_SCAN, _MAX_SCAN))
    with _snapshot(connection) as conn:
        tables = _table_names(conn)
        query = _face_query(tables)
        rows = _named_face_rows(conn, query, person_id, face_id, scan_after, scan_size)
        targets = [_Face(row) for row in rows[:scan_size]]
        if not targets:
            return {"items": [], "scanned_count": 0, "limited": False, "next_scan_after": None}
        complete = len(rows) <= scan_size
        rejected = set()
        if _TABLES[1] in tables:
            rejected = {(row[0], row[1]) for row in conn.execute(
                "SELECT face_id, person_id FROM face_person_rejection WHERE face_id IN (SELECT value FROM json_each(?))",
                (json.dumps([face.id for face in targets]),),
            )}
        recurrence = [face for face in targets if (face.id, face.person_id) in rejected]
        items = [_item("recurrence", [face], reason="explicit_rejection") for face in recurrence]
        photo_items, photos_complete = _photo_items(conn, query, targets, person_id)
        embedding_items, names_complete = _embedding_items(
            conn, query, targets, {face.id for face in recurrence}, rejected, _TABLES[1] in tables,
        )
        items.extend(photo_items)
        items.extend(embedding_items)
        if items and not include_dismissed and _TABLES[2] in tables:
            dismissed = {row[0] for row in conn.execute(
                "SELECT fingerprint FROM assignment_review_dismissal WHERE fingerprint IN (SELECT value FROM json_each(?))",
                (json.dumps([item["id"] for item in items]),),
            )}
            items = [item for item in items if item["id"] not in dismissed]
        items.sort(key=lambda item: (review_hint_rank(item["kind"]), item["faces"][0]["face_id"], item["id"]))
        return {"items": items, "scanned_count": len(targets), "limited": not (photos_complete and names_complete),
                "next_scan_after": None if complete else targets[-1].id}


def list_assignment_review(*, person_id=None, face_id=None, offset=0, limit=40, scan_after=None,
                           include_dismissed=False, connection=None):
    """Return a deterministic page of findings from a bounded scan window."""
    offset, limit = max(0, offset), _cap(limit)
    window = assignment_review_window(person_id=person_id, face_id=face_id, scan_after=scan_after,
                                      include_dismissed=include_dismissed, connection=connection)
    items = window["items"]
    return {
        "items": items[offset:offset + limit], "total": len(items), "has_more": offset + limit < len(items),
        "scanned_count": window["scanned_count"], "complete": window["next_scan_after"] is None and not window["limited"],
        "next_scan_after": window["next_scan_after"], "comparison_limited": window["limited"],
    }


def _weak_pair(faces, profile):
    """A review candidate with only one within-group comparison."""
    if len(faces) != 2:
        return None
    first, second = faces
    if first.vector is None or second.vector is None or _same_capture(first, second):
        return None
    lower, upper = profile["person_anchor_threshold"], profile["neighbor_threshold"]
    if lower < _distance(first, second) <= upper:
        return _item("weak_pair", faces, reason="weak_two_face_link", profile=(lower, upper, first.row["cluster_label"]))
    return None


def list_weak_pair_review(*, offset=0, limit=40, scan_after=None, connection=None):
    """List optionally requested candidates in a bounded range of group IDs."""
    offset, limit = max(0, offset), _cap(limit)
    with _snapshot(connection) as conn:
        clusters = [row[0] for row in conn.execute("""
            SELECT c.id FROM cluster c
            WHERE c.id > ? AND c.person_id IS NULL AND
              (SELECT COUNT(*) FROM (SELECT 1 FROM face f WHERE f.cluster_id = c.id LIMIT 3)) = 2
            ORDER BY c.id LIMIT ?
        """, (scan_after or 0, _WEAK_PAIR_SCAN + 1))]
        cluster_ids = clusters[:_WEAK_PAIR_SCAN]
        query = _face_query(_table_names(conn), unnamed=True)
        groups = defaultdict(list)
        for row in conn.execute(query + """
            AND c.person_id IS NULL AND c.id IN (SELECT value FROM json_each(?))
            ORDER BY c.id, f.id
        """, (json.dumps(cluster_ids),)):
            groups[row["cluster_id"]].append(_Face(row))
        profile = get_clustering_profile(conn)
        candidates = [item for faces in groups.values() if (item := _weak_pair(faces, profile))]
        dismissed = {row[0] for row in conn.execute("""
            SELECT fingerprint FROM assignment_review_dismissal WHERE fingerprint IN (SELECT value FROM json_each(?))
        """, (json.dumps([item["id"] for item in candidates]),))}
        items = [item for item in candidates if item["id"] not in dismissed]
        scan_finished = len(clusters) <= _WEAK_PAIR_SCAN
        limited = any(len(faces) == 2 and any(face.vector is None for face in faces) for faces in groups.values())
        return {
            "items": items[offset:offset + limit], "total": len(items), "has_more": offset + limit < len(items),
            "scanned_count": sum(map(len, groups.values())), "complete": scan_finished and not limited,
            "next_scan_after": None if scan_finished else cluster_ids[-1], "comparison_limited": limited,
        }


def split_weak_pair(case_id, face_ids):
    """Revalidate the requested group and separate both faces atomically."""
    if len(face_ids) != 2 or len(set(face_ids)) != 2:
        raise ValueError("Wähle beide Gesichter der Gruppe aus.")
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        row = cur.execute("SELECT cluster_id FROM face WHERE id = ?", (face_ids[0],)).fetchone()
        if row is None or row["cluster_id"] is None:
            raise ValueError("Die Gesichtsgruppe wurde inzwischen geändert.")
        cluster_id = row["cluster_id"]
        query = _face_query(_table_names(conn), unnamed=True)
        faces = [_Face(row) for row in cur.execute(
            query + " AND c.person_id IS NULL AND c.id = ? ORDER BY f.id LIMIT 3", (cluster_id,),
        )]
        face_ids_in_group = [face.id for face in faces]
        current = _weak_pair(faces, get_clustering_profile(conn))
        if (
            current is None or current["id"] != case_id or not set(face_ids).issubset(face_ids_in_group)
            or cur.execute("SELECT COUNT(*) FROM face WHERE cluster_id = ?", (cluster_id,)).fetchone()[0] != 2
            or cur.execute("SELECT 1 FROM assignment_review_dismissal WHERE fingerprint = ?", (case_id,)).fetchone()
        ):
            raise ValueError("Die Gesichtsgruppe wurde inzwischen geändert.")

        def mutate():
            for face_id in face_ids_in_group:
                cur.execute("INSERT INTO cluster DEFAULT VALUES")
                cur.execute("UPDATE face SET cluster_id = ? WHERE id = ?", (cur.lastrowid, face_id))
            cur.execute("DELETE FROM cluster WHERE id = ?", (cluster_id,))
            cur.execute("INSERT INTO face_pair_separation VALUES (?, ?)", face_ids_in_group)
            return len(face_ids_in_group)

        result = record_face_action(cur, face_ids_in_group, "split_weak_pair", mutate)
    invalidate_image_query_cache()
    return result
