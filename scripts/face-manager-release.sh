#!/usr/bin/env bash
# Publish the next Face Manager release from your own computer.
#
# Runs the release runbook from CONTRIBUTING.md and .agents/skills/release-cut:
#   1. Enable GitHub Pages for the WLAN start page (Source: GitHub Actions)
#   2. Optional: set up update signing (key, repository secret, PR with public key)
#   3. Release preparation PR into develop (release-version.sh, check-all.sh)
#   4. Release PR from develop into main (merge commit)
#   5. Wait for CI and "Publish Release", then verify tag, release and installers
#   6. Check the WLAN start page deployment and sync local main/develop
#
# It never tags or creates the GitHub release itself; CI does that.
#
# Usage (from the repository root):
#   ./scripts/face-manager-release.sh [minor|patch|major|X.Y.Z] [--from STEP] [--skip-signing]
#
#   --from STEP      resume at step 1-6 after an interruption (e.g. --from 4)
#   --skip-signing   do not ask about update signing
#
# Requirements: git, gh (logged in with admin rights on the repository),
# python3, npm, and the backend environment from ./scripts/setup-dev.sh.

set -Eeuo pipefail

# The script switches branches; a copy outside the checkout keeps running even
# when this file does not exist on the branch it switches to.
if [[ -z "${FACE_MANAGER_RELEASE_COPY:-}" ]]; then
  copy="$(mktemp "${TMPDIR:-/tmp}/face-manager-release.XXXXXX")"
  cp -- "$0" "$copy"
  FACE_MANAGER_RELEASE_COPY="$copy" exec bash "$copy" "$@"
fi
trap 'rm -f -- "$FACE_MANAGER_RELEASE_COPY"' EXIT

REPO="KaiPressmar/face-manager"
BUMP="minor"
FROM_STEP=1
SKIP_SIGNING=0
KEY_FILE="${HOME}/face-manager-update-signing.key"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --from) FROM_STEP="${2:?--from needs a step number}"; shift 2 ;;
    --skip-signing) SKIP_SIGNING=1; shift ;;
    major|minor|patch) BUMP="$1"; shift ;;
    [0-9]*.[0-9]*.[0-9]*) BUMP="$1"; shift ;;
    -h|--help) sed -n '2,22p' "$FACE_MANAGER_RELEASE_COPY"; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2 ;;
  esac
done

say()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
info() { printf '    %s\n' "$*"; }
fail() { printf '\n\033[1;31mFehler: %s\033[0m\n' "$*" >&2; exit 1; }
ask()  { local answer; read -r -p "    $* [j/N] " answer; [[ "$answer" =~ ^[jJyY] ]]; }
need() { command -v "$1" >/dev/null 2>&1 || fail "'$1' ist nicht installiert."; }

python_with_crypto() {
  if [[ -x backend/.venv/bin/python ]]; then echo backend/.venv/bin/python
  elif [[ -x backend/.venv/Scripts/python.exe ]]; then echo backend/.venv/Scripts/python.exe
  else echo python3; fi
}

# Wait until a PR has checks, then until all of them finished successfully.
wait_for_checks() {
  local pr="$1" sha
  sha="$(gh pr view "$pr" --repo "$REPO" --json headRefOid -q .headRefOid)"
  info "Warte auf die CI von PR #$pr (Commit ${sha:0:7}) …"
  for _ in $(seq 1 60); do
    if [[ "$(gh api "repos/$REPO/commits/$sha/check-runs" -q '.total_count')" -gt 0 ]]; then break; fi
    sleep 10
  done
  # --watch returns non-zero as soon as a check fails.
  gh pr checks "$pr" --repo "$REPO" --watch --interval 30 >/dev/null \
    || fail "Die CI von PR #$pr ist fehlgeschlagen: gh pr checks $pr --repo $REPO"
  # Checks can be added late (e.g. Windows installer jobs); confirm the final state once more.
  sleep 20
  gh pr checks "$pr" --repo "$REPO" --watch --interval 30 >/dev/null \
    || fail "Die CI von PR #$pr ist fehlgeschlagen: gh pr checks $pr --repo $REPO"
  info "CI grün."
}

