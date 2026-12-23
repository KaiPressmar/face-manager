# Contributing

This document is the source of truth for the development and release workflow.
The [CI workflow](.github/workflows/ci.yml), [main-branch policy](.github/workflows/main-branch-policy.yml),
and [release workflow](.github/workflows/release.yml) are the executable source
of truth if this document and automation ever disagree.

## Workflow Overview

```text
work branch --------> PR -----> develop
release-prep branch -> PR -----> develop
                                  |
                                  v
                          release PR to main
                                  |
                             merge commit
                                  |
                                  v
                                main
                                  |
                           successful CI
                                  |
                                  v
                  tag + release + desktop artifacts
```

## Branch Model

| Branch                                    | Purpose                                 | Accepted changes                                                                               |
| ----------------------------------------- | --------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `develop`                                 | Integration branch for the next release | Feature, fix, documentation, dependency, and release-preparation changes through pull requests |
| `main`                                    | Exact source of released versions       | Release pull requests whose source branch is `develop`                                         |
| `feature/*`, `fix/*`, `docs/*`, `chore/*` | Focused work                            | Changes intended for a pull request into `develop`                                             |

Do not push feature work directly to `develop` or `main`. Do not open a pull
request to `main` from any branch other than `develop`; the **Main Branch
Policy** workflow rejects it.

Suggested branch names:

```text
feature/folder-metadata
fix/import-progress
docs/setup-notes
chore/dependency-updates
```

## Development Workflow

### 1. Start from the current integration branch

```bash
git switch develop
git pull --ff-only origin develop
git switch -c feature/my-change
```

Choose the prefix that matches the work. Keep unrelated changes in separate
branches and pull requests.

### 2. Prepare and run the application

Install or reconcile the Ubuntu/WSL2 development environment:

```bash
./scripts/setup-dev.sh
```

The script is safe to rerun. It creates `backend/.venv` with Ubuntu's Python
when needed and installs the frontend from `frontend/package-lock.json`. Node.js
must be at least the major version in `.nvmrc`, which is also the build and CI
default. Each clone or worktree has its own environment and dependencies; run
setup there instead of copying a virtual environment from another checkout.
Use `--cpu` or `--gpu` to choose a runtime explicitly. Use
`./scripts/setup-dev.sh --check` to verify the existing environment without
installing packages or building.

Open the repository root in VS Code (in an Ubuntu WSL window on Windows).
Install the recommended extensions, then use **Setup: Development environment**
and **Full Stack: Debug**. If VS Code remembers a different interpreter, select
this checkout's `backend/.venv` with **Python: Select Interpreter**. The debugger
uses the same interpreter as the editor. Accept the prompt to use the
workspace TypeScript version so IntelliSense and the build use the same SDK.

Run **Full Stack: Dev servers** or `backend/.venv/bin/python scripts/dev-stack.py`
to restart both servers. **Full Stack: Debug** performs the same cleanup before
launching the debugger. Use **Full Stack: Stop dev servers** or add `--stop-only`
to stop both. Cleanup matches the current user's Uvicorn reloader and Vite in
this checkout on the configured ports. Other services must be stopped separately.
Run `./scripts/check-dev-stack.sh` to test restarts on isolated ports.

For separate terminals, start the backend with `./scripts/dev-backend.sh` and the frontend with
`npm --prefix frontend run dev`. The backend watcher intentionally reloads only
runtime Python sources; tests, the virtual environment, generated data, and
frontend changes do not restart it. Vite handles frontend source changes with
HMR, proxies `/api` to port 8000, and fails clearly if its fixed port 5173 is
already occupied.

### 3. Validate the change

Run the complete local check before pushing:

```bash
./scripts/check-all.sh
```

That command runs, in order:

1. Semantic-version consistency checks.
2. Changelog format checks.
3. Packaging metadata and dependency-inventory checks.
4. Formatting and lint checks.
5. Python dependency validation, compilation, and the backend unit tests.
6. Frontend behavior tests, TypeScript checking, and a production Vite build.

Run `./scripts/check-code-quality.sh` (or **Check: Formatting and lint** in VS
Code) for a faster, read-only check. Ruff formats and lints Python; Prettier
formats frontend code and supported repository text files, while ESLint checks
JavaScript and TypeScript. The formatter skips published notes, third-party
materials, generated assets and lockfiles. The same pinned tools run in the
editor, commit hook and release CI; pull requests to `develop` still use local
validation.

