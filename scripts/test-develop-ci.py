import runpy
import unittest
from pathlib import Path
from unittest.mock import patch


ci = runpy.run_path(Path(__file__).with_name("develop-ci.py"))


class DevelopCI(unittest.TestCase):
    def test_selects_checks_for_changed_paths(self):
        cases = {
            "README.md": (),
            "docs/screenshots/review.webp": (),
            "frontend/src/App.tsx": ("browser", "frontend"),
            "backend/tests/test_favorites.py": ("backend",),
            "backend/api/suggestions.py": ("backend", "browser"),
            "backend/db/migrations.py": ci["FLAGS"],
            "frontend/vite.config.js": ci["FLAGS"],
            "frontend/src/hooks/useDesktopCommands.ts": ci["FLAGS"],
            "packaging/windows/license_files.py": ci["FLAGS"],
            ".github/workflows/ci.yml": ci["FLAGS"],
            "some-new-build-input": ci["FLAGS"],
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                result = ci["select"]([path, "CHANGELOG.md"])
                self.assertEqual(tuple(flag for flag, selected in result.items() if selected), expected)

    def test_refuses_to_classify_against_a_different_base(self):
        with patch("subprocess.check_output", return_value="different-base\n") as git:
            self.assertIsNone(ci["changed_paths"]("event-base"))
        git.assert_called_once_with(["git", "rev-parse", "HEAD^1"], text=True)

    def test_merge_gate_accepts_only_the_expected_results(self):
        needs = {
            "scope": {"result": "success", "outputs": {
                "backend": "false", "browser": "true", "frontend": "true", "platforms": "false",
            }},
            "metadata": {"result": "success"},
            "backend": {"result": "success"},
            "backend-newest-python": {"result": "skipped"},
            "frontend": {"result": "success"},
            "windows-preview-cache": {"result": "skipped"},
            "ubuntu-installer": {"result": "skipped"},
        }
        self.assertEqual(ci["problems"](needs), [])
        for result in ("failure", "cancelled", "skipped"):
            with self.subTest(result=result):
                altered = {**needs, "backend": {"result": result}}
                self.assertEqual(ci["problems"](altered), [f"backend: expected success, got {result}"])
        missing = {job: result for job, result in needs.items() if job != "frontend"}
        self.assertEqual(ci["problems"](missing), ["frontend: expected success, got missing"])

    def test_merge_gate_rejects_an_incomplete_scope(self):
        needs = {"scope": {"result": "failure"}, "metadata": {"result": "success"}}
        self.assertEqual(ci["problems"](needs), ["scope did not pass", "the integration scope is incomplete"])


if __name__ == "__main__":
    unittest.main()
