"""Direct, certificate-pinned WebTransport between a local browser and desktop."""

import asyncio
import ipaddress
import json
import socket
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from aioquic.asyncio import QuicConnectionProtocol
from aioquic.asyncio.server import QuicServer
from aioquic.buffer import Buffer, encode_uint_var
from aioquic.h3.connection import H3_ALPN, H3Connection
from aioquic.h3.events import DataReceived, HeadersReceived, WebTransportStreamDataReceived
from aioquic.h3.exceptions import H3Error
from aioquic.quic.configuration import QuicConfiguration
from aioquic.quic.events import ConnectionTerminated, ProtocolNegotiated, StopSendingReceived, StreamReset
from aioquic.quic.packet import pull_quic_header
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

_MAX_CONNECTIONS = 16
_MAX_STREAMS = 32
_MAX_REQUEST = 2048
_MAX_RESPONSE = 2 * 1024 * 1024
_MAX_QUEUED_BYTES = 12 * 1024 * 1024
_REQUEST_WINDOW = 5
_CLOSE_SESSION_CAPSULE = 0x2843
_SESSION_ENDED = 410


@dataclass(eq=False)
class TransportSession:
    peer: str
    user_agent: str = ""
    disconnect: Callable[[], None] | None = None
    pending_token: str | None = None
    device_id: str | None = None
    closed: bool = False


def _configuration(address: ipaddress.IPv4Address) -> tuple[QuicConfiguration, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Face Manager LAN")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    config = QuicConfiguration(
        is_client=False,
        alpn_protocols=H3_ALPN,
        idle_timeout=45,
        max_data=128 * 1024,
        max_stream_data=16 * 1024,
        max_datagram_frame_size=65536,
    )
    config.certificate = cert
    config.private_key = key
    return config, cert.fingerprint(hashes.SHA256()).hex()


class _LanQuicServer(QuicServer):
    def __init__(self, *, network: ipaddress.IPv4Network, **kwargs):
        super().__init__(**kwargs)
        self._network = network
        self._ending = False

    @property
    def port(self) -> int:
        return self._transport.get_extra_info("sockname")[1]

    def datagram_received(self, data: bytes, addr) -> None:
        if ipaddress.IPv4Address(addr[0]) not in self._network:
            return
        if self._ending or len(set(self._protocols.values())) >= _MAX_CONNECTIONS:
            try:
                header = pull_quic_header(Buffer(data=data), host_cid_length=self._configuration.connection_id_length)
            except ValueError:
                return
            if header.destination_cid not in self._protocols:
                return
        super().datagram_received(data, addr)

    def end_sessions(self) -> None:
        self._ending = True
        for protocol in set(self._protocols.values()):
            protocol.end_session()


