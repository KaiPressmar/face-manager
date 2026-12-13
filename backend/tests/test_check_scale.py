"""Budget evaluation and known-issue matching of scripts/check-scale.py."""

import importlib.util
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check-scale.py"
_SPEC = importlib.util.spec_from_file_location("check_scale", _SCRIPT)
check_scale = importlib.util.module_from_spec(_SPEC)
sys.modules["check_scale"] = check_scale
_SPEC.loader.exec_module(check_scale)


def sample(seconds, status=200, retry_after=False, **extra):
    return {"s": seconds, "status": status, "retry_after": retry_after, "t": 100.0, "end": 100.0 + seconds, **extra}


def evaluate(check, samples):
    result = check_scale.evaluate_check(samples, check_scale.budget_for(check))
    result["check"] = check
    return result


class BudgetTests(unittest.TestCase):
    def test_budget_lookup_uses_first_matching_pattern(self):
        self.assertEqual(check_scale.budget_for("read:folders:cold").max, 1.5)
        self.assertEqual(check_scale.budget_for("read:folders:warm").p95, 1.0)
        self.assertTrue(check_scale.budget_for("write:rename-person").allow_busy)
        self.assertEqual(check_scale.budget_for("upgrade:lock-wait:library.write_lock").max, 5.0)
        self.assertIsNone(check_scale.budget_for("liveness:first-reviewable").hard_max)
        self.assertEqual(check_scale.budget_for("liveness:stable-reviewable").max, 120.0)
        self.assertEqual(check_scale.budget_for("settle:suggestions-quiet").max, 600.0)
        self.assertEqual(check_scale.budget_for("settle:image-renames-count").max, 10.0)

    def test_percentile_is_nearest_rank(self):
        values = [float(value) for value in range(1, 21)]
        self.assertEqual(check_scale.percentile(values, 0.95), 19.0)
        self.assertEqual(check_scale.percentile(values, 0.5), 10.0)
        self.assertEqual(check_scale.percentile([3.0], 0.95), 3.0)
        self.assertIsNone(check_scale.percentile([], 0.95))

    def test_read_p95_within_budget_passes_despite_one_slow_sample(self):
        result = evaluate("read:persons:warm", [sample(0.1)] * 19 + [sample(3.0)])
        self.assertEqual(result["violations"], [])
        self.assertEqual(result["max"], 3.0)

    def test_read_over_p95_or_hard_limit_violates(self):
        slow = evaluate("read:persons:warm", [sample(0.1), sample(1.5)])
        self.assertIn("p95 1.50s > 1s", slow["violations"])
        stuck = evaluate("read:persons:warm", [sample(0.1)] * 30 + [sample(12.0)])
        self.assertEqual(stuck["violations"], ["12.0s > 10s"])

    def test_write_accepts_quick_busy_answer_with_retry_after(self):
        result = evaluate("write:rename-person", [sample(0.2, 503, retry_after=True), sample(0.3)])
        self.assertEqual(result["violations"], [])

    def test_write_rejects_slow_busy_server_error_and_conflict(self):
        self.assertIn("max 4.00s > 2s", evaluate("write:merge-person", [sample(4.0, 503, retry_after=True)])["violations"])
        self.assertIn("HTTP 503 without Retry-After", evaluate("write:merge-person", [sample(0.1, 503)])["violations"])
        self.assertIn("HTTP 500", evaluate("write:merge-person", [sample(0.1, 500)])["violations"])
        self.assertIn("HTTP 409", evaluate("undo:merge-person", [sample(0.1, 409)])["violations"])
        self.assertIn("HTTP 500", evaluate("read:persons:warm", [sample(0.1, 500)])["violations"])

    def test_timeouts_and_explicit_failures_violate(self):
        self.assertIn("no response (timeout or connection error)",
                      evaluate("read:persons:warm", [sample(0.5, 0)])["violations"])
        result = evaluate("liveness:stable-reviewable", [sample(300.0, None, fail="not reviewable")])
        self.assertEqual(result["violations"], ["not reviewable", "max 300.00s > 120s"])

    def test_duration_checks_use_max_without_request_limit(self):
        self.assertEqual(evaluate("liveness:first-reviewable", [sample(95.0, None)])["violations"], [])
        self.assertEqual(evaluate("lock-wait:library.write_lock", [sample(5.5, None)])["violations"],
                         ["max 5.50s > 5s"])

    def test_repeated_reasons_are_counted(self):
        result = evaluate("write:rename-person", [sample(0.1, 500), sample(0.1, 500)])
        self.assertIn("HTTP 500 (x2)", result["violations"])

    def test_violating_samples_explain_the_violation(self):
        budget = check_scale.budget_for("write:rename-person")
        bad = check_scale.violating_samples([sample(0.1), sample(3.0), sample(0.2, 500)], budget)
        self.assertEqual([item["status"] for item in bad], [500])
        slow = check_scale.violating_samples([sample(0.1), sample(3.0)], budget)
        self.assertEqual([item["s"] for item in slow], [3.0])


