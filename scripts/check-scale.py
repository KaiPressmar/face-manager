#!/usr/bin/env python3
"""Drive a real Face Manager backend on a scale library and check budgets.

Scale, background-concurrency and timing bugs (#271, #273, #288, #296, #300,
#302) only showed up on a real library of ~125,000 faces. This tool acts like
the UI against a running backend (started by ``scripts/check-scale.sh`` on a
library from ``scripts/scale-library.py``), records every request, parses the
server log for lock waits, and compares the results with per-check budgets.

    check-scale.py run --base-url URL --data-dir DIR --server-log LOG \
        --phase main|upgrade --scenarios reads,... --out RAW.json
    check-scale.py evaluate RAW.json [RAW.json ...] [--known JSON] [--report OUT.json]

Scenarios (phase main unless noted)
  reads         cold and warm latency of the main pages' reads
  accept-quiet  accept one person suggestion, then poll like the UI until the
                suggestions are reviewable again and stay so (#273)
  writes        start a recluster and write while it runs: rename, merge and
                delete scratch persons, rename a group, restore-to-review,
                move-to-unnamed, remove-from-group (#271, #288, #300)
  undo-redo     undo and redo each write that returned a history action
  upgrade       (phase upgrade, legacy-recipe library) time until the
                one-time regroup finishes while reads stay fast

``evaluate`` prints one table (check, n, p50, p95, max, budget, status) and
log excerpts for violations. Violations listed in
``scripts/scale-known-issues.json`` ({check, issue, note}; ``check`` may be an
fnmatch pattern) are KNOWN and do not fail; a known entry whose checks all pass
is reported FIXED. Any other violation exits 1.
"""

from __future__ import annotations

import argparse
import fnmatch
import http.client
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_KNOWN = ROOT / "scripts" / "scale-known-issues.json"
SCENARIOS = ("reads", "accept-quiet", "writes", "undo-redo", "upgrade")
MAIN_SCENARIOS = ("reads", "accept-quiet", "writes", "undo-redo")
REQUEST_TIMEOUT = 300.0
UI_BUSY_ATTEMPTS = 3  # frontend/src/utils/requestPolicy.ts MAX_BUSY_ATTEMPTS
SETTLE_SECONDS = 100.0  # longer than the 90 s idle-recluster debounce
HARD_REQUEST_SECONDS = 10.0  # SlowRequestWatchdog threshold


# ---------------------------------------------------------------------------
# Budgets and evaluation (pure; unit-tested in backend/tests/test_check_scale.py)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Budget:
    """Limits for one check. Seconds; None means not limited."""

    p95: float | None = None
    max: float | None = None
    hard_max: float | None = HARD_REQUEST_SECONDS
    allow_busy: bool = False  # 503 with Retry-After is an acceptable answer
    describe: str = ""

    def label(self) -> str:
        if self.describe:
            return self.describe
        parts = []
        if self.p95 is not None:
            parts.append(f"p95<={self.p95:g}s")
        if self.max is not None:
            parts.append(f"max<={self.max:g}s")
        if self.allow_busy:
            parts.append("or 503+RA")
        return " ".join(parts) or "info"


INTERACTIVE_READ = Budget(p95=1.0)
INTERACTIVE_WRITE = Budget(max=2.0, allow_busy=True)

# First matching pattern wins.
BUDGETS: list[tuple[str, Budget]] = [
    ("read:*:cold", Budget(max=1.5)),
    ("read:*", INTERACTIVE_READ),
    ("poll:*", INTERACTIVE_READ),
    ("upgrade:read:*", INTERACTIVE_READ),
    ("write:recluster-trigger", Budget(max=5.0, allow_busy=True)),
    ("write:*", INTERACTIVE_WRITE),
    ("undo:*", INTERACTIVE_WRITE),
    ("redo:*", INTERACTIVE_WRITE),
    ("undo-chain:*", Budget(hard_max=None, describe="history head = write")),
    ("liveness:*", Budget(max=120.0, hard_max=None)),
    # Background recomputation may continue while published suggestions stay reviewable.
    ("settle:*", Budget(max=600.0, hard_max=None)),
    ("*lock-wait:*", Budget(max=5.0, hard_max=None)),
    ("upgrade:regroup", Budget(max=600.0, hard_max=None)),
    ("*startup:*", Budget(max=60.0, hard_max=None)),
    ("consistency:*", Budget(hard_max=None, describe="must hold")),
    ("conflict:*", Budget(hard_max=None, describe="no 409")),
    ("*server:*", Budget(hard_max=None, describe="none")),
    ("background:*", Budget(hard_max=None, describe="info")),
    ("setup:*", Budget(describe="<=10s, no 5xx")),
    ("*", INTERACTIVE_READ),
]


def budget_for(check: str) -> Budget:
    for pattern, budget in BUDGETS:
        if fnmatch.fnmatchcase(check, pattern):
            return budget
    return INTERACTIVE_READ


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def sample_problem(sample: dict, budget: Budget) -> str | None:
    """Why one sample alone violates the budget, or None."""
    if sample.get("fail"):
        return str(sample["fail"])
    status = sample.get("status")
    seconds = float(sample.get("s") or 0.0)
    if budget.hard_max is not None and seconds > budget.hard_max:
        return f"{seconds:.1f}s > {budget.hard_max:g}s"
    if status is None:
        return None
    if status == 0:
        return "no response (timeout or connection error)"
    if status == 503 and budget.allow_busy and sample.get("retry_after"):
        return None
    if status >= 500:
        return f"HTTP {status}" + ("" if sample.get("retry_after") else " without Retry-After" if status == 503 else "")
    if not 200 <= status < 300:
        return f"HTTP {status}"
    return None


