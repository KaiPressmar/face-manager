"""Read import provenance against the current library and face assignments."""

from contextlib import closing
from hashlib import sha256
import json

from ..db.schema import FACE_REVIEW_STATUS_ACTIVE, get_conn
from .photo_identity import open_registered_photo


_REVIEW_PHOTOS = """
    SELECT photo.job_id, photo.image_id
    FROM import_photo photo
    WHERE photo.job_id IN ({jobs})
      AND EXISTS (SELECT 1 FROM image_location WHERE image_id = photo.image_id)
"""
_REVIEW_FACES = """
    SELECT photo.job_id, face.id, face.cluster_id
    FROM photos photo
    JOIN face ON face.image_id = photo.image_id
    JOIN cluster ON cluster.id = face.cluster_id
    JOIN import_review_run review ON review.job_id = photo.job_id AND review.ready = 1
    WHERE face.review_status = ? AND face.is_manual = 0 AND cluster.person_id IS NULL
"""

# Only catalog photos added by this run, not duplicate paths registered later.
# No filesystem work belongs in this query or in the assignment writer slot.
_PARTIAL_LOCATION = """
    COALESCE(l.content_hash, i.content_hash) = i.content_hash
    AND NOT EXISTS (SELECT 1 FROM import_inflight WHERE path = l.path)
"""
_PARTIAL_FACES = f"""
    SELECT f.id, i.id AS image_id, f.cluster_id, i.content_hash, i.processed_at,
           i.raw_width, i.raw_height, i.exif_orientation, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h
    FROM import_photo p
    JOIN image i ON i.id = p.image_id
    JOIN face f ON f.image_id = i.id
    JOIN cluster c ON c.id = f.cluster_id
    JOIN import_review_run review ON review.job_id = p.job_id
    WHERE p.job_id = ? AND f.review_status = ? AND f.is_manual = 0 AND c.person_id IS NULL
      AND i.processed_at IS NOT NULL AND i.content_hash IS NOT NULL AND i.content_hash != ''
      AND f.bbox_x IS NOT NULL AND f.bbox_y IS NOT NULL AND f.bbox_w > 0 AND f.bbox_h > 0
      AND NOT EXISTS (SELECT 1 FROM pending_face_analysis WHERE image_id = i.id)
      AND NOT EXISTS (SELECT 1 FROM image_rename_intent WHERE image_id = i.id)
      AND EXISTS (
          SELECT 1 FROM catalog_image_location l
          WHERE l.image_id = i.id AND {_PARTIAL_LOCATION}
      )
"""
_PARTIAL_ORIGINALS = f"""
    SELECT l.image_id, l.path, i.content_hash, l.file_device, l.file_inode,
           l.file_size, l.modified_at_ns, l.file_changed_at_ns
    FROM image i JOIN catalog_image_location l ON l.image_id = i.id
    WHERE i.id IN (SELECT value FROM json_each(?)) AND {_PARTIAL_LOCATION}
"""

MAX_PARTIAL_FACES = 48


class StaleImportReview(ValueError):
    """The selected crop or its import eligibility changed after display."""

    def __init__(self):
        super().__init__("Die ausgewählten Importgesichter wurden geändert. Lade die Auswahl neu.")


def _revision(row):
    """Fingerprint only this crop's catalog state, not the global import progress."""
    return sha256(json.dumps(tuple(row), separators=(",", ":")).encode()).hexdigest()


def get_partial_import_review(job_id, after, limit):
    """Page through committed individual faces without declaring the run complete."""
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        review = conn.execute("SELECT ready FROM import_review_run WHERE job_id = ?", (job_id,)).fetchone()
        if review is None:
            return None
        image_id, face_id = after
        rows = conn.execute(
            _PARTIAL_FACES
            + """ AND p.image_id >= ? AND (p.image_id > ? OR f.id > ?)
                  ORDER BY p.image_id, f.id LIMIT ?""",
            (job_id, FACE_REVIEW_STATUS_ACTIVE, image_id, image_id, face_id, limit + 1),
        ).fetchall()
    page = rows[:limit]
    return {
        "review_ready": bool(review["ready"]),
        "items": [{"id": row["id"], "image_id": row["image_id"], "revision": _revision(row)} for row in page],
        "next_after": f"{page[-1]['image_id']}:{page[-1]['id']}" if len(rows) > limit else None,
    }


