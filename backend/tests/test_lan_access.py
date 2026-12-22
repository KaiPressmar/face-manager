import asyncio
import ipaddress
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aioquic.h3.exceptions import H3Error
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from backend.api import library
from backend.lan_access import LanAccess, LanConfig, _suspend_offset
from backend.lan_transport import TransportSession, _configuration, _LanProtocol


class LanAccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        router = APIRouter(prefix="/api/lan/library")
        self.read_started = asyncio.Event()
        self.finish_read = asyncio.Event()

        @router.get("/photos")
        def photos():
            return {"photos": [{"id": 42}]}

        @router.get("/slow")
        async def slow():
            async def stream():
                yield b"example-data"
                self.read_started.set()
                await self.finish_read.wait()

            return StreamingResponse(stream(), media_type="application/octet-stream")

        @router.put("/photos/{photo_id}/favorite")
        def favorite(photo_id: int, request: Request):
            with request.app.state.lan_access.write_session(request):
                return {"id": photo_id, "favorite": True}

        config = LanConfig(ipaddress.IPv4Interface("192.168.9.4/24"))
        self.lan = LanAccess(router, config=config)
        await self.lan.attach()
        self.addAsyncCleanup(self.lan.close)
        self.assertFalse(self.lan.status()["active"])
        self.lan._server = SimpleNamespace(port=49325, end_sessions=lambda: None, close=lambda: None)
        self.lan._pin = "a" * 64
        self.lan._expires = time.monotonic() + 1800
        self.lan._generation = library.get_generation()
        self.lan._suspend_offset = _suspend_offset()
        self.browser = TransportSession("192.168.9.30", "Safari iPhone")

    def invitation(self, target=None):
        status = self.lan.invite(target)
        parsed = urlsplit(status["invitation"]["url"])
        self.assertEqual(
            f"{parsed.scheme}://{parsed.netloc}{parsed.path}", "https://kaipressmar.github.io/face-manager/"
        )
        query = parse_qs(parsed.fragment)
        self.assertEqual(query["host"], ["192.168.9.4"])
        self.assertEqual(query["port"], ["49325"])
        self.assertEqual(query["pin"], ["a" * 64])
        return query["einladung"][0]

    async def request(self, method, path, body=None, browser=None):
        status, content_type, response = await self.lan.dispatch(browser or self.browser, method, path, body)
        self.assertEqual(content_type, "application/json")
        return status, json.loads(response) if response else None

    async def pair(self, browser=None, target=None):
        status, result = await self.request("POST", "/api/lan/pair", {"token": self.invitation(target)}, browser)
        self.assertEqual(status, 200, result)
        self.assertEqual(result["state"], "pending")
        self.assertRegex(result["code"], r"^\d{6}$")
        pending = self.lan.status()["pending"][0]
        self.assertEqual(pending["code"], result["code"])
        return pending

    async def authorize(self, browser=None, target=None):
        pending = await self.pair(browser, target)
        self.lan.approve(pending["id"])
        status, result = await self.request("GET", "/api/lan/pair", browser=browser)
        self.assertEqual(status, 200, result)
        self.assertEqual(result["state"], "authorized")
        self.assertEqual(result["target"], target or "#/bilder")
        self.assertEqual(result["expiresAt"], self.lan.status()["expiresAt"])
        return result

    async def test_device_approval_and_single_use_pairing(self):
        token = self.invitation("#/bilder/foto/42")
        status, result = await self.request("POST", "/api/lan/pair", {"token": token})
        self.assertEqual(status, 200)
        self.assertEqual(result["state"], "pending")
        self.assertEqual((await self.request("GET", "/api/lan/library/photos"))[0], 401)
        self.assertEqual((await self.request("GET", "/api/lan/pair"))[1], result)
        another = TransportSession("192.168.9.30")
        self.assertEqual((await self.request("POST", "/api/lan/pair", {"token": token}, another))[0], 401)
        self.assertEqual((await self.request("GET", "/api/lan/pair", browser=another))[0], 401)
        self.lan.approve(self.lan.status()["pending"][0]["id"])
        status, result = await self.request("GET", "/api/lan/pair")
        self.assertEqual(status, 200)
        self.assertEqual(result["target"], "#/bilder/foto/42")
        self.assertRegex(result["resumeToken"], r"^[A-Za-z0-9_-]{43}$")
        self.assertEqual((await self.request("GET", "/api/lan/pair"))[0], 401)
        self.assertEqual((await self.request("GET", "/api/lan/library/photos"))[1], {"photos": [{"id": 42}]})

    async def test_resume_rotates_token_and_unbinds_previous_transport(self):
        session = await self.authorize()
        token = session["resumeToken"]
        another = TransportSession("192.168.9.31")
        status, resumed = await self.request("POST", "/api/lan/resume", {"token": token}, another)
        self.assertEqual(status, 200)
        self.assertNotEqual(resumed["resumeToken"], token)
        self.assertEqual(len(self.lan.status()["devices"]), 1)
        self.assertEqual((await self.request("GET", "/api/lan/library/photos"))[0], 401)
        self.assertEqual((await self.request("GET", "/api/lan/library/photos", browser=another))[0], 200)
        replay = TransportSession("192.168.9.32")
        self.assertEqual((await self.request("POST", "/api/lan/resume", {"token": token}, replay))[0], 401)

    async def test_reject_rename_and_individual_revocation(self):
        pending = await self.pair()
        self.lan.reject(pending["id"])
        self.assertEqual((await self.request("GET", "/api/lan/pair"))[0], 403)
        token = (await self.authorize())["resumeToken"]
        second = TransportSession("192.168.9.31")
        await self.authorize(second, "#/weltkarte")
        first, second_device = self.lan.status()["devices"]
        status = self.lan.rename(first["id"], "  Handy  von  Kai ")
        self.assertEqual(status["devices"][0]["name"], "Handy von Kai")
        self.assertEqual(self.lan.revoke(first["id"])["devices"], [second_device])
        self.assertTrue(self.browser.closed)
        self.assertEqual((await self.request("GET", "/api/lan/session"))[0], 401)
        new_browser = TransportSession("192.168.9.30")
        self.assertEqual((await self.request("POST", "/api/lan/resume", {"token": token}, new_browser))[0], 401)
        self.assertEqual((await self.request("GET", "/api/lan/session", browser=second))[1]["target"], "#/weltkarte")
        self.assertEqual((await self.request("DELETE", "/api/lan/session", browser=second))[0], 204)
        self.assertEqual((await self.request("GET", "/api/lan/session", browser=second))[0], 401)
        self.assertEqual(self.lan.status()["devices"], [])

    async def test_unlisted_routes_are_denied_and_writes_are_fenced(self):
        await self.authorize()
        for path in ("/api/settings", "/api/database/export", "/api/images/42/file", "/api/lan/library/../session"):
            self.assertEqual((await self.request("GET", path))[0], 404)
        favorite = "/api/lan/library/photos/42/favorite"
        self.assertEqual((await self.request("PUT", favorite))[0], 200)
        self.lan.invalidate_library()
        self.assertEqual((await self.request("PUT", favorite))[0], 401)

    async def test_expiry_generation_suspend_and_stale_presence(self):
        await self.authorize()
        device = next(iter(self.lan._devices.values()))
        device.last_seen = time.monotonic() - 50
        self.assertFalse(self.lan.status()["devices"][0]["connected"])
        self.assertEqual((await self.request("GET", "/api/lan/session"))[0], 200)
        self.assertTrue(self.lan.status()["devices"][0]["connected"])
        with patch.object(library, "generation", library.get_generation() + 1):
            self.assertEqual((await self.request("GET", "/api/lan/session"))[0], 401)
        with patch("backend.lan_access._suspend_offset", return_value=self.lan._suspend_offset + 2):
            self.assertEqual((await self.request("GET", "/api/lan/session"))[0], 401)
        self.lan._expires = time.monotonic() - 1
        self.assertEqual((await self.request("GET", "/api/lan/session"))[0], 401)

    async def test_revocation_removes_authorization_before_an_open_read_completes(self):
        await self.authorize()
        task = asyncio.create_task(self.request("GET", "/api/lan/library/slow"))
        try:
            await asyncio.wait_for(self.read_started.wait(), 1)
            self.lan.invalidate_library()
            self.finish_read.set()
            result = await asyncio.wait_for(task, 1)
            self.assertEqual(result[0], 401)
            self.assertNotIn("example-data", str(result))
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_pairing_is_time_limited_rate_limited_and_target_is_local(self):
        token = self.invitation("https://other.example.net")
        self.assertEqual(self.lan._invitation.target, "#/bilder")
        self.lan._invitation.expires = time.monotonic() - 1
        for _ in range(10):
            self.assertEqual((await self.request("POST", "/api/lan/pair", {"token": token}))[0], 401)
        self.assertEqual((await self.request("POST", "/api/lan/pair", {"token": token}))[0], 429)


