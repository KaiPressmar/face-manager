#!/usr/bin/env python3
"""Serve the real WLAN browser bundle and an isolated synthetic desktop API."""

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
    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist-lan"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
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
        def start():
            return access.start("#/bilder")

        @fixture.post("/_test/lan/invite")
        def invite():
            return access.invite("#/weltkarte")

        @fixture.post("/_test/lan/approve/{device}")
        def approve(device: str):
            return access.approve(device)

        @fixture.post("/_test/lan/revoke/{device}")
        def revoke(device: str):
            return access.revoke(device)

        @fixture.post("/_test/lan/stop")
        def stop():
            return access.stop()

        fixture.mount("/desktop", desktop)
        fixture.mount("/", StaticFiles(directory=dist, html=True))
        uvicorn.Server(uvicorn.Config(fixture, log_level="warning", access_log=False)).run(sockets=[listener])


if __name__ == "__main__":
    main()
