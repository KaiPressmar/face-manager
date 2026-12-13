"""HTTP endpoints for renaming photo files after the people they show."""

import os
import re
from typing import List

from fastapi import APIRouter, Body, HTTPException, Query, Request

from . import library
from ..services.desktop import normalize_import_folder_path, to_display_path
from ..services.filename_rename import (
    count_filename_rename_candidates,
    list_filename_rename_candidates,
    list_interrupted_image_renames,
    preview_image_location_renames,
    recover_interrupted_image_renames,
    rename_image_locations_to_match_people,
)
from ..services.person_suggestions import get_person_suggestion_epoch
from ..services.image_listing import list_available_image_persons


def _image_rename_selection(data):
    def filter_values(key):
        values = data.get(key, [])
        if not isinstance(values, list):
            raise HTTPException(status_code=422, detail="Die Dateiauswahl ist ungültig.")
        return (value for value in values if isinstance(value, str) and value.strip())

    return {
        "folders": [normalize_import_folder_path(path) for path in filter_values("folders")],
        "persons": [person.strip() for person in filter_values("persons")],
        "selected_paths": [normalize_import_folder_path(path) for path in filter_values("selected_paths")],
        "excluded_paths": [normalize_import_folder_path(path) for path in filter_values("excluded_paths")],
        "rename_all": bool(data.get("rename_all")),
        "sort_by": data.get("sort_by", "date"),
        "sort_direction": data.get("sort_direction", "desc"),
    }


def create_image_renames_router(get_display_platform, notify_clusters_changed, safe_cluster_mutation):
    router = APIRouter(prefix="/api/image-renames")

    def _display_rename_recovery(request: Request, result: dict) -> dict:
        if get_display_platform(request) == "windows":
            for group in ("pending", "quarantined"):
                if group in result:
                    result[group] = [
                        {key: to_display_path(value) for key, value in item.items()}
                        for item in result[group]
                    ]
        return result

    @router.get("")
    def api_get_image_rename_candidates(
        request: Request,
        folders: List[str] = Query(default=[]),
        persons: List[str] = Query(default=[]),
        sort_by: str = Query(default="date"),
        sort_direction: str = Query(default="desc"),
        limit: int = Query(default=100, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        include_total: bool = Query(default=True),
    ):
        """List image paths whose filenames should be updated with person names."""
        display_platform = get_display_platform(request)
        normalized_folders = [normalize_import_folder_path(folder) for folder in folders]
        candidates, total = list_filename_rename_candidates(
            folders=normalized_folders,
            persons=persons,
            sort_by=sort_by,
            sort_direction=sort_direction,
            limit=limit,
            offset=offset,
            allow_prefix=not include_total,
        )
        if include_total:
            total = count_filename_rename_candidates(
                folders=normalized_folders,
                persons=persons,
                sort_by=sort_by,
                sort_direction=sort_direction,
            )
        else:
            total = None

        items = []
        for candidate in candidates:
            display_directory = (
                to_display_path(candidate["directory"])
                if display_platform == "windows"
                else candidate["directory"]
            )
            display_path = (
                to_display_path(candidate["path"])
                if display_platform == "windows"
                else candidate["path"]
            )
            items.append(
                {
                    **candidate,
                    "directory": display_directory,
                    "path": display_path,
                    "proposed_path": os.path.join(
                        display_directory, candidate["proposed_filename"]
                    ),
                }
            )

        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": len(items) == limit if total is None else offset + len(items) < total,
            "available_persons": list_available_image_persons(normalized_folders),
        }

    @router.get("/count")
    def api_count_image_rename_candidates(
        folders: List[str] = Query(default=[]),
        persons: List[str] = Query(default=[]),
        sort_by: str = Query(default="date"),
        sort_direction: str = Query(default="desc"),
    ):
        """Count image paths whose filenames should be updated with person names."""
        normalized_folders = [normalize_import_folder_path(folder) for folder in folders]
        total = count_filename_rename_candidates(
            folders=normalized_folders,
            persons=persons,
            sort_by=sort_by,
            sort_direction=sort_direction,
        )
        return {"total": total}

    @router.post("/preview")
    def api_preview_image_rename_candidates(request: Request, data: dict = Body(...)):
        generation = library.get_generation()
        library_id = get_person_suggestion_epoch()
        preview = preview_image_location_renames(**_image_rename_selection(data))
        library.get_generation(generation)
        if get_display_platform(request) == "windows":
            for item in preview["items"]:
                item["path"] = to_display_path(item["path"])
                if item["target_path"]:
                    item["target_path"] = to_display_path(item["target_path"])
        return {**preview, "library_id": library_id}

    @router.get("/recovery")
    def api_list_interrupted_image_renames(request: Request):
        generation = library.get_generation()
        report = list_interrupted_image_renames()
        library.get_generation(generation)
        return _display_rename_recovery(request, report)

    @router.post("/recovery")
    @safe_cluster_mutation
    def api_recover_interrupted_image_renames(request: Request):
        library.get_generation()
        try:
            report = recover_interrupted_image_renames()
        except OSError as exc:
            raise HTTPException(status_code=409, detail="Umbenennungen werden bereits geprüft. Versuche es erneut.") from exc
        if report["resolved_count"]:
            notify_clusters_changed("image_rename_recovery")
        return _display_rename_recovery(request, report)

    @router.post("/apply")
    @safe_cluster_mutation
    def api_apply_image_rename_candidates(data: dict = Body(...)):
        """Rename selected image paths and update the database."""
        library.get_generation()
        if "expected_library_id" in data and data["expected_library_id"] != get_person_suggestion_epoch():
            raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Prüfe die Dateinamenvorschläge erneut.")
        selection = _image_rename_selection(data)
        targets = data.get("confirmed_targets")
        if targets is not None:
            if not isinstance(targets, dict) or not all(
                isinstance(path, str) and path.strip() and isinstance(confirmation, dict)
                and isinstance(confirmation.get("target_path"), str) and confirmation["target_path"].strip()
                and isinstance(confirmation.get("source_token"), str)
                and re.fullmatch(r"[a-f0-9]{64}", confirmation["source_token"])
                for path, confirmation in targets.items()
            ):
                raise HTTPException(status_code=422, detail="Die bestätigten Dateinamen sind ungültig.")
            selection["confirmed_targets"] = {
                normalize_import_folder_path(path): normalize_import_folder_path(confirmation["target_path"])
                for path, confirmation in targets.items()
            }
            selection["confirmed_source_tokens"] = {
                normalize_import_folder_path(path): confirmation["source_token"]
                for path, confirmation in targets.items()
            }
        result = rename_image_locations_to_match_people(**selection)
        notify_clusters_changed("image_rename")
        return result

    return router