def evaluate_check(samples: list[dict], budget: Budget) -> dict:
    """Return stats and violation reasons for one check."""
    seconds = [float(sample.get("s") or 0.0) for sample in samples]
    result = {
        "n": len(samples),
        "p50": percentile(seconds, 0.5),
        "p95": percentile(seconds, 0.95),
        "max": max(seconds) if seconds else None,
        "budget": budget.label(),
        "violations": [],
    }
    if not samples:
        return result
    reasons: dict[str, int] = {}
    for sample in samples:
        problem = sample_problem(sample, budget)
        if problem:
            reasons[problem] = reasons.get(problem, 0) + 1
    if budget.p95 is not None and result["p95"] > budget.p95:
        reasons[f"p95 {result['p95']:.2f}s > {budget.p95:g}s"] = 1
    if budget.max is not None and result["max"] > budget.max:
        reasons[f"max {result['max']:.2f}s > {budget.max:g}s"] = 1
    result["violations"] = [reason if count == 1 else f"{reason} (x{count})" for reason, count in reasons.items()]
    return result


def violating_samples(samples: list[dict], budget: Budget) -> list[dict]:
    """Samples that explain the violation (bad ones, else the slowest)."""
    bad = [sample for sample in samples if sample_problem(sample, budget)]
    if bad:
        return bad
    limit = budget.max if budget.max is not None else budget.p95
    if limit is None:
        return []
    return [sample for sample in samples if float(sample.get("s") or 0.0) > limit]


def load_known(path: Path | None) -> list[dict]:
    if path is None or not path.exists():
        return []
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise ValueError(f"{path}: expected a JSON list")
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("check"), str) or "issue" not in entry:
            raise ValueError(f"{path}: every entry needs 'check' and 'issue': {entry!r}")
        sizes = entry.get("sizes")
        if sizes is not None and (not isinstance(sizes, list) or not all(isinstance(size, str) for size in sizes)):
            raise ValueError(f"{path}: 'sizes' must be a list of library sizes: {entry!r}")
    return entries


def classify(
    results: dict[str, dict],
    known: list[dict],
    size: str | None = None,
) -> tuple[dict[str, dict], list[dict], list[dict]]:
    """Mark each result PASS/FAIL/KNOWN/SKIP; return (results, fixed, unused known entries).

    A known entry is FIXED when it matches at least one measured check and none
    of the matched checks violates its budget. An entry with ``sizes`` applies
    only to runs of those library sizes.
    """
    known = [entry for entry in known if size is None or not entry.get("sizes") or size in entry["sizes"]]
    for check, result in results.items():
        if not result["n"]:
            result["status"] = "SKIP"
            continue
        if not result["violations"]:
            result["status"] = "PASS"
            continue
        issues = [entry for entry in known if fnmatch.fnmatchcase(check, entry["check"])]
        if issues:
            result["status"] = "KNOWN"
            result["issues"] = sorted({str(entry["issue"]) for entry in issues})
        else:
            result["status"] = "FAIL"
    fixed, unused = [], []
    for entry in known:
        matched = [r for check, r in results.items() if fnmatch.fnmatchcase(check, entry["check"]) and r["n"]]
        if not matched:
            unused.append(entry)
        elif not any(r["violations"] for r in matched):
            fixed.append(entry)
    return results, fixed, unused


def status_label(result: dict) -> str:
    if result.get("status") == "KNOWN":
        return "KNOWN " + ",".join(f"#{issue}" for issue in result.get("issues", []))
    return result.get("status", "?")


# ---------------------------------------------------------------------------
# Server log parsing
# ---------------------------------------------------------------------------

_LOG_START = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3}) (\w+) \[([^\]]+)\] ([^:]*): (.*)$")
_LOCK_DONE = re.compile(r"^(?P<lock>\S+) (?P<state>acquired|not acquired) after (?P<s>[\d.]+) s in (?P<thread>.+)$")
_LOCK_WAIT = re.compile(r"^(?P<lock>\S+) waited (?P<s>[\d.]+) s in (?P<thread>.+?); held by (?P<holder>.+?)$", re.M)


def parse_log(path: Path, since: float = 0.0) -> list[dict]:
    """WARNING and ERROR records (with continuation lines) of the rotating app log."""
    if not path.exists():
        return []
    records: list[dict] = []
    current = None
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.rstrip("\n")
            match = _LOG_START.match(line)
            if match:
                stamp = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S").timestamp() + int(match.group(2)) / 1000
                current = {
                    "t": stamp,
                    "level": match.group(3),
                    "logger": match.group(4),
                    "thread": match.group(5),
                    "lines": [match.group(6)],
                }
                if current["level"] in ("WARNING", "ERROR", "CRITICAL") and stamp >= since - 1:
                    records.append(current)
                else:
                    current = None
            elif current is not None and len(current["lines"]) < 400:
                current["lines"].append(line)
    return records


def lock_samples(records: list[dict]) -> dict[str, list[dict]]:
    """Lock waits reported by backend/services/lock_monitor.py, as samples."""
    samples: dict[str, list[dict]] = {}
    for record in records:
        match = _LOCK_DONE.match(record["lines"][0])
        if not match:
            continue
        seconds = float(match.group("s"))
        sample = {
            "s": seconds,
            "status": None,
            "t": record["t"] - seconds,
            "end": record["t"],
            "note": f"{match.group('state')} in {match.group('thread')}",
        }
        if match.group("state") == "not acquired":
            sample["fail"] = f"lock not acquired after {seconds:.1f}s"
        samples.setdefault(f"lock-wait:{match.group('lock')}", []).append(sample)
    return samples


def error_signature(record: dict) -> str:
    """Logger plus the exception line (last line of a traceback), for known-issue matching."""
    logger = record["logger"].removeprefix("face_manager.")
    lines = [line.strip() for line in record["lines"] if line.strip()]
    tail = lines[-1] if len(lines) > 1 and "Traceback" in "\n".join(lines) else lines[0] if lines else ""
    cleaned = re.sub(r"[^\w .:-]+", "", tail)[:60]
    return f"server:error:{logger}:{cleaned}"


def error_samples(records: list[dict]) -> dict[str, list[dict]]:
    samples: dict[str, list[dict]] = {}
    for record in records:
        if record["level"] in ("ERROR", "CRITICAL"):
            samples.setdefault(error_signature(record), []).append(
                {
                    "s": 0.0,
                    "status": None,
                    "t": record["t"],
                    "end": record["t"],
                    "fail": f"{record['logger']}: {record['lines'][0][:140]}",
                }
            )
    return samples


