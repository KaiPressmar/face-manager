"""Read endpoints of the assignment review."""

from contextlib import closing
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path as ApiPath, Query, Response

from . import library
from ..db.schema import get_conn
from ..services.archive_repair import preview_archive_repair
from ..services.assignment_review import (
    get_assignment_review_face,
    list_assignment_review,
    list_assignment_review_references,
    list_profile_comparisons,
    list_weak_pair_review,
)
from ..services.assignment_review_worker import (
    assignment_review_activity,
    assignment_review_page_generation,
    assignment_review_status,
    cached_assignment_review,
)
from ..services.person_directory import get_person_directory_entry
from ..services.library_epoch import get_library_epoch

ASSIGNMENT_REVIEW_PAGE = 24
# Without a finished background scan, a request checks only this many faces,
# so the first page stays quick in large libraries.
FOREGROUND_SCAN = 128
_STALE_PAGE = "Die Prüfung hat sich geändert. Lade die Hinweise ab Seite eins."
_NO_ARCHIVE = {
    "candidates": [],
    "conflicts": [],
    "review_count": 0,
    "has_more": False,
    "checked_backups": 0,
    "skipped_conflicts": 0,
    "dismissed_count": 0,
    "latest_batch": None,
}


def archive_assignment_review_item(candidate: dict) -> dict:
    person_id = candidate["person_id"]
    person_name = candidate["person_name"]
    token = candidate.get("token")
    item = {
        "id": token or candidate["id"],
        "kind": "archive",
        "person_id": person_id,
        "person_name": person_name,
        "reference_face_ids": [],
        "faces": [
            {
                "face_id": candidate["face_id"],
                "image_id": candidate["image_id"],
                "person_id": person_id,
                "person_name": person_name,
                "cluster_id": candidate["cluster_id"],
                "review_status": "active",
                "assignment_origin": candidate.get("assignment_origin", "unknown"),
                "filename": candidate["photo_filename"],
                "is_trusted": candidate.get("is_trusted", False),
            }
        ],
    }
    if token:
        item.update(
            archive_token=token,
            restore_status=candidate["restore_status"],
            source_name=candidate["source_name"],
            source_date=candidate["source_date"],
        )
    else:
        item["reason_code"] = candidate["reason"]
    return item


def assignment_review_page(
    person_id,
    face_id,
    offset,
    scan_after,
    include_weak_pairs,
    include_profile_comparisons,
    page_source,
    page_generation,
    limit,
    person_sort,
):
    """Read one page from the finished background scan, or else from a bounded live window.

    Cache pages carry the result set ID as ``page_generation``. It stays valid
    while newer scans run, so paging does not restart on background changes.
    Window pages carry the live review generation and conflict once it moves.
    """
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        generation = assignment_review_page_generation(conn)
        pinned_set = page_generation if page_source == "cache" else None
        if page_source == "window" and page_generation is not None and page_generation != generation:
            raise HTTPException(status_code=409, detail=_STALE_PAGE)
        can_use_cache = scan_after is None and face_id is None and not include_weak_pairs
        hints, status = None, None
        if page_source != "window" and can_use_cache:
            hints, status = cached_assignment_review(
                person_id=person_id,
                offset=offset,
                limit=limit,
                profile_comparisons=include_profile_comparisons,
                connection=conn,
                person_sort=person_sort,
                set_id=pinned_set,
            )
        if page_source == "cache" and hints is None:
            raise HTTPException(status_code=409, detail=_STALE_PAGE)
        source = "cache" if hints is not None else "window"
        if hints is None:
            parameters = dict(offset=offset, limit=limit, scan_after=scan_after, connection=conn)
            if include_weak_pairs:
                hints = list_weak_pair_review(**parameters)
            elif include_profile_comparisons:
                hints = list_profile_comparisons(
                    person_id=person_id, face_id=face_id, person_sort=person_sort, **parameters
                )
            else:
                hints = list_assignment_review(
                    person_id=person_id,
                    face_id=face_id,
                    person_sort=person_sort,
                    scan_size=FOREGROUND_SCAN,
                    **parameters,
                )
                if status is None:
                    status = assignment_review_status(connection=conn)
        else:
            generation = hints.pop("set_id")
        if include_weak_pairs or include_profile_comparisons:
            status = None
        return {**hints, "page_source": source, "page_generation": generation}, status


