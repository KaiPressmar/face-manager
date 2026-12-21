---
name: release-commit
description: >
  Commit and push local changes the Face Manager way, then open (and auto-merge)
  a pull request into develop. Classifies the diff (user-visible / internal-only /
  mixed), routes user outcomes to CHANGELOG.md Unreleased in German and technical
  detail to the PR Developer Notes, writes a Conventional Commit, runs the
  validation gate, and fills the PR template. Use when the user says "commit and
  push", "commit my changes", "open a PR", "ship this work", "/release-commit".
  Not for cutting a version — use release-cut for that.
---

Drive the everyday change → PR → develop flow exactly as `CONTRIBUTING.md`
prescribes, so users get clean release notes and developers keep the detail.

## Golden rules (never break)

- Never push directly to `develop` or `main`. Everything lands via a PR into
  `develop`.
- Reserve changes to `VERSION` and the app version fields in the frontend
  manifests for `release-cut`. Dependency and script edits are ordinary work.
- Never edit a released `CHANGELOG.md` section. Only touch `## [Unreleased]`.
- Never `git tag` or `gh release create` — publishing is automated by CI.
- The in-app changelog is for users; the PR is for developers. Keep them separate.
- Refresh the affected README screenshots in the same PR as a visible UI
  change. See [Capture and verify README screenshots](../../../docs/screenshots/maintenance.md).

## Steps

### 1. Inspect and classify the full diff

```bash
git fetch origin
git status --short --branch
git log --oneline origin/develop..HEAD
git diff origin/develop...HEAD   # committed PR changes
git diff HEAD                   # staged and unstaged tracked changes
```

