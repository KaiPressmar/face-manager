"""Opt-in gzip for large JSON list responses.

An app-wide GZipMiddleware would also wrap images, ranges, SSE and streamed
originals, so routers call these helpers for the few large JSON bodies only.
The compressed bytes are built once next to the identity body (and cached with
it), the gzip variant gets its own ETag, and every answer says it varies by
Accept-Encoding so caches never mix the two.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from typing import NamedTuple

from fastapi import Request, Response

GZIP_LEVEL = 4
# Below this size the header overhead outweighs the saving.
GZIP_MIN_BYTES = 1024
_GZIP_SUFFIX = "-gz"


class EncodedBody(NamedTuple):
    """An encoded JSON body, its ETag and, when worthwhile, its gzip form."""

    etag: str
    body: bytes
    gzipped: bytes | None = None


def encode_json_bytes(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def gzip_bytes(body: bytes) -> bytes | None:
    """Compress deterministically (mtime=0); None when the body is too small to bother."""
    if len(body) < GZIP_MIN_BYTES:
        return None
    return gzip.compress(body, GZIP_LEVEL, mtime=0)


def encode_body(body: bytes) -> EncodedBody:
    etag = f'"{hashlib.blake2b(body, digest_size=16).hexdigest()}"'
    return EncodedBody(etag, body, gzip_bytes(body))


def encode_json(payload) -> EncodedBody:
    """Encode once per state: identity body, ETag and gzip form."""
    return encode_body(encode_json_bytes(payload))


def gzip_etag(etag: str) -> str:
    return f'{etag[:-1]}{_GZIP_SUFFIX}"' if etag.endswith('"') else f"{etag}{_GZIP_SUFFIX}"


def accepts_gzip(request: Request) -> bool:
    """True when Accept-Encoding allows gzip (explicitly or via a non-zero wildcard)."""
    quality: dict[str, float] = {}
    for part in request.headers.get("accept-encoding", "").split(","):
        name, _, params = part.partition(";")
        name = name.strip().lower()
        if not name:
            continue
        value = 1.0
        for param in params.split(";"):
            key, _, raw = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    value = float(raw)
                except ValueError:
                    value = 0.0
        quality[name] = value
    return quality.get("gzip", quality.get("x-gzip", quality.get("*", 0.0))) > 0


def _tags(header: str) -> set[str]:
    return {candidate.strip().removeprefix("W/") for candidate in header.split(",")}


def json_response(request: Request, encoded: EncodedBody, headers: dict[str, str] | None = None) -> Response:
    """Answer with the identity or gzip body; If-None-Match accepts either tag."""
    use_gzip = encoded.gzipped is not None and accepts_gzip(request)
    etag = gzip_etag(encoded.etag) if use_gzip else encoded.etag
    out = {"ETag": etag, "Cache-Control": "no-cache", "Vary": "Accept-Encoding", **(headers or {})}
    if _tags(request.headers.get("if-none-match", "")) & {encoded.etag, gzip_etag(encoded.etag)}:
        return Response(status_code=304, headers=out)
    if use_gzip:
        out["Content-Encoding"] = "gzip"
        return Response(content=encoded.gzipped, media_type="application/json", headers=out)
    return Response(content=encoded.body, media_type="application/json", headers=out)


def compressed_json_response(request: Request, payload, headers: dict[str, str] | None = None) -> Response:
    """Encode a per-request payload (no ETag) and gzip it when the client accepts it."""
    body = encode_json_bytes(payload)
    out = {"Vary": "Accept-Encoding", **(headers or {})}
    compressed = gzip_bytes(body) if accepts_gzip(request) else None
    if compressed is not None:
        out["Content-Encoding"] = "gzip"
        body = compressed
    return Response(content=body, media_type="application/json", headers=out)
