---
name: release-cut
description: >
  Cut the next Face Manager version end to end. Runs the release-preparation
  runbook: bumps VERSION via scripts/release-version.sh, finalizes the German
  CHANGELOG Unreleased section into a dated release, merges the locally checked
  release-prep PR into develop, then opens and auto-merges the release PR from
  develop into main,
  monitors publishing, recovers transient artifact failures, and reports the
  release that CI publishes. Use when the user says "cut a release", "create the
  next release", "release a new version", "/release-cut". Does not tag or create
  the GitHub release itself — CI does that.
---

Drive the release runbook from `CONTRIBUTING.md`. Land committed work first with
**release-commit**; this skill only turns already-merged `develop` work into a
published version.

## Golden rules (never break)

- Never push directly to `develop` or `main`. Both hops go through PRs.
- Never `git tag` or `gh release create`. On a merge to `main`, CI runs, and on
  success `.github/workflows/release.yml` creates the annotated tag `vX.Y.Z`, the
  GitHub Release (notes rendered from `CHANGELOG.md`), and the desktop installers.
  Doing any of this by hand corrupts the release.
- Let `scripts/release-version.sh` do all version/changelog edits — do not hand-edit
  `VERSION`, `frontend/package.json`, `frontend/package-lock.json`, or move the
  `Unreleased` section yourself.
- Squash the release-prep PR into `develop`; use a **merge commit** for the release
  PR into `main` (preserves the release boundary).

## Steps

### 1. Preconditions

```bash
git switch develop && git pull --ff-only origin develop
git status                       # tree clean
python3 scripts/changelog.py check
```

When resuming an interrupted release, first locate the preparation PR, release
PR, tag, and publication run for the intended version. Continue from the last
confirmed step for that version. A merged preparation PR already finalized
`Unreleased`, so resume with the release PR instead of preparing a new version.

For a new release, `## [Unreleased]` must contain at least one item. If it is empty, **abort** and
tell the user there is nothing user-facing to release — land user-visible work via
release-commit first. (`release-version.sh` will otherwise fail its
`--require-unreleased` guard.)

### 2. Choose the version

Use an explicit `X.Y.Z` if the user gave one. Otherwise derive `major` / `minor` /
`patch` from the nature of the `Unreleased` items and **confirm with the user**
before proceeding. The target must be strictly newer than the current `VERSION`.

### 3. Refresh the README screenshots before version preparation

On the latest `develop`, compare the README tour with the running release
candidate. Walk through the documented views with public example data. Capture
fresh images for any stale or missing screenshots and update the surrounding
text and alt text. Review new or substantially changed workflows at desktop and
compact sizes where applicable. Check all image paths even when captures are
already current. Follow [Capture and verify README screenshots](../../../docs/screenshots/maintenance.md).

Land any fixes into `develop` via **release-commit** before continuing. Reuse
fresh captures from the feature PR if the documented UI still matches the
release candidate. Record the screenshot check and any refresh PR in the
release PR validation notes. Keep this work separate from the scripted
four-file version bump.

### 4. Prepare on a release branch

```bash
git switch -c chore/release-preparation
./scripts/release-version.sh <major|minor|patch|X.Y.Z>
git diff -- VERSION frontend/package.json frontend/package-lock.json CHANGELOG.md
```

Confirm the diff touches exactly those four files: `VERSION`, both frontend
manifests, and the finalized `CHANGELOG.md` (`Unreleased` → `## [X.Y.Z] - DATE`,
with a fresh empty `Unreleased`).

The script validates the generated files in a temporary directory before
updating the checkout. If preparation fails, inspect the error and the four
release files before retrying. Review the full staged and unstaged diff before
committing the version bump.

This is the last chance to polish wording before it ships. Read every bullet in
the new `## [X.Y.Z]` section as a non-technical user would: each one must plainly
say what changes for them, in everyday German, with no technical terms. Refine any
unclear bullet now, while it is part of this unmerged release prep — do **not**
touch sections from earlier, already-released versions.

### 5. Validate

```bash
./scripts/check-all.sh
```

### 6. Release-prep PR into develop

Copy `assets/release-prep-pr.md` from this skill into a temporary file. Fill the
validation evidence and check only the boxes supported by that evidence.

```bash
git add VERSION frontend/package.json frontend/package-lock.json CHANGELOG.md
git commit -m "Release v$(cat VERSION)"
git push -u origin HEAD
gh pr create --base develop --title "Release v$(cat VERSION)" \
  --body-file <completed-release-prep-body>
```

Record the PR number and confirm the head SHA matches the locally validated
commit. Repeat local validation on a head change. No automatic CI or required
status checks are expected for the preparation PR into `develop`. Pass the
verified SHA to the merge command and confirm `state=MERGED` before proceeding.

```bash
pr_head=$(gh pr view <prep-pr-number> --json headRefOid --jq .headRefOid)
test "$pr_head" = "$(git rev-parse HEAD)" &&
  gh pr merge <prep-pr-number> --squash --match-head-commit "$pr_head"
```

