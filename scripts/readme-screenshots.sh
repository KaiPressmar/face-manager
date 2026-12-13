#!/usr/bin/env bash
# Capture the README screenshots against an isolated example library (see docs/screenshots/maintenance.md).
#   ./scripts/readme-screenshots.sh                       # all scenes into docs/screenshots/
#   README_SCREENSHOTS_ONLY=appearance,photo-map ./scripts/readme-screenshots.sh
# README_SCREENSHOT_SOURCES caches the downloaded public-domain originals between runs (default: a temp dir).
# README_SCREENSHOT_OUT writes the WebP files elsewhere, for example to compare them first.
# README_SCREENSHOT_MODELS caches the two search models (default: SOURCES/models), which the search scenes download.
# The `wlan` phase needs a private IPv4 interface (set FACE_MANAGER_LAN_BIND when there are several).
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PYTHON="${PYTHON_BIN:-${PROJECT_ROOT}/backend/.venv/bin/python}"
API_PORT="${README_SCREENSHOT_API_PORT:-8197}"
WEB_PORT="${README_SCREENSHOT_WEB_PORT:-5197}"
OUT="${README_SCREENSHOT_OUT:-${PROJECT_ROOT}/docs/screenshots}"

[[ -x "$PYTHON" ]] || { printf 'Backend Python environment missing: %s (run ./scripts/setup-dev.sh)\n' "$PYTHON" >&2; exit 1; }
[[ -x "${PROJECT_ROOT}/frontend/node_modules/.bin/vite" ]] || { printf 'Run npm --prefix frontend install first.\n' >&2; exit 1; }
if [[ -z "${NODE_PATH:-}" ]] && command -v npm >/dev/null 2>&1; then
  GLOBAL_MODULES="$(npm root -g 2>/dev/null || true)"
  if [[ -n "$GLOBAL_MODULES" ]] && NODE_PATH="$GLOBAL_MODULES" node -e 'require("playwright")' 2>/dev/null; then
    export NODE_PATH="$GLOBAL_MODULES"
  fi
fi
if [[ -z "${PLAYWRIGHT_BROWSERS_PATH:-}" && -d /opt/pw-browsers ]]; then
  export PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers
fi
node -e 'require("playwright")' 2>/dev/null || {
  printf 'Playwright is required; set NODE_PATH to a node_modules directory that contains it.\n' >&2; exit 1; }
for port in "$API_PORT" "$WEB_PORT"; do
  if (exec 3<>"/dev/tcp/127.0.0.1/${port}") 2>/dev/null; then
    printf 'Port %s is in use; set README_SCREENSHOT_API_PORT/README_SCREENSHOT_WEB_PORT.\n' "$port" >&2
    exit 1
  fi
done

# Photo paths appear in some pictures, so the example library lives at a short, fixed path.
WORK="${README_SCREENSHOT_WORK:-/tmp/face-manager-demo}"
mkdir -- "$WORK" || { printf '%s exists; remove it or set README_SCREENSHOT_WORK.\n' "$WORK" >&2; exit 1; }
SOURCES="${README_SCREENSHOT_SOURCES:-${WORK}/sources}"
MODELS="${README_SCREENSHOT_MODELS:-${SOURCES}/models}"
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
    printf '\nAPI log:\n' >&2; tail -30 "$WORK/api.log" 2>/dev/null >&2 || true
  fi
  if [[ "${README_SCREENSHOT_KEEP:-0}" == "1" ]]; then printf 'Work directory kept: %s\n' "$WORK"; else rm -rf -- "$WORK"; fi
  exit "$result"
}
trap cleanup EXIT
cd "$PROJECT_ROOT"
"$PYTHON" scripts/readme-screenshot-fixture.py "$WORK/data" --sources "$SOURCES"
scene_env() {
  env README_API_BASE="http://127.0.0.1:${API_PORT}/api" README_WEB_BASE="http://127.0.0.1:${WEB_PORT}" \
    README_FIXTURE_MANIFEST="$WORK/data/readme-screenshots.json" README_PNG_DIR="$WORK/png" README_WORK_DIR="$WORK" "$@"
}
# Later phases restart the API on a prepared copy of the untouched library; list those with a requested scene.
mapfile -t PHASES < <(scene_env README_SCREENSHOT_PHASE=list node scripts/readme-screenshots.cjs)
# The WLAN scenes pair a real second browser; that needs a private IPv4 address on this computer.
if [[ " ${PHASES[*]} " == *" wlan "* ]] && ! "$PYTHON" -c 'from backend.lan_access import LanConfig; LanConfig.from_network()' 2>/dev/null; then
  printf 'Skipping the wlan scenes: no single private IPv4 interface (set FACE_MANAGER_LAN_BIND).\n' >&2
  PHASES=("${PHASES[@]/wlan}")
  mapfile -t PHASES < <(printf '%s\n' "${PHASES[@]}" | sed '/^$/d')
