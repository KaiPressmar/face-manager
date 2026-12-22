"""Desktop-owned sharing and device authorization over a local WebTransport listener."""

import asyncio
import ctypes
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import sys
import threading
import time
from collections import deque
from concurrent.futures import TimeoutError as ControlTimeout
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

import psutil
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .api import library
from .lan_transport import TransportSession, start_transport

logger = logging.getLogger(__name__)

_PRIVATE_NETWORKS = tuple(ipaddress.IPv4Network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_TARGET = re.compile(
    r"#/(?:bilder(?:/foto/[1-9][0-9]{0,17})?|"
    r"gesichter-pruefen/(?:verzeichnis|person/[1-9][0-9]{0,17})|weltkarte(?:/foto/[1-9][0-9]{0,17})?)"
)
_BOOTSTRAP = "https://kaipressmar.github.io/face-manager/"
_SHARE_SECONDS = 3600
_INVITE_SECONDS = 300
_PRESENCE_SECONDS = 40
_MAX_DEVICES = 5
_RESPONSE_LIMIT = 2 * 1024 * 1024
_PAIR_ATTEMPT_WINDOW = 60
_PAIR_ATTEMPTS_PER_ADDRESS = 10
_PAIR_ATTEMPTS_TOTAL = 60
_PAIR_PATHS = {
    "/api/lan/pair": {"GET", "POST"},
    "/api/lan/resume": {"POST"},
    "/api/lan/session": {"GET", "DELETE"},
}


def _private_interface(interface: ipaddress.IPv4Interface) -> bool:
    return any(interface.network.subnet_of(network) for network in _PRIVATE_NETWORKS) and interface.ip not in (
        interface.network.network_address,
        interface.network.broadcast_address,
    )


def _interfaces() -> list[ipaddress.IPv4Interface]:
    interfaces = []
    stats = psutil.net_if_stats()
    for name, addresses in psutil.net_if_addrs().items():
        if name not in stats or not stats[name].isup:
            continue
        for address in addresses:
            if address.family == socket.AF_INET and address.netmask:
                with suppress(ValueError):
                    interface = ipaddress.IPv4Interface(f"{address.address}/{address.netmask}")
                    if _private_interface(interface) and interface not in interfaces:
                        interfaces.append(interface)
    return interfaces


def _routed_ipv4() -> str | None:
    with suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        # UDP connect chooses a local route without transmitting a datagram.
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]
    return None


@dataclass(frozen=True)
class LanConfig:
    interface: ipaddress.IPv4Interface
    bootstrap_url: str = _BOOTSTRAP
    port: int = 0

    @property
    def origin(self) -> str:
        value = urlsplit(self.bootstrap_url)
        local_test = value.scheme == "http" and value.hostname == "127.0.0.1"
        if (
            (value.scheme != "https" and not local_test)
            or not value.hostname
            or value.username
            or value.password
            or value.query
            or value.fragment
        ):
            raise ValueError("Die Verbindungsseite braucht eine feste HTTPS-Adresse.")
        return f"{value.scheme}://{value.netloc}"

    @classmethod
    def from_network(cls) -> "LanConfig":
        interfaces = _interfaces()
        bind = os.environ.get("FACE_MANAGER_LAN_BIND", "").strip()
        if bind:
            try:
                requested = ipaddress.IPv4Interface(bind)
            except ValueError as exc:
                raise ValueError("Die konfigurierte lokale IPv4-Adresse ist ungültig.") from exc
            for interface in interfaces:
                if interface.ip == requested.ip and ("/" not in bind or interface == requested):
                    return cls(interface)
            raise ValueError("Die konfigurierte Adresse gehört zu keiner aktiven privaten Netzwerkverbindung.")
        if len(interfaces) == 1:
            return cls(interfaces[0])
        if interfaces:
            preferred = _routed_ipv4()
            for interface in interfaces:
                if str(interface.ip) == preferred:
                    return cls(interface)
            raise ValueError("Die passende Netzwerkverbindung konnte nicht automatisch ermittelt werden.")
        raise ValueError("Keine aktive private IPv4-Netzwerkverbindung gefunden.")


@dataclass
class _Invitation:
    token: str
    target: str
    expires: float


@dataclass
class _Pending:
    id: str
    name: str
    code: str
    target: str
    expires: float
    state: str = "pending"


@dataclass
class _Device:
    id: str
    name: str
    target: str
    last_seen: float
    connection: TransportSession
    resume_token: str


