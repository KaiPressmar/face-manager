"""Review committed faces without waiting for the import run to finish."""

from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from . import library
from ..db.schema import FACE_REVIEW_STATUS_NOT_FACE, FACE_REVIEW_STATUS_UNKNOWN_PERSON
from ..services.import_review import (
    MAX_PARTIAL_FACES,
    StaleImportReview,
    get_partial_import_review,
    validate_partial_import_faces,
    verify_partial_import_originals,
)
from ..services.library_epoch import get_library_epoch, library_epoch_guard
from ..services.storage import StaleFaceAssignmentError, assign_faces_to_person, mark_faces_with_review_status

_MAX_ID = 2**63 - 1
_REVIEW_PATH = "/{job_id}/review/partial"


class _ReviewFace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(strict=True, gt=0, le=_MAX_ID)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class _ReviewSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    library_id: str = Field(min_length=1, max_length=64)
    action: Literal["assign_person", "mark_unknown_person", "mark_not_face"]
    faces: list[_ReviewFace] = Field(min_length=1, max_length=MAX_PARTIAL_FACES)
    person_name: str | None = Field(default=None, max_length=256)
    expected_target_person_id: int | None = Field(default=None, strict=True, gt=0, le=_MAX_ID)


def _require_library(expected, actual):
    if expected != actual:
        raise HTTPException(409, "Die Bibliothek wurde gewechselt. Lade die Gesichtsauswahl neu.")


def create_import_review_router(
    *,
    safe_cluster_mutation,
    handle_sqlite_write_contention,
    shared_library_preview,
    reset_import_resources,
    mark_cluster_assignments_dirty,
    notify_clusters_changed,
):
    router = APIRouter(prefix="/api/imports")

    @router.get(_REVIEW_PATH)
    def api_partial_review(
        job_id: str,
        response: Response,
        after: Annotated[str | None, Query(pattern=r"^[1-9][0-9]{0,18}:[1-9][0-9]{0,18}$")] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_PARTIAL_FACES)] = 24,
    ):
        image_id, face_id = map(int, after.split(":")) if after else (0, 0)
        if max(image_id, face_id) > _MAX_ID:
            raise HTTPException(422, "Die Position in der Importprüfung ist ungültig.")
        generation = library.get_generation()
        library_id = get_library_epoch()
        page = get_partial_import_review(job_id, (image_id, face_id), limit)
        library.get_generation(generation)
        if page is None:
            raise HTTPException(404, "Für diesen Import ist keine Gesichtsauswahl verfügbar.")
        response.headers["Cache-Control"] = "no-store"
        return {**page, "library_id": library_id}

    @safe_cluster_mutation(interactive=True, cancel_reclustering=False)
    def apply_review(job_id, selection, name, expected, originals):
        validate = partial(
            validate_partial_import_faces, job_id=job_id, expected=expected, verified_originals=originals
        )
        with (
            shared_library_preview.local_face_history_allowed() as record_history,
            library_epoch_guard(interactive=True) as actual_library,
        ):
            _require_library(selection.library_id, actual_library)
            face_ids = list(expected)
            if selection.action == "assign_person":
                target = (
                    {"expected_target_person_id": selection.expected_target_person_id}
                    if "expected_target_person_id" in selection.model_fields_set
                    else {}
                )
                result = assign_faces_to_person(
                    face_ids, name, record_history=record_history, validate=validate, **target
                )
            else:
                status = (
                    FACE_REVIEW_STATUS_UNKNOWN_PERSON
                    if selection.action == "mark_unknown_person"
                    else FACE_REVIEW_STATUS_NOT_FACE
                )
                result = mark_faces_with_review_status(
                    face_ids, status, record_history=record_history, validate=validate
                )
        return result[1] if record_history else None

    @router.post(_REVIEW_PATH)
    def api_apply_partial_review(job_id: str, selection: _ReviewSelection):
        expected = {face.id: face.revision for face in selection.faces}
        if len(expected) != len(selection.faces):
            raise HTTPException(422, "Wähle jedes Gesicht nur einmal aus.")
        name = (selection.person_name or "").strip()
        if selection.action == "assign_person" and not name:
            raise HTTPException(422, "Gib einen Namen ein.")
        generation = library.get_generation()
        _require_library(selection.library_id, get_library_epoch())
        try:
            with handle_sqlite_write_contention():
                originals = verify_partial_import_originals(job_id, expected)
                library.get_generation(generation)
                history_action = apply_review(job_id, selection, name, expected, originals)
        except (StaleImportReview, StaleFaceAssignmentError) as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        reason = f"import_review:{selection.action}"
        reset_import_resources()
        mark_cluster_assignments_dirty(reason)
        notify_clusters_changed(reason)
        return {"status": "ok", "updated_count": len(expected), "history_action": history_action}

    return router
