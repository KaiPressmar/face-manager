"""Proposals that sort unrecognised groups out of the review queue."""

import json
from collections import defaultdict
from contextlib import closing

from ..db.schema import (
    FACE_REVIEW_STATUS_ACTIVE,
    FACE_REVIEW_STATUS_NOT_FACE,
    FACE_REVIEW_STATUS_UNKNOWN_PERSON,
    get_conn,
)
from .face_action_history import record_face_action
from .storage import _delete_empty_clusters, _valid_proposal_id, invalidate_image_query_cache


def list_review_suggestions() -> list[dict]:
    """Return review-status proposals with compact face previews."""
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT s.cluster_id, s.review_status, s.confidence, s.best_distance,
               s.support_count, s.face_count, s.support_ratio,
               (SELECT COUNT(*) FROM face f WHERE f.cluster_id = s.cluster_id
                AND f.review_status = ?) AS current_face_count
        FROM cluster_review_suggestion s
        JOIN cluster c ON c.id = s.cluster_id AND c.person_id IS NULL
        WHERE s.status = 'pending'
          AND EXISTS (
              SELECT 1 FROM face f WHERE f.cluster_id = s.cluster_id AND f.review_status = ?
          )
        ORDER BY s.confidence DESC, s.face_count DESC
        """,
        (FACE_REVIEW_STATUS_ACTIVE, FACE_REVIEW_STATUS_ACTIVE),
    ).fetchall()
    result = []
    for row in rows:
        previews = conn.execute(
            "SELECT id FROM face WHERE cluster_id = ? AND review_status = ? ORDER BY id LIMIT 6",
            (row["cluster_id"], FACE_REVIEW_STATUS_ACTIVE),
        ).fetchall()
        result.append(
            {
                "cluster_id": int(row["cluster_id"]),
                "review_status": row["review_status"],
                "confidence": float(row["confidence"]),
                "best_distance": float(row["best_distance"]),
                "support_count": int(row["support_count"]),
                "face_count": int(row["current_face_count"]),
                "support_ratio": float(row["support_ratio"]),
                "recommended": float(row["confidence"]) >= 0.80,
                "preview_face_ids": [int(item["id"]) for item in previews],
            }
        )
    conn.close()
    return result


def dismiss_review_suggestion(cluster_id: int, expected_status: str | None = None) -> None:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        UPDATE cluster_review_suggestion
        SET status = 'dismissed', updated_at = CURRENT_TIMESTAMP
        WHERE cluster_id = ? AND status = 'pending'
          AND (? IS NULL OR review_status = ?)
        """,
        (int(cluster_id), expected_status, expected_status),
    )
    if cur.rowcount == 0:
        conn.close()
        raise LookupError("Review suggestion not found")
    conn.commit()
    conn.close()


def accept_review_suggestions(
    cluster_ids: list[int],
    expected_statuses: dict[str, str] | None = None,
    expected_face_ids: dict[str, list[int]] | None = None,
    *, record_history: bool = False,
):
    normalized_ids = sorted({int(value) for value in cluster_ids if int(value) > 0})
    if not normalized_ids:
        raise ValueError("No cluster_ids supplied")
    if expected_statuses is not None and (
        not isinstance(expected_statuses, dict)
        or expected_statuses.keys() != {str(cluster_id) for cluster_id in normalized_ids}
        or any(
            status not in (FACE_REVIEW_STATUS_UNKNOWN_PERSON, FACE_REVIEW_STATUS_NOT_FACE)
            for status in expected_statuses.values()
        )
    ):
        raise ValueError("Die Aussortierkategorien sind ungültig.")
    if expected_face_ids is not None and (
        not isinstance(expected_face_ids, dict)
        or expected_face_ids.keys() != {str(cluster_id) for cluster_id in normalized_ids}
        or any(
            not isinstance(ids, list) or not ids or not all(map(_valid_proposal_id, ids))
            or len(ids) != len(set(ids))
            for ids in expected_face_ids.values()
        )
    ):
        raise ValueError("Die geprüfte Gesichtsauswahl ist ungültig.")
    selected_clusters = json.dumps(normalized_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        # Keep the eligibility check and the move in the same writer transaction.
        # A person assignment may have won since the archive proposal was shown.
        cur.execute("BEGIN IMMEDIATE")
        rows = cur.execute(
            """
            SELECT s.cluster_id, s.review_status
            FROM cluster_review_suggestion s
            JOIN cluster c ON c.id = s.cluster_id AND c.person_id IS NULL
            WHERE s.status = 'pending' AND s.cluster_id IN (SELECT value FROM json_each(?))
              AND EXISTS (
                  SELECT 1 FROM face f WHERE f.cluster_id = s.cluster_id AND f.review_status = ?
              )
            """,
            (selected_clusters, FACE_REVIEW_STATUS_ACTIVE),
        ).fetchall()
        if len(rows) != len(normalized_ids) or (
            expected_statuses is not None
            and any(expected_statuses[str(row["cluster_id"])] != row["review_status"] for row in rows)
        ):
            raise ValueError("Mindestens ein Aussortiervorschlag hat sich geändert. Prüfe die aktualisierte Liste.")
        selected = defaultdict(list)
        for face in cur.execute(
            """SELECT id, cluster_id FROM face
               WHERE cluster_id IN (SELECT value FROM json_each(?)) AND review_status = ? ORDER BY id""",
            (selected_clusters, FACE_REVIEW_STATUS_ACTIVE),
        ):
            selected[face["cluster_id"]].append(face["id"])
        if expected_face_ids is not None and any(
            selected[cluster_id] != sorted(expected_face_ids[str(cluster_id)]) for cluster_id in normalized_ids
        ):
            raise ValueError("Mindestens ein Aussortiervorschlag hat sich geändert. Prüfe die aktualisierte Liste.")

        def mutate():
            for row in rows:
                cur.execute(
                    "UPDATE face SET cluster_id = NULL, review_status = ? WHERE cluster_id = ? AND review_status = ?",
                    (row["review_status"], row["cluster_id"], FACE_REVIEW_STATUS_ACTIVE),
                )
            cur.execute(
                "DELETE FROM cluster_review_suggestion WHERE cluster_id IN (SELECT value FROM json_each(?))",
                (selected_clusters,),
            )
            _delete_empty_clusters(cur)
            return len(normalized_ids)

        face_ids = [face_id for members in selected.values() for face_id in members]
        result = record_face_action(cur, face_ids, "accept_review_suggestions", mutate) if record_history else mutate()
    invalidate_image_query_cache()
    return result