class _LanProtocol(QuicConnectionProtocol):
    def __init__(self, *args, access, browser_origin: str, authority: Callable[[], str], **kwargs):
        super().__init__(*args, **kwargs)
        self._access = access
        self._browser_origin = browser_origin.encode("ascii")
        self._authority = authority
        self._peer: tuple | None = None
        self._http: H3Connection | None = None
        self._session: TransportSession | None = None
        self._session_stream: int | None = None
        self._partial: dict[int, bytearray] = {}
        self._tasks: dict[int, asyncio.Task] = {}
        self._requests: deque[float] = deque()
        self._ending = False

    def datagram_received(self, data: bytes, addr) -> None:
        # A browser whose address changes can resume through a new connection.
        if self._peer is None:
            self._peer = addr
        if self._peer == addr:
            super().datagram_received(data, addr)

    def quic_event_received(self, event) -> None:
        if isinstance(event, ConnectionTerminated):
            self._finish()
            return
        if isinstance(event, ProtocolNegotiated):
            self._http = H3Connection(self._quic, enable_webtransport=True)
        if isinstance(event, (StreamReset, StopSendingReceived)):
            self._partial.pop(event.stream_id, None)
            if event.stream_id in self._tasks:
                self._tasks[event.stream_id].cancel()
            if event.stream_id == self._session_stream:
                self.disconnect()
        if self._http is None:
            return
        for request in self._http.handle_event(event):
            if isinstance(request, HeadersReceived):
                self._connect(request)
            elif isinstance(request, DataReceived) and request.stream_id == self._session_stream:
                if request.stream_ended:
                    self.disconnect()
            elif isinstance(request, WebTransportStreamDataReceived):
                self._read_stream(request)

    def _connect(self, event: HeadersReceived) -> None:
        headers = dict(event.headers)
        allowed = {
            b":method": b"CONNECT",
            b":protocol": b"webtransport",
            b":scheme": b"https",
            b":path": b"/lan",
            b":authority": self._authority().encode("ascii"),
            b"origin": self._browser_origin,
        }
        if (
            self._ending
            or self._session is not None
            or event.stream_ended
            or not self._access.is_active()
            or any(
                headers.get(name) != value or sum(key == name for key, _ in event.headers) != 1
                for name, value in allowed.items()
            )
        ):
            self._http.send_headers(event.stream_id, [(b":status", b"403")], end_stream=True)
            if self._session is None and not self._ending:
                self._ending = True
                self._loop.call_later(0.15, self.disconnect)
            return
        agent = headers.get(b"user-agent", b"")[:256].decode(errors="replace")
        self._session = TransportSession(self._peer[0], agent, self.end_session)
        self._session_stream = event.stream_id
        self._http.send_headers(
            event.stream_id,
            [(b":status", b"200"), (b"sec-webtransport-http3-draft", b"draft02")],
        )

    def _read_stream(self, event: WebTransportStreamDataReceived) -> None:
        stream_id = event.stream_id
        if self._ending:
            return
        if self._session is None or self._session.closed or event.session_id != self._session_stream or stream_id % 4:
            self.disconnect()
            return
        if stream_id not in self._partial and len(self._partial) + len(self._tasks) >= _MAX_STREAMS:
            self.disconnect()
            return
        message = self._partial.setdefault(stream_id, bytearray())
        if len(message) + len(event.data) > _MAX_REQUEST:
            self.disconnect()
            return
        message.extend(event.data)
        if event.stream_ended:
            self._partial.pop(stream_id)
            now = self._loop.time()
            while self._requests and now - self._requests[0] >= _REQUEST_WINDOW:
                self._requests.popleft()
            limit = 160 if self._session.device_id else 16
            if len(self._requests) >= limit:
                self.disconnect()
                return
            self._requests.append(now)
            task = asyncio.create_task(self._answer(stream_id, message))
            self._tasks[stream_id] = task
            task.add_done_callback(lambda _: self._tasks.pop(stream_id, None))

    async def _answer(self, stream_id: int, message: bytearray) -> None:
        try:
            query = json.loads(message.decode("utf-8"))
            if (
                not isinstance(query, dict)
                or set(query) - {"method", "path", "body"}
                or not isinstance(query.get("method"), str)
                or not isinstance(query.get("path"), str)
                or (query.get("body") is not None and not isinstance(query["body"], dict))
            ):
                raise ValueError
        except (ValueError, RecursionError):
            self._respond(stream_id, 400, "application/json", '{"detail":"Ungültige Anfrage."}'.encode())
            return
        status, content_type, body = await self._access.dispatch(
            self._session,
            query["method"],
            query["path"],
            query.get("body"),
        )
        if len(body) > _MAX_RESPONSE:
            status, content_type, body = 413, "application/json", b'{"detail":"Antwort ist zu gross."}'
        if not self._session.closed:
            self._respond(stream_id, status, content_type, body)

    def _respond(self, stream_id: int, status: int, content_type: str, body: bytes) -> None:
        # aioquic retains stream bytes until the peer acknowledges them.
        queued = sum(len(stream.sender._buffer) for stream in self._quic._streams.values())
        if queued + len(body) > _MAX_QUEUED_BYTES:
            self.disconnect()
            return
        header = json.dumps({"status": status, "contentType": content_type}, separators=(",", ":")).encode()
        self._quic.send_stream_data(stream_id, header + b"\n" + body, end_stream=True)
        self.transmit()

    def _finish(self) -> None:
        if self._session is not None:
            self._access.connection_closed(self._session)
        self._partial.clear()
        for task in self._tasks.values():
            task.cancel()

    def disconnect(self) -> None:
        self.close()

    def end_session(self) -> None:
        if self._ending:
            return
        self._ending = True
        self._finish()
        if self._session_stream is None or self._closed.is_set() or self._quic._close_event is not None:
            self.close()
            return
        try:
            for stream_id in self._quic._streams:
                if stream_id % 4 == 0 and stream_id != self._session_stream:
                    self._quic.reset_stream(stream_id, 0)
            payload = _SESSION_ENDED.to_bytes(4, "big")
            capsule = encode_uint_var(_CLOSE_SESSION_CAPSULE) + encode_uint_var(len(payload)) + payload
            self._http.send_data(self._session_stream, capsule, end_stream=True)
        except (H3Error, ValueError, AssertionError):
            # The peer can close its CONNECT stream just before we revoke it.
            self.close()
            return
        self.transmit()
        self._loop.call_later(0.2, self.close)

    def close(self, *args, **kwargs) -> None:
        self._finish()
        super().close(*args, **kwargs)


async def start_transport(access, interface: ipaddress.IPv4Interface, port: int, origin: str):
    config, pin = _configuration(interface.ip)
    server: _LanQuicServer

    def authority() -> str:
        return str(interface.ip) if server.port == 443 else f"{interface.ip}:{server.port}"

    def protocol(*args, **kwargs):
        return _LanProtocol(*args, access=access, browser_origin=origin, authority=authority, **kwargs)

    _, server = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: _LanQuicServer(network=interface.network, configuration=config, create_protocol=protocol, retry=True),
        local_addr=(str(interface.ip), port),
        family=socket.AF_INET,
    )
    return server, pin
