---
name: face-manager-validation
description: >
  Validate Face Manager changes on Windows and Ubuntu. Use when selecting tests
  for backend, browser workflows, desktop installers, updates, or shared libraries,
  or when verifying a change before handoff.
---

Read [CONTRIBUTING.md](../../../CONTRIBUTING.md) for setup and project policy.
Inspect the full diff and identify affected user entry points and platforms.
Run focused checks during development and `./scripts/check-all.sh` before
handing off completed implementation.

| Changed behavior | Additional validation |
| --- | --- |
| Backend or API | Run focused tests with `backend/.venv/bin/python -m unittest backend.tests.<module>`. Use isolated test data. |
| UI, navigation, map, export, backup or restore | Run `./scripts/check-ui.sh` with the Playwright module and Chromium paths described by the script. Use `UI_SMOKE_JOURNEY_ONLY=1` for the additional journey fixture when travel behavior changes. |
| Installer, update, startup or hardware behavior | Exercise the affected package and workflow on its target platform. Use `packaging/windows/build-release.ps1` on Windows and `./scripts/package-linux.sh` on each affected Ubuntu LTS target (22.04, 24.04 or 26.04 amd64). Use `./scripts/package-linux.sh --check <artifact>` to inspect an existing Ubuntu package. |
| Library schema, migration, import or restore | Use an isolated copy from a supported older release. Open it, exercise the affected operation, restart, and check that photos, assignments, and settings are still available. For backups, verify restore and reopening the previous library where applicable. |
| Face detection, clustering or accelerator selection | Run focused CPU tests. For changes to an accelerated path, use supported GPU hardware to verify the active provider and a representative import. Exercise CPU fallback where the change affects it. |
| Shared library or SMB transport | Choose the relevant interoperability workflow from `.github/workflows/`. For a supported local Windows/WSL setup, use the documented `scripts/test-wsl-smb.ps1` procedure. |

For user-facing changes, compare the affected README instructions, screenshots,
and in-app help against the running app with public example data. Check
desktop and compact views where relevant and follow the
[screenshot maintenance guide](../../../docs/screenshots/maintenance.md).

Report the commands and outcomes. State which target-platform checks could
not run and why. Use completed evidence when filling PR validation boxes.
