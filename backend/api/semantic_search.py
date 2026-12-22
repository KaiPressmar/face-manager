"""HTTP endpoints for optional, local photo search by description."""

import logging
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal, TypedDict
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from . import library
from .visual_search import VisualSearchOptions, _with_photo_names
from ..models.semantic_model import (
    SEMANTIC_ARCHIVE_BYTES,
    SEMANTIC_ARCHIVE_URL,
    ModelTransferPhase,
    SemanticModelBusy,
    SemanticModelDownloadError,
    SemanticModelError,
    download_semantic_model,
    install_semantic_model,
    semantic_model_health,
)
from ..services.geo_query import GeoPhotoSelection, validate_photo_selection
from ..services.visual_search import RESULT_DEPTH, PhotoSearchScope, VisualSearchError, VisualSearchService

logger = logging.getLogger(__name__)


class _ModelOperationStatus(TypedDict):
    id: str
    method: Literal["download", "file"]
    phase: Literal["connecting", "transferring", "installing"]
    received_bytes: int
    total_bytes: int


class _ModelOperation:
    def __init__(self, method: Literal["download", "file"]):
        self.snapshot: _ModelOperationStatus = {
            "id": uuid4().hex,
            "method": method,
            "phase": "connecting" if method == "download" else "transferring",
            "received_bytes": 0,
            "total_bytes": SEMANTIC_ARCHIVE_BYTES,
        }

    def advance(self, phase: ModelTransferPhase, received_bytes: int) -> None:
        # Replace rather than mutate: status can run in a different thread.
        self.snapshot = {**self.snapshot, "phase": phase, "received_bytes": received_bytes}


class SemanticQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=256)
    album_id: str | None = None
    from_date: date | None = None
    to_date: date | None = None
    favorites_only: bool = False


def _scope(body: SemanticQuery) -> PhotoSearchScope | None:
    selection = GeoPhotoSelection(
        album_id=body.album_id,
        from_date=body.from_date,
        to_date=body.to_date,
        favorites_only=body.favorites_only,
    )
    try:
        validate_photo_selection(selection)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return (
        PhotoSearchScope(selection)
        if any((selection.album_id, selection.from_date, selection.to_date, selection.favorites_only))
        else None
    )