Setup enables the repository's commit hook unless Git already has custom hooks.
It checks staged files and formats them without staging any extra changes.
If a formatter changes a file, inspect and stage the intended changes again,
then repeat the commit. This preserves partially staged work. To run the hooks
over all tracked files, use `backend/.venv/bin/python -m pre_commit run --all-files`.
If you maintain a custom hook, chain `.githooks/pre-commit` from it.

Backend tests use an isolated temporary data directory, so validation does not
initialize or lock the library used by a running development server.

Also test user-visible behavior manually where applicable. Update documentation
in the same pull request when commands, configuration, UI behavior, or release
outputs change.

Face Manager targets Windows and Ubuntu PCs and laptops. Validate UI changes in
a desktop window and a smaller laptop window with a mouse and keyboard. Include
window resizing and text zoom where the change affects layout or navigation.
Use the [UI guidelines](docs/ui-guidelines.md) when designing and reviewing new or
changed interfaces.

For changes to library migrations or regrouping, run the **Ubuntu packaged
regroup smoke test**. Extract the candidate `.deb` with `dpkg-deb -x` and set
`candidate_bundle` to the extracted `opt/face-manager` directory. Point
`--legacy-bundle` at a package with an older schema to test the schema upgrade
as well:

```bash
/usr/bin/python3 -IB scripts/check-packaged-regroup.py --bundle "$candidate_bundle" --legacy-bundle /opt/face-manager
```

The test starts the packaged backend without a desktop window and checks that
review decisions survive a running regroup, cancellation, and a fresh startup.
It only uses a disposable synthetic library and does not download models.
Omit `--legacy-bundle` to test a recipe upgrade without changing the schema.

The manually triggered **Windows and Ubuntu SMB interoperability proof** drives
separate Windows UNC and Ubuntu 26.04 CIFS clients against a temporary Windows
SMB share on one host. To run it directly, use elevated PowerShell on a Windows
test machine with the SMB Server service running and an Ubuntu WSL2 distribution
in NAT mode with `cifs-utils`, `iproute2`, and `python3` installed.

```powershell
./scripts/test-wsl-smb.ps1 -Distribution Ubuntu-26.04
```

### Release notes and developer notes

Before opening or updating a pull request, review the complete change from an
end-user perspective. Classify the PR using exactly one checkbox in the pull
request template:

| Classification | Changelog                                                             | Pull request                                                                    |
| -------------- | --------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| User-visible   | Required under `Unreleased`                                           | Summarize user impact and record technical details under **Developer notes**    |
| Internal-only  | No release-note item                                                  | Explain purpose, implementation, risk, and validation under **Developer notes** |
| Mixed          | Required only for the visible outcome; select **User-visible change** | Keep all internal work under **Developer notes**                                |

A change is user-visible when someone using the released application can notice
a meaningful before/after difference: a capability, workflow, corrected bug,
visible performance improvement, reliability improvement, compatibility change,
or security behavior. A change is internal-only when its value requires
developer context, such as a refactor, test, CI change, developer tooling,
comment, internal log, dependency refresh without changed behavior, or release
automation.

For every user-visible outcome, add or refine an entry under `## [Unreleased]`
in `CHANGELOG.md`:

- Write concise German for people using the application, not for developers.
- Use `Neu` for new capabilities, `Verbessert` for better existing behavior, and
  `Behoben` for corrected user-facing problems.
- Describe the outcome rather than files, endpoints, database changes, classes,
  algorithms, dependencies, tests, or internal architecture.
- Combine related changes and update existing bullets instead of producing a
  chronological commit list.
- Do not mention internal work generically just to include it. If users cannot
  understand the benefit without implementation context, leave it out.
- Never edit a released version section. Corrections to released behavior belong
  in the next `Unreleased` section.

Example:

```text
Avoid:  "Added SSE endpoint and thumbnail warmup queue."
Prefer: "Importe und Vorschaubilder aktualisieren ihren Status jetzt live im Hintergrund."

Internal-only example — PR developer notes, no changelog item:
"Refactored event subscriptions and added reconnect regression tests."

Mixed example:
- Changelog: "Aktivitäten aktualisieren sich nach einer unterbrochenen Verbindung wieder automatisch."
- Developer notes: "Centralized SSE reconnect handling and added lifecycle tests."
```

Validate the format directly when working only on release notes:

```bash
python3 scripts/changelog.py check
```

Classify each pull request in its description. User-visible application changes
must update `CHANGELOG.md`; internal-only changes may omit it. On release pull
requests into `main`, **Metadata and scripts** checks the classification and
changelog against the base branch.

### Keep the README and in-app help current