fi
for phase in "${PHASES[@]}"; do
  cp -a "$WORK/data" "$WORK/data-$phase"
  "$PYTHON" scripts/readme-screenshot-fixture.py "$WORK/data-$phase" --variant "$phase" --models "$MODELS"
done
start_api() {
  env "${@:2}" FACE_MANAGER_DATA_DIR="$1" "$PYTHON" -m uvicorn backend.app:app --host 127.0.0.1 --port "$API_PORT" >>"$WORK/api.log" 2>&1 &
  API_PID=$!
}
# The WLAN scenes drive the real pairing flow: the test fixture serves the API and the phone bundle on one port.
start_lan_api() {
  env FACE_MANAGER_DATA_DIR="$1" FACE_MANAGER_LAN_FIXTURE_PORT="$API_PORT" FACE_MANAGER_LAN_FIXTURE_ROOT=1 \
    FACE_MANAGER_LAN_DIST="$WORK/dist-lan" "$PYTHON" -m scripts.lan-ui-fixture "$WORK/lan-ready" >>"$WORK/api.log" 2>&1 &
  API_PID=$!
}
stop_api() {
  kill "$API_PID" 2>/dev/null || true
  wait "$API_PID" 2>/dev/null || true
  API_PID=""
}
start_api "$WORK/data"
# A production build, as users see it: the development server's StrictMode double effects differ in places.
(cd frontend && ./node_modules/.bin/vite build --outDir "$WORK/dist" --emptyOutDir --logLevel warn) >"$WORK/vite-build.log" 2>&1 \
  || { tail -20 "$WORK/vite-build.log" >&2; exit 1; }
(cd frontend && FACE_MANAGER_VITE_API_TARGET="http://127.0.0.1:$API_PORT" exec ./node_modules/.bin/vite preview --outDir "$WORK/dist" \
  --host 127.0.0.1 --port "$WEB_PORT" --strictPort) >"$WORK/vite.log" 2>&1 &
WEB_PID=$!
for _ in {1..60}; do
  if curl --silent --fail "http://127.0.0.1:${API_PORT}/openapi.json" >/dev/null && curl --silent --fail "http://127.0.0.1:${WEB_PORT}/" >/dev/null; then
    break
  fi
  kill -0 "$API_PID" 2>/dev/null && kill -0 "$WEB_PID" 2>/dev/null || { printf 'A server exited early.\n' >&2; exit 1; }
  sleep 0.5
done
mkdir -p "$WORK/png"
status=0
run_phase() {
  scene_env README_SCREENSHOT_PHASE="$1" node scripts/readme-screenshots.cjs || status=$?
}
wait_for_api() {
  for _ in {1..160}; do
    curl --silent --fail "http://127.0.0.1:${API_PORT}/openapi.json" >/dev/null && return 0
    sleep 0.5
  done
  printf 'The API did not start.\n' >&2
  return 1
}
run_phase main
for phase in "${PHASES[@]}"; do
  stop_api
  extra=()
  # The shared library is a developer preview; its scene starts a shared state, which needs the write test.
  [[ "$phase" == shared-library ]] && extra=(FACE_MANAGER_SHARED_LIBRARY_PREVIEW=1 FACE_MANAGER_SHARED_LIBRARY_WRITE_TEST=1)
  if [[ "$phase" == wlan ]]; then
    (cd frontend && ./node_modules/.bin/vite build --config vite.lan.config.js --outDir "$WORK/dist-lan/lan" --emptyOutDir --logLevel warn) \
      >"$WORK/vite-lan-build.log" 2>&1 || { tail -20 "$WORK/vite-lan-build.log" >&2; exit 1; }
    start_lan_api "$WORK/data-$phase"
  else
    start_api "$WORK/data-$phase" "${extra[@]}"
  fi
  wait_for_api && run_phase "$phase"
done
mkdir -p "$OUT"
"$PYTHON" - "$WORK/png" "$OUT" <<'PY'
import sys
from pathlib import Path
from PIL import Image

source, target = Path(sys.argv[1]), Path(sys.argv[2])
for png in sorted(source.glob("*.png")):
    with Image.open(png) as image:
        image.convert("RGB").save(target / f"{png.stem}.webp", "WEBP", quality=82, method=6)
    print(f"{target / png.stem}.webp {image.size[0]}x{image.size[1]}")
PY
exit "$status"
