#!/usr/bin/env bash
# Run the production frontend and API on a throwaway library.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
benchmark_python="${PYTHON_BIN:-backend/.venv/bin/python}"
benchmark_dir="$(mktemp -d -t face-manager-desktop-benchmark.XXXXXXXX)"
benchmark_pid=""
cleanup() {
  result=$?
  trap - EXIT
  if [[ -n "$benchmark_pid" ]]; then
    kill "$benchmark_pid" 2>/dev/null || true
    wait "$benchmark_pid" 2>/dev/null || true
  fi
  if [[ "$result" -ne 0 && -f "$benchmark_dir/api.log" ]]; then
    tail -40 "$benchmark_dir/api.log" >&2
  fi
  rm -rf -- "$benchmark_dir"
  exit "$result"
}
trap cleanup EXIT

fixture_options=()
if [[ "${DESKTOP_BENCHMARK_LARGE:-0}" == "1" ]]; then
  fixture_options+=(--large-journey)
fi
"$benchmark_python" scripts/ui-fixture.py "$benchmark_dir/library" "${fixture_options[@]}" >&2
npm --prefix frontend run build -- --emptyOutDir --outDir "$benchmark_dir/frontend" >&2
FACE_MANAGER_DATA_DIR="$benchmark_dir/library" FACE_MANAGER_FRONTEND_DIST="$benchmark_dir/frontend" \
  "$benchmark_python" - "$benchmark_dir/url" >"$benchmark_dir/api.log" 2>&1 <<'PYTHON' &
import os
import socket
import sys
from pathlib import Path

listener = socket.socket()
listener.bind(("127.0.0.1", 0))
listener.set_inheritable(True)
Path(sys.argv[1]).write_text(f"http://127.0.0.1:{listener.getsockname()[1]}")
os.execv(sys.executable, [sys.executable, "-m", "uvicorn", "backend.app:app", "--fd", str(listener.fileno())])
PYTHON
benchmark_pid=$!
benchmark_url=""
for attempt in {1..60}; do
  kill -0 "$benchmark_pid"
  if [[ -s "$benchmark_dir/url" ]]; then
    benchmark_url="$(cat "$benchmark_dir/url")"
    if curl --silent --fail --max-time 1 "$benchmark_url/openapi.json" >/dev/null; then
      node scripts/benchmark-desktop.cjs "$benchmark_url"
      exit
    fi
  fi
  sleep 0.5
done
printf 'Benchmark backend did not start.\n' >&2
exit 1
