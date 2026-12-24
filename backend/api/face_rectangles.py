"""Edit a face in the same upright preview coordinates as a manual mark."""

from fastapi import APIRouter, Body, HTTPException
from starlette.concurrency import run_in_threadpool

from . import library
from ..services.face_rectangles import correct_face_rectangle
from ..services.library_epoch import get_library_epoch
from ..services.manual_face_preview import ManualFaceConflictError
from ..services.preview_cache import correct_bbox_for_orientation


def raw_manual_face_box(geometry, normalized_box):
    orientation, width, height = geometry
    upright_width, upright_height = (height, width) if orientation in {5, 6, 7, 8} else (width, height)
    x, y, w, h = normalized_box
    left, top = round(x * upright_width), round(y * upright_height)
    right = round(min(1, x + w) * upright_width)
    bottom = round(min(1, y + h) * upright_height)
    if right <= left or bottom <= top:
        raise HTTPException(status_code=422, detail="Die Gesichtsmarkierung ist zu klein.")
    inverse_orientation = {6: 8, 8: 6}.get(orientation, orientation)
    return correct_bbox_for_orientation(
        (inverse_orientation, upright_width, upright_height),
        left,
        top,
        right - left,
        bottom - top,
    )


def normalized_face_box(data, *, original=False):
    normalized_box = tuple(data.get(key) for key in ("x", "y", "width", "height"))
    # Legacy detections may extend beyond an edge. Only accept those as
    # comparison data. The new rectangle must fit entirely within the photo.
    if original and all(type(value) in (int, float) and abs(value) < float("inf") for value in normalized_box):
        if min(normalized_box[2:]) > 0:
            return normalized_box
    if not all(type(value) in (int, float) and 0 <= value <= 1 for value in normalized_box):
        raise HTTPException(status_code=422, detail="Die Gesichtsmarkierung muss innerhalb des Bildes liegen.")
    x, y, w, h = normalized_box
    if w <= 0 or h <= 0 or x + w > 1 + 1e-9 or y + h > 1 + 1e-9:
        raise HTTPException(
            status_code=422, detail="Die Gesichtsmarkierung muss innerhalb des Bildes liegen und eine Fläche haben."
        )
    return normalized_box


def create_face_rectangles_router(verified_source, safe_cluster_mutation, handle_contention, notify):
    router = APIRouter()

    @safe_cluster_mutation
    def commit(image_id, face_id, library_id, source, expected, box):
        content_hash, geometry, generation, source_path = source
        library.get_generation(generation)
        if library_id != get_library_epoch():
            raise HTTPException(409, "Die Bibliothek wurde gewechselt. Öffne die Markierung erneut.")
        try:
            with handle_contention():
                cluster_id = correct_face_rectangle(
                    image_id,
                    face_id,
                    content_hash,
                    geometry,
                    source_path,
                    expected,
                    box,
                )
        except ManualFaceConflictError as exc:
            raise HTTPException(409, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        notify("face_rectangle_changed")
        return {"face_id": face_id, "cluster_id": cluster_id}

    @router.patch("/api/images/{image_id}/faces/{face_id}")
    async def update_face_rectangle(image_id: int, face_id: int, data: dict = Body(...)):
        if "expected_content_hash" not in data or not isinstance(data.get("expected_rectangle"), dict):
            raise HTTPException(422, "Öffne die Markierung erneut, um den ursprünglichen Ausschnitt zu prüfen.")
        normalized = normalized_face_box(data)
        expected = normalized_face_box(data["expected_rectangle"], original=True)
        source = await verified_source(image_id, data)
        return await run_in_threadpool(
            commit,
            image_id,
            face_id,
            data.get("expected_library_id"),
            source,
            expected,
            raw_manual_face_box(source[1], normalized),
        )

    return router