Inspect intended untracked files from the status output too. Classify the combined change as one of (`CONTRIBUTING.md` → "Release notes and developer
notes"):

- **User-visible** — a released-app user can notice a before/after difference: a
  capability, workflow, corrected bug, visible performance/reliability change,
  compatibility, or security behavior. → changelog required.
- **Internal-only** — value needs developer context: refactor, tests, CI,
  tooling, comments, internal logging, dependency refresh without behavior change,
  release automation, docs. → no changelog entry.
- **Mixed** — has both. → changelog for the visible outcome only; classify the PR
  as **User-visible**.

### 2. Route user outcomes to the changelog (German)

For user-visible / mixed work, add or refine consolidated bullets under
`## [Unreleased]` in `CHANGELOG.md`, in the correct category:

- `Neu` — new capability
- `Verbessert` — better existing behavior
- `Behoben` — corrected user-facing problem

**Write for a non-technical user. The entry must make it obvious what changes for
them.** Someone who has never seen the code should read the bullet and immediately
understand what is now different when they use the app.

- **German, everyday words.** No technical terms — no `Endpoint`, `Cache`, `SSE`,
  `Backend`, `Queue`, `Datenbank`, `API`, class/file names, or feature-flag names.
  If a normal user wouldn't say the word, don't use it.
- **Describe what the user notices, from their side.** State the concrete benefit
  or the fixed annoyance — "Importe laufen jetzt spürbar schneller", not "Import
  optimiert". Prefer the user's action or result over the mechanism.
- **One outcome per bullet, short and plain.** A single readable sentence. No
  "why" or implementation detail. Combine related changes and refine existing
  bullets instead of appending a commit log.
- **If you can't explain the benefit without technical context, it's internal —
  leave it out** (it belongs in the PR Developer Notes, not the changelog).
- Read each bullet back as if you were a first-time user: "What is different for
  me now?" If that isn't clear, rewrite it.

```
Too technical:  "Added SSE endpoint and thumbnail warmup queue."
Still unclear:  "Vorschau-Handling verbessert."
Clear for users: "Importe und Vorschaubilder aktualisieren ihren Status jetzt live im Hintergrund."

Too technical:  "Fixed null-pointer in face-cluster merge."
Clear for users: "Personen werden beim Zusammenführen nicht mehr versehentlich doppelt angezeigt."
```

Validate the changelog on its own before the full gate:

```bash
python3 scripts/changelog.py check
```

### 3. Refresh the README and screenshots

During diff review, map changes in layout, controls, labels, navigation, or
visible workflows to the README tour. Start the changed app with public
example data, exercise the affected workflows, and capture replacement
screenshots of the real rendered UI before committing. Add a screenshot when a
new view or workflow belongs in the tour. Include relevant desktop and compact
states. Update adjacent instructions, alt text, and in-app help as needed.

Follow [Capture and verify README screenshots](../../../docs/screenshots/maintenance.md)
to inspect the captures and verify that the README image paths resolve. Use the
current branch and avoid screenshots with private data, loading placeholders, or
errors outside the documented workflow. Include the refreshed images in the PR.
In **Developer Notes**, list the UI views captured or state which tour views
were checked when no screenshot changes were needed.

### 4. Ensure a conforming work branch

Work branches are `feature/*`, `fix/*`, `docs/*`, or `chore/*`.
If the current branch needs a new name or base, preserve all intended commits
and working-tree changes first. Use a separate worktree from `origin/develop`
and cherry-pick the intended commits oldest first when the histories diverge.
Transfer staged, unstaged, and intended untracked work as well. Keep the
original branch and worktree available until the full diff has been checked.
Review the resulting diff against `origin/develop` before proceeding.

### 5. Run the full validation gate

Follow **face-manager-validation** for scope-specific checks. Run the baseline
before creating the dedicated commit:

```bash
./scripts/check-all.sh
```

Fix anything it reports, review the complete diff again, and confirm the
classification and changelog still match the final implementation.

### 6. Commit (Conventional Commits)

Stage intentionally and commit. Use the repository's Conventional Commit format:
`<type>(<scope>): <imperative summary>`, types `feat|fix|refactor|perf|docs|test|
chore|build|ci|style|revert`, imperative, lowercase after the colon, no trailing
period, subject ≤50 (hard cap 72). Add a body only for a non-obvious *why*,
breaking changes, or migrations. Reference issues at the end (`Closes #42`).

### 7. Push and open the PR into develop

```bash
git push -u origin HEAD
gh pr create --base develop --title "<conventional-commit-style title>" \
  --body-file <completed-pr-body-file>
```

When resuming, check for an existing PR with this head and base. Reuse an open PR
and update its description for the current diff. If it already merged, verify
the merge before starting any new work.

Copy `.github/PULL_REQUEST_TEMPLATE.md` to a unique temporary file, fill it, and
pass it with `--body-file`. Avoid a long inline `--body`: quoting errors are easy
and rerunning a check after correcting the PR body retains the old event payload.

Fill the template:

- **Change Classification** — check exactly one box. Mixed ⇒ **User-visible
  change**.
- **User Impact** — observable before/after, or `None` for internal-only.
- **Developer Notes** — all implementation, architecture, migrations, deps, risk,
  tests, CI, and maintenance detail. This is where developer-level information
  lives — never in the changelog.
- **Validation** — tick the boxes that hold (`check-all.sh` passed, changelog
  updated for user-visible outcomes, `VERSION` unchanged, etc.).

### 8. Verify CI, then auto-merge

`--auto` can merge immediately when branch protection does not require pending
checks. Before invoking it, capture the PR head and wait for CI on that commit:

```bash
pr_head=$(gh pr view <pr-number> --json headRefOid --jq .headRefOid)
gh pr checks <pr-number> --watch --fail-fast
```

For `develop`, proceed only after `Develop integration` and `Metadata and
scripts` are successful, and no other applicable check has failed or remains
pending. The integration check verifies every selected job; deliberately
unselected jobs may skip. For the one PR introducing this gate, require the
full selected suite as well. Release PRs into `main` still need all release
checks, including `Metadata and scripts`, `Backend`, and `Frontend`.
Confirm `headRefOid` still equals the captured SHA after verification. If
checks have not appeared yet, wait for registration; do not merge on an empty
list. After any head change, repeat verification. Do not use `--required`
alone: repository protection may omit applicable checks.

```bash
gh pr merge <pr-number> --squash --auto --match-head-commit "$pr_head"
```

Report the PR URL and its merge state. PRs into `develop` are squash-merged.
Passing checks do not guarantee auto-merge has completed; always verify the PR
itself reports `state=MERGED` and has a merge commit.

### 9. Sync local branches after the merge

Once the PR actually merges, bring the local repo up to date so the next task
starts clean:

```bash
gh pr view <pr-number> --json state,mergedAt,mergeCommit,url
git switch develop
git pull --ff-only origin develop
```

Delete the local work branch only after the merge is confirmed and the worktree
is clean and its tip is the verified PR head. Because squash merging deliberately replaces its commit, `git branch
-d` may reject the redundant branch; `git branch -D <work-branch>` is appropriate
only after those checks. If you keep working on a follow-up branch, cut it (or
rebase it) from the freshly updated `develop` so it never lags behind.

## Boundaries

Handles commit + PR into `develop` only. It does not release. When the user wants
to cut a version, hand off to **release-cut**.
