"""HTTP endpoints for the person list, profiles, renaming, merging and deletion."""

from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from fastapi import Path as ApiPath

from . import library
from ..services.geo_query import GeoPhotoSelection
from ..services.image_listing import list_images_page
from ..services.person_directory import (
    MAX_PERSON_DIRECTORY_PAGE_SIZE,
    PERSON_NAME_PART_FIELDS,
    PersonChangedError,
    StalePersonRenameTargetError,
    delete_person,
    get_person_directory_entry,
    get_person_faces,
    list_person_directory,
    list_persons,
    person_list_revision,
    person_review_counts,
    preview_person_names,
    rename_person,
    update_person_names,
)
from ..services.person_names import clean_person_name_part
from ..services.library_epoch import get_library_epoch
from ..services.storage import normalize_face_review_group

_PERSON_NAME_CONFLICT_MESSAGE = (
    "Eine andere Person hat bereits diesen vollständigen Namen. "
    "Führe die Personen zusammen oder ergänze den vollständigen Namen."
)
MAX_PERSON_NAME_LENGTH = 255
PERSONS_REVISION_HEADER = "X-Persons-Revision"


def _person_name_parts_from_body(data: dict) -> dict:
    """Validate and clean optional first, last and nickname fields."""
    parts = {}
    for field in PERSON_NAME_PART_FIELDS:
        if field not in data:
            continue
        value = data[field]
        if value is not None and not isinstance(value, str):
            raise HTTPException(status_code=400, detail="Gib die Namen als Text ein.")
        cleaned = clean_person_name_part(value)
        if cleaned is not None and len(cleaned) > MAX_PERSON_NAME_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"Ein Name darf höchstens {MAX_PERSON_NAME_LENGTH} Zeichen lang sein.",
            )
        parts[field] = cleaned
    return parts


def _rename_person_options(data: dict) -> dict:
    options = {}
    if "expected_target_person_id" in data:
        target_id = data["expected_target_person_id"]
        if target_id is not None and (type(target_id) is not int or not 0 < target_id <= 2**63 - 1):
            raise HTTPException(status_code=400, detail="Wähle eine gültige Zielperson aus.")
        options["expected_target_person_id"] = target_id
    if "expected_source_name" in data:
        if not isinstance(data["expected_source_name"], str) or not data["expected_source_name"].strip():
            raise HTTPException(status_code=400, detail="Lade die Person erneut.")
        options["expected_source_name"] = data["expected_source_name"]
    return options


def _person_change_response(person_id: int, history_action: dict | None) -> dict:
    response = {"status": "ok", "person_id": person_id}
    if history_action is not None:
        response["history_action"] = history_action
    return response


def _require_person_management_library(expected_library_id: str) -> None:
    if expected_library_id != get_library_epoch():
        raise HTTPException(
            status_code=409,
            detail="Die Bibliothek hat sich geändert. Öffne das Personenprofil erneut.",
        )


