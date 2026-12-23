"""The intentionally small library surface for paired browsers."""

from contextlib import closing
from datetime import date, datetime
from io import BytesIO
from typing import Annotated, Literal

from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from PIL import Image

from ..db.schema import FACE_REVIEW_STATUS_ACTIVE, get_conn, sqlite_busy_timeout
from ..services import favorites
from ..services.geo import MAP_GRID_SIZE, list_map_points
from ..services.geo_query import GeoPhotoSelection, photo_selection_sql
from ..services.image_thumbnails import (
    IMAGE_THUMBNAIL_MAX_SIZE,
    get_cached_image_thumbnail,
    write_image_thumbnail,
)
from ..services.manual_face_preview import render_face_preview
from ..services.motion_media import encode_video_poster
from ..services.preview_cache import FACE_PREVIEW_MAX_SOURCE_BYTES, bounded_upright_face_preview
from ..services.preview_cache_budget import read_preview_bytes
from ..services.storage import get_image_preview_source, list_image_locations, open_available_image_file
from ..services.person_directory import get_person_directory_entry, list_person_directory, person_labels
from . import library
from .favorites import _favorite_call
from .photo_selection import optional_map_bounds, validated_photo_selection

_LIMIT = Annotated[int, Query(ge=1, le=100)]
_OFFSET = Annotated[int, Query(ge=0, le=2**31 - 1)]
_ID = Annotated[int, Path(ge=1, le=2**63 - 1)]
_LONGITUDE = Annotated[float | None, Query(ge=-180, le=180)]
_LATITUDE = Annotated[float | None, Query(ge=-90, le=90)]
_GRID_SIZE = Annotated[int, Query(ge=1, le=MAP_GRID_SIZE)]
_JPEG_MAX_BYTES = 2 * 1024 * 1024
_PHOTO_FIELDS = "i.id, i.filename, i.captured_at, i.latitude, i.longitude"
_FAVORITE = "EXISTS (SELECT 1 FROM image_favorite fav WHERE fav.image_id = i.id) AS is_favorite"
_HAS_LOCATION = "EXISTS (SELECT 1 FROM image_location loc WHERE loc.image_id = i.id)"


def _require_session(request: Request) -> None:
    if not getattr(request.state, "lan_session_id", None):
        raise HTTPException(401, "Verbinde diesen Browser zuerst mit Face Manager.")


def _read_library():
    library.start_read()
    try:
        yield library.get_generation()
    finally:
        library.finish_read()


def _capture_time(value: str | None) -> str | None:
    if value:
        try:
            return datetime.fromisoformat(value).isoformat()
        except (TypeError, ValueError):
            pass
    return None


def _coordinate(value: float | None, bound: int) -> float | None:
    return value if isinstance(value, (int, float)) and -bound <= value <= bound else None


def _photos(conn, rows) -> list[dict]:
    result = {}
    for row in rows:
        # Older libraries can contain display names in the other OS's path format.
        filename = row["filename"].replace("\\", "/").rsplit("/", 1)[-1]
        result[row["id"]] = {
            "id": row["id"],
            "filename": filename or "Foto",
            "captured_at": _capture_time(row["captured_at"]),
            "latitude": _coordinate(row["latitude"], 90),
            "longitude": _coordinate(row["longitude"], 180),
            "is_favorite": bool(row["is_favorite"]),
            "people": [],
        }
    if not result:
        return []
    labels = person_labels()
    placeholders = ",".join("?" for _ in result)
    for person in conn.execute(
        f"""SELECT DISTINCT f.image_id, p.id, p.name FROM face f
            JOIN cluster c ON c.id = f.cluster_id JOIN person p ON p.id = c.person_id
            WHERE f.image_id IN ({placeholders}) AND f.review_status = ?
            ORDER BY p.name COLLATE NOCASE, p.id""",
        [*result, FACE_REVIEW_STATUS_ACTIVE],
    ):
        result[person["image_id"]]["people"].append(
            {
                "id": person["id"],
                "name": labels.get(person["id"], person["name"]),
            }
        )
    return list(result.values())


def _representative_photos(items: list[dict]) -> list[dict]:
    face_ids = [item["representative_face_id"] for item in items if item["representative_face_id"] is not None]
    representatives = {}
    if face_ids:
        placeholders = ",".join("?" for _ in face_ids)
        with closing(get_conn()) as conn:
            representatives = dict(
                conn.execute(f"SELECT id, image_id FROM face WHERE id IN ({placeholders})", face_ids)
            )
    return [
        {
            "id": item["id"],
            "name": item["label"],
            "photo_count": item["photo_count"],
            "photo_id": representatives.get(item["representative_face_id"]),
        }
        for item in items
    ]