Review the README, screenshots, and related in-app help whenever a user-facing
workflow or label changes. Update the affected material in the same pull request.
Use the labels people see in the app and short German instructions. Replace
screenshots when the controls or steps they illustrate change. Mention in the
pull request what you checked and which material you updated.

#### Check suggestions during background updates

- Select recommended groups for the same person that contain different faces
  from the same photo or an exact copy. After submitting, check that the app
  marks the conflicting crops, moves focus to the first conflict on request,
  and disables confirmation until the selection resolves every conflict.
  Check both a desktop and a compact window. Keep the remaining selections and
  confirm that only those faces are assigned.
- While a face grouping task is queued or running in **Aktivitäten**, confirm
  five valid suggestions in succession. Check that each assignment saves and
  can be undone. The active task should continue. Any groups still due for an
  update should be processed together after the review activity settles.

### 4. Open a pull request into `develop`

```bash
git push -u origin HEAD
```

Open the pull request with `develop` as its base branch and complete the pull
request template. `VERSION` must remain unchanged in ordinary development pull
requests.

Pull requests targeting `develop` do not start automatic CI and have no
required status checks. Merging into `develop` does not start CI either. Run
`./scripts/check-all.sh` locally and record the results in the pull request
before merging. The Windows installer migration and SMB workflows use manual
dispatch. GitHub lists new manual triggers after they reach the default branch.

Ready-for-review release pull requests into `main` run the full suite. Pushes
to `main` retain the exact-tree reuse check and full fallback before publication.
The release workflow still verifies a clean Windows x64 installation and an
upgrade from the previous published release, through the shared
[Windows installer workflow](.github/workflows/windows-installer.yml).

Use a squash merge for ordinary pull requests into `develop` so each focused
change has one integration commit.

## Release Workflow

### Release invariants

- Every released source commit has one unique semantic version.
- Every release pull request comes from `develop` and targets `main`.
- `main` receives released code only; do not merge an unversioned documentation
  or maintenance change directly into it.
- Never move an existing version tag or publish a different commit using an
  existing version number. If released code changes, create at least a patch
  release.
- The current Windows artifacts are not Authenticode-signed. Checksums and
  GitHub attestations prove integrity and build origin but do not suppress
  Windows SmartScreen warnings. Free code signing for open-source projects (for
  example through the SignPath Foundation) requires an application by the
  maintainer; until then the builds stay unsigned.
- In-app updates can additionally require an Ed25519 signature that binds each
  installer's file name to its SHA-256 digest. Signing is active exactly when
  `UPDATE_SIGNING_PUBLIC_KEYS` in `backend/services/update_signing.py` lists a
  key. Then the app ignores releases without a valid `<installer>.sig`, and
  **Publish Release** fails unless the repository secret `UPDATE_SIGNING_KEY`
  exists and signs every installer verifiably. While the tuple is empty, the
  updater relies on the SHA-256 files and nothing is signed. One-time setup by
  the repository owner:

  ```bash
  python3 scripts/update-signing-key.py generate \
    --private-key-out ~/face-manager-update-signing.key
  gh secret set UPDATE_SIGNING_KEY --repo KaiPressmar/face-manager \
    < ~/face-manager-update-signing.key
  ```

  The command prints only the public key and the exact
  `UPDATE_SIGNING_PUBLIC_KEYS` line; commit that line through the normal pull
  request flow. Store the private key offline (for example in a password
  manager or on an encrypted medium) and delete the working copy; never commit
  it or paste it into an issue. Set the secret before merging the public key
  line: the release that adds the key is already signed, while older app
  versions ignore signatures. Check a signature with
  `python3 scripts/update-signing-key.py verify --asset NAME --sha256 HEX
--signature-file NAME.sig`.

  Rotation: generate a new key and append its public key to the tuple while the
  secret still holds the old key, then release. Only after most installations
  run that release, replace the secret with the new key and remove the old
  public key in a later release. Installations older than the release with both
  keys reject releases signed only by the new key and must be updated manually
  from the release page. If the private key leaks, remove its public key
  immediately and rotate; already installed versions keep trusting the leaked
  key until they update.

- The WLAN start page is published from `main` by the **LAN start page**
  workflow to GitHub Pages. The repository setting **Settings → Pages →
  Source** must be **GitHub Actions** before the first release that uses it;
  check that the deployment succeeded after each release.

### 1. Prepare the version through `develop`

Wait until all intended changes are merged into `develop`, then update it:

```bash
git switch develop
git pull --ff-only origin develop
```