# Merge exactly the verified head and wait until GitHub reports MERGED.
merge_pr() {
  local pr="$1" method="$2" sha state
  sha="$(gh pr view "$pr" --repo "$REPO" --json headRefOid -q .headRefOid)"
  ask "PR #$pr jetzt mit '$method' mergen (Commit ${sha:0:7})?" || fail "Abgebrochen. Später fortsetzen mit --from."
  gh pr merge "$pr" --repo "$REPO" "--$method" --match-head-commit "$sha"
  for _ in $(seq 1 60); do
    state="$(gh pr view "$pr" --repo "$REPO" --json state -q .state)"
    [[ "$state" == "MERGED" ]] && { info "PR #$pr ist gemergt."; return; }
    sleep 10
  done
  fail "PR #$pr ist nach 10 Minuten noch nicht gemergt (Status: $state)."
}

# Wait for the run of a workflow for a commit and require success.
wait_for_run() {
  local workflow="$1" sha="$2" event="${3:-}" id=""
  info "Warte auf den Workflow '$workflow' für ${sha:0:7} …"
  for _ in $(seq 1 90); do
    id="$(gh run list --repo "$REPO" --workflow "$workflow" ${event:+--event "$event"} --limit 30 \
      --json databaseId,headSha -q "[.[] | select(.headSha == \"$sha\")][0].databaseId // empty")"
    [[ -n "$id" ]] && break
    sleep 20
  done
  [[ -n "$id" ]] || fail "Kein Lauf von '$workflow' für ${sha:0:7} gefunden."
  gh run watch "$id" --repo "$REPO" --exit-status --interval 60 >/dev/null \
    || fail "Der Workflow '$workflow' ist fehlgeschlagen: gh run view $id --repo $REPO --log-failed"
  info "'$workflow' erfolgreich (Lauf $id)."
}

state_file() { echo ".git/face-manager-release.state"; }
save_state() { printf '%s=%s\n' "$1" "$2" >> "$(state_file)"; }
load_state() { [[ -f "$(state_file)" ]] && grep -E "^$1=" "$(state_file)" | tail -n1 | cut -d= -f2- || true; }

# --- Preconditions -----------------------------------------------------------
need git; need gh; need python3; need npm
[[ -f VERSION && -f scripts/release-version.sh ]] || fail "Bitte im Wurzelordner von face-manager ausführen."
gh auth status >/dev/null 2>&1 || fail "gh ist nicht angemeldet: gh auth login"
[[ -z "$(git status --porcelain)" ]] || fail "Es gibt nicht committete Änderungen. Bitte zuerst aufräumen."
git fetch --quiet origin --tags --prune

# --- Step 1: GitHub Pages ------------------------------------------------------
if (( FROM_STEP <= 1 )); then
  say "1/6 GitHub Pages für die WLAN-Startseite"
  if build_type="$(gh api "repos/$REPO/pages" -q .build_type 2>/dev/null)"; then
    if [[ "$build_type" != "workflow" ]]; then
      gh api -X PUT "repos/$REPO/pages" -f build_type=workflow >/dev/null
      info "Quelle auf 'GitHub Actions' umgestellt."
    else
      info "Bereits aktiv (Quelle: GitHub Actions)."
    fi
  else
    gh api -X POST "repos/$REPO/pages" -f build_type=workflow >/dev/null \
      || fail "Pages ließ sich nicht aktivieren. Bitte unter Settings → Pages → Source: GitHub Actions einstellen."
    info "Pages aktiviert (Quelle: GitHub Actions)."
  fi
fi

# --- Step 2: optional update signing -------------------------------------------
if (( FROM_STEP <= 2 )) && (( ! SKIP_SIGNING )); then
  say "2/6 Update-Signatur (optional)"
  git switch --quiet develop && git pull --quiet --ff-only origin develop
  PY="$(python_with_crypto)"
  configured="$("$PY" scripts/update-signing-key.py configured 2>/dev/null || echo error)"
  if [[ "$configured" == "true" ]]; then
    gh secret list --repo "$REPO" | grep -q '^UPDATE_SIGNING_KEY' \
      || fail "Ein öffentlicher Schlüssel ist eingetragen, aber das Secret UPDATE_SIGNING_KEY fehlt."
    info "Bereits eingerichtet."
  elif [[ "$configured" == "error" ]]; then
    fail "Das Signaturwerkzeug läuft nicht. Bitte ./scripts/setup-dev.sh ausführen oder mit --skip-signing starten."
  elif ask "Sollen Updates ab dieser Version signiert werden?"; then
    if [[ ! -f "$KEY_FILE" ]]; then
      output="$("$PY" scripts/update-signing-key.py generate --private-key-out "$KEY_FILE")"
      printf '%s\n' "$output" | sed 's/^/    /'
    else
      info "Verwende den vorhandenen Schlüssel $KEY_FILE."
      output="$("$PY" - "$KEY_FILE" <<'PY'
import sys
from backend.services.update_signing import public_key_for
key = open(sys.argv[1], encoding="ascii").read().strip()
print(f'UPDATE_SIGNING_PUBLIC_KEYS: tuple[str, ...] = ("{public_key_for(key)}",)')
PY
)"
    fi
    line="$(printf '%s\n' "$output" | grep '^UPDATE_SIGNING_PUBLIC_KEYS' | tail -n1)"
    [[ -n "$line" ]] || fail "Der öffentliche Schlüssel wurde nicht ausgegeben."
    gh secret set UPDATE_SIGNING_KEY --repo "$REPO" < "$KEY_FILE"
    info "Secret UPDATE_SIGNING_KEY gesetzt."
    branch="chore/update-signing-key"
    git switch --quiet -C "$branch" origin/develop
    LINE="$line" python3 - <<'PY'