def _legacy_preview(photo_id: int) -> bytes | None:
    # Older entries without a content hash qualify only if the existing source
    # verifier can still identify an open, registered file.
    try:
        available = open_available_image_file(photo_id)
        if available is None:
            return None
        _, source, info = available
        with source:
            if info.st_size > FACE_PREVIEW_MAX_SOURCE_BYTES:
                return None
            with bounded_upright_face_preview(source) as (pixels, _), BytesIO() as output:
                pixels.save(output, format="JPEG", quality=89)
                return output.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _photo_preview(photo_id: int, size: str, generation: int) -> bytes:
    library.get_generation(generation)
    image = get_image_preview_source(photo_id)
    if image is None:
        raise HTTPException(404, "Das Foto wurde nicht gefunden.")
    content_hash = image["content_hash"]
    if size == "grid" and content_hash:
        cached_path = get_cached_image_thumbnail(photo_id, content_hash)
        if cached_path is not None:
            try:
                cached = read_preview_bytes(cached_path, _JPEG_MAX_BYTES + 1)
            except OSError:
                cached = b""
            if 0 < len(cached) <= _JPEG_MAX_BYTES:
                return cached

    if "media_type" in image.keys() and image["media_type"] == "video":
        try:
            available = open_available_image_file(photo_id)
            body = (
                encode_video_poster(available, IMAGE_THUMBNAIL_MAX_SIZE if size == "grid" else 1536)
                if available
                else None
            )
        except (OSError, ValueError):
            body = None
        if not body or len(body) > _JPEG_MAX_BYTES:
            raise HTTPException(404, "Die Videovorschau ist nicht verfügbar.")
        return body

    locations = list_image_locations([photo_id], include_source_hash=True).get(photo_id, [])
    sources = [
        (location["path"], location.get("source_hash", content_hash))
        for location in locations
        if location.get("source_hash", content_hash)
    ]
    if sources:
        preview = render_face_preview(sources, content_hash)
        body = preview.body if preview is not None else None
    else:
        body = _legacy_preview(photo_id)
    if not body or len(body) > _JPEG_MAX_BYTES:
        raise HTTPException(404, "Die Fotovorschau ist nicht verfügbar.")
    if size == "grid":
        with Image.open(BytesIO(body)) as pixels, BytesIO() as output:
            pixels.thumbnail((IMAGE_THUMBNAIL_MAX_SIZE,) * 2, Image.Resampling.LANCZOS)
            if content_hash:
                try:
                    write_image_thumbnail(
                        photo_id,
                        content_hash,
                        pixels,
                        1,
                        before_publish=lambda: library.get_generation(generation),
                    )
                except OSError:
                    pass
            pixels.save(output, format="JPEG", quality=85)
            return output.getvalue()
    return body