Choose the next semantic version. The helper accepts `major`, `minor`, `patch`,
or an explicit `X.Y.Z` value:

- `patch`: backward-compatible fixes or maintenance.
- `minor`: backward-compatible user-facing functionality.
- `major`: incompatible behavior, data, or workflow changes.

```bash
git switch -c chore/release-preparation
./scripts/release-version.sh patch
# or: ./scripts/release-version.sh 1.2.0
```

The helper updates the three canonical version files, finalizes the changelog,
and does not commit or tag anything:

- `VERSION`
- `frontend/package.json`
- `frontend/package-lock.json`
- `CHANGELOG.md`: moves non-empty `Unreleased` categories into a dated
  `vX.Y.Z` section and creates a new empty `Unreleased` template.

Release preparation fails if `Unreleased` has no user-facing item or if the
target version is not newer than the current version or already exists in the
changelog.

Review and validate the release preparation:

```bash
git diff -- VERSION frontend/package.json frontend/package-lock.json CHANGELOG.md
./scripts/check-all.sh
```

Commit and push the version bump on the preparation branch:

```bash
git add VERSION frontend/package.json frontend/package-lock.json CHANGELOG.md
git commit -m "Release v$(cat VERSION)"
git push -u origin HEAD
```

Open a pull request from the preparation branch into `develop`, record the
local validation results, and squash-merge it. No automatic checks are expected
for this PR. Then update the local integration branch:

```bash
git switch develop
git pull --ff-only origin develop
```

### 2. Open and merge the release pull request

Open exactly one pull request with:

- Base branch: `main`
- Source branch: `develop`
- Title: `Release vX.Y.Z`

Confirm that the pull request contains all commits intended for the release,
the three canonical version files and dated changelog section contain the
selected version, and all CI plus **Require develop as source** checks pass.
Walk through the affected README examples and in-app help in the release build.
Check the screenshot captions and links against the visible interface.

If GitHub requires the release branch to be updated and branch protection
blocks the update, use an ancestry-sync pull request into `develop`. Merge
`main` into a temporary branch based on `develop`, verify the resulting diff,
and land that pull request with a merge commit to retain the previous release
boundary. Recheck the release pull request and its CI after the head changes.
See the [release skill](.agents/skills/release-cut/SKILL.md) for the procedure.

Merge the release pull request with a merge commit. This preserves the release
boundary and records the complete `develop` history in `main`.

### 3. Automated publication after the merge

A push to `main` runs **CI** first. Metadata checks always run. For a merged
`develop` release PR, CI can reuse the successful backend, frontend, Windows,
and Ubuntu package checks from the latest linked PR CI attempt when the tree
recorded by that run matches the actual `main` commit tree. A changed CI workflow or verifier, a
different tree, or unavailable verification triggers the full suite on `main`.
The **Publish Release** workflow uses `workflow_run` for the exact `main`
commit and proceeds only after that CI run succeeds.

The publication then performs these steps:

1. Check out the exact successful `main` commit and validate its version.
2. Extract the curated `vX.Y.Z` section from `CHANGELOG.md`.
3. Create and push the annotated `vX.Y.Z` tag if it does not exist.
4. Create a GitHub Release draft from the curated notes or refresh the draft
   for an unchanged retry.
5. Build and verify the Windows installer and the amd64 packages for Ubuntu
   22.04, 24.04, and 26.04 on their target runners. Each Ubuntu package uses the
   target's system Python and WebKitGTK. The Windows installer is built once
   and then checked in parallel on Windows x64: a clean installation and the
   upgrade from the previous release.
6. Upload the desktop installers, the byte-identical Windows GPU compatibility
   copy, and their SHA-256 files to the draft. When update signing is
   configured, sign each installer, verify the signature against the embedded
   public keys, and upload it as `.sig`. Public builds provide GitHub
   provenance attestations for the installers.
7. After all packaging jobs succeed, verify the draft's tag, all ten assets
   (fifteen with signatures), the uploaded installer digests and checksum
   contents, and each signature. Publish the draft and mark it as the latest
   release.

Users continue to see the previous latest release until these checks succeed.

GitHub Release notes are never maintained as a separate changelog. The workflow
always renders them from the matching released section in `CHANGELOG.md`. On a
retry for the same unchanged release commit, it synchronizes the draft title
and notes before continuing with the artifacts.

### Published artifacts

