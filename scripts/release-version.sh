#!/usr/bin/env bash

set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
VERSION_FILE="${PROJECT_ROOT}/VERSION"

usage() {
  cat <<'EOF'
Usage: ./scripts/release-version.sh <major|minor|patch|X.Y.Z>

Updates the canonical VERSION file, frontend package metadata, and changelog.
It does not create a commit or Git tag.
EOF
}

[[ $# -eq 1 ]] || {
  usage
  exit 1
}

current_version="$(tr -d '[:space:]' < "${VERSION_FILE}")"
next_version="$(python3 - "${current_version}" "$1" <<'PYVERSION'
import re
import sys

current, requested = sys.argv[1:]
pattern = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"
if not re.fullmatch(pattern, current):
    sys.exit(f"Invalid current version: {current}")

current_parts = tuple(map(int, current.split(".")))
if requested in ("major", "minor", "patch"):
    index = ("major", "minor", "patch").index(requested)
    parts = list(current_parts[:index]) + [current_parts[index] + 1] + [0] * (2 - index)
    requested = ".".join(map(str, parts))
if not re.fullmatch(pattern, requested):
    sys.exit("Version must use X.Y.Z semantic versioning without leading zeros.")
if tuple(map(int, requested.split("."))) <= current_parts:
    sys.exit(f"Next version must be greater than current version {current}.")

print(requested)
PYVERSION
)"

# Prepare and verify all four files before touching the checkout.
staging="$(mktemp -d "${PROJECT_ROOT}/.release-version.XXXXXXXX")"
trap 'rm -rf -- "${staging}"' EXIT
mkdir "${staging}/"{backend,frontend,scripts}
cp -p "${PROJECT_ROOT}/"{CHANGELOG.md,VERSION} "${staging}/"
cp -p "${PROJECT_ROOT}/backend/changelog.py" "${staging}/backend/"
cp -p "${PROJECT_ROOT}/scripts/"{changelog.py,check-version.sh} "${staging}/scripts/"
cp -p "${PROJECT_ROOT}/frontend/"{package.json,package-lock.json} "${staging}/frontend/"

python3 "${staging}/scripts/changelog.py" check \
  --require-unreleased \
  --next-version "${next_version}"
printf '%s\n' "${next_version}" > "${staging}/VERSION"
npm --prefix "${staging}/frontend" version \
  "${next_version}" \
  --no-git-tag-version \
  --allow-same-version \
  --ignore-scripts >/dev/null
python3 "${staging}/scripts/changelog.py" release --version "${next_version}"
bash "${staging}/scripts/check-version.sh"

for file in frontend/package.json frontend/package-lock.json CHANGELOG.md VERSION; do
  mv -f -- "${staging}/${file}" "${PROJECT_ROOT}/${file}"
done

printf 'Version updated: %s -> %s\n' "${current_version}" "${next_version}"