def create_lan_library_router() -> APIRouter:
    router = APIRouter(prefix="/api/lan/library", dependencies=[Depends(_require_session)])
    preview_workers = CapacityLimiter(2)
    queued_previews = 0

    @router.get("/photos")
    def photos(
        generation: Annotated[int, Depends(_read_library)],
        limit: _LIMIT = 36,
        offset: _OFFSET = 0,
        person_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
        year: Annotated[int | None, Query(ge=1, le=9999)] = None,
        favorites_only: bool = False,
        west: _LONGITUDE = None,
        east: _LONGITUDE = None,
        south: _LATITUDE = None,
        north: _LATITUDE = None,
    ):
        selection = validated_photo_selection(
            GeoPhotoSelection(
                bounds=optional_map_bounds(west, east, south, north),
                from_date=date(year, 1, 1) if year is not None else None,
                to_date=date(year, 12, 31) if year is not None else None,
                favorites_only=favorites_only,
            )
        )
        where, parameters = photo_selection_sql(selection)
        if person_id is not None:
            where += """ AND EXISTS (
                SELECT 1 FROM face f JOIN cluster c ON c.id = f.cluster_id
                WHERE f.image_id = i.id AND f.review_status = ? AND c.person_id = ?
            )"""
            parameters.extend((FACE_REVIEW_STATUS_ACTIVE, person_id))
        with closing(get_conn()) as conn:
            conn.execute("BEGIN")
            rows = conn.execute(
                f"""SELECT {_PHOTO_FIELDS}, {_FAVORITE} FROM image i
                    WHERE {where} AND {_HAS_LOCATION}
                    ORDER BY i.captured_at DESC, i.id DESC LIMIT ? OFFSET ?""",
                [*parameters, limit + 1, offset],
            ).fetchall()
            items = _photos(conn, rows[:limit])
        library.get_generation(generation)
        return {"items": items, "has_more": len(rows) > limit}

    @router.get("/photos/{photo_id}")
    def photo(photo_id: _ID, generation: Annotated[int, Depends(_read_library)]):
        with closing(get_conn()) as conn:
            conn.execute("BEGIN")
            rows = conn.execute(
                f"SELECT {_PHOTO_FIELDS}, {_FAVORITE} FROM image i WHERE i.id = ? AND {_HAS_LOCATION}",
                [photo_id],
            ).fetchall()
            items = _photos(conn, rows)
        library.get_generation(generation)
        if not items:
            raise HTTPException(404, "Das Foto wurde nicht gefunden.")
        return items[0]

    @router.get("/photos/{photo_id}/preview")
    async def photo_preview(photo_id: _ID, size: Literal["grid", "screen"] = "grid"):
        # Cap pending work as well as running decodes. Remote gallery requests
        # must leave capacity for the desktop and its background queues.
        nonlocal queued_previews
        if queued_previews >= 24:
            raise HTTPException(503, "Die Fotovorschauen laden gerade.", headers={"Retry-After": "2"})
        queued_previews += 1
        try:
            generation = library.get_generation()
            body = await to_thread.run_sync(_photo_preview, photo_id, size, generation, limiter=preview_workers)
            library.get_generation(generation)
            return Response(body, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        finally:
            queued_previews -= 1

    @router.get("/people")
    def people(
        generation: Annotated[int, Depends(_read_library)],
        limit: _LIMIT = 36,
        offset: _OFFSET = 0,
    ):
        page = list_person_directory(limit=limit, offset=offset)
        items = _representative_photos(page["items"])
        library.get_generation(generation)
        return {"items": items, "has_more": page["has_more"]}

    @router.get("/people/{person_id}")
    def person(person_id: _ID, generation: Annotated[int, Depends(_read_library)]):
        entry = get_person_directory_entry(person_id)
        if entry is None:
            raise HTTPException(404, "Diese Person wurde nicht gefunden.")
        result = _representative_photos([entry])[0]
        library.get_generation(generation)
        return result

    @router.get("/map")
    def map_points(
        generation: Annotated[int, Depends(_read_library)],
        west: Annotated[float, Query(ge=-180, le=180)] = -180,
        east: Annotated[float, Query(ge=-180, le=180)] = 180,
        south: Annotated[float, Query(ge=-90, le=90)] = -90,
        north: Annotated[float, Query(ge=-90, le=90)] = 90,
        zoom: Annotated[int, Query(ge=0, le=20)] = 2,
        columns: _GRID_SIZE = MAP_GRID_SIZE,
        rows: _GRID_SIZE = MAP_GRID_SIZE,
    ):
        validated_photo_selection(GeoPhotoSelection(bounds=optional_map_bounds(west, east, south, north)))
        result = list_map_points(west, east, south, north, zoom=zoom, grid_columns=columns, grid_rows=rows)
        library.get_generation(generation)
        return {"items": result["points"], "grid": {"columns": columns, "rows": rows}}

    @router.get("/revision")
    def favorite_revision():
        return {"revision": favorites.current_revision()}

    def set_favorite(request: Request, photo_id: int, value: bool):
        # A busy database returns a retryable error quickly, releasing the
        # session lock so a pending desktop revocation can finish.
        with library.write_lock, request.app.state.lan_access.write_session(request), sqlite_busy_timeout(150):
            _, revision = _favorite_call([photo_id], value, require_photo=True)
        return {"id": photo_id, "is_favorite": value, "revision": revision}

    @router.put("/photos/{photo_id}/favorite")
    def add_favorite(request: Request, photo_id: _ID):
        return set_favorite(request, photo_id, True)

    @router.delete("/photos/{photo_id}/favorite")
    def remove_favorite(request: Request, photo_id: _ID):
        return set_favorite(request, photo_id, False)

    return router