| Artifact                                           | Purpose                                                                                   |
| -------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| `FaceManager-Setup-X.Y.Z.exe`                      | Shared Windows x64 installer for NVIDIA, Intel GPU and CPU                                |
| `FaceManager-Setup-X.Y.Z.exe.sha256`               | Windows installer checksum                                                                |
| `FaceManager-Setup-GPU-X.Y.Z.exe`                  | Byte-identical compatibility copy for legacy Windows GPU updaters                         |
| `FaceManager-Setup-GPU-X.Y.Z.exe.sha256`           | Windows compatibility checksum with the legacy filename                                   |
| `face-manager_X.Y.Z_ubuntu-22.04_amd64.deb`        | Ubuntu 22.04 amd64 package                                                                |
| `face-manager_X.Y.Z_ubuntu-22.04_amd64.deb.sha256` | Ubuntu 22.04 package checksum                                                             |
| `face-manager_X.Y.Z_ubuntu-24.04_amd64.deb`        | Ubuntu 24.04 amd64 package                                                                |
| `face-manager_X.Y.Z_ubuntu-24.04_amd64.deb.sha256` | Ubuntu 24.04 package checksum                                                             |
| `face-manager_X.Y.Z_amd64.deb`                     | Ubuntu 26.04 amd64 package for NVIDIA, Intel GPU and CPU                                  |
| `face-manager_X.Y.Z_amd64.deb.sha256`              | Ubuntu 26.04 package checksum                                                             |
| `<installer>.sig`                                  | Ed25519 update signature for each installer above, only when update signing is configured |

For public repositories, users can verify without any key that an installer
or package was built by this repository's release workflow with GitHub CLI:

```bash
gh attestation verify FaceManager-Setup-X.Y.Z.exe \
  --repo KaiPressmar/face-manager
gh attestation verify face-manager_X.Y.Z_amd64.deb \
  --repo KaiPressmar/face-manager
```

The adjacent checksum can be verified from Linux/WSL2 with:

```bash
sha256sum --check FaceManager-Setup-X.Y.Z.exe.sha256
```

The dependency inventory generated under `build/` is a local review aid. It is
not packaged into the application or uploaded to the GitHub Release.

The same curated version section is bundled with the desktop application. On
the first start after an update, the UI shows it once as **Neu in Face Manager**.
After dismissal, users can reopen it by clicking the version number beside the
application name in the sidebar.

The application also checks the public GitHub latest-release endpoint at startup
and then no more than once per hour unless the user triggers a manual check.
Release assets must retain the filenames above and their matching `.sha256`
files. The updater chooses the asset for the installed platform and verifies
its SHA-256 before allowing installation. With configured update signing it
also requires the matching `.sig` and checks it after the download and again
before starting the installer. Legacy Windows GPU updaters use the
compatibility filename. Keep that file and its own checksum on each latest stable
release while those updaters are supported. The shared Windows installer is also
available directly from GitHub Releases. Ubuntu package users can open the
release page and install the downloaded `.deb` with APT. Keep the explicit
installation confirmation for unsigned Windows installers. Update-check settings
and skipped versions are persisted locally.

### Failures and retries

- If CI on `main` fails, publication does not proceed. Fix the issue through
  `develop` and a new release pull request. The version may be reused only if no
  tag or GitHub Release was created for it.
- If a packaging or publication job fails for an unchanged release commit,
  rerun the failed GitHub Actions jobs. The workflow reuses the existing tag
  and draft, and replaces matching draft assets on retry.
- If fixing the failure changes application source after a tag or GitHub Release
  exists, bump at least the patch version and publish a new release. Do not
  replace an existing version with binaries from another commit.

## Manual desktop release builds

Follow [Build desktop installers](README.md#build-desktop-installers) for the
Windows x64 and Ubuntu amd64 build commands. For an existing Windows signing
setup, `-RequireSigned` verifies that both executables have valid Authenticode
signatures. The automated workflow currently produces unsigned Windows builds.

## Recommended GitHub Protection

Keep `main` as the repository default branch so visitors see the released
version by default. Open development pull requests against `develop`.
Repository administrators can run `./scripts/configure-github-repo.sh` with a
GitHub CLI credential that can edit repository settings to set the description,
latest-release link and topics.
Configure branch protection under **Settings > Rules > Rulesets**.

### `develop`

- Require a pull request before merging.
- Do not require CI status checks; validate changes locally before merging.
- Block force pushes and deletion.

### `main`

- Require a pull request before merging.
- Require `Backend`, `Frontend`, `Metadata and scripts`, and `Require develop as source`.
- Require branches to be up to date before merging.
- Block force pushes and deletion.
- Use merge commits for release pull requests.
