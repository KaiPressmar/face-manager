"""Album routes and request models."""

from contextlib import nullcontext
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..services import albums
from ..services.geo_query import GeoPhotoSelection
from ..services.journey import JourneyDetail
from ..services.library_epoch import get_library_epoch
from . import library
from .photo_selection import _GeoSelectionBody, validated_photo_selection

router = APIRouter(prefix="/api/albums")


class _AlbumJourneyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_date: date | None = None
    to_date: date | None = None
    detail: JourneyDetail = "trip"
    title: Annotated[str, Field(max_length=albums.MAX_ALBUM_NAME)] | None = None
    arrival_included: bool | None = None
    departure_included: bool | None = None

    def metadata(self) -> dict:
        validated_photo_selection(GeoPhotoSelection(from_date=self.from_date, to_date=self.to_date))
        result = self.model_dump(mode="json", exclude_none=True)
        if self.title:
            result["title"] = self.title.strip()
        return result


class _AlbumDraftOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _AlbumDraftDimensions(_AlbumDraftOptions):
    width: Annotated[int, Field(ge=0, le=99_999)]
    height: Annotated[int, Field(ge=0, le=99_999)]


_AlbumColor = Annotated[str, Field(max_length=7, pattern=r"^(?:#?[0-9a-fA-F]{3}|#?[0-9a-fA-F]{6})?$")]


class _AlbumDraftColors(_AlbumDraftOptions):
    paper: _AlbumColor | None = None
    accent: _AlbumColor | None = None
    land: _AlbumColor | None = None
    water: _AlbumColor | None = None


class _AlbumDraftFormatting(_AlbumDraftOptions):
    typeface: Literal["serif", "sans"] | None = None
    alignment: Literal["left", "center"] | None = None
    titleScale: Annotated[int, Field(ge=75, le=130)] | None = None
    margins: Literal["narrow", "normal", "wide"] | None = None
    listColumns: Literal[1, 2] | None = None


class _AlbumDraftFraming(_AlbumDraftOptions):
    zoom: Annotated[int, Field(ge=50, le=400)]
    horizontal: Annotated[int, Field(ge=-200, le=200)]
    vertical: Annotated[int, Field(ge=-200, le=200)]


class _AlbumDraftViewport(_AlbumDraftOptions):
    west: Annotated[float, Field(ge=-180, le=180)]
    east: Annotated[float, Field(ge=-180, le=180)]
    south: Annotated[float, Field(ge=-90, le=90)]
    north: Annotated[float, Field(ge=-90, le=90)]


class _AlbumDraftBounds(_AlbumDraftViewport):
    @model_validator(mode="after")
    def validate_bounds(self):
        if self.west == self.east or self.south >= self.north:
            raise ValueError("Ungültiger Kartenausschnitt.")
        return self


_AlbumDraftDate = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
_AlbumDraftStopId = Annotated[str, Field(pattern=r"^[0-9]{1,19}$")]


class _AlbumDraftDates(_AlbumDraftOptions):
    fromDate: _AlbumDraftDate | None = None
    toDate: _AlbumDraftDate | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        start = date.fromisoformat(self.fromDate) if self.fromDate is not None else None
        end = date.fromisoformat(self.toDate) if self.toDate is not None else None
        if start and end and start > end:
            raise ValueError("Das Enddatum muss am oder nach dem Startdatum liegen.")
        return self


class _AlbumDraftJourneyQuery(_AlbumDraftDates):
    bounds: _AlbumDraftBounds | None = None
    detail: JourneyDetail


class _AlbumDraftJourney(_AlbumDraftJourneyQuery):
    includeInferred: bool


class _AlbumDraftTrip(_AlbumDraftJourneyQuery):
    firstStopId: _AlbumDraftStopId
    lastStopId: _AlbumDraftStopId


