"""Read import provenance against the current library and face assignments."""

from contextlib import closing

from ..db.schema import FACE_REVIEW_STATUS_ACTIVE, get_conn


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