def create_persons_router(
    *,
    safe_cluster_mutation,
    handle_sqlite_write_contention,
    shared_library_preview,
    reset_import_resources,
    notify_clusters_changed,
    mark_cluster_assignments_dirty,
    person_suggestion_worker,
    get_display_platform,
    group_image_rows,
):
    router = APIRouter()

    @router.get("/api/persons")
    def api_persons(response: Response):
        """List known people.

        Returns:
            Person identifier and name dictionaries; ``X-Persons-Revision`` tells
            when the list changed.
        """
        response.headers[PERSONS_REVISION_HEADER] = person_list_revision()
        return list_persons()

    @router.get("/api/person-directory")
    def api_person_directory(
        search: Annotated[str, Query(max_length=200)] = "",
        limit: Annotated[int, Query(ge=1, le=MAX_PERSON_DIRECTORY_PAGE_SIZE)] = 24,
        offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
        needs_review: bool = False,
        sort: Annotated[str, Query(pattern="^(name|faces)$")] = "name",
    ):
        generation = library.get_generation()
        # The page is shared through the cache, so the counts are added to a copy.
        result = {
            **list_person_directory(search, limit, offset, needs_review=needs_review, sort=sort),
            "review_counts": person_review_counts(),
        }
        library.get_generation(generation)
        return result

    @router.get("/api/person-directory/{person_id}")
    def api_person_profile(person_id: Annotated[int, ApiPath(ge=1, le=2**63 - 1)]):
        generation = library.get_generation()
        library_id = get_library_epoch()
        profile = get_person_directory_entry(person_id)
        library.get_generation(generation)
        if profile is None:
            raise HTTPException(status_code=404, detail="Diese Person wurde nicht gefunden.")
        return {**profile, "assignment_library_id": library_id}

    @router.get("/api/person-directory/{person_id}/photos")
    def api_person_photos(
        request: Request,
        person_id: Annotated[int, ApiPath(ge=1, le=2**63 - 1)],
        limit: Annotated[int, Query(ge=1, le=MAX_PERSON_DIRECTORY_PAGE_SIZE)] = 24,
        offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
        favorites_only: bool = False,
    ):
        generation = library.get_generation()
        if get_person_directory_entry(person_id) is None:
            library.get_generation(generation)
            raise HTTPException(status_code=404, detail="Diese Person wurde nicht gefunden.")
        rows, total = list_images_page(
            limit=limit,
            offset=offset,
            person_id=person_id,
            **({"selection": GeoPhotoSelection(favorites_only=True)} if favorites_only else {}),
        )
        items = group_image_rows(rows, get_display_platform(request))
        library.get_generation(generation)
        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(items) < total,
            "available_persons": [],
        }

    @router.get("/api/persons/{person_id}/faces")
    def api_person_faces(person_id: int):
        """List faces assigned to a person.

        Args:
            person_id: Person identifier.

        Returns:
            Face dictionaries assigned through clusters.
        """
        return get_person_faces(person_id)

    @router.patch("/api/persons/{person_id}")
    @safe_cluster_mutation(interactive=True)
    def api_rename_person(person_id: int, data: dict = Body(...)):
        """Rename one person or edit their first name, last name and nickname."""
        if "expected_library_id" in data:
            _require_person_management_library(data["expected_library_id"])
        if data.keys() & {*PERSON_NAME_PART_FIELDS, "name_needs_review", "expected_name"}:
            return _update_person_names(person_id, data)
        name = data.get("name") or data.get("person_name") or data.get("personName")
        if not name or not str(name).strip():
            raise HTTPException(status_code=400, detail="Gib einen Namen ein.")
        options = _rename_person_options(data)
        try:
            with (
                handle_sqlite_write_contention(),
                shared_library_preview.local_face_history_allowed() as record_history,
            ):
                result = rename_person(person_id, str(name), record_history=record_history, **options)
            next_person_id, history_action = result if record_history else (result, None)
        except StalePersonRenameTargetError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        reset_import_resources()
        person_suggestion_worker.wake()
        notify_clusters_changed("rename_person")
        return _person_change_response(next_person_id, history_action)

    def _update_person_names(person_id: int, data: dict):
        parts = _person_name_parts_from_body(data)
        if "name_needs_review" in data and data["name_needs_review"] is not False:
            raise HTTPException(status_code=400, detail="Die Prüfmarkierung kann nur entfernt werden.")
        expected_name = data.get("expected_name")
        if (parts or "expected_name" in data) and not isinstance(expected_name, str):
            raise HTTPException(status_code=400, detail="Lade die Person erneut.")
        name = data.get("name")
        if name is not None:
            if not isinstance(name, str) or not name.strip():
                raise HTTPException(status_code=400, detail="Gib einen vollständigen Namen ein.")
            if len(name.strip()) > MAX_PERSON_NAME_LENGTH:
                raise HTTPException(
                    status_code=400,
                    detail=f"Der vollständige Name darf höchstens {MAX_PERSON_NAME_LENGTH} Zeichen lang sein.",
                )
        options = _rename_person_options(data)
        # New clients rename in place; a merge needs an explicit target.
        options.setdefault("expected_target_person_id", None)
        try:
            with (
                handle_sqlite_write_contention(),
                shared_library_preview.local_face_history_allowed() as record_history,
            ):
                next_person_id, renamed, *recorded = update_person_names(
                    person_id,
                    expected_name=expected_name,
                    name_parts=parts,
                    name=name,
                    record_history=record_history,
                    **options,
                )
        except PersonChangedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except StalePersonRenameTargetError as exc:
            if exc.conflict is not None and options["expected_target_person_id"] is None:
                raise HTTPException(
                    status_code=409,
                    detail={"message": _PERSON_NAME_CONFLICT_MESSAGE, "conflict": exc.conflict},
                ) from exc
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if renamed:
            reset_import_resources()
            person_suggestion_worker.wake()
            notify_clusters_changed("rename_person")
        else:
            notify_clusters_changed("person_names")
        return _person_change_response(next_person_id, recorded[0] if recorded else None)

    @router.post("/api/persons/name-preview")
    def api_preview_person_name(data: dict = Body(...)):
        """Preview the label of an edited or new person and who else changes. Read-only."""
        person_id = data.get("person_id")
        if person_id is not None and (type(person_id) is not int or not 0 < person_id <= 2**63 - 1):
            raise HTTPException(status_code=400, detail="Wähle eine gültige Person aus.")
        parts = _person_name_parts_from_body(data)
        name = data.get("name")
        if name is not None and not isinstance(name, str):
            raise HTTPException(status_code=400, detail="Gib einen vollständigen Namen ein.")
        generation = library.get_generation()
        try:
            result = preview_person_names(person_id, parts, name)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="Diese Person wurde nicht gefunden.") from exc
        library.get_generation(generation)
        return result

    @router.delete("/api/persons/{person_id}")
    @safe_cluster_mutation(interactive=True)
    def api_delete_person(
        person_id: int,
        reassignment_group: str = Query(...),
        expected_library_id: Annotated[str | None, Query(max_length=128)] = None,
    ):
        """Delete one person and reclassify all assigned faces."""
        if expected_library_id is not None:
            _require_person_management_library(expected_library_id)
        try:
            normalize_face_review_group(reassignment_group)
            with handle_sqlite_write_contention():
                delete_person(person_id, reassignment_group)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        reset_import_resources()
        mark_cluster_assignments_dirty("delete_person")
        notify_clusters_changed("delete_person")
        return {"status": "ok"}

    return router
