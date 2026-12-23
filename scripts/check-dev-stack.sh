#!/usr/bin/env bash
# Exercise real Linux launchers without touching the developer's data or default ports.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
exec "${PYTHON_BIN:-backend/.venv/bin/python}" - <<'PY'
import os
import socket
import subprocess
import sys
import tempfile
import time
from http.client import HTTPConnection

host = "127.0.0.1"
command = [sys.executable, "scripts/dev-stack.py"]
with socket.socket() as api, socket.socket() as ui:
    api.bind((host, 0))
    ui.bind((host, 0))
    backend, frontend = api.getsockname()[1], ui.getsockname()[1]


def serves(port, path):
    conn = HTTPConnection(host, port, timeout=1)
    try:
        conn.request("GET", path)
        return conn.getresponse().status == 200
    except OSError:
        return False
    finally:
        conn.close()


def wait_ready(current, previous=None):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if current.poll() is not None:
            sys.exit("Stack launcher exited early")
        if previous is None or previous.poll() is not None:
            if serves(backend, "/openapi.json") and serves(frontend, "/"):
                return
        time.sleep(0.25)
    sys.exit("Timed out waiting for the replacement stack or HTTP readiness")


with tempfile.TemporaryDirectory(prefix="face-manager-stack-") as work:
    os.environ.update(FACE_MANAGER_DATA_DIR=work, FACE_MANAGER_DEV_HOST=host,
                      FACE_MANAGER_DEV_PORT=str(backend), FACE_MANAGER_FRONTEND_PORT=str(frontend),
                      PYTHON_BIN=sys.executable)
    launchers = []
    try:
        for _ in range(2):
            launchers.append(subprocess.Popen(command))
            wait_ready(launchers[-1], launchers[0] if len(launchers) > 1 else None)

        subprocess.run([*command, "--stop-only"], check=True, timeout=20)
        launchers[-1].wait(timeout=10)
        for port in (backend, frontend):
            with socket.socket() as probe:
                if probe.connect_ex((host, port)) == 0:
                    sys.exit(f"Port {port} still listening after stop")

        with socket.socket() as foreign:
            foreign.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            foreign.bind((host, frontend))
            foreign.listen()
            launchers.append(subprocess.Popen(command))
            if launchers[-1].wait(timeout=20) <= 0:
                sys.exit("Expected a clean failure on a foreign listener")
            with socket.create_connection((host, frontend), timeout=1):
                pass
    finally:
        for process in reversed(launchers):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
print("Dev stack restart, stop and foreign port protection passed.")
PY
