"""Routes for checked removal of missing photo locations."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..services.image_path_cleanup import CleanupBusy, CleanupReviewChanged, ImagePathCleanup
from ..services.library_epoch import get_library_epoch
from ..services.scoped_image_path_cleanup import FolderCleanupScope
from . import library


class _CleanupConfirmation(BaseModel):
    token: str = Field(min_length=1, max_length=64)


class _FolderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    library_id: str
    relative_path: str = Field(max_length=4096)


class _FolderConfirmation(_FolderRequest):
    token: str = Field(min_length=1, max_length=64)


def create_image_path_cleanup_router(cleanup: ImagePathCleanup) -> APIRouter:
    router = APIRouter(prefix="/api/maintenance/image-paths")

    @router.get("")
    def snapshot():
        return cleanup.snapshot()

    def start_global(reason: str, token: str | None = None):
        with library.write_lock:
            try:
                return cleanup.start(reason, generation=library.get_generation(), review_token=token)
            except (CleanupBusy, CleanupReviewChanged) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("")
    def start_check(remove_missing: bool = False):
        if remove_missing:
            raise HTTPException(status_code=409, detail="Prüfe zuerst die Auswirkungen der Bereinigung.")
        return start_global("manual_check")

    @router.post("/review")
    def start_review():
        return start_global("manual_review")

    @router.post("/removal")
    def confirm(confirmation: _CleanupConfirmation):
        return start_global("manual", confirmation.token)

    def start_folder(request: _FolderRequest, token: str | None = None):
        with library.write_lock:
            generation = library.get_generation()
            if request.library_id != get_library_epoch():
                raise HTTPException(
                    status_code=409, detail="Die Bibliothek wurde gewechselt. Lade die Ordnerliste neu."
                )
            try:
                scope = FolderCleanupScope.resolve(request.source_id, request.library_id, request.relative_path)
                return cleanup.start(
                    "manual" if token else "manual_review",
                    generation=generation,
                    review_token=token,
                    scope=scope,
                )
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/folder/review")
    def review_folder(request: _FolderRequest):
        return start_folder(request)

    @router.post("/folder/removal")
    def confirm_folder(confirmation: _FolderConfirmation):
        return start_folder(confirmation, confirmation.token)

    return router
