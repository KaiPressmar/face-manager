"""HTTP endpoints for reviewing person and review-queue suggestions."""

from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Query, Response
from fastapi.responses import JSONResponse

from . import library
from ..services.person_suggestions import (
    PersonSuggestionPhotoConflict,
    StalePersonSuggestionError,
    accept_person_suggestion_assignments,
    dismiss_person_suggestion,
    get_person_suggestion_epoch,
    get_person_suggestion_snapshot,
)
from ..services.review_suggestions import (
    accept_review_suggestions,
    dismiss_review_suggestion,
    list_review_suggestions,
)

PERSON_SUGGESTIONS_PENDING_HEADER = "X-Person-Suggestions-Pending"
PERSON_SUGGESTIONS_REVIEWABLE_HEADER = "X-Person-Suggestions-Reviewable"
ASSIGNMENT_LIBRARY_ID_HEADER = "X-Assignment-Library-Id"


def create_suggestions_router(
    *,
    safe_cluster_mutation,
    handle_sqlite_write_contention,
    shared_library_preview,
    notify_clusters_changed,
    mark_cluster_assignments_dirty,
    reset_import_resources,
):
    router = APIRouter()

    @router.get("/api/person-suggestions")
    def api_person_suggestions(
        response: Response,
        person_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
        limit: Annotated[int | None, Query(ge=1, le=50)] = None,
    ):
        """List conservative, reviewable matches for existing people."""
        generation = library.get_generation()
        # No library writer lock: the snapshot reads in its own transaction and
        # takes the epoch under the suggestion lock, and the generation check
        # rejects a library swap. Holding the writer lock here made quick accepts
        # and undos after a refresh report a busy library.
        suggestions, pending, library_id, reviewable = get_person_suggestion_snapshot(person_id=person_id, limit=limit)
        library.get_generation(generation)
        response.headers[PERSON_SUGGESTIONS_PENDING_HEADER] = "1" if pending else "0"
        response.headers[PERSON_SUGGESTIONS_REVIEWABLE_HEADER] = "1" if reviewable else "0"
        response.headers[ASSIGNMENT_LIBRARY_ID_HEADER] = library_id
        response.headers["Cache-Control"] = "no-store"
        return suggestions

    @router.post("/api/person-suggestions/accept")
    @safe_cluster_mutation(interactive=True, cancel_reclustering=False)
    def api_accept_person_suggestions(data: dict = Body(...)):
        """Confirm one or several proposals in a single user action."""
        assignments = data.get("assignments")
        if not isinstance(assignments, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("proposal_token"), str)
            for item in assignments
        ):
            raise HTTPException(
                status_code=409,
                detail="Lade die Vorschläge neu und wähle die Gesichter erneut aus.",
            )
        try:
            history_action = None
            with handle_sqlite_write_contention(), shared_library_preview.local_face_history_allowed() as history_available:
                if data.get("record_history") is True and history_available:
                    updated, history_action = accept_person_suggestion_assignments(assignments, record_history=True)
                else:
                    updated = accept_person_suggestion_assignments(assignments)
        except PersonSuggestionPhotoConflict as exc:
            return JSONResponse(status_code=409, content={
                "code": "person_suggestion_photo_conflict",
                "detail": str(exc),
                "conflicts": exc.conflicts,
            })
        except StalePersonSuggestionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        reset_import_resources()
        mark_cluster_assignments_dirty("accept_person_suggestions")
        notify_clusters_changed("accept_person_suggestions")
        return {"status": "ok", "accepted_count": updated, "history_action": history_action}

    @router.post("/api/person-suggestions/{cluster_id}/dismiss")
    @safe_cluster_mutation(interactive=True, cancel_reclustering=False)
    def api_dismiss_person_suggestion(cluster_id: int, data: dict | None = Body(default=None)):
        """Dismiss a proposal while leaving its cluster unassigned."""
        token = (data or {}).get("proposal_token")
        if not isinstance(token, str) or not token:
            raise HTTPException(status_code=409, detail="Lade die Vorschläge neu und versuche es erneut.")
        try:
            with handle_sqlite_write_contention():
                dismiss_person_suggestion(cluster_id, token)
        except StalePersonSuggestionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        notify_clusters_changed("dismiss_person_suggestion")
        return {"status": "ok"}

    @router.get("/api/review-suggestions")
    def api_review_suggestions():
        """List conservative proposals learned from explicit review decisions."""
        with library.write_lock:
            library_id = get_person_suggestion_epoch()
            return [dict(item, library_id=library_id) for item in list_review_suggestions()]

    @router.post("/api/review-suggestions/accept")
    @safe_cluster_mutation(interactive=True, cancel_reclustering=False)
    def api_accept_review_suggestions(data: dict = Body(...)):
        cluster_ids = data.get("cluster_ids") or data.get("clusterIds") or []
        expected_statuses = data.get("expected_review_statuses")
        expected_face_ids = data.get("expected_face_ids")
        if (
            data.get("library_id") != get_person_suggestion_epoch()
            or not isinstance(expected_statuses, dict)
            or not isinstance(expected_face_ids, dict)
        ):
            raise HTTPException(status_code=409, detail="Lade die Vorschläge neu und prüfe die Gesichter erneut.")
        try:
            history_action = None
            with handle_sqlite_write_contention(), shared_library_preview.local_face_history_allowed() as history_available:
                if data.get("record_history") is True and history_available:
                    updated, history_action = accept_review_suggestions(
                        cluster_ids, expected_statuses, expected_face_ids, record_history=True,
                    )
                else:
                    updated = accept_review_suggestions(cluster_ids, expected_statuses, expected_face_ids)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        reset_import_resources()
        mark_cluster_assignments_dirty("accept_review_suggestions")
        notify_clusters_changed("accept_review_suggestions")
        return {"status": "ok", "accepted_count": updated, "history_action": history_action}

    @router.post("/api/review-suggestions/{cluster_id}/dismiss")
    @safe_cluster_mutation
    def api_dismiss_review_suggestion(cluster_id: int, data: dict | None = Body(default=None)):
        payload = data or {}
        category = payload.get("review_status")
        if payload.get("library_id") != get_person_suggestion_epoch() or category not in ("unknown_person", "not_face"):
            raise HTTPException(status_code=409, detail="Lade die Aussortiervorschläge neu und versuche es erneut.")
        try:
            dismiss_review_suggestion(cluster_id, category)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        notify_clusters_changed("dismiss_review_suggestion")
        return {"status": "ok"}

    return router