class _AlbumDraftSource(_AlbumDraftDates):
    bounds: _AlbumDraftBounds
    viewport: _AlbumDraftBounds
    hasSelection: bool
    # Same camelCase spelling as the other draft fields the map stores.
    favoritesOnly: bool | None = None
    journey: _AlbumDraftJourney | None = None
    trip: _AlbumDraftTrip | None = None


class _AlbumDraftStopOverride(_AlbumDraftOptions):
    latitude: Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)] | None = None
    longitude: Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)] | None = None
    hidden: bool | None = None

    @model_validator(mode="after")
    def validate_coordinates(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Breitengrad und Längengrad müssen zusammen angegeben werden.")
        return self


class _AlbumLayoutDraftBody(_AlbumDraftOptions):
    version: Literal[1]
    title: Annotated[str, Field(max_length=72)] | None = None
    subtitle: Annotated[str, Field(max_length=100)] | None = None
    format: (
        Literal[
            "a4",
            "portrait",
            "square",
            "square-210",
            "square-300",
            "book-landscape",
            "book-portrait",
            "book-spread",
            "custom",
        ]
        | None
    ) = None
    foldGuide: bool | None = None
    foldWidth: Annotated[int, Field(ge=4, le=30, multiple_of=2)] | None = None
    dimensions: _AlbumDraftDimensions | None = None
    dpi: Literal[150, 240, 300, 400] | None = None
    palette: Literal["sand", "coast", "ink"] | None = None
    accent: Literal["automatic", "rust", "ocean", "pine", "plum"] | None = None
    colors: _AlbumDraftColors | None = None
    formatting: _AlbumDraftFormatting | None = None
    contextPercent: Annotated[int, Field(ge=0, le=100)] | None = None
    markerScale: Annotated[int, Field(ge=70, le=140)] | None = None
    useViewport: bool | None = None
    viewportSnapshot: _AlbumDraftViewport | None = None
    source: _AlbumDraftSource | None = None
    transports: (
        dict[
            Annotated[str, Field(pattern=r"^[0-9]{1,19}:[0-9]{1,19}$")],
            Literal["car", "motorcycle", "train", "plane", "walk", "bike", "boat"],
        ]
        | None
    ) = None
    style: Literal["standard", "landscape", "satellite"] | None = None
    showNames: bool | None = None
    showPeriod: bool | None = None
    showStopsList: bool | None = None
    fullBleed: bool | None = None
    framing: _AlbumDraftFraming | None = None
    markerStyle: Literal["standard", "dots", "none"] | None = None
    showPlaceNames: bool | None = None
    showRoute: bool | None = None
    placeNames: (
        dict[
            Annotated[str, Field(pattern=r"^[0-9]{1,19}$")],
            Annotated[str, Field(max_length=60)],
        ]
        | None
    ) = None
    stopAnchors: (
        dict[_AlbumDraftStopId, Annotated[list[_AlbumDraftStopId], Field(min_length=1, max_length=8)]] | None
    ) = None
    stopOverrides: Annotated[dict[_AlbumDraftStopId, _AlbumDraftStopOverride], Field(max_length=512)] | None = None


_AlbumImageId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


class _AlbumPhotoSelectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_ids: list[_AlbumImageId] | None = None
    selection: _GeoSelectionBody | None = None
    expected_library_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None

    @model_validator(mode="after")
    def require_snapshot_ids(self):
        if self.expected_library_id is not None and (self.image_ids is None or self.selection is not None):
            raise ValueError("Ein festgelegter Bereich benötigt eine konkrete Fotoliste.")
        return self

    def photo_kwargs(self):
        return {
            "image_ids": self.image_ids,
            "selection": self.selection.to_selection() if self.selection is not None else None,
        }


class _AlbumCreateBody(_AlbumPhotoSelectionBody):
    name: str
    journey: _AlbumJourneyBody | None = None
    layout_draft: _AlbumLayoutDraftBody | None = None
    kind: albums.AlbumKind | None = None
    suggestion_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")] | None = None

    @model_validator(mode="after")
    def require_suggestion_selection(self):
        if self.suggestion_id is not None and not (self.kind and self.image_ids and self.expected_library_id):
            raise ValueError("Ein Albumvorschlag benötigt Fotos, eine Kategorie und die aktive Bibliothek.")
        return self


class _AlbumUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    cover_image_id: _AlbumImageId | None = None
    kind: albums.AlbumKind | None = None
    journey: _AlbumJourneyBody | None = None
    layout_draft: _AlbumLayoutDraftBody | None = None


class _AlbumRemovePhotosBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_ids: list[_AlbumImageId]


def _album_call(operation, *args, write=False, expected_library_id=None, **kwargs):
    generation = library.get_generation()
    # The database restore takes the same operation lock before it replaces
    # the library. A write cannot commit into a newly imported database.
    with library.write_lock if write else nullcontext():
        library.get_generation(generation)
        if expected_library_id is not None and expected_library_id != get_library_epoch():
            raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Wähle die Fotos erneut.")
        try:
            result = operation(*args, **kwargs)
        except albums.AlbumWriteBusyError as exc:
            raise HTTPException(
                status_code=503,
                detail="Die Bibliothek speichert gerade andere Änderungen. Versuche es gleich erneut.",
                headers={"Retry-After": "2"},
            ) from exc
        except albums.AlbumPhotosMissingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        library.get_generation(generation)
        if write:
            library.publish_active_cluster_change("albums_changed")
        return result


def _validate_album_id(album_id: str) -> None:
    validated_photo_selection(GeoPhotoSelection(album_id=album_id))


@router.get("")
def get_albums():
    return {"albums": _album_call(albums.list_albums)}


@router.post("/photo-selection")
def get_album_photo_selection(data: _GeoSelectionBody):
    epoch = get_library_epoch()
    ids = _album_call(albums.snapshot_album_photos, data.to_selection())
    if epoch != get_library_epoch():
        raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Wähle die Fotos erneut.")
    return {"image_ids": ids, "expected_library_id": epoch}


@router.get("/{album_id}")
def get_album(album_id: str):
    _validate_album_id(album_id)
    return _album_call(albums.get_album, album_id)


@router.post("", status_code=201)
def create_album(data: _AlbumCreateBody):
    return _album_call(
        albums.create_album,
        data.name,
        write=True,
        expected_library_id=data.expected_library_id,
        require_visible=data.expected_library_id is not None,
        **data.photo_kwargs(),
        kind=data.kind,
        suggestion_id=data.suggestion_id,
        journey=data.journey.metadata() if data.journey is not None else None,
        layout_draft=data.layout_draft.model_dump(exclude_none=True) if data.layout_draft is not None else None,
    )


@router.patch("/{album_id}")
def update_album(album_id: str, data: _AlbumUpdateBody):
    _validate_album_id(album_id)
    changes = data.model_dump(exclude_unset=True)
    if "name" in changes and data.name is None:
        raise HTTPException(status_code=422, detail="Gib einen Albumname an.")
    if data.journey is not None:
        changes["journey"] = data.journey.metadata()
    if data.layout_draft is not None:
        changes["layout_draft"] = data.layout_draft.model_dump(exclude_none=True)
    return _album_call(albums.update_album, album_id, changes, write=True)


@router.delete("/{album_id}")
def delete_album(album_id: str):
    _validate_album_id(album_id)
    _album_call(albums.delete_album, album_id, write=True)
    return {"status": "deleted"}


@router.post("/{album_id}/photos")
def add_album_photos(album_id: str, data: _AlbumPhotoSelectionBody):
    _validate_album_id(album_id)
    return _album_call(
        albums.add_album_photos,
        album_id,
        write=True,
        expected_library_id=data.expected_library_id,
        require_visible=data.expected_library_id is not None,
        **data.photo_kwargs(),
    )


@router.delete("/{album_id}/photos")
def remove_album_photos(album_id: str, data: _AlbumRemovePhotosBody):
    _validate_album_id(album_id)
    return _album_call(albums.remove_album_photos, album_id, data.image_ids, write=True)