import os, pathlib
path = pathlib.Path("backend/services/update_signing.py")
text = path.read_text(encoding="utf-8")
old = "UPDATE_SIGNING_PUBLIC_KEYS: tuple[str, ...] = ()"
assert text.count(old) == 1, "Unexpected update_signing.py"
path.write_text(text.replace(old, os.environ["LINE"]), encoding="utf-8")
changelog = pathlib.Path("CHANGELOG.md")
text = changelog.read_text(encoding="utf-8")
bullet = "- Updates werden vor der Installation zusätzlich anhand einer digitalen Signatur geprüft.\n"
head, sep, rest = text.partition("## [Unreleased]")
section, nxt, tail = rest.partition("\n## [")
marker = "### Verbessert\n\n"
assert marker in section, "CHANGELOG Unreleased has no Verbessert section"
section = section.replace(marker, marker + bullet, 1)
changelog.write_text(head + sep + section + nxt + tail, encoding="utf-8")
PY
    python3 scripts/changelog.py check
    "$PY" scripts/update-signing-key.py configured | grep -q true || fail "Der Schlüssel wurde nicht erkannt."
    git add backend/services/update_signing.py CHANGELOG.md
    git commit --quiet -m "feat(updates): enable update signing"
    git push --quiet -u origin "$branch"
    body="$(mktemp)"
    cat > "$body" <<'EOF'
## Summary

Enable update signatures: adds the public key to `backend/services/update_signing.py`. The repository secret `UPDATE_SIGNING_KEY` is set.

## Change Classification

- [x] **User-visible change** — users can notice a feature, fix, workflow, performance, reliability, compatibility, or security difference
- [ ] **Internal-only change** — refactoring, tests, CI, tooling, documentation, dependencies, or release mechanics without a changed user experience

## User Impact

From this release on, the app only installs updates with a valid signature.

## Developer Notes

- Generated with `scripts/update-signing-key.py generate`; the private key is kept offline.
- The release workflow signs every installer and verifies it against this key before upload.

## Target Branch

- Feature, fix, documentation, or dependency PRs target `develop`.

## Validation

- [x] `python3 scripts/changelog.py check` and `scripts/update-signing-key.py configured` pass locally
- [x] User-visible outcomes are covered under `CHANGELOG.md` → `Unreleased`
- [x] `VERSION` was changed only when preparing a release — unchanged
EOF
    pr="$(gh pr create --repo "$REPO" --base develop --head "$branch" \
      --title "feat(updates): enable update signing" --body-file "$body" | grep -oE '[0-9]+$')"
    rm -f "$body"
    wait_for_checks "$pr"
    merge_pr "$pr" squash
    git switch --quiet develop && git pull --quiet --ff-only origin develop
    git branch -D "$branch" >/dev/null
    info "Wichtig: $KEY_FILE jetzt offline sichern (z. B. USB-Stick, Passwortmanager) und danach vom Rechner löschen."
  else
    info "Übersprungen."
  fi
fi

