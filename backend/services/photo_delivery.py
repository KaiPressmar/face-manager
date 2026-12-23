"""Serve verified originals and browser-compatible still images."""

import os
import re
from io import BytesIO
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from PIL import Image
from starlette.concurrency import run_in_threadpool

from .photo_identity import RegisteredPhotoChanged, file_identity
from .preview_cache import get_image_geometry, orient_image

_PHOTO_MEDIA_TYPES = {
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".jfif": "image/jpeg",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mp4": "video/mp4",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".webp": "image/webp",
    ".webm": "video/webm",
}
_CONVERT_FOR_BROWSER = {".avif", ".bmp", ".gif", ".tif", ".tiff"}
_BROWSER_MAX_SIDE = 4096
_BROWSER_MAX_DECODE_PIXELS = 64_000_000


def browser_photo_response(path, source, info) -> Response | None:
    """Render a still from the same open, verified file used for original delivery."""
    suffix = Path(path).suffix.lower()
    if suffix not in _CONVERT_FOR_BROWSER and suffix != ".webp":
        return None

    try:
        with Image.open(source) as image:
            orientation, width, height = get_image_geometry(image)
            if suffix == ".webp" and orientation == 1 and not getattr(image, "is_animated", False):
                source.seek(0)
                return None
            if width * height > _BROWSER_MAX_DECODE_PIXELS:
                raise ValueError("Das Foto ist zu groß für die Browseransicht.")

            has_alpha = "A" in image.getbands() or "transparency" in image.info
            profile = image.info.get("icc_profile") if image.mode in {"RGB", "RGBA"} else None
            with image.convert("RGBA" if has_alpha else "RGB") as pixels, BytesIO() as output:
                pixels.thumbnail((_BROWSER_MAX_SIDE,) * 2, Image.Resampling.LANCZOS)
                upright = orient_image(pixels, orientation)
                try:
                    if has_alpha:
                        upright.save(output, format="PNG", icc_profile=profile)
                    else:
                        upright.save(output, format="JPEG", quality=92, icc_profile=profile)
                    body = output.getvalue()
                finally:
                    if upright is not pixels:
                        upright.close()
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        if file_identity(os.fstat(source.fileno())) != file_identity(info):
            raise RegisteredPhotoChanged("Die Originaldatei wurde während der Prüfung geändert.") from error
        raise HTTPException(422, "Das Foto konnte nicht für die Browseransicht geöffnet werden.") from error

    if file_identity(os.fstat(source.fileno())) != file_identity(info):
        raise RegisteredPhotoChanged("Die Originaldatei wurde während der Prüfung geändert.")
    return Response(
        body,
        media_type="image/png" if has_alpha else "image/jpeg",
        headers={"Cache-Control": "private, no-store"},
    )


def _original_photo_range(value: str, size: int) -> tuple[int, int] | None:
    # A single range covers progressive image reads and resumed downloads.
    # For multiple ranges, the HTTP server can send the complete resource.
    if "," in value:
        return None
    match = re.fullmatch(r"bytes\s*=\s*([0-9]*)\s*-\s*([0-9]*)", value.strip())
    if match is None or not any(match.groups()):
        raise HTTPException(status_code=400, detail="Der angeforderte Dateibereich ist ungültig.")
    first, last = match.groups()
    try:
        start = int(first) if first else max(0, size - int(last))
        stop = min(size, int(last) + 1) if first and last else size
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Der angeforderte Dateibereich ist ungültig.") from exc
    if start >= size:
        raise HTTPException(
            status_code=416,
            detail="Der angeforderte Dateibereich liegt außerhalb des Fotos.",
            headers={"Content-Range": f"bytes */{size}"},
        )
    if stop <= start:
        raise HTTPException(status_code=400, detail="Der angeforderte Dateibereich ist ungültig.")
    return start, stop


class OriginalPhotoResponse(StreamingResponse):
    def __init__(self, path, source, info, request):
        self._source = source
        self._identity = file_identity(info)
        media_type = _PHOTO_MEDIA_TYPES.get(Path(path).suffix.lower())
        headers = dict(FileResponse(path, stat_result=info, media_type=media_type).headers)
        headers["cache-control"] = "private, no-store"
        headers["accept-ranges"] = "bytes"
        start, stop = 0, info.st_size
        status_code = 200
        if request is not None and (range_header := request.headers.get("range")):
            if_range = request.headers.get("if-range")
            if if_range is None or if_range in (headers["etag"], headers["last-modified"]):
                requested = _original_photo_range(range_header, info.st_size)
                if requested is not None:
                    start, stop = requested
                    status_code = 206
                    headers["content-range"] = f"bytes {start}-{stop - 1}/{info.st_size}"
                    headers["content-length"] = str(stop - start)
        super().__init__(
            self._chunks(start, stop),
            status_code=status_code,
            headers=headers,
        )

    def _chunks(self, start: int, stop: int):
        if start:
            self._source.seek(start)
        while start < stop:
            chunk = self._source.read(min(256 * 1024, stop - start))
            if not chunk or not self._unchanged():
                raise OSError("Die Originaldatei wurde während der Übertragung geändert.")
            start += len(chunk)
            yield chunk

    def _unchanged(self) -> bool:
        return file_identity(os.fstat(self._source.fileno())) == self._identity

    async def __call__(self, scope, receive, send):
        try:
            if await run_in_threadpool(self._unchanged):
                await super().__call__(scope, receive, send)
            else:
                await JSONResponse(
                    {"detail": "Die Originaldatei wurde während der Prüfung geändert."},
                    status_code=409,
                )(scope, receive, send)
        finally:
            self._source.close()
