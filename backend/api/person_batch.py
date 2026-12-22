"""HTTP endpoints for face-level batch suggestions per person and the outlier review."""

from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Query, Response
from fastapi import Path as ApiPath
from fastapi.responses import JSONResponse

from . import library
from ..services.person_face_scoring import (
    StalePersonBatchError,
    accept_person_batch,
    dismiss_person_batch,
    get_person_batch_suggestions,
    get_person_outlier_groups,
    get_person_outliers,
    list_person_batch_dismissals,
    restore_person_batch_dismissals,
)
from ..services.person_suggestions import PersonSuggestionPhotoConflict

BATCH_PENDING_HEADER = "X-Person-Batch-Suggestions-Pending"
BATCH_REVIEWABLE_HEADER = "X-Person-Batch-Suggestions-Reviewable"
ASSIGNMENT_LIBRARY_ID_HEADER = "X-Assignment-Library-Id"
_ID = Annotated[int, ApiPath(ge=1, le=2**63 - 1)]


def create_person_batch_router(
    *,
    safe_cluster_mutation,
    handle_sqlite_write_contention,
    shared_library_preview,
    notify_clusters_changed,
    mark_cluster_assignments_dirty,
    reset_import_resources,
    wake_person_suggestions=lambda: None,
):
    """``wake_person_suggestions`` starts a waiting suggestion worker at once."""
    router = APIRouter()

    @router.get("/api/person-batch-suggestions")
    def api_person_batch_suggestions(
        response: Response,
        person_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 10,
        offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
        group_limit: Annotated[int, Query(ge=1, le=200)] = 40,
        group_offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ):
        """List proposed unnamed faces per person, grouped by their current group."""
        generation = library.get_generation()
        result = get_person_batch_suggestions(
            person_id=person_id,
            limit=limit,
            offset=offset,
            group_limit=group_limit,
            group_offset=group_offset,
        )
        library.get_generation(generation)
        if not result["reviewable"]:
            wake_person_suggestions()  # Nothing published yet: someone waits for the first pass.
        response.headers[BATCH_PENDING_HEADER] = "1" if result["pending"] else "0"
        response.headers[BATCH_REVIEWABLE_HEADER] = "1" if result["reviewable"] else "0"
        response.headers[ASSIGNMENT_LIBRARY_ID_HEADER] = result["library_id"]
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.post("/api/person-batch-suggestions/accept")
    @safe_cluster_mutation(interactive=True, cancel_reclustering=False)
    def api_accept_person_batch_suggestions(data: dict = Body(...)):
        """Assign the reviewed selection of one person's batch in a single action."""
        person_id = data.get("person_id")
        token = data.get("token")
        if not isinstance(token, str) or not token:
            raise HTTPException(status_code=409, detail="Lade die Vorschläge neu und wähle die Gesichter erneut aus.")
        continue_history = data.get("continue_history")
        if continue_history is not None and (
            not isinstance(continue_history, str) or not 0 < len(continue_history) <= 64
        ):
            raise HTTPException(status_code=400, detail="Der vorige Teilschritt ist ungültig.")
        try:
            history_action = None
            with (
                handle_sqlite_write_contention(),
                shared_library_preview.local_face_history_allowed() as history_available,
            ):
                accepted, cluster_ids, history_action = accept_person_batch(
                    person_id,
                    token,
                    data.get("face_ids"),
                    record_history=data.get("record_history") is True and history_available,
                    continue_history=continue_history,
                )
        except PersonSuggestionPhotoConflict as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "code": "person_suggestion_photo_conflict",
                    "detail": str(exc),
                    "conflicts": exc.conflicts,
                },
            )
        except StalePersonBatchError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        reset_import_resources()
        mark_cluster_assignments_dirty("accept_person_batch_suggestions")
        notify_clusters_changed("accept_person_batch_suggestions")
        return {
            "status": "ok",
            "accepted_count": accepted,
            "cluster_ids": cluster_ids,
            "history_action": history_action,
            "history_continued": bool(history_action and history_action.get("continued")),
        }

    @router.post("/api/person-batch-suggestions/dismiss")
    @safe_cluster_mutation(interactive=True, cancel_reclustering=False)
    def api_dismiss_person_batch_suggestions(data: dict = Body(...)):
        """Stop proposing these faces for the person, also after regrouping."""
        try:
            with handle_sqlite_write_contention():
                dismissed = dismiss_person_batch(data.get("person_id"), data.get("face_ids"))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        notify_clusters_changed("dismiss_person_batch_suggestions")
        return {"status": "ok", "dismissed_count": dismissed}

    @router.get("/api/person-batch-suggestions/dismissals")
    def api_person_batch_dismissals(
        response: Response,
        person_id: Annotated[int, Query(gt=0, le=2**63 - 1)],
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ):
        """List the faces declined for the person with „Nicht diese Person“."""
        try:
            result = list_person_batch_dismissals(person_id, limit=limit, offset=offset)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.delete("/api/person-batch-suggestions/dismiss")
    @safe_cluster_mutation(interactive=True, cancel_reclustering=False)
    def api_restore_person_batch_dismissals(data: dict = Body(...)):
        """Undo „Nicht diese Person“ for the given faces; they are proposed again after the next pass."""
        try:
            with handle_sqlite_write_contention():
                restored = restore_person_batch_dismissals(data.get("person_id"), data.get("face_ids"))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        notify_clusters_changed("restore_person_batch_dismissals")
        if restored:
            wake_person_suggestions()  # The faces are proposed again once the next pass has run.
        return {"status": "ok", "restored_count": restored}

    @router.get("/api/persons/{person_id}/outliers")
    def api_person_outliers(
        response: Response,
        person_id: _ID,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ):
        """Rank a person's faces from least to most typical; changes use the existing actions."""
        generation = library.get_generation()
        try:
            result = get_person_outliers(person_id, limit=limit, offset=offset)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        library.get_generation(generation)
        response.headers[ASSIGNMENT_LIBRARY_ID_HEADER] = result["library_id"]
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.get("/api/persons/{person_id}/outlier-groups")
    def api_person_outlier_groups(response: Response, person_id: _ID):
        """List coherent groups of the person that look like someone else; read-only."""
        generation = library.get_generation()
        try:
            result = get_person_outlier_groups(person_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        library.get_generation(generation)
        response.headers[ASSIGNMENT_LIBRARY_ID_HEADER] = result["library_id"]
        response.headers["Cache-Control"] = "no-store"
        return result

    return router