def create_semantic_search_router(service: VisualSearchService, data_root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/semantic-search")
    query_slot = BoundedSemaphore()
    upload_slot = BoundedSemaphore()
    model_operation: _ModelOperation | None = None
    data_root = Path(data_root)

    @contextmanager
    def model_transfer(method: Literal["download", "file"]) -> Iterator[_ModelOperation]:
        nonlocal model_operation
        if not upload_slot.acquire(blocking=False):
            raise HTTPException(409, "Das Suchmodell wird bereits installiert.")
        try:
            model_operation = _ModelOperation(method)
            yield model_operation
        finally:
            model_operation = None
            upload_slot.release()

    def with_model_status(status: dict) -> dict:
        health = semantic_model_health(data_root)
        return {
            **status,
            "model_installed": health == "ready",
            "model_health": health,
            "model_bytes": SEMANTIC_ARCHIVE_BYTES,
            "model_download_url": SEMANTIC_ARCHIVE_URL,
        }

    def status():
        try:
            return with_model_status(service.status())
        except VisualSearchError as error:
            raise HTTPException(error.status_code, error.detail) from error

    @router.get("/status")
    def get_status():
        result = status()
        active = model_operation
        if active is not None:
            result["model_operation"] = active.snapshot
        return result

    @router.post("/warm")
    def warm():
        """Start loading the text model and the photo vectors; returns at once."""
        if not service.enabled or semantic_model_health(data_root) != "ready":
            return {"state": "skipped"}
        return {"state": service.warm()}

    @router.patch("/status")
    def update_status(options: VisualSearchOptions):
        if options.enabled is not None and options.paused is not None:
            raise HTTPException(422, "Ändere jeweils eine Einstellung der Bildsuche.")
        if options.enabled is True and semantic_model_health(data_root) != "ready":
            raise HTTPException(409, "Installiere zuerst das Suchmodell.")
        try:
            if options.enabled is not None:
                return with_model_status(service.set_enabled(options.enabled))
            if options.paused is not None:
                return with_model_status(service.set_paused(options.paused))
            return with_model_status(service.status())
        except VisualSearchError as error:
            raise HTTPException(error.status_code, error.detail) from error

    @router.delete("/index")
    def delete_index():
        try:
            return with_model_status(service.clear_index())
        except VisualSearchError as error:
            raise HTTPException(error.status_code, error.detail) from error

    @router.post("/query")
    def query(body: SemanticQuery):
        generation = library.get_generation()
        if not service.enabled:
            raise HTTPException(409, "Aktiviere zuerst die Suche nach Beschreibungen.")
        if semantic_model_health(data_root) != "ready":
            raise HTTPException(409, "Installiere zuerst das Suchmodell.")
        text = body.text.strip()
        if not text:
            raise HTTPException(422, "Gib eine Beschreibung ein.")
        if not query_slot.acquire(blocking=False):
            raise HTTPException(409, "Eine Suche nach Beschreibungen läuft bereits. Versuche es gleich erneut.")
        try:
            eligible = _scope(body)
            library.get_generation(generation)
            result = service.search_text(text, limit=RESULT_DEPTH, eligible_ids=eligible)
            result = _with_photo_names(service, result, generation)
            result["status"] = with_model_status(result["status"])
            return result
        except VisualSearchError as error:
            raise HTTPException(error.status_code, error.detail) from error
        finally:
            query_slot.release()

    @router.post("/model")
    async def upload_model(request: Request):
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in {"application/zip", "application/x-zip-compressed", "application/octet-stream"}:
            raise HTTPException(415, "Wähle die ZIP-Datei des Suchmodells.")
        length = request.headers.get("content-length")
        if length is not None and length != str(SEMANTIC_ARCHIVE_BYTES):
            if length.isascii() and length.isdecimal() and len(length) <= 16 and int(length) > SEMANTIC_ARCHIVE_BYTES:
                raise HTTPException(413, "Die ZIP-Datei des Suchmodells ist zu groß.")
            raise HTTPException(422, "Die ZIP-Datei hat nicht die erwartete Größe.")
        try:
            with model_transfer("file") as operation:
                data_root.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryFile(dir=data_root) as archive:
                    received = 0
                    async for part in request.stream():
                        received += len(part)
                        if received > SEMANTIC_ARCHIVE_BYTES:
                            raise HTTPException(413, "Die ZIP-Datei des Suchmodells ist zu groß.")
                        if part:
                            await run_in_threadpool(archive.write, part)
                            operation.advance("transferring", received)
                    if received != SEMANTIC_ARCHIVE_BYTES:
                        raise HTTPException(422, "Die ZIP-Datei hat nicht die erwartete Größe.")
                    operation.advance("installing", received)
                    await run_in_threadpool(install_semantic_model, data_root, archive)
                service.wake()
                return await run_in_threadpool(status)
        except ClientDisconnect as error:
            raise HTTPException(400, "Die Übertragung des Suchmodells wurde abgebrochen.") from error
        except SemanticModelBusy as error:
            raise HTTPException(409, str(error)) from error
        except SemanticModelError as error:
            raise HTTPException(422, str(error)) from error
        except OSError as error:
            logger.warning("Could not install semantic search model", exc_info=True)
            raise HTTPException(
                507, "Das Suchmodell konnte nicht gespeichert werden. Prüfe den freien Speicher."
            ) from error

    @router.post("/model/download")
    async def download_model():
        try:
            with model_transfer("download") as operation:
                await run_in_threadpool(download_semantic_model, data_root, operation.advance)
                service.wake()
                return await run_in_threadpool(status)
        except SemanticModelDownloadError as error:
            raise HTTPException(502, str(error)) from error
        except SemanticModelBusy as error:
            raise HTTPException(409, str(error)) from error
        except SemanticModelError as error:
            raise HTTPException(422, str(error)) from error
        except OSError as error:
            logger.warning("Could not save downloaded semantic search model", exc_info=True)
            raise HTTPException(
                507, "Das Suchmodell konnte nicht gespeichert werden. Prüfe den freien Speicher."
            ) from error

    return router
