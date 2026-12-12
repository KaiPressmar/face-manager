#!/usr/bin/env bash
# Run the real backend on a generated scale library and check latency budgets.
#
#   scripts/check-scale.sh [--size small|medium|large] [--minutes N]
#       [--scenario reads,accept-quiet,writes,undo-redo,upgrade] [--report PATH]
#       [--template DIR] [--legacy-template DIR] [--poll-seconds S] [--keep]
#
# Generates (scripts/scale-library.py) or copies (--template, cp -a) a library
# into a temporary directory, starts `python -m uvicorn backend.app:app` on a
# free port in 8500-8599 with an isolated FACE_MANAGER_DATA_DIR and all
# background workers enabled, drives it with scripts/check-scale.py, stops
# only the processes it started and prints the report. The upgrade scenario
# uses a second library generated with --legacy-recipe and a second backend.
# Exit status 1 means a violation that scripts/scale-known-issues.json does
# not list.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PROJECT_ROOT="$(pwd)"
PYTHON="${PYTHON_BIN:-${PROJECT_ROOT}/backend/.venv/bin/python}"

size=medium
minutes=5
poll_seconds=5
scenarios=all
report=""
template=""
legacy_template=""
keep=0
usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; }
while [[ $# -gt 0 ]]; do
  case "$1" in
    --size) size="$2"; shift 2 ;;
    --minutes) minutes="$2"; shift 2 ;;
    --scenario|--scenarios) scenarios="$2"; shift 2 ;;
    --poll-seconds) poll_seconds="$2"; shift 2 ;;
    --report) report="$2"; shift 2 ;;
    --template) template="$2"; shift 2 ;;
    --legacy-template) legacy_template="$2"; shift 2 ;;
    --keep) keep=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
  esac
done
case "$size" in small|medium|large) ;; *) printf 'Unknown size: %s\n' "$size" >&2; exit 2 ;; esac
if [[ ! -x "$PYTHON" ]]; then
  printf 'Backend Python environment not found: %s (run scripts/setup-dev.sh)\n' "$PYTHON" >&2
  exit 1
fi
if [[ -n "$report" ]]; then
  report="$(cd "$(dirname "$report")" && pwd)/$(basename "$report")"
fi

work="$(mktemp -d "${TMPDIR:-/tmp}/face-manager-scale.XXXXXXXX")"
server_pid=""

stop_server() {
  if [[ -z "$server_pid" ]]; then
    return
  fi
  # The backend runs in its own process group (setsid), so this reaches its
  # worker processes and nothing else.
  kill -TERM -- "-$server_pid" 2>/dev/null || true
  for _ in $(seq 1 40); do
    kill -0 "$server_pid" 2>/dev/null || break
    sleep 0.5
  done
  kill -KILL -- "-$server_pid" 2>/dev/null || true
  wait "$server_pid" 2>/dev/null || true
  server_pid=""
}

cleanup() {
  local result=$?
  trap - EXIT INT TERM
  stop_server
  if [[ "$keep" == "1" ]]; then
    printf 'Kept work directory: %s\n' "$work" >&2
  else
    rm -rf -- "$work"
  fi
  exit "$result"
}
trap cleanup EXIT INT TERM

free_port() {
  "$PYTHON" - <<'PY'
import random, socket
ports = list(range(8500, 8600))
random.shuffle(ports)
for port in ports:
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            continue
        print(port)
        break
else:
    raise SystemExit("no free port in 8500-8599")
PY
}

prepare_library() { # target legacy(0|1) template
  local target="$1" legacy="$2" source="$3" started
  started=$(date +%s)
  if [[ -n "$source" ]]; then
    cp -a -- "$source" "$target"
  else
    local options=(--size "$size")
    [[ "$legacy" == "1" ]] && options+=(--legacy-recipe)
    "$PYTHON" scripts/scale-library.py "$target" "${options[@]}" >"$work/generate.log" 2>&1 || {
      tail -20 "$work/generate.log" >&2
      return 1
    }
  fi
  # lock_monitor and the slow-request watchdog log at WARNING; the default
  # file log level (ERROR) would drop them. Only this temporary copy changes.
  "$PYTHON" - "$target/database.sqlite" <<'PY'
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as conn:
    conn.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES ('file_log_level', 'WARNING')")
PY
  printf 'Library %s ready in %ss\n' "$target" "$(( $(date +%s) - started ))" >&2
}

run_phase() { # phase library
  local phase="$1" library="$2" port started
  port="$(free_port)"
  started="$("$PYTHON" -c 'import time; print(time.time())')"
  FACE_MANAGER_DATA_DIR="$library" setsid "$PYTHON" -m uvicorn backend.app:app \
    --host 127.0.0.1 --port "$port" >"$work/server-$phase.log" 2>&1 &
  server_pid=$!
  printf 'Backend %s (pid %s) on port %s, phase %s\n' "$library" "$server_pid" "$port" "$phase" >&2
  local status=0
  "$PYTHON" scripts/check-scale.py run --base-url "http://127.0.0.1:$port" --data-dir "$library" \
    --phase "$phase" --scenarios "$scenarios" --minutes "$minutes" --poll-seconds "$poll_seconds" --size "$size" \
    --started-at "$started" --server-pid "$server_pid" --out "$work/raw-$phase.json" || status=$?
  stop_server
  if [[ "$status" -ne 0 ]]; then
    printf 'Phase %s ended early (status %s); server log tail:\n' "$phase" "$status" >&2
    tail -30 "$work/server-$phase.log" >&2
  fi
  raws+=("$work/raw-$phase.json")
}

wants() { [[ "$scenarios" == "all" || ",$scenarios," == *",$1,"* ]]; }

raws=()
if wants reads || wants accept-quiet || wants writes || wants undo-redo; then
  prepare_library "$work/library" 0 "$template"
  run_phase main "$work/library"
fi
if wants upgrade; then
  prepare_library "$work/legacy" 1 "$legacy_template"
  run_phase upgrade "$work/legacy"
fi
if [[ ${#raws[@]} -eq 0 ]]; then
  printf 'No scenario selected.\n' >&2
  exit 2
fi
evaluate=("$PYTHON" scripts/check-scale.py evaluate "${raws[@]}")
[[ -n "$report" ]] && evaluate+=(--report "$report")
"${evaluate[@]}"
