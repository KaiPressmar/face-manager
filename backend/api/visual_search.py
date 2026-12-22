"""HTTP endpoints for optional local photo similarity."""

from io import BytesIO
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from . import library
from ..services.geo_query import GeoPhotoSelection, validate_photo_selection
from ..services.thumbnail_cache_headers import photo_thumbnail_version
from ..services.visual_search import (
    MAX_IMAGE_PIXELS,
    RESULT_DEPTH,
    PhotoSearchScope,
    VisualSearchError,
    VisualSearchService,
)


_MAX_EXAMPLE_BYTES = 16 * 1024 * 1024
_EXAMPLE_FORMATS = ("JPEG", "PNG", "WEBP")


class VisualSearchOptions(BaseModel):
    enabled: bool | None = None
    paused: bool | None = None


class VisualSearchPhoto(BaseModel):
    image_id: int = Field(gt=0, le=2**63 - 1)
    album_id: str | None = None
    person_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    favorites_only: bool = False


def _scope(album_id: str | None, person_id: int | None, favorites_only: bool = False) -> PhotoSearchScope | None:
    if album_id is None and person_id is None and not favorites_only:
        return None
    selection = GeoPhotoSelection(album_id=album_id, favorites_only=favorites_only)
    try:
        validate_photo_selection(selection)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return PhotoSearchScope(selection, person_id)


def _with_photo_names(service: VisualSearchService, result: dict, generation: int) -> dict:
    items = result["items"]
    if items:
        marks = ",".join("?" for _ in items)
        with service.library_read(generation) as conn:
            names = {
                row[0]: (row[1], bool(row[2]), row[3])
                for row in conn.execute(
                    f"""SELECT id, path, id IN (SELECT image_id FROM image_favorite), content_hash
                    FROM image WHERE id IN ({marks})""",
                    [item["id"] for item in items],
                ).fetchall()
            }
        result["items"] = [
            {
                **item,
                "filename": names[item["id"]][0].replace("\\", "/").rsplit("/", 1)[-1],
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
                eligible_ids=_scope(body.album_id, body.person_id, body.favorites_only),
            )
            return _with_photo_names(service, result, generation)
        except VisualSearchError as error:
            headers = {"X-Face-Manager-Reference-Pending": "1"} if error.reference_pending else None
            raise HTTPException(error.status_code, error.detail, headers=headers) from error

    def query_example(
        body: bytearray, album_id: str | None, person_id: int | None, generation: int, favorites_only: bool = False
    ):
        library.get_generation(generation)
        try:
            with Image.open(BytesIO(body), formats=_EXAMPLE_FORMATS) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise HTTPException(422, "Das Beispielbild darf höchstens 40 Megapixel haben.")
                if getattr(image, "n_frames", 1) != 1:
                    raise HTTPException(422, "Wähle ein Bild mit einer einzelnen Aufnahme.")
                result = service.search_image(
                    image, limit=RESULT_DEPTH, eligible_ids=_scope(album_id, person_id, favorites_only)
                )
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
        favorites_only: bool = False,
    ):
        generation = library.get_generation()
        if not service.enabled:
            raise HTTPException(409, "Aktiviere zuerst die visuelle Suche.")
        if not example_slot.acquire(blocking=False):
            raise HTTPException(409, "Eine Bildsuche läuft bereits. Versuche es gleich erneut.")
        try:
            body = bytearray()
            async for part in request.stream():
                if len(body) + len(part) > _MAX_EXAMPLE_BYTES:
                    raise HTTPException(413, "Das Beispielbild darf höchstens 16 MiB groß sein.")
                body.extend(part)
            return await run_in_threadpool(query_example, body, album_id, person_id, generation, favorites_only)
        except ClientDisconnect as error:
            raise HTTPException(400, "Die Übertragung des Beispielbilds wurde abgebrochen.") from error
        finally:
            example_slot.release()

    return router
