## Summary

Publish the combined, reviewed Face Manager release from develop to main.

## Change Classification

- [x] **User-visible change** — users can notice a feature, fix, workflow, performance, reliability, compatibility, or security difference
- [ ] **Internal-only change** — refactoring, tests, CI, tooling, documentation, dependencies, or release mechanics without a changed user experience

## User Impact

Users receive the improvements described in the finalized release section of `CHANGELOG.md`.

## Developer Notes

- This develop-to-main pull request is the single release boundary.
- CI creates the annotated tag and drafts the release notes after merge. It tests the Windows and Ubuntu packages, uploads their checksums and provenance, and then publishes.

## Validation

- [ ] `./scripts/check-all.sh` passes locally
- [ ] User-facing behavior was tested where applicable
- [ ] Documentation was updated where applicable
- [ ] User-visible outcomes are covered by the finalized changelog section
- [ ] `VERSION` was changed only when preparing a release
- [ ] The release follows the checklist in `CONTRIBUTING.md`

Validation evidence: <record commands, results, and screenshot review>
