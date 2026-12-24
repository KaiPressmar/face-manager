"""Correct only the selected face geometry, retaining its identity and decisions."""

from contextlib import closing
from math import isclose

from ..db.schema import get_conn
from .face_geometry import face_boxes_overlap
from .manual_face_preview import ManualFaceConflictError, verify_face_image
from .preview_cache import correct_bbox_for_orientation
from .storage import _recorded_face_boxes, _safe_float, invalidate_image_query_cache


def correct_face_rectangle(image_id, face_id, content_hash, geometry, source_path, expected, box):
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        verify_face_image(cur, image_id, content_hash, geometry, source_path)
        face = cur.execute(
            """SELECT cluster_id, bbox_x, bbox_y, bbox_w, bbox_h, review_status, embedding IS NOT NULL AS had_embedding
                 FROM face WHERE id = ? AND image_id = ?""",
            (face_id, image_id),
        ).fetchone()
        if face is None:
            raise LookupError("Die Markierung wurde in diesem Foto nicht gefunden.")
        orientation, width, height = geometry
        if orientation >= 5:
            width, height = height, width
        # Preserve fractional detector coordinates when comparing the original.
        coordinates = tuple(face[key] for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h"))
        if None in coordinates:
            raise ManualFaceConflictError("Die Markierung ist nicht mehr verfügbar.")
        current = tuple(map(_safe_float, coordinates))
        upright = correct_bbox_for_orientation(geometry, *current)
        if not all(
            isclose(pixel, fraction * size, rel_tol=0, abs_tol=1e-6)
            for pixel, fraction, size in zip(upright, expected, (width, height, width, height))
        ):
            raise ManualFaceConflictError("Die Markierung wurde geändert. Öffne sie erneut.")
        if current == box:
            return face["cluster_id"]
        others = _recorded_face_boxes(conn, image_id, include_not_faces=False, exclude_id=face_id)
        if any(face_boxes_overlap(box, other) for other in others):
            raise ManualFaceConflictError("Dort ist bereits ein anderes Gesicht markiert.")
        # The generic changed-crop trigger assumes a replacement detection.
        # This edit explicitly retains the same face, including user separations.
        separations = cur.execute(
            "SELECT first_face_id, second_face_id FROM face_pair_separation WHERE first_face_id=? OR second_face_id=?",
            (face_id, face_id),
        ).fetchall()
        # Manual marks survive re-import. Old recognition data describes different
        # pixels. Crop cache keys already include the raw box and content hash.
        cur.execute(
            """UPDATE face SET bbox_x = ?, bbox_y = ?, bbox_w = ?, bbox_h = ?, is_manual = 1,
                               embedding = NULL, embedding_space = NULL, comparison_quality = NULL
               WHERE id = ?""",
            (*box, face_id),
        )
        cur.executemany(
            "INSERT OR IGNORE INTO face_pair_separation(first_face_id, second_face_id) VALUES (?, ?)",
            separations,
        )
        # Person suggestions are generation-guarded by the face update trigger.
        # Review hints lack that guard. An archived embedding can be a reference
        # for other groups, while an active one only contributes to its own group.
        if face["had_embedding"]:
            if face["review_status"] == "active":
                cur.execute(
                    "DELETE FROM cluster_review_suggestion WHERE status='pending' AND cluster_id=?",
                    (face["cluster_id"],),
                )
            else:
                cur.execute(
                    "DELETE FROM cluster_review_suggestion WHERE status='pending' AND review_status=?",
                    (face["review_status"],),
                )
    invalidate_image_query_cache()
    return face["cluster_id"]
