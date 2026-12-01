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
from ..db.schema import FACE_REVIEW_STATUS_ACTIVE
from ..services.geo_query import GeoPhotoSelection, validate_photo_selection
from ..services.visual_search import MAX_IMAGE_PIXELS, VisualSearchError, VisualSearchService


_MAX_EXAMPLE_BYTES = 16 * 1024 * 1024
_EXAMPLE_FORMATS = ("JPEG", "PNG", "WEBP")


class VisualSearchOptions(BaseModel):
    enabled: bool | None = None
    paused: bool | None = None


class VisualSearchPhoto(BaseModel):
    image_id: int = Field(gt=0, le=2**63 - 1)
    album_id: str | None = None
    person_id: int | None = Field(default=None, gt=0, le=2**63 - 1)


def _scope(service: VisualSearchService, generation: int, album_id: str | None,
           person_id: int | None) -> set[int] | None:
    if album_id is None and person_id is None:
        return None
    selection = GeoPhotoSelection(album_id=album_id)
    try:
        validate_photo_selection(selection)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    queries = []
    params = []
    if album_id is not None:
        queries.append("SELECT image_id FROM album_photo WHERE album_id = ?")
        params.append(album_id)
    if person_id is not None:
        queries.append("""SELECT DISTINCT f.image_id FROM cluster c
            JOIN face f ON c.id = f.cluster_id
            WHERE c.person_id = ? AND f.review_status = ?""")
        params.extend((person_id, FACE_REVIEW_STATUS_ACTIVE))
    with service.library_read(generation) as conn:
        return {row[0] for row in conn.execute(" INTERSECT ".join(queries), params)}


def _with_photo_names(service: VisualSearchService, result: dict, generation: int) -> dict:
    items = result["items"]
    if items:
        marks = ",".join("?" for _ in items)
        with service.library_read(generation) as conn:
            names = dict(conn.execute(
                f"SELECT id, path FROM image WHERE id IN ({marks})",
                [item["id"] for item in items],
            ).fetchall())
        result["items"] = [
            {**item, "filename": names[item["id"]].replace("\\", "/").rsplit("/", 1)[-1]}
            for item in items if item["id"] in names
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
            result = service.similar(body.image_id, eligible_ids=_scope(service, generation, body.album_id, body.person_id))
            return _with_photo_names(service, result, generation)
        except VisualSearchError as error:
            raise HTTPException(error.status_code, error.detail) from error

    def query_example(body: bytearray, album_id: str | None, person_id: int | None, generation: int):
        library.get_generation(generation)
        try:
            with Image.open(BytesIO(body), formats=_EXAMPLE_FORMATS) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise HTTPException(422, "Das Beispielbild darf höchstens 40 Megapixel haben.")
                if getattr(image, "n_frames", 1) != 1:
                    raise HTTPException(422, "Wähle ein Bild mit einer einzelnen Aufnahme.")
                result = service.search_image(image, eligible_ids=_scope(service, generation, album_id, person_id))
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
            return await run_in_threadpool(query_example, body, album_id, person_id, generation)
        except ClientDisconnect as error:
            raise HTTPException(400, "Die Übertragung des Beispielbilds wurde abgebrochen.") from error
        finally:
            example_slot.release()

    return router
