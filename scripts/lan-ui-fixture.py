#!/usr/bin/env python3
"""Serve the real WLAN browser bundle and an isolated synthetic desktop API.

Optional environment: FACE_MANAGER_LAN_FIXTURE_PORT (fixed port instead of a free one),
FACE_MANAGER_LAN_DIST (folder with the built WLAN bundle) and FACE_MANAGER_LAN_FIXTURE_ROOT=1 (serve the desktop
API under `/` and the WLAN bundle under `/lan/`; the README screenshots use this).
"""

import os
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.api.lan_library import create_lan_library_router
from backend.app import app as desktop
from backend.lan_access import LanAccess, LanConfig


def main() -> None:
    ready_file = Path(sys.argv[1])
    dist = Path(
        os.environ.get("FACE_MANAGER_LAN_DIST") or Path(__file__).resolve().parents[1] / "frontend" / "dist-lan"
    )
    root_mode = os.environ.get("FACE_MANAGER_LAN_FIXTURE_ROOT") == "1"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        # A fixed port is reused by the next run right away.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", int(os.environ.get("FACE_MANAGER_LAN_FIXTURE_PORT") or 0)))
        port = listener.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        network = LanConfig.from_network()
        if network is None:
            raise RuntimeError("The WLAN browser test requires a private IPv4 interface.")
        access = LanAccess(
            create_lan_library_router(),
            config=LanConfig(network.interface, bootstrap_url=f"{origin}/lan/", port=0),
        )
        desktop.state.lan_access = access

        @asynccontextmanager
        async def lifespan(_test_app):
            async with desktop.router.lifespan_context(desktop):
                ready_file.write_text(origin, encoding="ascii")
                yield

        fixture = FastAPI(lifespan=lifespan)

        @fixture.get("/_test/lan/status")
        def status():
            return access.status()

        @fixture.post("/_test/lan/start")
        def start(target: str = "#/bilder"):
            return access.start(target)

        @fixture.post("/_test/lan/invite")
        def invite(target: str = "#/weltkarte"):
            return access.invite(target)

        @fixture.post("/_test/lan/rename/{device}")
        def rename(device: str, name: str):
            return access.rename(device, name)

        @fixture.post("/_test/lan/reject/{device}")
        def reject(device: str):
            return access.reject(device)

        @fixture.post("/_test/lan/approve/{device}")
        def approve(device: str):
            return access.approve(device)

        @fixture.post("/_test/lan/revoke/{device}")
        def revoke(device: str):
            return access.revoke(device)

        @fixture.post("/_test/lan/stop")
        def stop():
            return access.stop()

        if root_mode:
            fixture.mount("/lan", StaticFiles(directory=dist / "lan", html=True))
            fixture.mount("/", desktop)
        else:
            fixture.mount("/desktop", desktop)
            fixture.mount("/", StaticFiles(directory=dist, html=True))
        uvicorn.Server(uvicorn.Config(fixture, log_level="warning", access_log=False)).run(sockets=[listener])


if __name__ == "__main__":
    main()
