"""Setup endpoints for the face recognition model supplied by the user."""

import logging
import tempfile
from threading import BoundedSemaphore

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from ..config import get_data_root
from ..services.face_model_setup import (
    FACE_MODEL_ARCHIVE_MAX_BYTES,
    FaceModelImportBusy,
    FaceModelImportError,
    face_model_status,
    install_face_model,
)
from ..services.model_package_activity import ModelPackageActivity

logger = logging.getLogger(__name__)


def create_face_model_setup_router() -> APIRouter:
    router = APIRouter(prefix="/api/setup/face-model")
    upload_slot = BoundedSemaphore()
    activity = ModelPackageActivity()

    @router.get("")
    def get_status(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return activity.status(lambda: face_model_status()["installed"])

    @router.post("/import")
    async def upload_model(request: Request):
        if request.headers.get("x-face-model-authorized") != "true":
            raise HTTPException(422, "Bestätige vor dem Import, dass du das Modell für deinen Zweck nutzen darfst.")
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in {"application/zip", "application/x-zip-compressed", "application/octet-stream"}:
            raise HTTPException(415, "Wähle die ZIP-Datei des Gesichtsmodells.")
        length = request.headers.get("content-length")
        if length is not None:
            if not length.isascii() or not length.isdecimal() or len(length) > 16:
                raise HTTPException(422, "Die ZIP-Datei des Gesichtsmodells hat eine unerwartete Größe.")
            if int(length) > FACE_MODEL_ARCHIVE_MAX_BYTES:
                raise HTTPException(413, "Die ZIP-Datei des Gesichtsmodells ist zu groß.")
        if not upload_slot.acquire(blocking=False):
            raise HTTPException(409, "Das Gesichtsmodell wird bereits installiert.")
        try:
            expected = int(length) if length is not None else None
            activity.begin("file", "uploading", expected, request_id=request.headers.get("x-model-setup-request-id"))
            data_root = get_data_root()
            data_root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=data_root) as archive:
                received = 0
                async for part in request.stream():
                    received += len(part)
                    if received > FACE_MODEL_ARCHIVE_MAX_BYTES:
                        raise HTTPException(413, "Die ZIP-Datei des Gesichtsmodells ist zu groß.")
                    if part:
                        await run_in_threadpool(archive.write, part)
                        activity.progress("uploading", received, expected)
                activity.progress("verifying")
                await run_in_threadpool(install_face_model, archive, lambda: activity.progress("installing"))
            activity.finish()
            return {"installed": True}
        except ClientDisconnect as error:
            detail = "Die Übertragung des Gesichtsmodells wurde abgebrochen."
            activity.finish(detail)
            raise HTTPException(400, detail) from error
        except FaceModelImportBusy as error:
            activity.finish(str(error))
            raise HTTPException(409, str(error)) from error
        except FaceModelImportError as error:
            activity.finish(str(error))
            raise HTTPException(422, str(error)) from error
        except OSError as error:
            logger.warning("Could not install the face model", exc_info=True)
            detail = "Das Gesichtsmodell konnte nicht gespeichert werden."
            activity.finish(detail)
            raise HTTPException(500, detail) from error
        except HTTPException as error:
            activity.finish(error.detail)
            raise
        finally:
            activity.finish("Das Gesichtsmodell konnte nicht eingerichtet werden.")
            upload_slot.release()

    return router