### 7. Release PR from develop into main

Copy `assets/release-pr.md` into a temporary file and fill the actual validation
evidence, including the screenshot review. Retain the user-visible classification.

```bash
git switch develop && git pull --ff-only origin develop
gh pr create --base main --head develop --title "Release v$(cat VERSION)" \
  --body-file <completed-release-body>
gh pr view <release-pr-number> --json mergeStateStatus,headRefOid
```

If GitHub reports `BEHIND`, update the head with
`gh pr update-branch <release-pr-number>` if supported and permitted. If that
operation is unavailable or blocked by protection on `develop`, fetch
`origin` and create a `chore/*` branch from current `origin/develop` and merge current `origin/main`
into it. Review the merged tree against `origin/develop` and investigate any
unexpected content changes. Open a PR into `develop` using the regular PR
template and classify an ancestry-only sync as internal. After local
validation, land that PR with a **merge commit** to preserve the ancestry from
`main`. If branch policy prevents a merge commit, surface the blocker without
bypassing protection. Refresh the release PR and confirm the intended release
contents after the sync.

Capture the current release PR head SHA and watch its CI. Verify that every
applicable release check passed, including `Metadata and scripts`, `Backend`,
`Frontend`, and
`Require develop as source`. Confirm that the head SHA still matches. A rerun of
an old PR event retains that event's payload. After updating the head or body,
use checks from the current PR event.

```bash
pr_head=$(gh pr view <release-pr-number> --json headRefOid --jq .headRefOid)
gh pr checks <release-pr-number> --watch --fail-fast &&
  test "$pr_head" = "$(gh pr view <release-pr-number> --json headRefOid --jq .headRefOid)" &&
  gh pr merge <release-pr-number> --merge --auto --match-head-commit "$pr_head"
```

Confirm the release PR merged and record its merge commit.

### 8. Let CI publish; then report

Do **not** tag or create the release. Capture the release PR's merge commit, find
the main CI run for that commit, and wait for it to succeed. Then find the
subsequent `Publish Release` workflow run triggered by `workflow_run`.

Prefer low-noise JSON status queries every 30–60 seconds over an unbounded
`gh run watch`: the latter repeats the full job tree and can flood the working
context during long Windows builds.

```bash
gh run view <run-id> --json status,conclusion,jobs \
  --jq '{status,conclusion,jobs:[.jobs[]|{name,status,conclusion}]}'
gh release view "v$(cat VERSION)" --json apiUrl,url,tagName,isDraft,isPrerelease,assets
```

The release workflow prepares a draft, builds and checks the Windows and Ubuntu
installers, and publishes after the build jobs succeed and all three installer and
checksum pairs are present. Keep monitoring until `Publish verified release`
finishes and `isDraft` is `false`.

If an installer job fails, inspect its failed log before changing code. Retry the
failed jobs once only when the log proves a transient infrastructure problem such
as an incomplete package download or runner timeout:

```bash
gh run view <run-id> --log-failed
gh run rerun <run-id> --failed
gh run watch <run-id> --exit-status
```

For deterministic failures, follow the recovery rules in `CONTRIBUTING.md`.
Retry publishing the same unchanged commit where permitted. Fix source failures
through a PR and use a newer version if a tag or draft already exists.

After publication, verify that the tag resolves to the recorded release merge
commit (`gh api repos/<owner>/<repo>/commits/<tag> --jq .sha`). Verify all six
assets from the release's paginated REST asset list (`apiUrl` identifies the
release). For each installer below and its corresponding `.sha256` file,
check for an uploaded asset with non-zero size, a download URL and a SHA-256
digest. Verify the sidecars name the correct installer and match the installer
digests. Report the three installer sizes and their SHA-256 digests.

- `FaceManager-Setup-X.Y.Z.exe`
- `FaceManager-Setup-GPU-X.Y.Z.exe`
- `face-manager_X.Y.Z_amd64.deb`

If CI failed before publishing, report that instead — never fill the gap by
tagging or creating the release manually.

### 9. Sync local branches after the release

Bring both long-lived branches up to date so the next cycle starts clean:

```bash
git fetch --all --tags --prune
git switch main   && git pull --ff-only origin main
git switch develop && git pull --ff-only origin develop
git status --short --branch
git diff --exit-code origin/main origin/develop
git rev-list --left-right --count origin/main...origin/develop
```

The two remote branches should have identical file content immediately after the
release, although `main` normally has one additional release merge commit. Do not
mistake that expected graph difference for content drift. Delete a leftover local
release-prep branch only after its PR is confirmed merged and the worktree is
clean and its tip matches the verified prep PR head. A squash-merged branch may require `git branch -D` because its original
commit is intentionally not an ancestor of `develop`.

If `develop` has already moved ahead, report that fact instead of forcing content
equality, and base subsequent work on the updated `develop`.

## Boundaries

Turns merged `develop` work into a published release. It does not author feature
work or changelog content — that happens earlier via **release-commit**.
