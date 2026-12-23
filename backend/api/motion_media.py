"""Read timeline information and full-resolution frames of registered media."""

from functools import partial
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import JSONResponse

from . import library
from ..services.motion_media import describe_motion_media, encode_motion_frame
from ..services.photo_identity import RegisteredPhotoChanged


def create_motion_media_router(open_photo, run_source_work) -> APIRouter:
    router = APIRouter(prefix="/api/images")

    def read(image_id, operation):
        available = open_photo(image_id)
        if available is None:
            raise HTTPException(404, "Die Originaldatei ist nicht erreichbar.")
        return operation(available)

    async def perform(image_id, operation):
        generation = library.get_generation()
        try:
            result = await run_source_work(partial(read, image_id, operation))
        except RegisteredPhotoChanged as error:
            raise HTTPException(409, str(error)) from error
        except (OSError, ValueError) as error:
            raise HTTPException(422, "Die Datei konnte nicht als Video oder GIF gelesen werden.") from error
        library.get_generation(generation)
        return result

    @router.get("/{image_id}/media")
    async def get_media(image_id: int):
        result = await perform(image_id, describe_motion_media)
        return JSONResponse(result, headers={"Cache-Control": "private, no-store"})

    @router.get("/{image_id}/frame")
    async def get_frame(
        image_id: int,
        time_ms: Annotated[int, Query(ge=0, le=2**53 - 1)] = 0,
        step: Annotated[int, Query(ge=-1, le=1)] = 0,
    ):
        body, actual_time = await perform(image_id, lambda available: encode_motion_frame(available, time_ms, step))
        return Response(
            body,
            media_type="image/png",
            headers={"Cache-Control": "private, no-store", "X-Frame-Time-Ms": str(actual_time)},
        )

    return router
