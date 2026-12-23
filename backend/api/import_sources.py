"""HTTP endpoints for managing the folders a library can scan."""

from contextlib import contextmanager
import os
import sqlite3

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ..db.errors import sqlite_is_busy
from ..services.desktop import normalize_import_folder_path, to_display_path
from ..services.location_aliases import canonical_source_path
from ..services.library_epoch import get_library_epoch
from . import library


class _LibraryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    library_id: str


class _FolderRequest(_LibraryRequest):
    folder_path: str = Field(min_length=1)
    confirm: bool = False


class _SourceSettings(_LibraryRequest):
    auto_scan: bool | None = None
    auto_import: bool | None = None


class _ScanRequest(_LibraryRequest):
    import_new: bool = False


class _SourceExclusion(_LibraryRequest):
    relative_path: str = Field(min_length=1, max_length=4096)
    excluded: bool


class _CatalogVisibilityRequest(_LibraryRequest):
    relative_path: str = Field(min_length=1, max_length=4096)
    hidden: bool


class _CatalogVisibilityPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_revision: int = Field(ge=0)
    relative_path: str = Field(min_length=1, max_length=4096)
    hidden: bool
    locations: int = Field(ge=0)
    photos: int = Field(ge=0)
    photos_with_other_locations: int = Field(ge=0)


class _CatalogVisibilityConfirmation(_LibraryRequest):
    expected: _CatalogVisibilityPreview


class _ResolutionRequest(_LibraryRequest):
    original_path: str = Field(min_length=1)
    new_path: str = Field(min_length=1)


def normalized_source_path(path: str) -> str:
    if "\0" in path or not path.strip():
        raise HTTPException(status_code=422, detail="Wähle einen Bilderordner aus.")
    return os.path.abspath(normalize_import_folder_path(path))


def existing_source_path(path: str) -> str:
    """Validate a folder a person adds and resolve symlink aliases of it."""
    normalized = normalized_source_path(path)
    if not normalized.startswith(("\\\\", "//")) and not os.path.isdir(normalized):
        raise HTTPException(
            status_code=422,
            detail=f"Der Ordner existiert nicht oder ist nicht erreichbar: {to_display_path(normalized)}",
        )
    return canonical_source_path(normalized)


@contextmanager
def _edit(library_id: str):
    generation = library.get_generation()
    with library.write_lock:
        library.get_generation(generation)
        if library_id != get_library_epoch():
            raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Lade die Ordnerliste neu.")
        try:
            yield
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Dieser Ordner wird bereits verwaltet.") from exc
        except sqlite3.OperationalError as exc:
            if not sqlite_is_busy(exc):
                raise
            raise HTTPException(
                status_code=503,
                detail="Die Bibliothek speichert gerade andere Änderungen. Versuche es gleich erneut.",
                headers={"Retry-After": "2"},
            ) from exc


def create_import_sources_router(sources, display_platform):
    router = APIRouter(prefix="/api/import-sources")

    def display(source: dict, request: Request) -> dict:
        if display_platform(request) == "windows":
            source["folder_path"] = to_display_path(source["folder_path"])
            if source["pending_path"]:
                source["pending_path"] = to_display_path(source["pending_path"])
            for choice in source["conflict_candidates"]:
                choice["original_path"] = to_display_path(choice["original_path"])
                choice["candidate_paths"] = [to_display_path(path) for path in choice["candidate_paths"]]
        return source

    @router.get("")
    def list_sources(request: Request, response: Response, include_folders: bool = False):
        generation = library.get_generation()
        identity = get_library_epoch()
        entries = sources.list(include_folders=include_folders)
        library.get_generation(generation)
        response.headers["Cache-Control"] = "no-store"
        return {"library_id": identity, "sources": [display(entry, request) for entry in entries]}

    @router.post("", status_code=201)
    def register_source(body: _FolderRequest, request: Request):
        folder_path = existing_source_path(body.folder_path)
        with _edit(body.library_id):
            return display(sources.register(folder_path), request)

    @router.patch("/{source_id}")
    def update_source(source_id: str, body: _SourceSettings, request: Request):
        with _edit(body.library_id):
            return display(sources.update(source_id, auto_scan=body.auto_scan, auto_import=body.auto_import), request)

    @router.patch("/{source_id}/exclusions")
    def update_source_exclusion(source_id: str, body: _SourceExclusion, request: Request):
        with _edit(body.library_id):
            return display(sources.set_exclusion(source_id, body.relative_path, excluded=body.excluded), request)

    @router.post("/{source_id}/catalog-visibility/preview")
    def preview_catalog_visibility(source_id: str, body: _CatalogVisibilityRequest):
        with _edit(body.library_id):
            return sources.catalog_visibility(source_id, body.relative_path, hidden=body.hidden)

    @router.patch("/{source_id}/catalog-visibility")
    def confirm_catalog_visibility(source_id: str, body: _CatalogVisibilityConfirmation, request: Request):
        expected = body.expected
        with _edit(body.library_id):
            return display(
                sources.catalog_visibility(
                    source_id,
                    expected.relative_path,
                    hidden=expected.hidden,
                    expected=expected.model_dump(),
                ),
                request,
            )

    @router.delete("/{source_id}", status_code=204)
    def remove_source(source_id: str, library_id: str):
        with _edit(library_id):
            sources.remove(source_id)
        return Response(status_code=204)

    @router.post("/{source_id}/scan", status_code=202)
    def scan_source(source_id: str, body: _ScanRequest, request: Request):
        with _edit(body.library_id):
            return display(sources.schedule(source_id, import_new=body.import_new), request)

    @router.post("/{source_id}/relink", status_code=202)
    def relink_source(source_id: str, body: _FolderRequest, request: Request):
        folder_path = canonical_source_path(normalized_source_path(body.folder_path))
        with _edit(body.library_id):
            return display(sources.relink(source_id, folder_path, confirm=body.confirm), request)

    @router.delete("/{source_id}/relink")
    def cancel_source_preview(source_id: str, library_id: str, request: Request):
        with _edit(library_id):
            return display(sources.cancel_preview(source_id), request)

    @router.post("/{source_id}/resolve", status_code=202)
    def resolve_source(source_id: str, body: _ResolutionRequest, request: Request):
        with _edit(body.library_id):
            return display(
                sources.resolve(
                    source_id,
                    normalized_source_path(body.original_path),
                    normalized_source_path(body.new_path),
                ),
                request,
            )

    return router
