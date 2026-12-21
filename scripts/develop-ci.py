#!/usr/bin/env python3
"""Select develop PR checks and verify that the selected jobs actually passed."""

import json
import os
import subprocess
import sys


PLATFORM_SENSITIVE = (
    "backend/api/desktop", "backend/db/", "backend/models/semantic_model.py", "backend/services/archive",
    "backend/services/desktop", "backend/services/face_thumbnail", "backend/services/filesystem",
    "backend/services/image_location", "backend/services/import", "backend/services/lan",
    "backend/services/library", "backend/services/pipeline.py", "backend/services/preview",
    "backend/services/shared_", "backend/services/storage.py", "backend/services/update",
    "frontend/src/components/settings/PreviewCacheSettings.tsx",
    "frontend/src/components/shared/UbuntuUpdateOutcome.tsx",
    "frontend/src/components/shared/UpdateAvailableModal.tsx",
    "frontend/src/hooks/useDesktopCommands.ts", "frontend/src/hooks/useUbuntuUpdateOutcome.ts",
)
FRONTEND = ("frontend/src/", "frontend/tests/")
BACKEND = ("backend/api/", "backend/models/", "backend/services/", "backend/tests/")
JOBS = {
    "backend": ("backend", "browser"),
    "backend-newest-python": ("backend",),
    "frontend": ("frontend",),
    "windows-preview-cache": ("platforms",),
    "ubuntu-installer": ("platforms",),
}
FLAGS = ("backend", "browser", "frontend", "platforms")


def select(paths):
    selected = set()
    for path in paths:
        if path.startswith("docs/") or path in {"README.md", "CONTRIBUTING.md", "CHANGELOG.md"}:
            continue
        if path.startswith(PLATFORM_SENSITIVE):
            return dict.fromkeys(FLAGS, True)
        if path.startswith(FRONTEND):
            selected.update(("browser", "frontend"))
        elif path.startswith(BACKEND):
            selected.add("backend")
            if not path.startswith(("backend/tests/", "backend/models/")):
                selected.add("browser")
        else:
            return dict.fromkeys(FLAGS, True)
    return {flag: flag in selected for flag in FLAGS}


def changed_paths(base):
    # Compare against the actual synthetic merge being tested. Count both sides of any rename.
    actual_base = subprocess.check_output(["git", "rev-parse", "HEAD^1"], text=True).strip()
    if base != actual_base:
        return None
    result = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--"],
    )
    return [os.fsdecode(path) for path in result.split(b"\0") if path]


def problems(needs):
    errors = []
    for job in ("scope", "metadata"):
        if needs.get(job, {}).get("result") != "success":
            errors.append(f"{job} did not pass")
    outputs = needs.get("scope", {}).get("outputs", {})
    if any(outputs.get(flag) not in {"true", "false"} for flag in FLAGS):
        return [*errors, "the integration scope is incomplete"]
    for job, flags in JOBS.items():
        expected = "success" if any(outputs[flag] == "true" for flag in flags) else "skipped"
        actual = needs.get(job, {}).get("result", "missing")
        if actual != expected:
            errors.append(f"{job}: expected {expected}, got {actual}")
    return errors


def main():
    if sys.argv[1:] == ["verify"]:
        errors = problems(json.loads(os.environ["CI_RESULTS"]))
        for error in errors:
            print(error, file=sys.stderr)
        return bool(errors)
    if sys.argv[1:] != ["select"]:
        raise SystemExit("usage: develop-ci.py select|verify")
    base = os.environ.get("BASE_SHA")
    try:
        paths = changed_paths(base) if base else None
    except subprocess.CalledProcessError:
        paths = None
    if base and paths is None:
        print("Could not verify the diff against the PR base; running the full suite.", file=sys.stderr)
    outputs = select(paths) if paths is not None else dict.fromkeys(FLAGS, True)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for flag, selected in outputs.items():
            print(f"{flag}={str(selected).lower()}", file=output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