# --- Step 3: release preparation PR into develop --------------------------------
if (( FROM_STEP <= 3 )); then
  say "3/6 Release vorbereiten"
  git switch --quiet develop && git pull --quiet --ff-only origin develop
  python3 scripts/changelog.py check
  current="$(tr -d '[:space:]' < VERSION)"
  info "Aktuelle Version: $current, Erhöhung: $BUMP"
  info "Vor dem Release die README-Screenshots mit der aktuellen App vergleichen"
  info "(docs/screenshots/maintenance.md). Veraltete Bilder zuerst per eigenem PR erneuern."
  ask "Sind die README-Screenshots geprüft und aktuell?" || fail "Bitte zuerst die Screenshots prüfen."
  git switch --quiet -C chore/release-preparation origin/develop
  ./scripts/release-version.sh "$BUMP"
  version="$(tr -d '[:space:]' < VERSION)"
  changed="$(git diff --name-only | sort | tr '\n' ' ')"
  [[ "$changed" == "CHANGELOG.md VERSION frontend/package-lock.json frontend/package.json " ]] \
    || fail "Unerwartete Änderungen: $changed"
  info "Neue Version: $version. Die Versionshinweise lauten:"
  python3 - "$version" <<'PY'
import sys
text = open("CHANGELOG.md", encoding="utf-8").read()
start = text.index(f"## [{sys.argv[1]}]")
end = text.find("\n## [", start + 1)
print("\n".join("    " + line for line in text[start:end].splitlines()))
PY
  if ask "Versionshinweise jetzt im Editor nachbessern?"; then
    "${EDITOR:-nano}" CHANGELOG.md
    python3 scripts/changelog.py check
  fi
  ask "Version $version so vorbereiten?" || { git checkout -- .; git switch --quiet develop; fail "Abgebrochen."; }
  info "Führe ./scripts/check-all.sh aus (dauert einige Minuten) …"
  ./scripts/check-all.sh > .git/face-manager-check-all.log 2>&1 \
    || fail "check-all.sh ist fehlgeschlagen, siehe .git/face-manager-check-all.log"
  git add VERSION frontend/package.json frontend/package-lock.json CHANGELOG.md
  git commit --quiet -m "Release v$version"
  git push --quiet -u origin chore/release-preparation --force-with-lease
  body="$(mktemp)"
  sed -e 's/^- \[ \] `\.\/scripts\/check-all\.sh`/- [x] `.\/scripts\/check-all.sh`/' \
      -e 's/^- \[ \] Documentation/- [x] Documentation/' \
      -e 's/^- \[ \] User-visible outcomes/- [x] User-visible outcomes/' \
      -e 's/^- \[ \] `VERSION`/- [x] `VERSION`/' \
      -e 's/^- \[ \] The release follows/- [x] The release follows/' \
      -e "s|^Validation evidence: .*|Validation evidence: \`./scripts/check-all.sh\` passed locally; \`release-version.sh $BUMP\` changed only the four release files; README screenshots reviewed by the maintainer.|" \
      .agents/skills/release-cut/assets/release-prep-pr.md > "$body"
  pr="$(gh pr create --repo "$REPO" --base develop --head chore/release-preparation \
    --title "Release v$version" --body-file "$body" | grep -oE '[0-9]+$')"
  rm -f "$body"
  save_state version "$version"
  wait_for_checks "$pr"
  merge_pr "$pr" squash
  git switch --quiet develop && git pull --quiet --ff-only origin develop
  git branch -D chore/release-preparation >/dev/null 2>&1 || true
fi

version="$(load_state version)"
version="${version:-$(git show origin/develop:VERSION | tr -d '[:space:]')}"

# --- Step 4: release PR develop -> main ---------------------------------------
if (( FROM_STEP <= 4 )); then
  say "4/6 Release-PR von develop nach main (v$version)"
  git fetch --quiet origin
  [[ "$(git show origin/develop:VERSION | tr -d '[:space:]')" == "$version" ]] \
    || fail "develop steht nicht auf Version $version."
  pr="$(gh pr list --repo "$REPO" --base main --head develop --state open --json number -q '.[0].number // empty')"
  if [[ -z "$pr" ]]; then
    body="$(mktemp)"
    sed -e 's/^- \[ \] `\.\/scripts\/check-all\.sh`/- [x] `.\/scripts\/check-all.sh`/' \
        -e 's/^- \[ \] Documentation/- [x] Documentation/' \
        -e 's/^- \[ \] User-visible outcomes/- [x] User-visible outcomes/' \
        -e 's/^- \[ \] `VERSION`/- [x] `VERSION`/' \
        -e 's/^- \[ \] The release follows/- [x] The release follows/' \
        -e "s|^Validation evidence: .*|Validation evidence: release preparation for v$version passed \`./scripts/check-all.sh\` and CI on develop; README screenshots reviewed by the maintainer.|" \
        .agents/skills/release-cut/assets/release-pr.md > "$body"
    pr="$(gh pr create --repo "$REPO" --base main --head develop \
      --title "Release v$version" --body-file "$body" | grep -oE '[0-9]+$')"
    rm -f "$body"
  fi
  info "Release-PR: #$pr"
  sleep 10
  merge_state="$(gh pr view "$pr" --repo "$REPO" --json mergeStateStatus -q .mergeStateStatus)"
  [[ "$merge_state" != "BEHIND" && "$merge_state" != "DIRTY" ]] || fail \
    "PR #$pr ist '$merge_state'. develop muss erst mit main abgeglichen werden (siehe .agents/skills/release-cut/SKILL.md, Schritt 7)."
  wait_for_checks "$pr"
  merge_pr "$pr" merge
  save_state release_pr "$pr"
