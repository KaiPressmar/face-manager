#!/usr/bin/env bash
# Opt-in browser check against a synthetic library of realistic size (no API mocks).
# Usage: scripts/check-ui-scale.sh [--size medium|large]
# Env: UI_SCALE_LIBRARY_SOURCE=DIR  copy this prepared library (cp -a) instead of generating one.
#      UI_SCALE_SHOT_DIR=DIR        screenshots on failure (default: a temp dir).
#      UI_SCALE_KEEP_DATA=1         keep the temp copy of the library.
#      UI_SCALE_SERVE_ONLY=1        start the servers, print their URLs and wait (for manual exploration).
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PYTHON="${PYTHON_BIN:-${PROJECT_ROOT}/backend/.venv/bin/python}"
SIZE="large"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --size) SIZE="${2:-}"; shift 2 ;;
    --size=*) SIZE="${1#--size=}"; shift ;;
    -h|--help) sed -n 2,8p "$0"; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2 ;;
  esac
done
case "$SIZE" in medium|large) ;; *) printf 'Size must be medium or large.\n' >&2; exit 2 ;; esac

if [[ "$PYTHON" != */* ]]; then
  PYTHON="$(command -v "$PYTHON")" || { printf "Python interpreter unavailable.\n" >&2; exit 1; }
fi
if [[ ! -x "$PYTHON" ]]; then
  printf 'Backend Python environment missing: %s (run ./scripts/setup-dev.sh)\n' "$PYTHON" >&2
  exit 1
fi
if [[ ! -x "${PROJECT_ROOT}/frontend/node_modules/.bin/vite" ]]; then
  printf 'Frontend dependencies missing; run npm --prefix frontend install.\n' >&2
  exit 1
fi
# Same Playwright detection as check-ui.sh; explicit NODE_PATH / PLAYWRIGHT_BROWSERS_PATH stay authoritative.
if [[ -z "${NODE_PATH:-}" ]] && command -v npm >/dev/null 2>&1; then
  GLOBAL_MODULES="$(npm root -g 2>/dev/null || true)"
  if [[ -n "$GLOBAL_MODULES" ]] && NODE_PATH="$GLOBAL_MODULES" node -e 'require("playwright")' 2>/dev/null; then
    export NODE_PATH="$GLOBAL_MODULES"
  fi
fi
if [[ -z "${PLAYWRIGHT_BROWSERS_PATH:-}" && -d /opt/pw-browsers ]]; then
  export PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers
fi
if [[ -z "${NODE_PATH:-}" ]] || ! NODE_PATH="$NODE_PATH" node -e 'require("playwright")' 2>/dev/null; then
  printf 'Playwright is required externally. Set NODE_PATH to a directory containing playwright.\n' >&2
  exit 1
fi
if [[ -z "${PLAYWRIGHT_BROWSERS_PATH:-}" || ! -d "${PLAYWRIGHT_BROWSERS_PATH:-}" ]]; then
  printf 'Set PLAYWRIGHT_BROWSERS_PATH to a directory containing installed Playwright browsers.\n' >&2
  exit 1
fi

free_port() {
  "$PYTHON" - "$1" "$2" <<'PY'
import socket, sys
for port in range(int(sys.argv[1]), int(sys.argv[2]) + 1):
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        continue
    finally:
        sock.close()
    print(port)
    sys.exit(0)
sys.exit(1)
PY
}
API_PORT="${UI_SCALE_API_PORT:-$(free_port 8600 8699)}" || { printf 'No free port in 8600-8699.\n' >&2; exit 1; }
WEB_PORT="${UI_SCALE_WEB_PORT:-$(free_port 5600 5699)}" || { printf 'No free port in 5600-5699.\n' >&2; exit 1; }

SCALE_TMP="$(mktemp -d -t face-manager-ui-scale.XXXXXXXX)"
API_PID=""
WEB_PID=""
cleanup() {
  result=$?
  trap - EXIT
  [[ -n "$WEB_PID" ]] && kill "$WEB_PID" 2>/dev/null || true
  [[ -n "$API_PID" ]] && kill "$API_PID" 2>/dev/null || true
  [[ -n "$WEB_PID" ]] && wait "$WEB_PID" 2>/dev/null || true
  [[ -n "$API_PID" ]] && wait "$API_PID" 2>/dev/null || true
  if [[ "$result" -ne 0 ]]; then
    printf '\nAPI log:\n' >&2
    tail -20 "$SCALE_TMP/api.log" 2>/dev/null >&2 || true
    printf '\nVite log:\n' >&2
    tail -20 "$SCALE_TMP/vite.log" 2>/dev/null >&2 || true
  fi
  if [[ "${UI_SCALE_KEEP_DATA:-0}" == "1" ]]; then
    printf 'Library retained: %s\n' "$SCALE_TMP"
  else
    rm -rf -- "$SCALE_TMP"
  fi
  exit "$result"
}
trap cleanup EXIT
cd "$PROJECT_ROOT"

DATA_DIR="$SCALE_TMP/data"
if [[ -n "${UI_SCALE_LIBRARY_SOURCE:-}" ]]; then
  [[ -d "$UI_SCALE_LIBRARY_SOURCE" ]] || { printf 'Library source missing: %s\n' "$UI_SCALE_LIBRARY_SOURCE" >&2; exit 1; }
  printf 'Copying library %s ...\n' "$UI_SCALE_LIBRARY_SOURCE"
  cp -a "$UI_SCALE_LIBRARY_SOURCE" "$DATA_DIR"
else
  printf 'Generating %s library ...\n' "$SIZE"
  "$PYTHON" scripts/scale-library.py "$DATA_DIR" --size "$SIZE"
fi

FACE_MANAGER_DATA_DIR="$DATA_DIR" "$PYTHON" -m uvicorn backend.app:app --host 127.0.0.1 --port "$API_PORT" >"$SCALE_TMP/api.log" 2>&1 &
API_PID=$!
(cd frontend && FACE_MANAGER_VITE_API_TARGET="http://127.0.0.1:$API_PORT" exec ./node_modules/.bin/vite --host 127.0.0.1 --port "$WEB_PORT" --strictPort) >"$SCALE_TMP/vite.log" 2>&1 &
WEB_PID=$!
ready=0
for attempt in {1..240}; do
  if curl --silent --fail "http://127.0.0.1:${API_PORT}/openapi.json" >/dev/null && curl --silent --fail "http://127.0.0.1:${WEB_PORT}/" >/dev/null; then
    ready=1
    break
  fi
  if ! kill -0 "$API_PID" 2>/dev/null || ! kill -0 "$WEB_PID" 2>/dev/null; then break; fi
  sleep 0.5
done
if [[ "$ready" != 1 ]]; then
  printf 'Servers did not start within 120 seconds.\n' >&2
  exit 1
fi
if [[ "${UI_SCALE_SERVE_ONLY:-0}" == "1" ]]; then
  printf 'API http://127.0.0.1:%s  Web http://127.0.0.1:%s  data %s\n' "$API_PORT" "$WEB_PORT" "$DATA_DIR"
  wait "$API_PID"
fi
SHOT_DIR="${UI_SCALE_SHOT_DIR:-$SCALE_TMP/shots}"
mkdir -p "$SHOT_DIR"
UI_SCALE_SIZE="$SIZE" UI_SCALE_DATA_DIR="$DATA_DIR" UI_SCALE_SHOT_DIR="$SHOT_DIR" \
  UI_SCALE_API_BASE="http://127.0.0.1:${API_PORT}/api" UI_SCALE_WEB_BASE="http://127.0.0.1:${WEB_PORT}" \
  node frontend/tests/scale-browser-flow.cjs
