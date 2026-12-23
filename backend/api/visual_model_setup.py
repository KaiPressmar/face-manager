"""Explicit setup of the optional model for finding similar photos."""

import logging
import zipfile
from threading import Lock

from fastapi import APIRouter, Header, HTTPException, Response

from ..models.visual_model import download_visual_model, visual_model_installed
from ..services.model_package_activity import ModelPackageActivity

logger = logging.getLogger(__name__)


def create_visual_model_setup_router(data_root, on_installed) -> APIRouter:
    router = APIRouter(prefix="/api/setup/visual-model")
    transfer_lock = Lock()
    activity = ModelPackageActivity()

    @router.get("")
    def status(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return activity.status(lambda: visual_model_installed(data_root))

    @router.post("/download")
    def download(x_model_setup: str = Header(default=""), x_model_setup_request_id: str | None = Header(default=None)):
        if x_model_setup != "1":
            raise HTTPException(400, "Starte den Download unter „Modelle einrichten“.")
        if not transfer_lock.acquire(blocking=False):
            raise HTTPException(409, "Das Modell wird bereits heruntergeladen.")
        try:
            activity.begin("download", "preparing", request_id=x_model_setup_request_id)
            download_visual_model(data_root, activity.progress)
            activity.finish()
        except (OSError, ValueError, zipfile.BadZipFile, KeyError) as error:
            logger.warning("Could not install the optional photo similarity model", exc_info=True)
            detail = "Das Modell für ähnliche Fotos konnte nicht installiert werden. Versuche es erneut."
            activity.finish(detail)
            raise HTTPException(502, detail) from error
        finally:
            activity.finish("Das Modell für ähnliche Fotos konnte nicht eingerichtet werden.")
            transfer_lock.release()
        on_installed()
        return {"installed": True}

    return router