class _TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=43, max_length=43, pattern=r"^[a-zA-Z0-9_-]+$")


def _iso(timestamp: float) -> str:
    # Wall-clock corrections update the displayed time without extending a session.
    return datetime.fromtimestamp(time.time() + timestamp - time.monotonic(), timezone.utc).isoformat(
        timespec="seconds"
    )


def _device_name(agent: str) -> str:
    if "iPhone" in agent:
        platform = "iPhone"
    elif "iPad" in agent or ("Macintosh" in agent and "Mobile/" in agent):
        platform = "iPad"
    elif "Android" in agent:
        platform = "Android"
    elif "Windows" in agent:
        platform = "Windows"
    elif "Linux" in agent:
        platform = "Linux"
    else:
        platform = "unbekanntem Gerät"
    if "Edg" in agent:
        browser = "Edge"
    elif "Chrome" in agent or "CriOS" in agent:
        browser = "Chrome"
    elif "Firefox" in agent or "FxiOS" in agent:
        browser = "Firefox"
    elif "Safari" in agent:
        browser = "Safari"
    else:
        browser = "Browser"
    return f"{browser} auf {platform}"


def _suspend_offset() -> float:
    """Measure accumulated suspend time independently of wall-clock changes."""
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
    if sys.platform == "win32":
        kernel = ctypes.windll.kernel32
        uptime = ctypes.c_ulonglong()
        kernel.GetTickCount64.restype = ctypes.c_ulonglong
        if kernel.QueryUnbiasedInterruptTime(ctypes.byref(uptime)):
            return kernel.GetTickCount64() / 1000 - uptime.value / 10_000_000
    return time.time() - time.monotonic()