def create_assignment_review_router(shared_library_preview, shared_face_history_block):
    router = APIRouter(prefix="/api/assignment-review")

    @router.get("/status")
    def api_assignment_review_status():
        generation = library.get_generation()
        status = assignment_review_status()
        library.get_generation(generation)
        return status

    @router.get("/activity")
    def api_assignment_review_activity(response: Response):
        generation = library.get_generation()
        activity = assignment_review_activity()
        library.get_generation(generation)
        if activity["library_id"] != get_library_epoch():
            raise HTTPException(409, "Die Bibliothek wird gewechselt. Bitte versuche es erneut.")
        response.headers["Cache-Control"] = "no-store"
        return activity

    @router.get("")
    def api_assignment_review(
        person_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
        face_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
        offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
        archive_offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
        scan_after: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
        include_weak_pairs: bool = False,
        include_profile_comparisons: bool = False,
        page_source: Literal["window", "cache"] | None = None,
        page_generation: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
        include_archive: bool = True,
        limit: Annotated[int | None, Query(ge=1, le=ASSIGNMENT_REVIEW_PAGE)] = None,
        person_sort: Literal["asc", "desc"] | None = None,
    ):
        generation = library.get_generation()
        library_id = get_library_epoch()
        if include_weak_pairs and (person_id is not None or face_id is not None):
            raise HTTPException(
                status_code=422, detail="Zweiergruppen können in der allgemeinen Prüfung geöffnet werden."
            )
        if include_weak_pairs and include_profile_comparisons:
            raise HTTPException(status_code=422, detail="Wähle nur eine Vergleichsansicht aus.")
        face = get_assignment_review_face(face_id) if face_id is not None else None
        if face is not None and person_id is not None and face["person_id"] != person_id:
            library.get_generation(generation)
            raise HTTPException(status_code=404, detail="Das Gesicht hat keine aktuelle Personenzuordnung.")
        if face is not None:
            person_id = face["person_id"]
        person = get_person_directory_entry(person_id) if person_id is not None else None
        if person_id is not None and person is None:
            library.get_generation(generation)
            raise HTTPException(status_code=404, detail="Diese Person wurde nicht gefunden.")
        hints, review_status = assignment_review_page(
            person_id,
            face_id,
            offset,
            scan_after,
            include_weak_pairs,
            include_profile_comparisons,
            page_source,
            page_generation,
            ASSIGNMENT_REVIEW_PAGE if limit is None else limit,
            person_sort,
        )
        backups = (
            _NO_ARCHIVE
            if not include_archive or include_weak_pairs or include_profile_comparisons
            else preview_archive_repair(
                person_id=person_id,
                face_id=face_id,
                offset=archive_offset,
                limit=ASSIGNMENT_REVIEW_PAGE,
                include_conflicts=True,
                person_sort=person_sort,
            )
        )
        archive_items = backups.get("ordered_items", backups["candidates"] + backups["conflicts"])
        with shared_library_preview.local_face_history_allowed() as history_available:
            result = {
                **hints,
                "library_id": library_id,
                "face": face,
                "person": {"id": person["id"], "name": person["name"]} if person else None,
                "history_available": history_available,
                "history_blocked_reason": None if history_available else shared_face_history_block,
                "archive": {
                    "items": [archive_assignment_review_item(item) for item in archive_items],
                    "total": backups["review_count"],
                    "has_more": backups["has_more"],
                    "checked_backups": backups["checked_backups"],
                    "skipped_conflicts": backups["skipped_conflicts"],
                    "dismissed_count": backups["dismissed_count"],
                    "latest_batch": backups["latest_batch"],
                    "diagnostics": {
                        "available_backups": backups.get("available_backups", 0),
                        "skipped_backups": backups.get("skipped_backups", 0),
                        "scan_limited": backups.get("scan_limited", False),
                        "backup_sources": backups.get("backup_sources", []),
                    },
                },
            }
            if review_status is not None:
                result["background_status"] = review_status
        library.get_generation(generation)
        return result

    @router.get("/references/{person_id}")
    def api_assignment_review_references(
        person_id: Annotated[int, ApiPath(gt=0, le=2**63 - 1)],
        offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
    ):
        generation = library.get_generation()
        result = list_assignment_review_references(person_id=person_id, offset=offset, limit=ASSIGNMENT_REVIEW_PAGE)
        library.get_generation(generation)
        return result

    return router