class KnownIssueTests(unittest.TestCase):
    def classify(self, results, known):
        return check_scale.classify({result["check"]: result for result in results}, known)

    def test_known_violation_does_not_fail_and_unknown_does(self):
        results, fixed, unused = self.classify([
            evaluate("read:image-renames-last:warm", [sample(30.0)]),
            evaluate("write:rename-person", [sample(0.1, 500)]),
            evaluate("read:persons:warm", [sample(0.1)]),
            evaluate("read:folders:warm", []),
        ], [{"check": "read:image-renames-*", "issue": 296, "note": ""}])
        self.assertEqual(results["read:image-renames-last:warm"]["status"], "KNOWN")
        self.assertEqual(results["read:image-renames-last:warm"]["issues"], ["296"])
        self.assertEqual(check_scale.status_label(results["read:image-renames-last:warm"]), "KNOWN #296")
        self.assertEqual(results["write:rename-person"]["status"], "FAIL")
        self.assertEqual(results["read:persons:warm"]["status"], "PASS")
        self.assertEqual(results["read:folders:warm"]["status"], "SKIP")
        self.assertEqual((fixed, unused), ([], []))

    def test_known_entry_without_violation_is_fixed(self):
        entry = {"check": "read:assignment-review*", "issue": 302, "note": ""}
        _, fixed, _ = self.classify([
            evaluate("read:assignment-review:warm", [sample(0.2)]),
            evaluate("read:assignment-review:cold", [sample(0.3)]),
        ], [entry])
        self.assertEqual(fixed, [entry])

    def test_known_entry_with_one_violating_match_is_not_fixed(self):
        entry = {"check": "read:assignment-review*", "issue": 302, "note": ""}
        results, fixed, _ = self.classify([
            evaluate("read:assignment-review:warm", [sample(6.0)]),
            evaluate("read:assignment-review:cold", [sample(0.3)]),
        ], [entry])
        self.assertEqual(fixed, [])
        self.assertEqual(results["read:assignment-review:cold"]["status"], "PASS")

    def test_known_entry_for_unmeasured_check_is_neither_fixed_nor_failing(self):
        entry = {"check": "upgrade:regroup", "issue": 1, "note": ""}
        _, fixed, unused = self.classify([evaluate("upgrade:regroup", []), evaluate("read:persons:warm", [sample(0.1)])],
                                         [entry])
        self.assertEqual((fixed, unused), ([], [entry]))

    def test_size_restricted_entry_applies_only_to_its_sizes(self):
        entry = {"check": "read:image-renames-last:*", "issue": 296, "note": "", "sizes": ["large"]}
        slow = {"read:image-renames-last:warm": evaluate("read:image-renames-last:warm", [sample(30.0)])}
        results, _, _ = check_scale.classify(slow, [entry], "medium")
        self.assertEqual(results["read:image-renames-last:warm"]["status"], "FAIL")
        fast = {"read:image-renames-last:warm": evaluate("read:image-renames-last:warm", [sample(0.1)])}
        _, fixed, unused = check_scale.classify(fast, [entry], "medium")
        self.assertEqual((fixed, unused), ([], []))
        results, _, _ = check_scale.classify(
            {"read:image-renames-last:warm": evaluate("read:image-renames-last:warm", [sample(30.0)])}, [entry], "large")
        self.assertEqual(results["read:image-renames-last:warm"]["status"], "KNOWN")

    def test_match_is_exact_unless_the_entry_is_a_pattern(self):
        results, _, _ = self.classify([evaluate("write:delete-person:unassigned", [sample(9.0)]),
                                       evaluate("write:delete-person:not_face", [sample(9.0)])],
                                      [{"check": "write:delete-person:unassigned", "issue": 300, "note": ""}])
        self.assertEqual(results["write:delete-person:unassigned"]["status"], "KNOWN")
        self.assertEqual(results["write:delete-person:not_face"]["status"], "FAIL")

    def test_load_known_validates_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "known.json"
            path.write_text(json.dumps([{"check": "read:*", "issue": 1, "note": "x"}]), encoding="utf-8")
            self.assertEqual(check_scale.load_known(path)[0]["issue"], 1)
            for invalid in ([{"issue": 1}], [{"check": "x", "issue": 1, "sizes": "large"}], {"check": "x"}):
                path.write_text(json.dumps(invalid), encoding="utf-8")
                with self.assertRaises(ValueError):
                    check_scale.load_known(path)
            self.assertEqual(check_scale.load_known(Path(folder) / "missing.json"), [])

    def test_repository_known_issues_file_is_valid(self):
        entries = check_scale.load_known(check_scale.DEFAULT_KNOWN)
        for entry in entries:
            self.assertIsInstance(entry["issue"], int)
            self.assertTrue(entry.get("note"))