def trim_record(record: dict, head: int = 2, tail: int = 10) -> str:
    lines = record["lines"]
    stamp = datetime.fromtimestamp(record["t"]).strftime("%H:%M:%S")
    body = (
        lines
        if len(lines) <= head + tail
        else [*lines[:head], f"    ... {len(lines) - head - tail} lines ...", *lines[-tail:]]
    )
    return f"{stamp} {record['level']} [{record['logger']}] {record['thread']}: " + "\n".join(body)


def excerpts_for(check: str, bad: list[dict], records: list[dict], limit: int = 3) -> list[str]:
    """Log records written while the violating samples ran; lock and slow-request records first."""
    if not bad or not records:
        return []
    start = min(float(sample.get("t") or 0) for sample in bad) - 1.0
    end = max(float(sample.get("end") or sample.get("t") or 0) for sample in bad) + 1.0
    inside = [record for record in records if start <= record["t"] <= end]
    if check.startswith("lock-wait:"):
        lock = check.split(":", 1)[1]
        inside = [record for record in inside if record["lines"][0].startswith(lock)]

    def rank(record):
        text = record["lines"][0]
        return (
            0 if "held by" in text else 1 if "Slow requests" in text else 2 if record["level"] == "ERROR" else 3,
            record["t"],
        )

    return [trim_record(record) for record in sorted(inside, key=rank)[:limit]]


# ---------------------------------------------------------------------------
# HTTP driver
# ---------------------------------------------------------------------------


@dataclass
class Reply:
    status: int
    headers: dict
    body: object
    seconds: float


class Recorder:
    def __init__(self) -> None:
        self.samples: dict[str, list[dict]] = {}
        self.notes: list[str] = []
        self._lock = threading.Lock()

    def add(self, check: str, sample: dict) -> None:
        with self._lock:
            self.samples.setdefault(check, []).append(sample)

    def note(self, text: str) -> None:
        line = f"{datetime.now().strftime('%H:%M:%S')} {text}"
        with self._lock:
            self.notes.append(line)
        print(line, file=sys.stderr, flush=True)