def validate_partial_import_faces(cur, job_id, expected, verified_originals=None):
    """Check every selected revision in the same transaction as the write."""
    rows = cur.execute(
        _PARTIAL_FACES + " AND f.id IN (SELECT value FROM json_each(?))",
        (job_id, FACE_REVIEW_STATUS_ACTIVE, json.dumps(list(expected))),
    ).fetchall()
    if {row["id"]: _revision(row) for row in rows} != expected:
        raise StaleImportReview()
    image_ids = {row["image_id"] for row in rows}
    if verified_originals is not None:
        present = {tuple(row) for row in cur.execute(_PARTIAL_ORIGINALS, (json.dumps(list(image_ids)),))}
        if not verified_originals.issubset(present):
            raise StaleImportReview()
    return image_ids


def verify_partial_import_originals(job_id, expected):
    """Check selected originals before entering the short interactive writer slot."""
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        image_ids = validate_partial_import_faces(conn, job_id, expected)
        originals = conn.execute(
            _PARTIAL_ORIGINALS + " ORDER BY l.id",
            (json.dumps(list(image_ids)),),
        ).fetchall()
    verified = set()
    for row in originals:
        image_id, path, content_hash, *identity = row
        if image_id not in image_ids:
            continue
        try:
            source, _ = open_registered_photo(path, content_hash, tuple(identity))
        except OSError:
            continue
        source.close()
        verified.add(tuple(row))
        image_ids.remove(image_id)
    if image_ids:
        raise StaleImportReview()
    return verified


def get_import_review_summaries(job_ids):
    """Get current photo and open face counts for a batch of visible imports."""
    jobs = tuple(dict.fromkeys(job_ids))
    if not jobs:
        return {}
    placeholders = ", ".join("?" for _ in jobs)
    photos_sql = _REVIEW_PHOTOS.format(jobs=placeholders)
    with closing(get_conn()) as conn:
        rows = conn.execute(
            f"""
            WITH photos AS ({photos_sql}),
            faces AS ({_REVIEW_FACES}),
            photo_counts AS (SELECT job_id, COUNT(*) AS count FROM photos GROUP BY job_id),
            face_counts AS (SELECT job_id, COUNT(*) AS count FROM faces GROUP BY job_id)
            SELECT review.job_id, review.ready,
                   COALESCE(photo_counts.count, 0) AS photo_count,
                   COALESCE(face_counts.count, 0) AS face_count
            FROM import_review_run review
            LEFT JOIN photo_counts ON photo_counts.job_id = review.job_id
            LEFT JOIN face_counts ON face_counts.job_id = review.job_id
            WHERE review.job_id IN ({placeholders})
        """,
            (*jobs, FACE_REVIEW_STATUS_ACTIVE, *jobs),
        ).fetchall()
    return {
        row["job_id"]: {
            "photos_available": row["photo_count"],
            "review_ready": bool(row["ready"]),
            "review_face_count": row["face_count"],
        }
        for row in rows
    }


def get_import_review(job_id):
    """Return open imported faces by current group once the run is ready."""
    photos_sql = _REVIEW_PHOTOS.format(jobs="?")
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        status = conn.execute(
            f"""
            WITH photos AS ({photos_sql})
            SELECT ready, (SELECT COUNT(*) FROM photos) AS photo_count
            FROM import_review_run WHERE job_id = ?
        """,
            (job_id, job_id),
        ).fetchone()
        if status is None:
            return None
        rows = []
        if status["ready"]:
            rows = conn.execute(
                f"""
                WITH photos AS ({photos_sql})
                {_REVIEW_FACES}
                ORDER BY face.id
            """,
                (job_id, FACE_REVIEW_STATUS_ACTIVE),
            ).fetchall()

    group_counts = {}
    for row in rows:
        group_id = row["cluster_id"]
        group_counts[group_id] = group_counts.get(group_id, 0) + 1
    return {
        "photo_count": status["photo_count"],
        "face_count": len(rows),
        "review_ready": bool(status["ready"]),
        "face_ids": [row["id"] for row in rows],
        "group_counts": group_counts,
    }