class RenameCountSettleTests(unittest.TestCase):
    """The count may answer ``exact: false`` first; the harness asks again like the UI."""

    class Client:
        def __init__(self, bodies):
            self.bodies = list(bodies)
            self.asked = 0

        def get(self, check, path):
            self.asked += 1
            return check_scale.Reply(200, {}, self.bodies.pop(0), 0.01)

    def driver(self, bodies):
        driver = check_scale.Driver.__new__(check_scale.Driver)
        driver.recorder = check_scale.Recorder()
        driver.client = self.Client(bodies)
        return driver

    def test_exact_first_answer_needs_no_settle_sample(self):
        driver = self.driver([])
        first = check_scale.Reply(200, {}, {"total": 7}, 1.2)
        self.assertEqual(driver.settle_rename_count(first), 7)
        self.assertNotIn("settle:image-renames-count", driver.recorder.samples)

    def test_inexact_answers_are_repeated_until_exact_and_timed_separately(self):
        driver = self.driver([{"total": None, "exact": False}, {"total": 9, "exact": True}])
        first = check_scale.Reply(200, {}, {"total": None, "exact": False}, 0.01)
        with unittest.mock.patch.object(check_scale.time, "sleep"):
            self.assertEqual(driver.settle_rename_count(first), 9)
        self.assertEqual(driver.client.asked, 2)
        self.assertEqual(len(driver.recorder.samples["settle:image-renames-count"]), 1)


class LogParsingTests(unittest.TestCase):
    LOG = (
        "2026-12-11 23:46:41,100 WARNING [face_manager.lock_monitor] scan: library.write_lock waited 1.0 s in scan (1); "
        "held by AnyIO worker thread (2)\n"
        "Holder stack:\n"
        "  File \"storage.py\", line 1194, in _plan_incremental_inbox_clusters\n"
        "2026-12-11 23:46:57,200 WARNING [face_manager.lock_monitor] scan: library.write_lock acquired after 16.2 s in scan (1)\n"
        "2026-12-11 23:46:58,000 INFO [face_manager.api] main: ignored\n"
        "2026-12-11 23:47:01,000 ERROR [face_manager.autocluster_queue] repair: Auto-clustering repair task failed\n"
        "Traceback (most recent call last):\n"
        "  File \"reclustering.py\", line 469, in recluster_all_active_faces\n"
        "sqlite3.OperationalError: database is locked\n"
    )

    def records(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "error.log"
            path.write_text(self.LOG, encoding="utf-8")
            return check_scale.parse_log(path)

    def test_parses_warning_and_error_records_with_continuations(self):
        records = self.records()
        self.assertEqual([record["level"] for record in records], ["WARNING", "WARNING", "ERROR"])
        self.assertEqual(len(records[0]["lines"]), 3)

    def test_lock_waits_become_samples(self):
        samples = check_scale.lock_samples(self.records())
        self.assertEqual(list(samples), ["lock-wait:library.write_lock"])
        self.assertEqual(samples["lock-wait:library.write_lock"][0]["s"], 16.2)
        result = check_scale.evaluate_check(samples["lock-wait:library.write_lock"],
                                            check_scale.budget_for("lock-wait:library.write_lock"))
        self.assertEqual(result["violations"], ["max 16.20s > 5s"])

    def test_errors_are_grouped_by_exception(self):
        samples = check_scale.error_samples(self.records())
        self.assertEqual(list(samples), ["server:error:autocluster_queue:sqlite3.OperationalError: database is locked"])

    def test_excerpts_prefer_holder_stacks_inside_the_window(self):
        records = self.records()
        bad = [{"t": records[0]["t"], "end": records[1]["t"]}]
        excerpts = check_scale.excerpts_for("write:restore-to-review", bad, records)
        self.assertIn("held by", excerpts[0])
        self.assertIn("_plan_incremental_inbox_clusters", excerpts[0])


if __name__ == "__main__":
    unittest.main()
