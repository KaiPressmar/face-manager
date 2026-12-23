"""Faces of the non-cluster review queues, optionally paged and gzip-compressed."""

from fastapi import APIRouter, HTTPException, Query, Request

from ..services.http_compress import compressed_json_response

MAX_PAGE_SIZE = 500


def create_face_review_groups_router(*, assignment_snapshot, get_faces_for_review_group, normalize_face_review_group):
    router = APIRouter(prefix="/api")

    @router.get("/face-review-groups/{group_key}/faces")
    def api_face_review_group_faces(
        request: Request,
        group_key: str,
        limit: int | None = Query(None, ge=1, le=MAX_PAGE_SIZE),
        offset: int = Query(0, ge=0),
    ):
        """Return faces for one non-cluster review queue.

        Without ``limit`` the whole queue is returned as before. With ``limit``
        the faces are sliced by ``offset`` in the stable (image, face) order and
        the response carries ``total``, ``offset`` and ``limit`` plus an
        ``X-Total-Count`` header; ``face_count`` and ``cluster_count`` always
        describe the whole queue. Offsets (not a cursor) are enough: the order
        is fixed and a page loop re-reads after any write anyway.
        """
        try:
            normalize_face_review_group(group_key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        result = assignment_snapshot(lambda: get_faces_for_review_group(group_key))
        headers = {}
        if limit is not None or offset:
            faces = result["faces"]
            total = len(faces)
            end = None if limit is None else offset + limit
            result = {**result, "faces": faces[offset:end], "total": total, "offset": offset, "limit": limit}
            headers["X-Total-Count"] = str(total)
        return compressed_json_response(request, result, headers)

    return router
