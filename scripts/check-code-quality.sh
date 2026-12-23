#!/usr/bin/env bash
set -Eeuo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
python="${PYTHON_BIN:-./backend/.venv/bin/python}"

"${python}" -m ruff check backend scripts packaging
"${python}" -m ruff format --check backend scripts packaging
npm --prefix frontend run lint

# Exclude ignored local files without scanning caches, libraries or other worktrees.
git ls-files -z --cached --others --exclude-standard -- \
  '*.js' '*.cjs' '*.mjs' '*.jsx' '*.ts' '*.cts' '*.mts' '*.tsx' \
  '*.css' '*.html' '*.json' '*.jsonc' '*.yml' '*.yaml' '*.md' '*.webmanifest' |
  while IFS= read -r -d '' file; do
    if [[ -f "${file}" ]]; then
      printf '%s\0' "${file}"
    fi
  done |
  xargs -0 -r node frontend/node_modules/prettier/bin/prettier.cjs --check --