class LanConfigTests(unittest.TestCase):
    def test_selects_private_interface_and_real_netmask(self):
        wired = ipaddress.IPv4Interface("192.168.0.4/24")
        wifi = ipaddress.IPv4Interface("10.2.0.4/23")
        with (
            patch("backend.lan_access._interfaces", return_value=[wired, wifi]),
            patch("backend.lan_access._routed_ipv4", return_value=str(wifi.ip)),
            patch.dict("os.environ", {}, clear=True),
        ):
            self.assertEqual(LanConfig.from_network().interface, wifi)
            with patch.dict("os.environ", {"FACE_MANAGER_LAN_BIND": str(wired.ip)}):
                self.assertEqual(LanConfig.from_network().interface, wired)
            with patch.dict("os.environ", {"FACE_MANAGER_LAN_BIND": "192.168.0.4/16"}):
                with self.assertRaises(ValueError):
                    LanConfig.from_network()

    def test_generates_certificate_and_pin_per_share(self):
        address = ipaddress.IPv4Address("192.168.0.2")
        config, pin = _configuration(address)
        _, other_pin = _configuration(address)
        self.assertRegex(pin, r"^[0-9a-f]{64}$")
        self.assertNotEqual(pin, other_pin)
        self.assertEqual(config.private_key.curve.name, "secp256r1")
        validity = config.certificate.not_valid_after_utc - config.certificate.not_valid_before_utc
        self.assertLess(validity.days, 14)

    def test_end_session_closes_when_http_stream_is_already_closing(self):
        protocol = object.__new__(_LanProtocol)
        protocol._ending = False
        protocol._finish = Mock()
        protocol._session_stream = 0
        protocol._closed = SimpleNamespace(is_set=lambda: False)
        protocol._quic = SimpleNamespace(_close_event=None, _streams={})
        protocol._http = SimpleNamespace(send_data=Mock(side_effect=H3Error("closing")))
        protocol.close = Mock()

        protocol.end_session()
        protocol.end_session()

        protocol.close.assert_called_once_with()
        protocol._http.send_data.assert_called_once_with(0, bytes.fromhex("6843040000019a"), end_stream=True)
