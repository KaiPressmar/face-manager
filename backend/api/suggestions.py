"""HTTP endpoints for reviewing person and review-queue suggestions."""

from typing import Annotated, Literal

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from fastapi import Path as ApiPath
from fastapi.responses import JSONResponse

from . import library
from ..services.http_compress import compressed_json_response
from ..services.library_epoch import get_library_epoch
from ..services.person_suggestions import (
    PERSON_SUGGESTION_PAGE_LIMIT,
    PersonSuggestionPhotoConflict,
    StalePersonSuggestionError,
    accept_person_suggestion_assignments,
    decode_person_suggestion_cursor,
    dismiss_person_suggestion,
    get_person_suggestion_page,
    read_person_suggestion_work_state,
)
from ..services.review_suggestions import (
    accept_review_suggestions,
    dismiss_review_suggestion,
    list_review_suggestions,
)

PERSON_SUGGESTIONS_PENDING_HEADER = "X-Person-Suggestions-Pending"
PERSON_SUGGESTIONS_REVIEWABLE_HEADER = "X-Person-Suggestions-Reviewable"
ASSIGNMENT_LIBRARY_ID_HEADER = "X-Assignment-Library-Id"
# Every listed suggestion, independent of paging.
PERSON_SUGGESTIONS_TOTAL_HEADER = "X-Person-Suggestions-Total"
# The published generation the list belongs to: when it changes between pages, start over.
PERSON_SUGGESTIONS_GENERATION_HEADER = "X-Person-Suggestions-Generation"
# Present while more pages follow; pass it back as ``cursor``.
PERSON_SUGGESTIONS_NEXT_CURSOR_HEADER = "X-Person-Suggestions-Next-Cursor"
# Page size of an unscoped request; callers page on with the next-cursor header.
DEFAULT_PERSON_SUGGESTION_LIMIT = 50
_ID = Annotated[int, ApiPath(ge=1, le=2**63 - 1)]


def _person_suggestion_headers(page) -> dict[str, str]:
    headers = {
        PERSON_SUGGESTIONS_PENDING_HEADER: "1" if page["pending"] else "0",
        PERSON_SUGGESTIONS_REVIEWABLE_HEADER: "1" if page["reviewable"] else "0",
        PERSON_SUGGESTIONS_TOTAL_HEADER: str(page["total"]),
        PERSON_SUGGESTIONS_GENERATION_HEADER: str(page["generation"]),
        ASSIGNMENT_LIBRARY_ID_HEADER: page["library_id"],
        "Cache-Control": "no-store",
    }
    if page["next_cursor"]:
        headers[PERSON_SUGGESTIONS_NEXT_CURSOR_HEADER] = page["next_cursor"]
    return headers