class Client:
    def __init__(self, base_url: str, recorder: Recorder) -> None:
        parsed = urllib.parse.urlsplit(base_url)
        self.host, self.port = parsed.hostname, parsed.port or 80
        self.recorder = recorder

    def raw(self, method: str, path: str, body: object = None, timeout: float = REQUEST_TIMEOUT) -> Reply:
        data = None if body is None else json.dumps(body).encode()
        headers = {"Accept": "application/json", "x-face-manager-display-platform": "linux"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        started = time.monotonic()
        connection = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            payload = response.read()
            status, reply_headers = response.status, {key.lower(): value for key, value in response.getheaders()}
        except (OSError, http.client.HTTPException) as exc:
            return Reply(0, {}, {"error": str(exc)}, time.monotonic() - started)
        finally:
            connection.close()
        seconds = time.monotonic() - started
        try:
            parsed = json.loads(payload) if payload else None
        except ValueError:
            parsed = payload.decode("utf-8", "replace")[:500]
        return Reply(status, reply_headers, parsed, seconds)

    def call(
        self,
        check: str | None,
        method: str,
        path: str,
        body: object = None,
        *,
        retry_busy: bool = False,
        note: str = "",
    ) -> Reply:
        """One user action. Writes repeat on 503+Retry-After like the UI; each attempt is a sample."""
        attempt = 1
        while True:
            wall = time.time()
            reply = self.raw(method, path, body)
            busy = reply.status == 503 and "retry-after" in reply.headers
            if check:
                sample = {
                    "s": round(reply.seconds, 4),
                    "status": reply.status,
                    "retry_after": busy,
                    "t": wall,
                    "end": wall + reply.seconds,
                    "note": f"{method} {path}"[:160] + (f" {note}" if note else ""),
                }
                if reply.status >= 400 and isinstance(reply.body, (dict, str)):
                    detail = reply.body.get("detail") if isinstance(reply.body, dict) else reply.body
                    sample["detail"] = str(detail)[:200]
                if busy and retry_busy and attempt >= UI_BUSY_ATTEMPTS:
                    sample["fail"] = f"still busy after {attempt} attempts (UI gives up)"
                self.recorder.add(check, sample)
            if not (busy and retry_busy and attempt < UI_BUSY_ATTEMPTS):
                return reply
            try:
                delay = float(reply.headers["retry-after"])
            except ValueError:
                delay = 1.0
            time.sleep(min(8.0, max(delay, 0.5 * 2 ** (attempt - 1))))
            attempt += 1

    def get(self, check: str | None, path: str) -> Reply:
        return self.call(check, "GET", path)

    def write(self, check: str, method: str, path: str, body: object = None, note: str = "") -> Reply:
        return self.call(check, method, path, body, retry_busy=True, note=note)


def ok(reply: Reply) -> bool:
    return 200 <= reply.status < 300


def fail(recorder: Recorder, check: str, reason: str, seconds: float = 0.0) -> None:
    now = time.time()
    recorder.add(check, {"s": seconds, "status": None, "t": now - seconds, "end": now, "fail": reason})


def measure(recorder: Recorder, check: str, seconds: float, note: str = "", t: float | None = None) -> None:
    now = time.time()
    recorder.add(
        check,
        {"s": round(seconds, 3), "status": None, "t": t if t is not None else now - seconds, "end": now, "note": note},
    )


class Driver:
    """User-like scenarios against one running backend."""

    def __init__(self, args, recorder: Recorder) -> None:
        self.args = args
        self.recorder = recorder
        self.client = Client(args.base_url, recorder)
        self.poll_seconds = args.poll_seconds
        self.deadline_seconds = args.minutes * 60.0

    # -- helpers ---------------------------------------------------------

    def wait_ready(self) -> None:
        started = self.args.started_at or time.time()
        limit = time.time() + 180
        while time.time() < limit:
            reply = self.client.raw("GET", "/api/version", timeout=5)
            if reply.status == 200:
                measure(self.recorder, "startup:ready", time.time() - started, t=started)
                return
            if self.args.server_pid and not _pid_alive(self.args.server_pid):
                raise SystemExit("backend exited during startup; see the server log")
            time.sleep(0.25)
        raise SystemExit("backend did not answer /api/version within 180 s")

    def task(self) -> dict | None:
        reply = self.client.get("poll:autocluster-tasks", "/api/autocluster-tasks")
        return reply.body.get("task") if ok(reply) and isinstance(reply.body, dict) else None

    @staticmethod
    def active(task: dict | None) -> bool:
        return bool(task) and task.get("status") in {"queued", "running", "paused", "cancelling"}

    def history(self, check: str | None = "poll:action-history") -> dict | None:
        reply = self.client.get(check, "/api/faces/action-history")
        return reply.body if ok(reply) and isinstance(reply.body, dict) else None

    def ui_poll(self) -> dict:
        """What an open cluster page reloads periodically or on change events."""
        state = {}
        reply = self.client.get("poll:person-suggestions", "/api/person-suggestions")
        state["pending"] = reply.headers.get("x-person-suggestions-pending")
        state["reviewable"] = reply.headers.get("x-person-suggestions-reviewable")
        reply = self.client.get(
            "poll:person-batch-suggestions", "/api/person-batch-suggestions?limit=10&group_limit=40"
        )
        if ok(reply) and isinstance(reply.body, dict):
            state["batch_pending"] = reply.body.get("pending")
            state["batch_reviewable"] = reply.body.get("reviewable")
        self.client.get("poll:clusters-overview", "/api/clusters-overview")
        self.client.get("poll:assignment-review-status", "/api/assignment-review/status")
        state["task"] = self.task()
        return state

    def start_poller(self, label: str):
        stop = threading.Event()

        def run():
            while not stop.is_set():
                started = time.monotonic()
                try:
                    self.ui_poll()
                except Exception as exc:  # keep polling; record nothing silently
                    self.recorder.note(f"{label} poll error: {exc}")
                stop.wait(max(0.0, self.poll_seconds - (time.monotonic() - started)))

        thread = threading.Thread(target=run, name=f"poller-{label}", daemon=True)
        thread.start()
        return stop, thread

    def overview(self, check: str | None = None) -> dict:
        reply = self.client.get(check, "/api/clusters-overview")
        return reply.body if ok(reply) and isinstance(reply.body, dict) else {}

    def persons(self) -> list[dict]:
        reply = self.client.get(None, "/api/persons")
        return reply.body if ok(reply) and isinstance(reply.body, list) else []

    def person_id(self, name: str) -> int | None:
        return next((person["id"] for person in self.persons() if person.get("name") == name), None)

    # -- scenario: reads -------------------------------------------------

    def read_paths(self) -> list[tuple[str, str]]:
        persons = self.persons()
        meta = self._library_meta()
        outlier_person = meta.get("special", {}).get("outlier_person_id") or (persons[0]["id"] if persons else 1)
        count = self.client.get(
            "read:image-renames-count:cold", "/api/image-renames/count?sort_by=date&sort_direction=desc"
        )
        total = int(count.body.get("total", 0)) if ok(count) and isinstance(count.body, dict) else 0
        self._rename_total = total
        page = 100
        last = max(0, (total - 1) // page * page)
        middle = (last // 2) // page * page
        renames = "/api/image-renames?sort_by=date&sort_direction=desc&limit=100&include_total=false&offset={}"
        return [
            ("clusters-overview", "/api/clusters-overview"),
            ("persons", "/api/persons"),
            ("person-suggestions", "/api/person-suggestions"),
            ("person-batch-suggestions", "/api/person-batch-suggestions?limit=10&group_limit=40"),
            ("assignment-review", "/api/assignment-review?offset=0&archive_offset=0&limit=20"),
            ("person-outliers", f"/api/persons/{outlier_person}/outliers?limit=50"),
            ("image-renames-first", renames.format(0)),
            ("image-renames-middle", renames.format(middle)),
            ("image-renames-last", renames.format(last)),
            ("folders", "/api/folders"),
            ("face-review-groups", "/api/face-review-groups"),
            ("action-history", "/api/faces/action-history"),
        ]

    def _library_meta(self) -> dict:
        path = Path(self.args.data_dir) / "scale-library.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def scenario_reads(self) -> None:
        self.recorder.note("reads: cold and warm")
        paths = self.read_paths()
        for name, path in paths:
            self.client.get(f"read:{name}:cold", path)
        for _ in range(self.args.warm_repeats):
            for name, path in paths:
                self.client.get(f"read:{name}:warm", path)
            self.client.get(
                "read:image-renames-count:warm", "/api/image-renames/count?sort_by=date&sort_direction=desc"
            )
        after = self.client.get(None, "/api/image-renames/count?sort_by=date&sort_direction=desc")
        total_after = after.body.get("total") if ok(after) and isinstance(after.body, dict) else None
        check = "consistency:image-renames-count"
        if total_after != self._rename_total:
            fail(self.recorder, check, f"count {self._rename_total} before, {total_after} after visiting the last page")
        else:
            measure(self.recorder, check, 0.0, note=f"count {total_after} stable")

    # -- scenario: accept a suggestion, then stay quiet -----------------

    def scenario_accept_quiet(self) -> None:
        self.recorder.note("accept-quiet: waiting until suggestions are reviewable")
        limit = time.time() + min(self.deadline_seconds, 300)
        reply = None
        for attempt in range(1, 4):
            items = []
            while time.time() < limit:
                listing = self.client.get("poll:person-suggestions", "/api/person-suggestions")
                reviewable = listing.headers.get("x-person-suggestions-reviewable") == "1"
                items = listing.body if ok(listing) and isinstance(listing.body, list) else []
                if reviewable and items:
                    break
                time.sleep(self.poll_seconds)
            if not items:
                fail(self.recorder, "liveness:suggestions-before-accept", "no reviewable person suggestion to accept")
                return
            item = next((entry for entry in items if entry.get("recommended")), items[0])
            # The card accepts what it shows: the preview faces (ReviewInbox personDecision(..., "preview")).
            decision = {
                "cluster_id": item["cluster_id"],
                "person_id": item["person_id"],
                "proposal_token": item["proposal_token"],
                "face_ids": item.get("preview_face_ids") or item["face_ids"],
                "scope": "preview",
            }
            read_at = time.time()
            # Not recorded directly: a 409 here is reported as a conflict below, like the UI reloads and retries.
            reply = self.client.call(
                None,
                "POST",
                "/api/person-suggestions/accept",
                {"assignments": [decision], "record_history": True},
                retry_busy=True,
            )
            sample = {
                "s": round(reply.seconds, 4),
                "status": reply.status,
                "retry_after": "retry-after" in reply.headers,
                "t": read_at,
                "end": time.time(),
                "note": f"attempt {attempt}",
            }
            if reply.status == 409:
                detail = reply.body.get("detail") if isinstance(reply.body, dict) else reply.body
                self.recorder.add(
                    "conflict:accept-suggestion",
                    {
                        **sample,
                        "status": None,
                        "s": round(time.time() - read_at, 3),
                        "fail": f"409 {str(detail)[:120]!r} right after a reviewable listing",
                    },
                )
                self.recorder.note(f"accept-quiet: accept answered 409 ({detail}); reloading like the UI")
                continue
            self.recorder.add("write:accept-suggestion", sample)
            break
        if reply is None or not ok(reply):
            return
        accepted = time.time()
        self.recorder.note(
            f"accept-quiet: accepted {len(decision['face_ids'])} faces for person {item['person_id']}; polling"
        )
        first_reviewable = None
        stable_since = None
        settled = None
        settled_since = None
        last_task = None
        deadline = accepted + self.deadline_seconds
        while time.time() < deadline:
            started = time.monotonic()
            state = self.ui_poll()
            task = state.get("task")
            label = (f"task={task.get('reason')}:{task.get('status')}" if task else "task=none") + (
                f" pending={state.get('pending')} reviewable={state.get('reviewable')}"
                f" batch_pending={state.get('batch_pending')} batch_reviewable={state.get('batch_reviewable')}"
            )
            if label != last_task:
                self.recorder.note(f"accept-quiet: {label} at +{time.time() - accepted:.0f}s")
                last_task = label
            # What the user sees: suggestions listed and reviewable (single and batch). A
            # background pass may still refresh them; that is measured as settling.
            good = state.get("reviewable") == "1" and state.get("batch_reviewable") is not False
            quiet = good and state.get("pending") == "0" and state.get("batch_pending") is not True
            now = time.time()
            if good:
                if first_reviewable is None:
                    first_reviewable = now - accepted
                    self.recorder.note(f"accept-quiet: reviewable at +{first_reviewable:.0f}s")
                if stable_since is None:
                    stable_since = now
            else:
                stable_since = None
            if quiet:
                if settled_since is None:
                    settled_since = now
                if now - settled_since >= SETTLE_SECONDS:
                    settled = settled_since - accepted
                    if stable_since is not None and now - stable_since >= SETTLE_SECONDS:
                        break
            else:
                settled_since = None
            time.sleep(max(0.0, self.poll_seconds - (time.monotonic() - started)))
        if first_reviewable is None:
            fail(
                self.recorder,
                "liveness:first-reviewable",
                f"not reviewable within {self.deadline_seconds:.0f}s",
                seconds=time.time() - accepted,
            )
        else:
            measure(self.recorder, "liveness:first-reviewable", first_reviewable, t=accepted)
        if stable_since is None or time.time() - stable_since < SETTLE_SECONDS - self.poll_seconds:
            fail(
                self.recorder,
                "liveness:stable-reviewable",
                f"not reviewable and quiet for {SETTLE_SECONDS:.0f}s within {self.deadline_seconds:.0f}s",
                seconds=time.time() - accepted,
            )
        else:
            measure(self.recorder, "liveness:stable-reviewable", stable_since - accepted, t=accepted)
        if settled is None:
            fail(
                self.recorder,
                "settle:suggestions-quiet",
                f"suggestions still recomputing after {self.deadline_seconds:.0f}s",
                seconds=time.time() - accepted,
            )
        else:
            measure(self.recorder, "settle:suggestions-quiet", settled, t=accepted)

    # -- scenario: writes while a recluster runs, with undo/redo --------

    SCRATCH = [
        "Anton Skalentest",
        "Berta Skalentest",
        "Carla Skalentest",
        "Dora Skalentest",
        "Emil Skalentest",
        "Fritz Skalentest",
    ]

    def undo_redo(self, name: str, reply: Reply) -> None:
        if not self.args.undo_redo or not ok(reply) or not isinstance(reply.body, dict):
            return
        action = reply.body.get("history_action")
        if not action:
            return
        history = self.history("read:action-history-before-undo")
        check = f"undo-chain:{name}"
        if history is None:
            fail(self.recorder, check, "history unavailable")
            return
        head = (history.get("undo") or {}).get("id")
        if head != action.get("id"):
            fail(self.recorder, check, f"history head {head} is not the write {action.get('id')}")
            return
        measure(self.recorder, check, 0.0, note="head ok")
        undo = self.client.write(
            f"undo:{name}",
            "POST",
            "/api/faces/action-history/undo",
            {"library_id": history["library_id"], "revision": history["revision"], "action_id": action["id"]},
        )
        if not ok(undo) or not isinstance(undo.body, dict):
            return
        after = undo.body.get("history") or {}
        self.client.write(
            f"redo:{name}",
            "POST",
            "/api/faces/action-history/redo",
            {
                "library_id": after.get("library_id", history["library_id"]),
                "revision": after.get("revision", history["revision"]),
                "action_id": action["id"],
            },
        )

    def keep_background_busy(self) -> None:
        if not self.args.background:
            return
        task = self.task()
        if self.active(task):
            self._background_hits += 1
            return
        self._background_misses += 1
        reply = self.client.write("write:recluster-trigger", "POST", "/api/clusters/recluster")
        if ok(reply) and isinstance(reply.body, dict) and reply.body.get("task"):
            self._recluster_tasks.add(reply.body["task"].get("id"))

    @staticmethod
    def expected(face: dict) -> dict:
        return {
            "id": face["id"],
            "cluster_id": face.get("cluster_id"),
            "review_status": face.get("review_status", "active"),
            "person_name": face.get("person_name"),
        }

    def create_scratch_persons(self) -> dict[str, int]:
        clusters = [
            c
            for c in self.overview().get("clusters", [])
            if c.get("person_name") is None and not c.get("cluster_label") and 2 <= c.get("face_count", 0) <= 4
        ]
        created: dict[str, int] = {}
        for name, cluster in zip(self.SCRATCH, clusters[len(clusters) // 3 :]):
            faces = self.client.get(None, f"/api/clusters/{cluster['cluster_id']}/faces")
            if not ok(faces):
                continue
            items = [face for face in faces.body.get("faces", []) if face.get("review_status") == "active"]
            reply = self.client.write(
                "write:assign-person",
                "POST",
                "/api/faces/batch",
                {
                    "action": "assign_person",
                    "face_ids": [face["id"] for face in items],
                    "person_name": name,
                    "expected_faces": [self.expected(face) for face in items],
                },
            )
            if name == self.SCRATCH[0]:
                self.undo_redo("assign-person", reply)
            person_id = self.person_id(name)
            if person_id:
                created[name] = person_id
        if len(created) < len(self.SCRATCH):
            fail(
                self.recorder, "setup:scratch-persons", f"created {len(created)} of {len(self.SCRATCH)} scratch persons"
            )
        return created

    def review_faces(self, person_id: int, count: int) -> list[dict]:
        """Faces of a person with the metadata the review UI sends back."""
        faces = self.client.get(None, f"/api/persons/{person_id}/faces")
        result = []
        for face in (faces.body if ok(faces) and isinstance(faces.body, list) else [])[:count]:
            review = self.client.get(
                "read:assignment-review-face",
                f"/api/assignment-review?face_id={face['id']}&include_archive=false&limit=1",
            )
            info = review.body.get("face") if ok(review) and isinstance(review.body, dict) else None
            if info:
                result.append(info)
        return result

    def scenario_writes(self) -> None:
        self._background_hits = self._background_misses = 0
        self._recluster_tasks: set = set()
        self.recorder.note("writes: creating scratch persons (idle library)")
        scratch = self.create_scratch_persons()
        history = self.history(None) or {}
        library_id = history.get("library_id")
        poller = self.start_poller("writes")
        started = time.time()
        try:
            if self.args.background:
                self.recorder.note("writes: starting recluster")
                reply = self.client.write("write:recluster-trigger", "POST", "/api/clusters/recluster")
                if ok(reply) and isinstance(reply.body, dict) and reply.body.get("task"):
                    self._recluster_tasks.add(reply.body["task"].get("id"))
                limit = time.time() + 30
                while time.time() < limit and not self.active(self.task()):
                    time.sleep(0.5)
            a, b, c, d, e, f = (scratch.get(name) for name in self.SCRATCH)

            self.keep_background_busy()
            if a:
                new_name = "Anton Skalentest-Neu"
                reply = self.client.write(
                    "write:rename-person",
                    "PATCH",
                    f"/api/persons/{a}",
                    {
                        "name": new_name,
                        "expected_target_person_id": None,
                        "expected_library_id": library_id,
                        "expected_source_name": self.SCRATCH[0],
                    },
                )
                self.undo_redo("rename-person", reply)
            self.keep_background_busy()
            if b and c:
                reply = self.client.write(
                    "write:merge-person",
                    "PATCH",
                    f"/api/persons/{b}",
                    {
                        "name": self.SCRATCH[2],
                        "expected_target_person_id": c,
                        "expected_library_id": library_id,
                        "expected_source_name": self.SCRATCH[1],
                    },
                )
                self.undo_redo("merge-person", reply)
            self.keep_background_busy()
            clusters = [
                cl
                for cl in self.overview().get("clusters", [])
                if cl.get("person_name") is None and not cl.get("cluster_label")
            ]
            if clusters:
                target = clusters[len(clusters) // 2]
                self.client.write(
                    "write:rename-cluster",
                    "PATCH",
                    f"/api/clusters/{target['cluster_id']}",
                    {"label": "Skalentest Gruppe"},
                )
            self.keep_background_busy()
            archived = self.client.get(None, "/api/face-review-groups/unknown_person/faces")
            faces = archived.body.get("faces", [])[:2] if ok(archived) and isinstance(archived.body, dict) else []
            if faces:
                reply = self.client.write(
                    "write:restore-to-review",
                    "POST",
                    "/api/faces/batch",
                    {
                        "action": "restore_to_manual_review",
                        "face_ids": [face["id"] for face in faces],
                        "expected_faces": [self.expected(face) for face in faces],
                    },
                )
                self.undo_redo("restore-to-review", reply)
            self.keep_background_busy()
            if a:
                faces = self.review_faces(a, 1)
                if faces:
                    reply = self.client.write(
                        "write:move-to-unnamed",
                        "POST",
                        "/api/faces/batch",
                        {
                            "action": "move_to_unnamed",
                            "face_ids": [face["face_id"] for face in faces],
                            "review_source_person_id": a,
                            "expected_library_id": library_id,
                            "expected_faces": [
                                {
                                    "id": face["face_id"],
                                    "cluster_id": face["cluster_id"],
                                    "review_status": face["review_status"],
                                    "person_name": face["person_name"],
                                    "assignment_origin": face["assignment_origin"],
                                    "is_trusted": face.get("is_trusted") is True,
                                }
                                for face in faces
                            ],
                        },
                    )
                    self.undo_redo("move-to-unnamed", reply)
            self.keep_background_busy()
            if c:
                faces = self.client.get(None, f"/api/persons/{c}/faces")
                items = faces.body[:1] if ok(faces) and isinstance(faces.body, list) else []
                if items and items[0].get("cluster_id"):
                    reply = self.client.write(
                        "write:remove-from-person",
                        "POST",
                        "/api/faces/batch",
                        {
                            "action": "remove_from_cluster",
                            "cluster_id": items[0]["cluster_id"],
                            "face_ids": [items[0]["id"]],
                            "expected_faces": [self.expected(items[0])],
                        },
                    )
                    self.undo_redo("remove-from-person", reply)
            for person, group in ((d, "unassigned"), (e, "unknown_person"), (f, "not_face")):
                self.keep_background_busy()
                if person:
                    query = urllib.parse.urlencode(
                        {"reassignment_group": group, "expected_library_id": library_id or ""}
                    )
                    self.client.write(f"write:delete-person:{group}", "DELETE", f"/api/persons/{person}?{query}")
            self.recorder.note(
                f"writes: done; background active before {self._background_hits} of "
                f"{self._background_hits + self._background_misses} write steps"
            )
            measure(
                self.recorder,
                "background:active-write-steps",
                float(self._background_hits),
                note=f"{self._background_hits}/{self._background_hits + self._background_misses} write steps ran during a recluster",
            )
            limit = time.time() + self.deadline_seconds
            while time.time() < limit and self.active(self.task()):
                time.sleep(self.poll_seconds)
            task = self.task()
            if self.active(task):
                fail(
                    self.recorder,
                    "background:recluster-finished",
                    f"recluster still {task.get('status')} after {self.deadline_seconds:.0f}s",
                )
            else:
                measure(self.recorder, "background:writes-scenario", time.time() - started, t=started)
                if task and task.get("status") == "failed":
                    fail(self.recorder, "background:recluster-finished", f"last task failed: {task.get('error')}")
        finally:
            poller[0].set()
            poller[1].join(timeout=REQUEST_TIMEOUT)

    # -- scenario: legacy recipe upgrade ---------------------------------

    def scenario_upgrade(self) -> None:
        self.recorder.note("upgrade: polling while the one-time regroup runs")
        ready = time.time()
        deadline = ready + self.deadline_seconds
        seen = False
        finished = None
        last = None
        log = Path(self.args.data_dir) / "logs" / "error.log"
        paths = [
            ("clusters-overview", "/api/clusters-overview"),
            ("persons", "/api/persons"),
            ("person-suggestions", "/api/person-suggestions"),
            ("folders", "/api/folders"),
            ("action-history", "/api/faces/action-history"),
        ]
        while time.time() < deadline:
            started = time.monotonic()
            reply = self.client.get("upgrade:read:autocluster-tasks", "/api/autocluster-tasks")
            task = reply.body.get("task") if ok(reply) and isinstance(reply.body, dict) else None
            for name, path in paths:
                self.client.get(f"upgrade:read:{name}", path)
            is_recipe = bool(task) and str(task.get("reason", "")).startswith("clustering_recipe")
            label = (
                f"{task.get('reason')}:{task.get('status')}:{task.get('processed_faces')}/{task.get('total_faces')}"
                if task
                else None
            )
            if label != last:
                self.recorder.note(f"upgrade: task {label} at +{time.time() - ready:.0f}s")
                last = label
            if is_recipe and self.active(task):
                seen = True
            elif is_recipe and task.get("status") == "completed":
                finished = time.time()
                break
            elif is_recipe and task.get("status") in {"failed", "cancelled"} and not seen:
                seen = True
            if not self.active(task) and _log_contains(log, "Applied clustering recipe"):
                finished = time.time()
                break
            time.sleep(max(0.0, self.poll_seconds - (time.monotonic() - started)))
        if finished is None:
            fail(
                self.recorder,
                "upgrade:regroup",
                f"regroup not finished within {self.deadline_seconds:.0f}s",
                seconds=time.time() - ready,
            )
        else:
            measure(
                self.recorder,
                "upgrade:regroup",
                finished - ready,
                t=ready,
                note="seen running" if seen else "finished before first poll",
            )

    # -- entry -------------------------------------------------------------

    def run(self, scenarios: list[str]) -> None:
        self.wait_ready()
        if "upgrade" in scenarios:
            self.scenario_upgrade()
        if "reads" in scenarios:
            self.scenario_reads()
        if "accept-quiet" in scenarios:
            self.scenario_accept_quiet()
        if "writes" in scenarios or "undo-redo" in scenarios:
            self.args.background = "writes" in scenarios
            self.args.undo_redo = "undo-redo" in scenarios
            self.scenario_writes()


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _log_contains(path: Path, text: str) -> bool:
    try:
        return text in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def parse_scenarios(value: str) -> list[str]:
    names = [name.strip() for name in value.split(",") if name.strip()]
    if not names or names == ["all"]:
        return list(SCENARIOS)
    unknown = [name for name in names if name not in SCENARIOS]
    if unknown:
        raise argparse.ArgumentTypeError(
            f"unknown scenario(s) {', '.join(unknown)}; choose from {', '.join(SCENARIOS)}"
        )
    return names


def command_run(args) -> int:
    recorder = Recorder()
    scenarios = [name for name in args.scenarios if (name == "upgrade") == (args.phase == "upgrade")]
    started = time.time()
    git = git_state()  # the code the backend loaded; other work may change the tree later
    driver = Driver(args, recorder)
    error = None
    try:
        driver.run(scenarios)
    except SystemExit as exc:
        error = str(exc)
        fail(recorder, f"startup:{args.phase}", error)
    finally:
        log = Path(args.data_dir) / "logs" / "error.log"
        records = parse_log(log, since=args.started_at or started)
        for check, samples in {**lock_samples(records), **error_samples(records)}.items():
            for sample in samples:
                recorder.add(check, sample)
        raw = {
            "phase": args.phase,
            "scenarios": scenarios,
            "size": args.size,
            "base_url": args.base_url,
            "git": git,
            "started": started,
            "finished": time.time(),
            "samples": recorder.samples,
            "notes": recorder.notes,
            "log": [
                {
                    **record,
                    "lines": record["lines"][:60] + record["lines"][-30:]
                    if len(record["lines"]) > 90
                    else record["lines"],
                }
                for record in records
            ],
            "server_log": str(log),
        }
        Path(args.out).write_text(json.dumps(raw, indent=1), encoding="utf-8")
    return 1 if error else 0


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def git_state() -> dict:
    def run(*cmd):
        try:
            return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=20).stdout.rstrip()
        except (OSError, subprocess.SubprocessError):
            return ""

    return {
        "commit": run("git", "rev-parse", "HEAD"),
        "status": [line for line in run("git", "status", "--porcelain").splitlines() if line.strip()],
    }


def build_report(raws: list[dict], known: list[dict]) -> dict:
    samples: dict[str, list[dict]] = {}
    records: list[dict] = []
    for raw in raws:
        for check, items in raw.get("samples", {}).items():
            upgrade_only = check.startswith("upgrade:")
            name = f"upgrade:{check}" if raw.get("phase") == "upgrade" and not upgrade_only else check
            samples.setdefault(name, []).extend(items)
        records.extend(raw.get("log", []))
    results = {}
    for check in sorted(samples):
        budget = budget_for(check)
        result = evaluate_check(samples[check], budget)
        result["check"] = check
        if result["violations"]:
            bad = violating_samples(samples[check], budget)
            result["examples"] = [
                {
                    key: sample.get(key)
                    for key in ("s", "status", "note", "detail", "fail")
                    if sample.get(key) is not None
                }
                for sample in sorted(bad, key=lambda item: -float(item.get("s") or 0))[:3]
            ]
            result["log_excerpts"] = excerpts_for(check.removeprefix("upgrade:"), bad, records)
        results[check] = result
    size = next((raw.get("size") for raw in raws if raw.get("size")), None)
    results, fixed, unused = classify(results, known, size)
    return {
        "git": git_state(),
        "size": next((raw.get("size") for raw in raws if raw.get("size")), None),
        "runs": [
            {
                "phase": raw.get("phase"),
                "scenarios": raw.get("scenarios"),
                "git": raw.get("git"),
                "seconds": round(raw.get("finished", 0) - raw.get("started", 0), 1),
                "notes": raw.get("notes", []),
            }
            for raw in raws
        ],
        "checks": list(results.values()),
        "fixed": fixed,
        "known_not_run": unused,
        "failed": sorted(check for check, result in results.items() if result["status"] == "FAIL"),
    }


def _fmt(value) -> str:
    return "-" if value is None else f"{value:.2f}" if value < 100 else f"{value:.0f}"


def render(report: dict) -> str:
    out = []
    git = report["git"]
    out.append(f"Scale check  size={report['size']}  commit={git['commit'][:12]}  dirty={len(git['status'])} path(s)")
    for path in git["status"]:
        out.append(f"  {path}")
    for run in report["runs"]:
        run_git = run.get("git") or {}
        changed = (
            ""
            if run_git == git or not run_git
            else (
                f" (backend started at commit {run_git.get('commit', '')[:12]}, {len(run_git.get('status', []))} dirty path(s))"
            )
        )
        out.append(f"Phase {run['phase']}: {','.join(run['scenarios'] or [])} in {run['seconds']:.0f}s{changed}")
    rows = [("check", "n", "p50", "p95", "max", "budget", "status")]
    for result in report["checks"]:
        name = result["check"] if len(result["check"]) <= 72 else result["check"][:71] + "~"
        rows.append(
            (
                name,
                str(result["n"]),
                _fmt(result["p50"]),
                _fmt(result["p95"]),
                _fmt(result["max"]),
                result["budget"],
                status_label(result),
            )
        )
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    for number, row in enumerate(rows):
        out.append(
            "  ".join(
                cell.ljust(widths[index]) if index in (0, 5, 6) else cell.rjust(widths[index])
                for index, cell in enumerate(row)
            ).rstrip()
        )
        if number == 0:
            out.append("  ".join("-" * width for width in widths))
    violations = [result for result in report["checks"] if result["violations"]]
    if violations:
        out.append("")
        out.append("Violations")
    for result in violations:
        out.append(f"* {result['check']} [{status_label(result)}]: {'; '.join(result['violations'])}")
        for example in result.get("examples", []):
            out.append(f"    e.g. {json.dumps(example, ensure_ascii=False)[:300]}")
        for excerpt in result.get("log_excerpts", []):
            out.extend("    | " + line for line in excerpt.splitlines())
    for entry in report["fixed"]:
        hint = (
            "remove it from scale-known-issues.json"
            if report["size"] == "large"
            else "remove it from scale-known-issues.json once it also passes at --size large"
        )
        out.append(f"FIXED: {entry['check']} (#{entry['issue']}) passed in this run (size={report['size']}); {hint}")
    out.append("")
    if report["failed"]:
        out.append(f"RESULT: FAIL ({len(report['failed'])} unknown violation(s): {', '.join(report['failed'])})")
    else:
        out.append("RESULT: OK (no unknown violations)")
    return "\n".join(out)


def command_evaluate(args) -> int:
    raws = [json.loads(Path(path).read_text(encoding="utf-8")) for path in args.raw]
    report = build_report(raws, load_known(Path(args.known) if args.known else None))
    print(render(report))
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"JSON report: {args.report}")
    return 1 if report["failed"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="drive one running backend")
    run.add_argument("--base-url", required=True)
    run.add_argument("--data-dir", required=True)
    run.add_argument("--phase", choices=("main", "upgrade"), default="main")
    run.add_argument("--scenarios", type=parse_scenarios, default=list(SCENARIOS))
    run.add_argument("--minutes", type=float, default=5.0, help="longest wait for liveness, recluster and regroup")
    run.add_argument("--poll-seconds", type=float, default=5.0)
    run.add_argument("--warm-repeats", type=int, default=3)
    run.add_argument("--size", default=None)
    run.add_argument("--started-at", type=float, default=None, help="epoch seconds when the backend was started")
    run.add_argument("--server-pid", type=int, default=None)
    run.add_argument("--out", required=True)
    evaluate = sub.add_parser("evaluate", help="compare recorded runs with budgets and known issues")
    evaluate.add_argument("raw", nargs="+")
    evaluate.add_argument("--known", default=str(DEFAULT_KNOWN))
    evaluate.add_argument("--report", default=None)
    args = parser.parse_args(argv)
    return command_run(args) if args.command == "run" else command_evaluate(args)


if __name__ == "__main__":
    sys.exit(main())
