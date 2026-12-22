#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd -P)"
PYTHON="${PYTHON_BIN:-${PROJECT_ROOT}/backend/.venv/bin/python}"

if [[ ! -x "${PYTHON}" ]]; then
  printf 'Backend Python environment not found: %s\n' "${PYTHON}" >&2
  printf 'Run ./scripts/setup-dev.sh first.\n' >&2
  exit 1
fi

cd "${PROJECT_ROOT}"

# Watch runtime Python sources only. Tests, the virtual environment, SQLite,
# logs, thumbnails and the frontend must never restart the API process.
# Uvicorn compares exclusion directories against absolute watch event paths.
reload_excludes=()
for directory in tests .venv .pytest_cache; do
  exclusion="${PROJECT_ROOT}/backend/${directory}"
  if [[ -d "${exclusion}" ]]; then
    reload_excludes+=(--reload-exclude "${exclusion}")
  fi
done

exec "${PYTHON}" -m uvicorn backend.app:app \
  --reload \
  --reload-dir "${PROJECT_ROOT}/backend" \
  --reload-include '*.py' \
  "${reload_excludes[@]}" \
  --host "${FACE_MANAGER_DEV_HOST:-127.0.0.1}" \
  --port "${FACE_MANAGER_DEV_PORT:-8000}"