def create_suggestions_router(
    *,
    safe_cluster_mutation,
    handle_sqlite_write_contention,
    shared_library_preview,
    notify_clusters_changed,
    mark_cluster_assignments_dirty,
    reset_import_resources,
    suggestion_worker_active=lambda: False,
    suggestion_import_blocked=lambda: False,
    suggestion_import_job_id=lambda: None,
    face_suggestion_work=None,
):
    router = APIRouter()

    @router.get("/api/person-suggestions")
    def api_person_suggestions(
        request: Request,
        person_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
        limit: Annotated[int | None, Query(ge=1, le=PERSON_SUGGESTION_PAGE_LIMIT)] = None,
        cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
        fields: Literal["full", "summary"] | None = None,
    ):
        """List conservative, reviewable matches for existing people.

        Without parameters the first
        ``DEFAULT_PERSON_SUGGESTION_LIMIT`` summaries (no ``face_ids``); the total and
        next-cursor headers page through the rest. ``fields=full`` opts in to every
        ``face_ids``; a scoped request keeps ``full`` unless ``fields=summary`` is given.
        """
        if person_id is None and limit is None and cursor is None and fields is None:
            limit = DEFAULT_PERSON_SUGGESTION_LIMIT
            fields = "summary"
        try:
            after = decode_person_suggestion_cursor(cursor) if cursor is not None else None
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="Die Seitenangabe ist ungültig. Lade die Vorschläge neu."
            ) from exc
        generation = library.get_generation()
        # No library writer lock: the snapshot reads in its own transaction and
        # takes the epoch under the suggestion lock, and the generation check
        # rejects a library swap. Holding the writer lock here made quick accepts
        # and undos after a refresh report a busy library.
        page = get_person_suggestion_page(person_id=person_id, limit=limit, after=after, summary=fields == "summary")
        library.get_generation(generation)
        return compressed_json_response(request, page["items"], _person_suggestion_headers(page))

    @router.get("/api/person-suggestions/status")
    def api_person_suggestion_status(response: Response):
        """Report durable outstanding group work without triggering a refresh."""
        library_generation = library.get_generation()
        library_id = get_library_epoch()
        generation, pending = read_person_suggestion_work_state()
        state = "idle"
        if pending:
            state = "running" if suggestion_worker_active() else "waiting"
        result = {"library_id": library_id, "generation": generation, "state": state}
        if face_suggestion_work is not None:
            result["face_work"] = face_suggestion_work(library_id, generation)
        if (state == "waiting" or "waiting" in result.get("face_work", {}).values()) and suggestion_import_blocked():
            result["reason"] = "import"
            if (job_id := suggestion_import_job_id()) is not None:
                result["blocking_import_job_id"] = job_id
        library.get_generation(library_generation)
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.get("/api/person-suggestions/{cluster_id}")
    def api_person_suggestion(response: Response, cluster_id: _ID):
        """One listed suggestion with all its ``face_ids``, for example to accept a selection of them."""
        generation = library.get_generation()
        page = get_person_suggestion_page(cluster_id=cluster_id)
        library.get_generation(generation)
        headers = _person_suggestion_headers(page)
        if not page["items"]:
            raise HTTPException(
                status_code=404,
                detail="Dieser Vorschlag ist nicht mehr aktuell. Lade die Vorschläge neu.",
                headers=headers,
            )
        response.headers.update(headers)
        return page["items"][0]

    @router.post("/api/person-suggestions/accept")
    @safe_cluster_mutation(interactive=True, cancel_reclustering=False)
    def api_accept_person_suggestions(data: dict = Body(...)):
        """Confirm one or several proposals in a single user action."""
        assignments = data.get("assignments")
        if not isinstance(assignments, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("proposal_token"), str) for item in assignments
        ):
            raise HTTPException(
                status_code=409,
                detail="Lade die Vorschläge neu und wähle die Gesichter erneut aus.",
            )
        try:
            history_action = None
            with (
                handle_sqlite_write_contention(),
                shared_library_preview.local_face_history_allowed() as history_available,
            ):
                if data.get("record_history") is True and history_available:
                    updated, history_action = accept_person_suggestion_assignments(assignments, record_history=True)
                else:
                    updated = accept_person_suggestion_assignments(assignments)
        except PersonSuggestionPhotoConflict as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "code": "person_suggestion_photo_conflict",
                    "detail": str(exc),
                    "conflicts": exc.conflicts,
                },
            )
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
            library_id = get_library_epoch()
            return [dict(item, library_id=library_id) for item in list_review_suggestions()]

    @router.post("/api/review-suggestions/accept")
    @safe_cluster_mutation(interactive=True, cancel_reclustering=False)
    def api_accept_review_suggestions(data: dict = Body(...)):
        cluster_ids = data.get("cluster_ids") or data.get("clusterIds") or []
        expected_statuses = data.get("expected_review_statuses")
        expected_face_ids = data.get("expected_face_ids")
        if (
            data.get("library_id") != get_library_epoch()
            or not isinstance(expected_statuses, dict)
            or not isinstance(expected_face_ids, dict)
        ):
            raise HTTPException(status_code=409, detail="Lade die Vorschläge neu und prüfe die Gesichter erneut.")
        try:
            history_action = None
            with (
                handle_sqlite_write_contention(),
                shared_library_preview.local_face_history_allowed() as history_available,
            ):
                if data.get("record_history") is True and history_available:
                    updated, history_action = accept_review_suggestions(
                        cluster_ids,
                        expected_statuses,
                        expected_face_ids,
                        record_history=True,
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
        if payload.get("library_id") != get_library_epoch() or category not in ("unknown_person", "not_face"):
            raise HTTPException(status_code=409, detail="Lade die Aussortiervorschläge neu und versuche es erneut.")
        try:
            dismiss_review_suggestion(cluster_id, category)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        notify_clusters_changed("dismiss_review_suggestion")
        return {"status": "ok"}

    return router