fi

# --- Step 5: CI publishes; verify the release -----------------------------------
if (( FROM_STEP <= 5 )); then
  say "5/6 Veröffentlichung von v$version abwarten und prüfen"
  pr="$(load_state release_pr)"
  [[ -n "$pr" ]] || pr="$(gh pr list --repo "$REPO" --base main --head develop --state merged --limit 1 --json number -q '.[0].number')"
  sha="$(gh pr view "$pr" --repo "$REPO" --json mergeCommit -q .mergeCommit.oid)"
  [[ -n "$sha" ]] || fail "Kein Merge-Commit für PR #$pr gefunden."
  wait_for_run "CI" "$sha" push
  wait_for_run "Publish Release" "$sha" workflow_run
  tag="v$version"
  [[ "$(gh release view "$tag" --repo "$REPO" --json isDraft -q .isDraft)" == "false" ]] \
    || fail "Das Release $tag ist noch ein Entwurf."
  [[ "$(gh api "repos/$REPO/commits/$tag" -q .sha)" == "$sha" ]] \
    || fail "Das Tag $tag zeigt nicht auf den Merge-Commit ${sha:0:7}."
  assets="$(gh api "repos/$REPO/releases/tags/$tag" -q '.assets[] | "\(.name) \(.size) \(.digest)"')"
  signing="$(git show "$sha:backend/services/update_signing.py" | grep -c '^UPDATE_SIGNING_PUBLIC_KEYS: tuple\[str, ...\] = ()' || true)"
  tmp="$(mktemp -d)"
  for package in "FaceManager-Setup-$version.exe" "FaceManager-Setup-GPU-$version.exe" "face-manager_${version}_amd64.deb"; do
    line="$(grep -E "^$package " <<< "$assets" || true)"
    [[ -n "$line" ]] || fail "Im Release fehlt $package."
    read -r _ size digest <<< "$line"
    (( size > 0 )) || fail "$package ist leer."
    grep -qE "^$package.sha256 " <<< "$assets" || fail "Im Release fehlt $package.sha256."
    gh release download "$tag" --repo "$REPO" --pattern "$package.sha256" --dir "$tmp" --clobber
    read -r sidecar name < "$tmp/$package.sha256"
    [[ "${name#\*}" == "$package" && "sha256:$sidecar" == "$digest" ]] \
      || fail "Die Prüfsumme von $package passt nicht."
    if [[ "$signing" == "0" ]]; then
      grep -qE "^$package.sig " <<< "$assets" || fail "Im Release fehlt $package.sig."
    fi
    printf '    %-42s %10s Bytes  %s\n' "$package" "$size" "$sidecar"
  done
  rm -rf "$tmp"
  info "Release: https://github.com/$REPO/releases/tag/$tag"
fi

# --- Step 6: WLAN start page and local branches --------------------------------
if (( FROM_STEP <= 6 )); then
  say "6/6 WLAN-Startseite und lokale Branches"
  sha="$(git ls-remote origin refs/heads/main | cut -f1)"
  ( wait_for_run "WLAN start page" "$sha" ) \
    || info "Bitte unter Actions → 'WLAN start page' prüfen, ob die Startseite veröffentlicht wurde."
  git fetch --quiet --all --tags --prune
  git switch --quiet main && git pull --quiet --ff-only origin main
  git switch --quiet develop && git pull --quiet --ff-only origin develop
  if git diff --quiet origin/main origin/develop; then
    info "main und develop haben denselben Inhalt."
  else
    info "Hinweis: develop enthält bereits weitere Änderungen nach dem Release."
  fi
  rm -f "$(state_file)"
  say "Fertig: v$version ist veröffentlicht."
fi
