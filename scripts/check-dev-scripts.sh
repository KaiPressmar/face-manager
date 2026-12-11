#!/usr/bin/env bash
# Starts scripts/dev-backend.sh (reload mode) against a throwaway data directory and waits until the
# API answers. Catches launcher breakage that unit tests never execute (for example #270).
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PYTHON="${PYTHON_BIN:-${PROJECT_ROOT}/backend/.venv/bin/python}"
if [[ "$PYTHON" != */* ]]; then
  PYTHON="$(command -v "$PYTHON")" || { printf 'Python interpreter unavailable.\n' >&2; exit 1; }
fi
[[ -x "$PYTHON" ]] || { printf 'Backend Python environment missing: %s\n' "$PYTHON" >&2; exit 1; }

PORT="$("$PYTHON" - <<'PY'
import socket
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)"
WORK="$(mktemp -d -t face-manager-dev-scripts.XXXXXXXX)"
PID=""
cleanup() {
  result=$?
  trap - EXIT
  if [[ -n "$PID" ]]; then
    # setsid made the launcher a process-group leader; this reaches only the processes it started
    # (uvicorn reloader and its server child).
    kill -TERM -- "-$PID" 2>/dev/null || true
    for _ in {1..20}; do kill -0 -- "-$PID" 2>/dev/null || break; sleep 0.25; done
    kill -KILL -- "-$PID" 2>/dev/null || true
    wait "$PID" 2>/dev/null || true
  fi
  if [[ "$result" -ne 0 ]]; then
    printf '\nDev backend log:\n' >&2
    tail -40 "$WORK/dev-backend.log" 2>/dev/null >&2 || true
  fi
  rm -rf -- "$WORK"
  exit "$result"
}
trap cleanup EXIT

cd "$PROJECT_ROOT"
FACE_MANAGER_DATA_DIR="$WORK/data" PYTHON_BIN="$PYTHON" FACE_MANAGER_DEV_HOST=127.0.0.1 FACE_MANAGER_DEV_PORT="$PORT" \
  setsid ./scripts/dev-backend.sh >"$WORK/dev-backend.log" 2>&1 &
PID=$!

for _ in {1..60}; do
  if curl --silent --fail "http://127.0.0.1:${PORT}/openapi.json" >/dev/null; then
    printf 'dev-backend.sh serves the API on port %s.\n' "$PORT"
    exit 0
  fi
  kill -0 "$PID" 2>/dev/null || { printf 'dev-backend.sh exited early.\n' >&2; exit 1; }
  sleep 0.5
done
printf 'dev-backend.sh did not serve the API within 30 seconds.\n' >&2
exit 1
