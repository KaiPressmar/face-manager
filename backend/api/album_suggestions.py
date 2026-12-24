"""Read-only views of locally derived album suggestions."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import Field

from ..services.album_suggestions import MAX_YEAR, get_suggestion, list_suggestions, list_visits
from ..services.library_epoch import get_library_epoch
from ..services.visual_search import VisualSearchError, VisualSearchService
from . import library
from .photo_selection import _GeoSelectionBody

Year = Annotated[int, Query(ge=1, le=MAX_YEAR)]
OptionalYear = Annotated[int | None, Query(ge=1, le=MAX_YEAR)]
SuggestionId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


class _VisitBody(_GeoSelectionBody):
    year: int | None = Field(default=None, strict=True, ge=1, le=MAX_YEAR)


def create_album_suggestions_router(visual_search: VisualSearchService | None = None):
    router = APIRouter(prefix="/api")

    def similar(image_id: int, eligible: set[int]) -> set[int]:
        if visual_search is None or not visual_search.enabled:
            return set()
        try:
            result = visual_search.similar(image_id, limit=len(eligible), eligible_ids=eligible)
        except VisualSearchError:
            return set()
        return {photo["id"] for photo in result["items"] if photo.get("is_variant") or photo["score"] >= 0.9}

    @router.post("/geo/visits")
    def visits(data: _VisitBody):
        generation = library.get_generation()
        result = list_visits(data.to_selection(), data.year)
        library.get_generation(generation)
        return result

    @router.get("/album-suggestions")
    def suggestions(year: OptionalYear = None):
        generation = library.get_generation()
        result = list_suggestions(year)
        library.get_generation(generation)
        return result

    @router.get("/album-suggestions/{suggestion_id}")
    def detail(suggestion_id: SuggestionId, year: Year):
        generation = library.get_generation()
        epoch = get_library_epoch()
        result = get_suggestion(year, suggestion_id, similar if visual_search else None)
        library.get_generation(generation)
        if epoch != get_library_epoch():
            raise HTTPException(409, "Die Bibliothek wurde gewechselt. Lade den Vorschlag erneut.")
        if result is None:
            raise HTTPException(404, "Dieser Vorschlag ist nicht mehr verfügbar.")
        return {**result, "expected_library_id": epoch}

    return router
