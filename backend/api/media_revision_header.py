"""Announce the library media token on every JSON API response.

A pure ASGI middleware (no ``BaseHTTPMiddleware``, which buffers and wraps
streaming responses): it only looks at ``http.response.start`` and adds
``X-Media-Revision`` to JSON responses below ``/api/``. Event streams, files,
thumbnails and crops pass through untouched. The token comes from the
in-memory cache in ``services.media_revision``; write requests ask for a fresh
value, so the response of a change that moved a face box already names the new
token. Reading the token is best effort: when it is unknown (restore,
migration, recovery) the header is left out and nothing fails.
"""

from __future__ import annotations

import logging
from typing import Awaitable, Callable

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..services.media_revision import MEDIA_REVISION_HEADER, media_token

logger = logging.getLogger("face_manager.media_revision")

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
TokenSource = Callable[..., Awaitable[str | None]]


class MediaRevisionHeaderMiddleware:
    """Add the current media token to JSON API responses."""

    def __init__(self, app: ASGIApp, read_token: TokenSource = media_token) -> None:
        self.app = app
        self.read_token = read_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        fresh = scope.get("method", "GET").upper() not in _READ_METHODS

        async def send_with_token(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if headers.get("content-type", "").startswith("application/json"):
                    try:
                        token = await self.read_token(fresh=fresh)
                    except Exception:  # noqa: BLE001 - the header is optional
                        logger.debug("Media token unavailable", exc_info=True)
                        token = None
                    if token:
                        headers[MEDIA_REVISION_HEADER] = token
            await send(message)

        await self.app(scope, receive, send_with_token)


def install_media_revision_header(application, read_token: TokenSource = media_token) -> None:
    """Register the middleware on ``application`` (call before the app starts)."""
    application.add_middleware(MediaRevisionHeaderMiddleware, read_token=read_token)