class LanAccess:
    """Manage desktop invitations and browser sessions on the primary event loop."""

    def __init__(
        self,
        mobile_router: APIRouter,
        *,
        config: LanConfig | None = None,
    ) -> None:
        self._configured = config
        self._config = config
        self._lock = threading.RLock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._control: asyncio.Lock | None = None
        self._server = None
        self._watch_task: asyncio.Task | None = None
        self._pin = ""
        self._expires = 0.0
        self._generation: int | None = None
        self._suspend_offset = 0.0
        self._invitation: _Invitation | None = None
        self._pending: dict[str, _Pending] = {}
        self._devices: dict[str, _Device] = {}
        self._pair_attempts: deque[tuple[float, str]] = deque()
        for route in mobile_router.routes:
            if not route.path.startswith("/api/lan/library/"):
                raise ValueError("Mobile data router must stay under /api/lan/library/.")
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
        app.state.lan_access = self
        app.include_router(mobile_router)
        app.add_api_route("/api/lan/pair", self._pair, methods=["POST"])
        app.add_api_route("/api/lan/pair", self._pair_status, methods=["GET"])
        app.add_api_route("/api/lan/resume", self._resume, methods=["POST"])
        app.add_api_route("/api/lan/session", self._session, methods=["GET"])
        app.add_api_route("/api/lan/session", self._disconnect, methods=["DELETE"])
        self._app = app

    async def attach(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._control = asyncio.Lock()

    async def close(self) -> None:
        try:
            await self._stop()
        finally:
            self._loop = None

    def is_active(self) -> bool:
        with self._lock:
            return self._active_locked()

    def status(self) -> dict:
        with self._lock:
            active = self._active_locked()
            result = {"available": self._loop is not None, "active": active}
            if not active:
                return result
            now = time.monotonic()
            result["expiresAt"] = _iso(self._expires)
            if self._invitation and self._invitation.expires > now:
                fragment = urlencode(
                    {
                        "einladung": self._invitation.token,
                        "host": str(self._config.interface.ip),
                        "port": self._server.port,
                        "pin": self._pin,
                    }
                )
                result["invitation"] = {
                    "url": f"{self._config.bootstrap_url}#{fragment}",
                    "expiresAt": _iso(self._invitation.expires),
                }
            result["pending"] = [
                {"id": item.id, "name": item.name, "code": item.code}
                for item in self._pending.values()
                if item.state == "pending" and item.expires > now
            ]
            result["devices"] = [
                {
                    "id": device.id,
                    "name": device.name,
                    "connected": not device.connection.closed and now - device.last_seen < _PRESENCE_SECONDS,
                    "lastSeenAt": _iso(device.last_seen),
                }
                for device in self._devices.values()
            ]
            return result

    def start(self, target: str | None = None) -> dict:
        return self._run_control(self._start, target)

    def stop(self) -> dict:
        return self._run_control(self._stop)

    def invite(self, target: str | None = None) -> dict:
        with self._lock:
            if self._active_locked():
                self._create_invitation_locked(target)
            return self.status()

    def approve(self, id: str) -> dict:
        with self._lock:
            self._prune_pending_locked()
            pending = self._find_pending_locked(id)
            if pending:
                slots = len(self._devices) + sum(item.state == "approved" for item in self._pending.values())
                if slots >= _MAX_DEVICES:
                    return {**self.status(), "error": "Es können höchstens fünf Browser verbunden sein."}
                pending.state = "approved"
            return self.status()

    def reject(self, id: str) -> dict:
        with self._lock:
            pending = self._find_pending_locked(id)
            if pending:
                pending.state = "rejected"
            return self.status()

    def revoke(self, id: str) -> dict:
        with self._lock:
            self._revoke_locked(id)
            return self.status()

    def rename(self, id: str, name: str) -> dict:
        with self._lock:
            device = self._devices.get(id)
            clean = " ".join(name.split())[:60]
            if device and clean:
                device.name = clean
            return self.status()

    def invalidate_library(self) -> None:
        """Fence new reads and writes immediately when the host changes library."""
        with self._lock:
            self._invalidate_locked()

    def authorized(self, request: Request) -> bool:
        with self._lock:
            return self._device_locked(request.state.lan_transport) is not None

    @contextmanager
    def write_session(self, request: Request):
        """Hold the authorization fence from the final check through commit."""
        with self._lock:
            if not self.authorized(request):
                raise HTTPException(401, "Die Gerätefreigabe ist beendet.")
            yield

    def connection_closed(self, connection: TransportSession) -> None:
        with self._lock:
            connection.closed = True
            connection.disconnect = None
            if connection.pending_token:
                self._pending.pop(connection.pending_token, None)
                connection.pending_token = None

    def _run_control(self, operation, *args) -> dict:
        loop = self._loop
        if loop is None or not loop.is_running():
            return {**self.status(), "error": "Der Gerätezugang ist noch nicht verfügbar."}
        future = asyncio.run_coroutine_threadsafe(operation(*args), loop)
        try:
            return future.result(timeout=12)
        except ControlTimeout:
            future.cancel()
            return {**self.status(), "error": "Die Gerätefreigabe hat nicht rechtzeitig geantwortet."}

    def _active_locked(self) -> bool:
        if not self._expires:
            return False
        try:
            return (
                time.monotonic() < self._expires
                and abs(_suspend_offset() - self._suspend_offset) < 0.8
                and library.get_generation(self._generation) == self._generation
            )
        except HTTPException:
            return False

    def _invalidate_locked(self) -> None:
        self._expires = 0.0
        self._invitation = None
        self._pending.clear()
        self._pair_attempts.clear()
        for id in list(self._devices):
            self._revoke_locked(id)

    def _close_connection_locked(self, connection: TransportSession) -> None:
        disconnect = connection.disconnect
        self.connection_closed(connection)
        connection.device_id = None
        if disconnect and self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(disconnect)

    def _revoke_locked(self, id: str) -> None:
        device = self._devices.pop(id, None)
        if device:
            self._close_connection_locked(device.connection)

    def _find_pending_locked(self, id: str) -> _Pending | None:
        if self._active_locked():
            for pending in self._pending.values():
                if pending.id == id and pending.state == "pending" and pending.expires > time.monotonic():
                    return pending
        return None

    def _device_locked(self, connection: TransportSession) -> _Device | None:
        if connection.closed or not connection.device_id or not self._active_locked():
            return None
        device = self._devices.get(connection.device_id)
        return device if device and device.connection is connection else None

    def _create_invitation_locked(self, target: str | None) -> None:
        target = target if target and _TARGET.fullmatch(target) else "#/bilder"
        self._invitation = _Invitation(
            secrets.token_urlsafe(32), target, min(self._expires, time.monotonic() + _INVITE_SECONDS)
        )

    async def _start(self, target: str | None) -> dict:
        async with self._control:
            if self.is_active():
                return self.invite(target)
            await self._stop_listener()
            try:
                config = self._configured or LanConfig.from_network()
            except ValueError as exc:
                return {**self.status(), "error": str(exc)}
            except OSError:
                return {**self.status(), "error": "Die Netzwerkverbindungen konnten nicht gelesen werden."}
            try:
                generation = library.get_generation()
                self._config = config
                self._server, self._pin = await start_transport(self, config.interface, config.port, config.origin)
                with self._lock:
                    library.get_generation(generation)
                    self._generation = generation
                    self._suspend_offset = _suspend_offset()
                    self._expires = time.monotonic() + _SHARE_SECONDS
                    self._create_invitation_locked(target)
                self._watch_task = asyncio.create_task(self._watch_listener())
            except asyncio.CancelledError:
                await self._stop_listener()
                raise
            except (HTTPException, OSError, RuntimeError, ValueError) as exc:
                logger.warning("LAN listener could not start (%s)", type(exc).__name__)
                await self._stop_listener()
                return {**self.status(), "error": "Die Freigabe konnte nicht starten. Prüfe die Netzwerkverbindung."}
            return self.status()

    async def _watch_listener(self) -> None:
        while True:
            await asyncio.sleep(1)
            with self._lock:
                self._prune_pending_locked()
                active = self._active_locked()
            if not active or not self._address_bound():
                # The watcher must not await its own cancellation during stop.
                self._watch_task = None
                await self._stop()
                return

    def _address_bound(self) -> bool:
        if self._configured is not None:
            return True
        try:
            return self._config.interface in _interfaces()
        except OSError:
            return False

    async def _stop(self) -> dict:
        if self._control is not None:
            async with self._control:
                await self._stop_listener()
        return self.status()

    async def _stop_listener(self) -> None:
        with self._lock:
            self._invalidate_locked()
        if self._watch_task is not None:
            self._watch_task.cancel()
            await asyncio.gather(self._watch_task, return_exceptions=True)
            self._watch_task = None
        if self._server is not None:
            server, self._server = self._server, None
            try:
                server.end_sessions()
                # Admission is already stopped. Let the encrypted notice leave
                # the socket before closing it.
                await asyncio.sleep(0.15)
            finally:
                server.close()

    def _prune_pending_locked(self) -> None:
        now = time.monotonic()
        for token, pending in list(self._pending.items()):
            if pending.expires <= now:
                self._pending.pop(token)

    def _accept_pair_attempt_locked(self, peer: str) -> bool:
        now = time.monotonic()
        while self._pair_attempts and now - self._pair_attempts[0][0] >= _PAIR_ATTEMPT_WINDOW:
            self._pair_attempts.popleft()
        if (
            len(self._pair_attempts) >= _PAIR_ATTEMPTS_TOTAL
            or sum(address == peer for _, address in self._pair_attempts) >= _PAIR_ATTEMPTS_PER_ADDRESS
        ):
            return False
        self._pair_attempts.append((now, peer))
        return True

    def _pair(self, data: _TokenRequest, request: Request) -> dict:
        connection = request.state.lan_transport
        with self._lock:
            self._prune_pending_locked()
            if not self._accept_pair_attempt_locked(connection.peer):
                raise HTTPException(429, "Zu viele Verbindungsversuche.")
            invite = self._invitation
            if (
                connection.closed
                or not self._active_locked()
                or invite is None
                or invite.expires <= time.monotonic()
                or not secrets.compare_digest(data.token, invite.token)
            ):
                raise HTTPException(401, "Die Einladung ist abgelaufen.")
            if connection.pending_token or connection.device_id or len(self._pending) >= _MAX_DEVICES:
                raise HTTPException(429, "Es warten bereits mehrere Geräte auf eine Bestätigung.")
            pending = _Pending(
                secrets.token_urlsafe(12),
                _device_name(connection.user_agent),
                f"{secrets.randbelow(1_000_000):06d}",
                invite.target,
                invite.expires,
            )
            pending_token = secrets.token_urlsafe(24)
            self._pending[pending_token] = pending
            connection.pending_token = pending_token
            self._invitation = None
            return {"state": "pending", "code": pending.code}

    def _pair_status(self, request: Request) -> dict:
        connection = request.state.lan_transport
        with self._lock:
            self._prune_pending_locked()
            pending = self._pending.get(connection.pending_token)
            if pending is None or connection.closed or not self._active_locked():
                raise HTTPException(401, "Die Einladung ist abgelaufen.")
            if pending.state == "pending":
                return {"state": "pending", "code": pending.code}
            del self._pending[connection.pending_token]
            connection.pending_token = None
            if pending.state == "rejected":
                raise HTTPException(403, "Der Computer hat die Verbindung abgelehnt.")
            device = _Device(
                secrets.token_urlsafe(12),
                pending.name,
                pending.target,
                time.monotonic(),
                connection,
                secrets.token_urlsafe(32),
            )
            self._devices[device.id] = device
            connection.device_id = device.id
            return {**self._session_result(device), "resumeToken": device.resume_token}

    def _resume(self, data: _TokenRequest, request: Request) -> dict:
        connection = request.state.lan_transport
        with self._lock:
            if not self._accept_pair_attempt_locked(connection.peer):
                raise HTTPException(429, "Zu viele Verbindungsversuche.")
            if connection.closed or connection.pending_token or connection.device_id or not self._active_locked():
                raise HTTPException(401, "Die Gerätefreigabe ist beendet.")
            device = next(
                (
                    device
                    for device in self._devices.values()
                    if secrets.compare_digest(data.token, device.resume_token)
                ),
                None,
            )
            if device is None:
                raise HTTPException(401, "Die Gerätefreigabe ist beendet.")
            self._close_connection_locked(device.connection)
            device.connection = connection
            device.last_seen = time.monotonic()
            device.resume_token = secrets.token_urlsafe(32)
            connection.device_id = device.id
            return {**self._session_result(device), "resumeToken": device.resume_token}

    def _session_result(self, device: _Device) -> dict:
        return {"state": "authorized", "target": device.target, "expiresAt": _iso(self._expires)}

    def _session(self, request: Request) -> dict:
        with self._lock:
            device = self._device_locked(request.state.lan_transport)
            if device is None:
                raise HTTPException(401, "Die Gerätefreigabe ist beendet.")
            device.last_seen = time.monotonic()
            return self._session_result(device)

    def _disconnect(self, request: Request) -> Response:
        connection = request.state.lan_transport
        with self._lock:
            device = self._device_locked(connection)
            if device is None:
                raise HTTPException(401, "Die Gerätefreigabe ist beendet.")
            del self._devices[device.id]
            # Leave the encrypted stream open long enough to acknowledge logout.
            connection.device_id = None
        return Response(status_code=204)

    async def dispatch(self, connection: TransportSession, method: str, target: str, payload: dict | None):
        """Deliver limited, connection-bound requests to the in-process API."""
        path, _, query = target.partition("?")
        if (
            method not in {"GET", "POST", "PUT", "DELETE"}
            or not path.isascii()
            or not query.isascii()
            or re.fullmatch(r"/api/lan/[a-z0-9/-]+", path) is None
            or len(target) > 1024
        ):
            return _error(404)
        private = path.startswith("/api/lan/library/")
        if not private and method not in _PAIR_PATHS.get(path, set()):
            return _error(404)
        with self._lock:
            if not self._active_locked() or connection.closed:
                return _error(401)
            device = self._device_locked(connection)
            if private and device is None:
                return _error(401)

        incoming = json.dumps(payload).encode() if payload is not None else b""
        request_sent = False

        async def receive():
            nonlocal request_sent
            if request_sent:
                await asyncio.Event().wait()
            request_sent = True
            return {"type": "http.request", "body": incoming, "more_body": False}

        status = 500
        content_type = "application/json"
        body = bytearray()

        async def send(message):
            nonlocal status, content_type
            if message["type"] == "http.response.start":
                status = message["status"]
                for key, value in message.get("headers", ()):
                    if key == b"content-type":
                        content_type = value.decode("ascii").split(";", 1)[0]
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                if len(body) + len(chunk) > _RESPONSE_LIMIT:
                    raise ValueError("LAN response exceeds the size limit.")
                body.extend(chunk)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "3",
            "method": method,
            "scheme": "https",
            "path": path,
            "root_path": "",
            "query_string": query.encode(),
            "client": (connection.peer, 0),
            "server": ("lan", 0),
            "headers": [(b"content-type", b"application/json")],
            "state": {"lan_transport": connection, "lan_session_id": device.id if device else None},
        }
        try:
            await asyncio.wait_for(self._app(scope, receive, send), timeout=12)
        except (ValueError, TimeoutError, asyncio.TimeoutError):
            return _error(503)
        except Exception:
            logger.warning("LAN request could not be completed")
            return _error(503)
        with self._lock:
            if private and self._device_locked(connection) is not device:
                return _error(401)
        return status, content_type, bytes(body)


def _error(status: int) -> tuple[int, str, bytes]:
    message = {
        401: "Die Gerätefreigabe ist beendet.",
        404: "Diese Anfrage ist nicht verfügbar.",
        503: "Die Anfrage konnte nicht abgeschlossen werden.",
    }[status]
    return status, "application/json", json.dumps({"detail": message}).encode()
