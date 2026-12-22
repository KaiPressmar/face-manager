"""Routes that mark photos as favorites."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path as ApiPath
from pydantic import BaseModel, ConfigDict, Field

from ..services import favorites
from ..services.library_epoch import get_library_epoch
from . import library

router = APIRouter(prefix="/api")

_ImageId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_ImagePath = Annotated[int, ApiPath(ge=1, le=2**63 - 1)]


class _FavoritesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    favorite: bool
    image_ids: Annotated[list[_ImageId], Field(min_length=1, max_length=favorites.MAX_FAVORITE_IMAGES)]
    library_id: str | None = None


def _favorite_call(image_ids: list[int], favorite: bool, *, require_photo: bool = False,
                   library_id: str | None = None) -> tuple[dict, int]:
    generation = library.get_generation()
    # The database restore takes the same operation lock before it replaces
    # the library. A write cannot commit into a newly imported database.
    with library.write_lock:
        library.get_generation(generation)
        if library_id is not None and library_id != get_library_epoch():
            raise HTTPException(409, "Die Bibliothek hat gewechselt. Wähle die Fotos erneut aus.")
        try:
            result = favorites.set_favorites(image_ids, favorite)
            if require_photo and not result["image_ids"]:
                raise favorites.FavoritePhotoMissingError("Das Foto wurde nicht gefunden.")
        except favorites.FavoriteWriteBusyError as exc:
            raise HTTPException(
                status_code=503,
                detail="Die Bibliothek speichert gerade andere Änderungen. Versuche es gleich erneut.",
                headers={"Retry-After": "2"},
            ) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        library.get_generation(generation)
        return result, favorites.announce_favorites(result)


@router.put("/images/{image_id}/favorite")
def add_favorite(image_id: _ImagePath):
    _, revision = _favorite_call([image_id], True, require_photo=True)
    return {"image_id": image_id, "favorite": True, "revision": revision}


@router.delete("/images/{image_id}/favorite")
def remove_favorite(image_id: _ImagePath):
    _, revision = _favorite_call([image_id], False, require_photo=True)
    return {"image_id": image_id, "favorite": False, "revision": revision}


@router.post("/favorites")
def set_favorites(data: _FavoritesBody):
    result, revision = _favorite_call(data.image_ids, data.favorite, library_id=data.library_id)
    return {**result, "revision": revision}
