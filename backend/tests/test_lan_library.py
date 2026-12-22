"""Exercise the mobile library surface with an isolated synthetic library."""

import asyncio
import hashlib
import json
import ssl
import tempfile
import unittest
from contextlib import closing, contextmanager
from io import BytesIO
from ipaddress import IPv4Interface
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from backend.api import library
from backend.api.lan_library import create_lan_library_router
from backend.db import schema
from backend.lan_access import LanAccess, LanConfig
from backend.services import favorites, storage


class _PairedSession:
    def __init__(self):
        self.allow_write = True

    @contextmanager
    def write_session(self, request):
        library.get_generation()
        if not self.allow_write:
            raise HTTPException(401, "Die Verbindung ist beendet.")
        yield


class LanLibraryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        cache = patch("backend.services.image_thumbnails.get_data_root", return_value=self.root)
        cache.start()
        self.addCleanup(cache.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db(scan_sources=False)
        self.session = _PairedSession()
        api = FastAPI()
        api.state.lan_access = self.session

        @api.middleware("http")
        async def paired_fixtures(request, call_next):
            # The actual listener verifies authorization before the router.
            if request.headers.get("x-test-pair") == "on":
                request.state.lan_session_id = "synthetic-session"
            return await call_next(request)

        api.include_router(create_lan_library_router())
        self.client = TestClient(api, headers={"x-test-pair": "on"})
        self.addCleanup(self.client.close)

    def _photo(self, photo_id, captured_at, latitude=None, longitude=None, content_hash=None, filename=None):
        filename = filename or f"photo-{photo_id}.jpg"
        path = str(self.root / f"photo-{photo_id}.jpg")
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                """INSERT INTO image(id, path, directory, filename, content_hash, captured_at,
                                     latitude, longitude, processed_at)
                   VALUES (?,?,?,?,?,?,?,?,'imported')""",
                (photo_id, path, str(self.root), filename, content_hash, captured_at, latitude, longitude),
            )
            conn.execute(
                "INSERT INTO image_location(image_id,path,directory,filename) VALUES (?,?,?,?)",
                (photo_id, path, str(self.root), filename),
            )

    def _person(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO person(id,name,first_name,last_name) VALUES (7,'Anna Beispiel','Anna','Beispiel')"
            )
            conn.execute("INSERT INTO cluster(id,person_id) VALUES (9,7)")
            conn.execute(
                """INSERT INTO face(image_id,cluster_id,review_status,bbox_x,bbox_y,bbox_w,bbox_h)
                   VALUES (1,9,'active',0,0,1,1),(1,9,'active',0,0,1,1),(2,9,'not_face',0,0,1,1)""",
            )

    def test_mobile_dtos_filters_and_bounds(self):
        self._photo(1, "2026-03-10T12:15:00", 44, 178, "host-only-hash", r"C:\private\portrait.jpg")
        self._photo(2, "2026-03-11T12:15:00", 45, -178)
        self._photo(3, "2025-03-10T12:15:00", 46, 160)
        self._person()
        favorites.set_favorites([1, 3], True)
        first_page = self.client.get("/api/lan/library/photos", params={"limit": 1}).json()
        self.assertTrue(first_page["has_more"])
        self.assertEqual(first_page["items"][0]["id"], 2)
        selected = self.client.get(
            "/api/lan/library/photos",
            params={
                "year": 2026,
                "person_id": 7,
                "favorites_only": True,
            },
        ).json()
        self.assertEqual(
            selected,
            {
                "has_more": False,
                "items": [
                    {
                        "id": 1,
                        "filename": "portrait.jpg",
                        "captured_at": "2026-03-10T12:15:00",
                        "is_favorite": True,
                        "people": [{"id": 7, "name": "Anna"}],
                        "latitude": 44,
                        "longitude": 178,
                    }
                ],
            },
        )
        photo = self.client.get("/api/lan/library/photos/1").json()
        self.assertEqual(photo, selected["items"][0])
        profiles = self.client.get("/api/lan/library/people").json()
        self.assertEqual(
            profiles, {"items": [{"id": 7, "name": "Anna", "photo_count": 1, "photo_id": 1}], "has_more": False}
        )
        self.assertEqual(self.client.get("/api/lan/library/people/7").json(), profiles["items"][0])

        bounds = dict(west=175, east=-175, south=40, north=50)
        points = self.client.get("/api/lan/library/map", params={**bounds, "rows": 3, "columns": 4}).json()
        self.assertEqual(points["grid"], {"rows": 3, "columns": 4})
        self.assertEqual(sum(point["count"] for point in points["items"]), 2)
        nearby = self.client.get("/api/lan/library/photos", params=bounds).json()
        self.assertEqual([item["id"] for item in nearby["items"]], [2, 1])
        self.assertEqual(self.client.get("/api/lan/library/photos?west=0").status_code, 422)
        self.assertEqual(self.client.get("/api/lan/library/map?south=50&north=0").status_code, 422)

    def test_favorites_use_the_same_write_path_and_recheck_session(self):
        self._photo(1, None)
        before = self.client.get("/api/lan/library/revision").json()["revision"]
        path = "/api/lan/library/photos/1/favorite"
        result = self.client.put(path)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {"id": 1, "is_favorite": True, "revision": before + 1})
        self.assertEqual(self.client.put(path).status_code, 200)
        self.assertTrue(self.client.get("/api/lan/library/photos/1").json()["is_favorite"])
        self.session.allow_write = False
        self.assertEqual(self.client.delete(path).status_code, 401)
        self.assertTrue(self.client.get("/api/lan/library/photos/1").json()["is_favorite"])
        self.session.allow_write = True
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertFalse(self.client.get("/api/lan/library/photos/1").json()["is_favorite"])

    def test_mobile_library_over_webtransport(self):
        """Use the production listener and ephemeral test-library bytes on loopback."""
        from aioquic.asyncio import QuicConnectionProtocol, connect
        from aioquic.h3.connection import H3_ALPN, H3Connection
        from aioquic.h3.events import HeadersReceived
        from aioquic.quic.configuration import QuicConfiguration
        from aioquic.quic.events import ProtocolNegotiated, StreamDataReceived
        from cryptography.hazmat.primitives.serialization import Encoding

        class BrowserProtocol(QuicConnectionProtocol):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.http = None
                self.session_id = None
                self.connected = asyncio.get_running_loop().create_future()
                self.responses = {}

            def quic_event_received(self, event):
                if isinstance(event, ProtocolNegotiated):
                    self.http = H3Connection(self._quic, enable_webtransport=True)
                if isinstance(event, StreamDataReceived) and event.stream_id in self.responses:
                    chunks, result = self.responses[event.stream_id]
                    chunks.extend(event.data)
                    if event.end_stream and not result.done():
                        result.set_result(bytes(chunks))
                    return
                if self.http is not None:
                    for message in self.http.handle_event(event):
                        if isinstance(message, HeadersReceived) and message.stream_id == self.session_id:
                            self.connected.set_result(int(dict(message.headers)[b":status"]))

            async def begin(self, port, origin):
                self.session_id = self._quic.get_next_available_stream_id()
                self.http.send_headers(
                    self.session_id,
                    [
                        (b":method", b"CONNECT"),
                        (b":scheme", b"https"),
                        (b":authority", f"127.0.0.1:{port}".encode()),
                        (b":path", b"/lan"),
                        (b":protocol", b"webtransport"),
                        (b"origin", origin.encode()),
                        (b"sec-webtransport-http3-draft", b"draft02"),
                    ],
                )
                self.transmit()
                return await asyncio.wait_for(self.connected, timeout=5)

            async def request(self, method, path, body=None):
                stream_id = self.http.create_webtransport_stream(self.session_id)
                result = asyncio.get_running_loop().create_future()
                self.responses[stream_id] = (bytearray(), result)
                request = {"method": method, "path": path}
                if body is not None:
                    request["body"] = body
                self._quic.send_stream_data(stream_id, json.dumps(request).encode(), end_stream=True)
                self.transmit()
                try:
                    header, payload = (await asyncio.wait_for(result, timeout=5)).split(b"\n", 1)
                    return json.loads(header), payload
                finally:
                    self.responses.pop(stream_id)

        original = self.root / "photo-1.jpg"
        with Image.new("RGB", (640, 480), "blue") as pixels:
            pixels.save(original)
        self._photo(1, None, content_hash=hashlib.sha256(original.read_bytes()).hexdigest())
        config = LanConfig(
            IPv4Interface("127.0.0.1/8"),
            bootstrap_url="https://photos.example.net/face-manager/lan/",
            port=0,
        )

        async def exercise():
            access = LanAccess(create_lan_library_router(), config=config)
            await access.attach()
            try:
                started = await asyncio.to_thread(access.start, "#/bilder/foto/1")
                self.assertTrue(started["active"], started)
                invitation = parse_qs(urlsplit(started["invitation"]["url"]).fragment)
                port = int(invitation["port"][0])
                token = invitation["einladung"][0]
                pin = invitation["pin"][0]
                quic = QuicConfiguration(
                    is_client=True,
                    alpn_protocols=H3_ALPN,
                    max_datagram_frame_size=65536,
                    verify_mode=ssl.CERT_NONE,
                )
                async with connect("127.0.0.1", port, configuration=quic, create_protocol=BrowserProtocol) as client:
                    self.assertEqual(await client.begin(port, "https://unrelated.example.net"), 403)
                async with connect("127.0.0.1", port, configuration=quic, create_protocol=BrowserProtocol) as client:
                    # Check the disposable peer's exact certificate before any
                    # application request, just as the browser does via its pin.
                    peer_der = client._quic.tls._peer_certificate.public_bytes(Encoding.DER)
                    self.assertEqual(hashlib.sha256(peer_der).hexdigest(), pin)
                    self.assertEqual(await client.begin(port, "https://photos.example.net"), 200)
                    photo = "/api/lan/library/photos/1"
                    favorite = photo + "/favorite"
                    self.assertEqual((await client.request("GET", photo))[0]["status"], 401)
                    response, payload = await client.request("POST", "/api/lan/pair", {"token": token})
                    self.assertEqual(response["status"], 200)
                    self.assertEqual(json.loads(payload)["state"], "pending")
                    access.approve(access.status()["pending"][0]["id"])
                    response, payload = await client.request("GET", "/api/lan/pair")
                    self.assertEqual(response["status"], 200)
                    session = json.loads(payload)
                    self.assertEqual(session["target"], "#/bilder/foto/1")
                    resume = session["resumeToken"]
                    response, payload = await client.request("GET", photo + "/preview?size=screen")
                    self.assertEqual(response, {"status": 200, "contentType": "image/jpeg"})
                    with Image.open(BytesIO(payload)) as preview:
                        self.assertEqual(preview.format, "JPEG")
                    self.assertEqual((await client.request("GET", "/api/database/export"))[0]["status"], 404)
                    response, payload = await client.request("PUT", favorite)
                    self.assertEqual(response["status"], 200)
                    self.assertTrue(json.loads(payload)["is_favorite"])
                    device_id = access.status()["devices"][0]["id"]

                async with connect("127.0.0.1", port, configuration=quic, create_protocol=BrowserProtocol) as client:
                    self.assertEqual(await client.begin(port, "https://photos.example.net"), 200)
                    response, payload = await client.request("POST", "/api/lan/resume", {"token": resume})
                    self.assertEqual(response["status"], 200)
                    resume = json.loads(payload)["resumeToken"]
                    self.assertEqual([device["id"] for device in access.status()["devices"]], [device_id])
                    self.assertTrue(json.loads((await client.request("GET", photo))[1])["is_favorite"])
                    access.revoke(device_id)
                    await asyncio.wait_for(client.wait_closed(), timeout=5)

                async with connect("127.0.0.1", port, configuration=quic, create_protocol=BrowserProtocol) as client:
                    self.assertEqual(await client.begin(port, "https://photos.example.net"), 200)
                    self.assertEqual(
                        (await client.request("POST", "/api/lan/resume", {"token": resume}))[0]["status"], 401
                    )
                    self.assertEqual((await client.request("DELETE", favorite))[0]["status"], 401)
            finally:
                await access.close()

        asyncio.run(exercise())

    def test_only_bounded_derivatives_without_exif_are_served(self):
        original = self.root / "photo-1.jpg"
        with Image.new("RGB", (2000, 1000), "royalblue") as pixels:
            exif = Image.Exif()
            exif[274] = 6
            exif[270] = "synthetic private metadata"
            pixels.save(original, exif=exif)
        self._photo(1, None, content_hash=hashlib.sha256(original.read_bytes()).hexdigest())
        url = "/api/lan/library/photos/1/preview"
        self.assertEqual(self.client.get(url, headers={"x-test-pair": "off"}).status_code, 401)
        for size, limit in (("grid", 480), ("screen", 1536), ("grid", 480)):
            with self.subTest(size=size):
                result = self.client.get(url, params={"size": size})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers["cache-control"], "no-store")
                self.assertNotEqual(result.content, original.read_bytes())
                with Image.open(BytesIO(result.content)) as preview:
                    self.assertEqual(preview.format, "JPEG")
                    self.assertLessEqual(max(preview.size), limit)
                    self.assertLess(preview.width, preview.height)
                    self.assertFalse(preview.getexif())
        self.assertEqual(self.client.get(url, params={"size": "original"}).status_code, 422)
        self.assertEqual(self.client.get("/api/lan/library/photos/1/file").status_code, 404)
        with Image.new("RGB", (20, 20), "red") as changed:
            changed.save(original)
        self.assertEqual(self.client.get(url, params={"size": "screen"}).status_code, 404)
