"""HTTP endpoints for optional local photo similarity."""

from datetime import date
from io import BytesIO
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field, StringConstraints
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from ..services.catalog_visibility import visible_photo_sql
from ..services.geo_query import GeoPhotoSelection, validate_photo_selection
from ..services.thumbnail_cache_headers import photo_thumbnail_version
from ..services.visual_search import (
    MAX_IMAGE_PIXELS,
    RESULT_DEPTH,
    PhotoSearchScope,
    VisualSearchError,
    VisualSearchService,
)
from . import library

_MAX_EXAMPLE_BYTES = 16 * 1024 * 1024
_EXAMPLE_FORMATS = ("JPEG", "PNG", "WEBP")
PhotoPersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class VisualSearchOptions(BaseModel):
    enabled: bool | None = None
    paused: bool | None = None


class VisualSearchPhoto(BaseModel):
    image_id: int = Field(gt=0, le=2**63 - 1)
    album_id: str | None = None
    person_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    person_names: tuple[PhotoPersonName, ...] = Field(default=(), max_length=200)
    from_date: date | None = None
    to_date: date | None = None
    favorites_only: bool = False


def photo_search_scope(selection: GeoPhotoSelection, *, person_id=None, person_names=()) -> PhotoSearchScope | None:
    if selection == GeoPhotoSelection() and person_id is None and not person_names:
        return None
    try:
        validate_photo_selection(selection)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return PhotoSearchScope(selection, person_id, person_names)


def _with_photo_names(service: VisualSearchService, result: dict, generation: int) -> dict:
    items = result["items"]
    if items:
        marks = ",".join("?" for _ in items)
        with service.library_read(generation) as conn:
            names = {
                row[0]: (row[1], bool(row[2]), row[3])
                for row in conn.execute(
                    f"""SELECT image.id,
                        COALESCE(
                            (SELECT location.filename FROM catalog_image_location location
                             WHERE location.image_id = image.id AND location.path = image.path),
                            (SELECT location.filename FROM catalog_image_location location
                             WHERE location.image_id = image.id ORDER BY location.id LIMIT 1),
                            image.filename
                        ),
                        image.id IN (SELECT image_id FROM image_favorite), image.content_hash
                    FROM image WHERE image.id IN ({marks}) AND {visible_photo_sql("image.id")}""",
                    [item["id"] for item in items],
                ).fetchall()
            }
        result["items"] = [
            {
                **item,
                "filename": names[item["id"]][0],
                "is_favorite": names[item["id"]][1],
                "thumbnail_version": photo_thumbnail_version(names[item["id"]][2]),
            }
            for item in items
            if item["id"] in names
        ]
    library.get_generation(generation)
    return result


def create_visual_search_router(service: VisualSearchService) -> APIRouter:
    router = APIRouter(prefix="/api/visual-search")
    example_slot = BoundedSemaphore()

    @router.get("/status")
    def status():
        try:
            return service.status()
        except VisualSearchError as error:
            raise HTTPException(error.status_code, error.detail) from error

    @router.patch("/status")
    def update_status(options: VisualSearchOptions):
        if options.enabled is not None and options.paused is not None:
            raise HTTPException(422, "Ändere jeweils eine Einstellung der Bildsuche.")
        try:
            if options.enabled is not None:
                return service.set_enabled(options.enabled)
            if options.paused is not None:
                return service.set_paused(options.paused)
            return service.status()
        except VisualSearchError as error:
            raise HTTPException(error.status_code, error.detail) from error

    @router.delete("/index")
    def delete_index():
        try:
            return service.clear_index()
        except VisualSearchError as error:
            raise HTTPException(error.status_code, error.detail) from error

    @router.post("/query")
    def query(body: VisualSearchPhoto):
        generation = library.get_generation()
        if not service.enabled:
            raise HTTPException(409, "Aktiviere zuerst die visuelle Suche.")
        try:
            result = service.similar(
                body.image_id,
                limit=RESULT_DEPTH,
                eligible_ids=photo_search_scope(
                    GeoPhotoSelection(
                        album_id=body.album_id,
                        from_date=body.from_date,
                        to_date=body.to_date,
                        favorites_only=body.favorites_only,
                    ),
                    person_id=body.person_id,
                    person_names=body.person_names,
                ),
            )
            return _with_photo_names(service, result, generation)
        except VisualSearchError as error:
            headers = {"X-Face-Manager-Reference-Pending": "1"} if error.reference_pending else None
            raise HTTPException(error.status_code, error.detail, headers=headers) from error

    def query_example(body: bytearray, generation: int, scope: PhotoSearchScope | None):
        library.get_generation(generation)
        try:
            with Image.open(BytesIO(body), formats=_EXAMPLE_FORMATS) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise HTTPException(422, "Das Beispielbild darf höchstens 40 Megapixel haben.")
                if getattr(image, "n_frames", 1) != 1:
                    raise HTTPException(422, "Wähle ein Bild mit einer einzelnen Aufnahme.")
                result = service.search_image(image, limit=RESULT_DEPTH, eligible_ids=scope)
            return _with_photo_names(service, result, generation)
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
            raise HTTPException(422, "Wähle ein lesbares JPEG-, PNG- oder WebP-Bild.") from error
        except VisualSearchError as error:
            raise HTTPException(error.status_code, error.detail) from error

    @router.post("/example")
    async def example(
        request: Request,
        album_id: str | None = None,
        person_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
        person_names: Annotated[tuple[PhotoPersonName, ...], Query(max_length=200)] = (),
        from_date: date | None = None,
        to_date: date | None = None,
        favorites_only: bool = False,
    ):
        generation = library.get_generation()
        if not service.enabled:
            raise HTTPException(409, "Aktiviere zuerst die visuelle Suche.")
        scope = photo_search_scope(
            GeoPhotoSelection(album_id=album_id, from_date=from_date, to_date=to_date, favorites_only=favorites_only),
            person_id=person_id,
            person_names=person_names,
        )
        if not example_slot.acquire(blocking=False):
            raise HTTPException(409, "Eine Bildsuche läuft bereits. Versuche es gleich erneut.")
        try:
            body = bytearray()
            async for part in request.stream():
                if len(body) + len(part) > _MAX_EXAMPLE_BYTES:
                    raise HTTPException(413, "Das Beispielbild darf höchstens 16 MiB groß sein.")
                body.extend(part)
            return await run_in_threadpool(query_example, body, generation, scope)
        except ClientDisconnect as error:
            raise HTTPException(400, "Die Übertragung des Beispielbilds wurde abgebrochen.") from error
        finally:
            example_slot.release()

    return router
