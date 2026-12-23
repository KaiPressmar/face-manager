#!/usr/bin/env bash

set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

"${SCRIPT_DIR}/check-version.sh"
python3 "${SCRIPT_DIR}/changelog.py" check
python3 "${SCRIPT_DIR}/check-packaging.py"
"${SCRIPT_DIR}/check-code-quality.sh"
"${SCRIPT_DIR}/check-backend.sh"
node --test "${PROJECT_ROOT}"/frontend/tests/*.test.cjs
npm --prefix "${PROJECT_ROOT}/frontend" run check

printf 'All checks passed.\n'
