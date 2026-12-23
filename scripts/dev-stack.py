"""Restart this checkout's development servers on Linux and WSL."""

import argparse
import fcntl
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
VITE = FRONTEND / "node_modules/.bin/vite"
API_PORT = int(os.getenv("FACE_MANAGER_DEV_PORT", "8000"))
WEB_PORT = int(os.getenv("FACE_MANAGER_FRONTEND_PORT", "5173"))
HOST = os.getenv("FACE_MANAGER_DEV_HOST", "127.0.0.1")


def dev_port(process):
    """Match the actual server, never a shell, debugger launcher or arbitrary port owner."""
    args = process.cmdline()
    if not args or any(arg.endswith("/debugpy/launcher") for arg in args):
        return None
    cwd = Path(process.cwd())
    if cwd == ROOT and Path(args[0]).name.startswith("python") and "backend.app:app" in args and "--reload" in args:
        index = args.index("backend.app:app")
        if index < 2 or args[index - 2 : index] != ["-m", "uvicorn"]:
            return None
        default, expected = 8000, API_PORT
    elif (
        cwd == FRONTEND
        and Path(args[0]).name in ("node", "nodejs")
        and len(args) > 1
        and (len(args) == 2 or args[2].startswith("-") or args[2] in ("dev", "serve"))
        and (cwd / args[1]).resolve() == VITE.resolve()
    ):
        default, expected = 5173, WEB_PORT
    else:
        return None
    port = default
    for index, arg in enumerate(args):
        if arg == "--port":
            port = int(args[index + 1])
        elif arg.startswith("--port="):
            port = int(arg.split("=", 1)[1])
    return port if port == expected else None


def stop_servers():
    servers = []
    for process in psutil.process_iter():
        try:
            if process.uids().real != os.getuid():
                continue
            if dev_port(process) is not None:
                servers.append(process)
        except (psutil.Error, OSError, ValueError, IndexError):
            continue
    for process in servers:
        try:
            print(f"Stopping {process.name()} (PID {process.pid})", flush=True)
            process.terminate()
            if process.status() == psutil.STATUS_STOPPED:
                process.resume()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(servers, timeout=12)
    if alive:
        raise SystemExit(f"Shutdown timed out. Check PIDs {[p.pid for p in alive]}.")
    for port in (API_PORT, WEB_PORT):
        try:
            with socket.create_server((HOST, port)):
                pass
        except OSError as exc:
            raise SystemExit(
                f"Cannot use {HOST}:{port}. Check for another service or checkout. "
                f"No unrelated processes were stopped. {exc.strerror}"
            ) from exc


def shutdown(*_):
    raise SystemExit(0)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stop-only", action="store_true")
    options = parser.parse_args()
    if not VITE.exists() and not options.stop_only:
        raise SystemExit("Vite missing. Run ./scripts/setup-dev.sh first.")
    children = []
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGHUP, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        # Serialize simultaneous starts until both servers have claimed their ports.
        with open(__file__) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            stop_servers()
            if options.stop_only:
                return
            env = os.environ.copy()
            target = "127.0.0.1" if HOST == "0.0.0.0" else HOST
            env.setdefault("FACE_MANAGER_VITE_API_TARGET", f"http://{target}:{API_PORT}")
            children.append(subprocess.Popen([ROOT / "scripts/dev-backend.sh"], cwd=ROOT))
            children.append(subprocess.Popen([VITE, "--port", str(WEB_PORT)], cwd=FRONTEND, env=env))
            deadline = time.monotonic() + 60
            while all(child.poll() is None for child in children):
                if all(listening(port) for port in (API_PORT, WEB_PORT)):
                    print("Full Stack ready", flush=True)
                    break
                if time.monotonic() >= deadline:
                    raise SystemExit("Timed out waiting for development servers.")
                time.sleep(0.2)
        while all(child.poll() is None for child in children):
            time.sleep(0.2)
        return next((child.returncode for child in children if child.returncode and child.returncode > 0), 0)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            child.wait()


def listening(port):
    try:
        with socket.create_connection((HOST, port), timeout=0.3):
            return True
    except OSError:
        return False


if __name__ == "__main__":
    sys.exit(run())
