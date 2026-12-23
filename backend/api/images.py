"""HTTP endpoints that list and search the photo gallery."""

from datetime import date
from typing import Annotated, List, Literal

from fastapi import APIRouter, Body, Query, Request

from . import library
from .photo_selection import _GeoSelectionBody, optional_map_bounds, validated_photo_selection
from ..services.desktop import normalize_import_folder_path
from ..services.geo_query import GeoPhotoSelection
from ..services.image_listing import (
    list_available_image_persons,
    list_images_page,
    normalize_face_status_filters,
)
from ..services.image_timeline import list_timeline_buckets


def create_images_router(get_display_platform, group_image_rows):
    router = APIRouter()

    @router.get("/api/images")
    def get_images(
        request: Request,
        folders: List[str] = Query(default=[]),
        persons: List[str] = Query(default=[]),
        sort_by: str = Query(default="date"),
        sort_direction: str = Query(default="desc"),
        limit: int = Query(default=40, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        face_statuses: List[str] = Query(default=[]),
        all_photos: bool = False,
        west: Annotated[float | None, Query(ge=-180, le=180)] = None,
        east: Annotated[float | None, Query(ge=-180, le=180)] = None,
        south: Annotated[float | None, Query(ge=-90, le=90)] = None,
        north: Annotated[float | None, Query(ge=-90, le=90)] = None,
        from_date: date | None = None,
        to_date: date | None = None,
        album_id: str | None = None,
        favorites_only: bool = False,
        import_job_id: str | None = None,
        search: Annotated[str | None, Query(max_length=1024)] = None,
        media_type: Literal["photo", "video"] | None = None,
    ):
        """List images and oriented face boxes.

        Args:
            folders: Optional folder roots used to filter images.
            persons: Optional person names used to require matching faces.
            sort_by: Primary gallery sort key.
            sort_direction: Primary gallery sort direction.
            limit: Maximum number of images returned in one page.
            offset: Starting image offset for pagination.
            search: Optional literal substring of a stored filename or path.
            favorites_only: Restrict the page to photos marked as favorites.

        Returns:
            Paginated image dictionaries containing nested face data.
        """
        selection = _query_selection(west, east, south, north, from_date, to_date, album_id, favorites_only)
        return _get_images_page(
            request,
            folders,
            persons,
            sort_by,
            sort_direction,
            limit,
            offset,
            face_statuses,
            all_photos,
            selection,
            import_job_id,
            search,
            media_type,
        )

    @router.get("/api/images/timeline")
    def get_images_timeline(
        folders: List[str] = Query(default=[]),
        persons: List[str] = Query(default=[]),
        sort_by: str = Query(default="date"),
        sort_direction: str = Query(default="desc"),
        face_statuses: List[str] = Query(default=[]),
        all_photos: bool = False,
        west: Annotated[float | None, Query(ge=-180, le=180)] = None,
        east: Annotated[float | None, Query(ge=-180, le=180)] = None,
        south: Annotated[float | None, Query(ge=-90, le=90)] = None,
        north: Annotated[float | None, Query(ge=-90, le=90)] = None,
        from_date: date | None = None,
        to_date: date | None = None,
        album_id: str | None = None,
        favorites_only: bool = False,
        import_job_id: str | None = None,
        search: Annotated[str | None, Query(max_length=1024)] = None,
        media_type: Literal["photo", "video"] | None = None,
    ):
        """Count the photos of a list per month of their file date, in list order.

        Takes the same filters as ``GET /api/images``. Every bucket's ``offset`` is the
        ``offset`` of its first photo in that list; the months follow the date the list
        sorts by (the file date), not the EXIF capture date of the date-range filter.
        ``generation`` changes when the library or the buckets change.
        """
        generation = library.get_generation()
        selection = _query_selection(west, east, south, north, from_date, to_date, album_id, favorites_only)
        import_filter = {"import_job_id": import_job_id} if import_job_id is not None else {}
        timeline = list_timeline_buckets(
            folders=[normalize_import_folder_path(folder) for folder in folders],
            persons=persons,
            sort_by=sort_by,
            sort_direction=sort_direction,
            face_statuses=normalize_face_status_filters(face_statuses),
            all_photos=all_photos,
            **import_filter,
            **({"selection": selection} if selection is not None else {}),
            **({"search": search} if search is not None else {}),
            **({"media_type": media_type} if media_type is not None else {}),
        )
        library.get_generation(generation)
        return {
            **{key: value for key, value in timeline.items() if key != "marker"},
            "generation": f"{generation}:{timeline['marker']}",
        }

    @router.post("/api/images/search")
    def search_selected_images(
        request: Request,
        selection: Annotated[_GeoSelectionBody, Body(embed=True)],
        folders: List[str] = Query(default=[]),
        persons: List[str] = Query(default=[]),
        sort_by: str = Query(default="date"),
        sort_direction: str = Query(default="desc"),
        limit: Annotated[int, Query(ge=1, le=200)] = 40,
        offset: Annotated[int, Query(ge=0)] = 0,
        face_statuses: List[str] = Query(default=[]),
        all_photos: bool = False,
        import_job_id: str | None = None,
        search: Annotated[str | None, Query(max_length=1024)] = None,
        media_type: Literal["photo", "video"] | None = None,
    ):
        """Apply regular library filters to an explicit photo selection."""
        return _get_images_page(
            request,
            folders,
            persons,
            sort_by,
            sort_direction,
            limit,
            offset,
            face_statuses,
            all_photos,
            selection.to_selection(),
            import_job_id,
            search,
            media_type,
        )

    def _query_selection(west, east, south, north, from_date, to_date, album_id, favorites_only):
        bounds = optional_map_bounds(west, east, south, north)
        if not (bounds or from_date or to_date or album_id is not None or favorites_only):
            return None
        return validated_photo_selection(
            GeoPhotoSelection(
                bounds,
                from_date,
                to_date,
                album_id=album_id,
                favorites_only=favorites_only,
            )
        )

    def _get_images_page(
        request,
        folders,
        persons,
        sort_by,
        sort_direction,
        limit,
        offset,
        face_statuses,
        all_photos,
        selection,
        import_job_id=None,
        search=None,
        media_type=None,
    ):
        generation = library.get_generation()
        display_platform = get_display_platform(request)
        normalized_folders = [normalize_import_folder_path(folder) for folder in folders]
        import_filter = {"import_job_id": import_job_id} if import_job_id is not None else {}
        rows, total = list_images_page(
            folders=normalized_folders,
            persons=persons,
            face_statuses=normalize_face_status_filters(face_statuses),
            sort_by=sort_by,
            sort_direction=sort_direction,
            limit=limit,
            offset=offset,
            all_photos=all_photos,
            **import_filter,
            **({"selection": selection} if selection is not None else {}),
            **({"search": search} if search is not None else {}),
            **({"media_type": media_type} if media_type is not None else {}),
        )
        items = group_image_rows(rows, display_platform)
        available_persons = list_available_image_persons(
            normalized_folders,
            **import_filter,
            **({"media_type": media_type} if media_type is not None else {}),
        )
        library.get_generation(generation)
        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(items) < total,
            "available_persons": available_persons,
        }

    return router
