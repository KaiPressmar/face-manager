"""Library fixture, state model and invariants for the randomized action-sequence tests.

The sequences drive the real HTTP API (``backend.app.app`` through Starlette's
``TestClient``) on a small library that has the *shape* of a real one: several
people (two share a first name), clusters bound to people, unnamed clusters,
singletons, archived faces, an inbox of cluster-less faces, and photos with
several faces. After every step the invariants of ``SequenceRun.after_step`` must
hold.

Reproduce a failure with the printed seed::

    ACTION_SEQUENCE_SEED=<seed> ACTION_SEQUENCE_STEPS=<steps> \\
        python -m unittest backend.tests.test_action_sequences -v

This module defines no tests; ``test_action_sequences`` holds the action vocabulary and the tests.
"""

from __future__ import annotations

import json
import random
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

import anyio.from_thread
import numpy as np
from fastapi.testclient import TestClient

from backend import app
from backend.tests.background_support import stop_background_tasks
from backend.db import schema
from backend.services import library_epoch, person_face_scoring
from backend.services.cache import app_cache
from backend.services.person_names import sync_person_name_parts

EMBEDDING_DIMENSIONS = 512
NOISE = 0.004

# (person name, ((embedding axis, cluster size), ...)). Ben's clusters look alike and merge when
# reclustered; Anna Berg's do not.
NAMED_PEOPLE = (
    ("Anna Berg", ((0, 4), (6, 3))),
    ("Anna Koch", ((1, 4),)),
    ("Ben Vogel", ((2, 3), (2, 2))),
    ("Clara Wolf", ((3, 6), (3, 3))),
    ("Dora Zeh", ((4, 3),)),
    ("Emil Ruh", ((5, 2),)),
)
# (embedding axis, cluster size) of unnamed clusters; the first axes look like named people.
UNNAMED_CLUSTERS = ((0, 3), (2, 3), (3, 3), (10, 2), (11, 2), (20, 1), (21, 1), (22, 1))
INBOX_AXES = (0, 12, 13)  # active faces without any cluster
NOT_FACE_AXIS, UNKNOWN_AXIS = 30, 31

# Issues that are still open: a violation tagged with one of these is reported
# by a dedicated expectedFailure test instead of failing the randomized runs.
ISSUE_EMPTY_PERSON = "#304"
OPEN_ISSUES: frozenset = frozenset()  # every known issue is fixed; all violations are enforced


class Violation(AssertionError):
    """An invariant failed; ``issue`` names the open GitHub issue it belongs to, if any."""

    def __init__(self, message: str, issue: str | None = None):
        super().__init__(message)
        self.issue = issue


def _vector(axis: int, rng: random.Random) -> bytes:
    values = np.zeros(EMBEDDING_DIMENSIONS, dtype=np.float32)
    values[axis] = 1.0
    values += NOISE * np.array([rng.gauss(0, 1) for _ in range(EMBEDDING_DIMENSIONS)], dtype=np.float32)
    return (values / np.linalg.norm(values)).tobytes()


def seed_library(conn, rng: random.Random) -> None:
    """Insert the fixed-shape library (about 60 faces on 36 photos)."""
    for number in range(36):
        conn.execute(
            "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '', ?)",
            (number + 1, f"photo-{number + 1}.jpg", f"photo-{number + 1}.jpg"),
        )
    counter = 0

    def add_faces(cluster_id, axis, count, status="active", embedding=True):
        nonlocal counter
        for _ in range(count):
            image_id = (counter * 7) % 36 + 1
            conn.execute(
                """INSERT INTO face(image_id, cluster_id, review_status, embedding, bbox_x, bbox_y, bbox_w, bbox_h)
                   VALUES (?, ?, ?, ?, ?, 10, 40, 40)""",
                (image_id, cluster_id, status, _vector(axis, rng) if embedding else None, 10 + 50 * (counter // 36)),
            )
            counter += 1

    for name, groups in NAMED_PEOPLE:
        person_id = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
        for axis, size in groups:
            cluster_id = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person_id,)).lastrowid
            add_faces(cluster_id, axis, size)
    for axis, size in UNNAMED_CLUSTERS:
        add_faces(conn.execute("INSERT INTO cluster(person_id) VALUES (NULL)").lastrowid, axis, size)
    for axis in INBOX_AXES:
        add_faces(None, axis, 1)
    # An active face whose embedding is missing still has to survive reclustering.
    add_faces(conn.execute("INSERT INTO cluster(person_id) VALUES (NULL)").lastrowid, 40, 1, embedding=False)
    for axis, status in ((NOT_FACE_AXIS, "not_face"), (UNKNOWN_AXIS, "unknown_person")):
        add_faces(
            conn.execute("INSERT INTO cluster(label, person_id) VALUES ('Archiv', NULL)").lastrowid,
            axis,
            3,
            status=status,
        )
    sync_person_name_parts(conn.cursor())  # startup does this for every library


@dataclass(frozen=True)
class FaceRow:
    cluster_id: int | None
    status: str
    person_id: int | None
    person_name: str | None

    @property
    def view(self) -> tuple[str, str | None]:
        """What a person sees: archive status and the person's name, never cluster ids."""
        return self.status, self.person_name


@dataclass
class State:
    faces: dict[int, FaceRow]
    clusters: dict[int, tuple[int | None, str | None]]  # id -> (person_id, label)
    persons: dict[int, str]
    rejections: frozenset
    separations: frozenset
    decisions: dict[int, tuple]  # face -> (provenance, trusted_person_id), human decisions only

    @property
    def views(self) -> dict[int, tuple[str, str | None]]:
        return {face_id: row.view for face_id, row in self.faces.items()}

    def members(self) -> dict[int, frozenset[int]]:
        result: dict[int, set[int]] = {}
        for face_id, row in self.faces.items():
            if row.cluster_id is not None:
                result.setdefault(row.cluster_id, set()).add(face_id)
        return {cluster_id: frozenset(faces) for cluster_id, faces in result.items()}

    def person_faces(self) -> dict[str, frozenset[int]]:
        result: dict[str, set[int]] = {}
        for face_id, row in self.faces.items():
            if row.person_name is not None and row.status == "active":
                result.setdefault(row.person_name, set()).add(face_id)
        return {name: frozenset(faces) for name, faces in result.items()}


def capture_state() -> State:
    with closing(schema.get_conn()) as conn:
        faces = {
            row[0]: FaceRow(row[1], row[2], row[3], row[4])
            for row in conn.execute("""
                SELECT f.id, f.cluster_id, f.review_status, p.id, p.name
                FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id LEFT JOIN person p ON p.id = c.person_id
            """)
        }
        clusters = {row[0]: (row[1], row[2]) for row in conn.execute("SELECT id, person_id, label FROM cluster")}
        persons = {row[0]: row[1] for row in conn.execute("SELECT id, name FROM person")}
        rejections = frozenset(
            tuple(row) for row in conn.execute("SELECT face_id, person_id FROM face_person_rejection")
        )
        separations = frozenset(
            tuple(row) for row in conn.execute("SELECT first_face_id, second_face_id FROM face_pair_separation")
        )
        decisions = {
            row[0]: (row[1], row[2])
            for row in conn.execute(
                "SELECT face_id, provenance, trusted_person_id FROM face_assignment_metadata "
                "WHERE provenance IN ('manual', 'accepted') OR trusted_person_id IS NOT NULL"
            )
        }
    return State(faces, clusters, persons, rejections, separations, decisions)


@dataclass
class Entry:
    """What the model knows about one recorded history entry."""

    action: str
    faces: frozenset[int]
    persons: frozenset[int]
    before: dict[int, tuple]
    after: dict[int, tuple]
    created_persons: frozenset[int]
    clusters: frozenset[int]  # groups the entry's before/after states refer to
    born: int
    tainted: bool = False
    renamed: bool = False  # a person rename was created or replayed over its people since it was recorded


@dataclass
class StepContext:
    """What one step announces so that the generic checks can verify its outcome."""

    expected: dict[int, tuple] = field(default_factory=dict)  # face -> view; other faces must not change
    recorded: bool | None = None  # True: must add a history entry when something changed; False: must not
    kind: str = "mutation"  # mutation | history | background
    new_entry: str | None = None  # id of the history entry the step created
    free: set = field(default_factory=set)  # faces whose view this step may change in ways the model cannot predict
    note: str = ""
    selected: set = field(
        default_factory=set
    )  # faces the request named; its history entry covers them even if their view stays


class SequenceRun:
    """One seeded sequence against its own temporary library."""

    def __init__(self, seed: int, steps: int, *, known_issues=OPEN_ISSUES):
        self.seed = seed
        self.steps = steps
        self.rng = random.Random(seed)
        self.rng_reads = random.Random(seed ^ 0x5EED)  # keeps read sampling from shifting the action choices
        self.known_issues = frozenset(known_issues)
        self.trace: list[str] = []
        self.known_hits: list[str] = []
        self.entries: dict[str, Entry] = {}
        self.sequence = 0
        self.last_revision = 0
        self.context = StepContext()
        self.state: State | None = None
        self._stack = []

    # ------------------------------------------------------------------ lifecycle
    def __enter__(self):
        folder = tempfile.TemporaryDirectory()
        self._stack.append(folder.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self._stack.append(database.stop)
        app_cache.clear()
        library_epoch.invalidate_library_epoch()
        person_face_scoring.reset_person_face_scores()
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            seed_library(conn, self.rng)
        # Background timers and workers must not run behind the test; the sequence
        # triggers the same code paths itself, in a known order.
        for target, name in (
            (app.idle_recluster_scheduler, "mark_dirty"),
            (app.person_suggestion_worker, "wake"),
            (app.assignment_review_worker, "wake"),
        ):
            patcher = patch.object(target, name)
            patcher.start()
            self._stack.append(patcher.stop)
        self.client = TestClient(app.app, raise_server_exceptions=False)
        self._stack.append(self.client.close)
        # One event-loop thread for the whole run (instead of one per request) without
        # starting the app's lifespan, so no background workers run behind the test.
        portal = anyio.from_thread.start_blocking_portal(**self.client.async_backend)
        self.client.portal = portal.__enter__()
        self._stack.append(lambda: portal.__exit__(None, None, None))
        self.state = capture_state()
        initial = self.history()
        self.last_revision, self.library_id = initial["revision"], initial["library_id"]
        self.trace.clear()
        return self

    def __exit__(self, *exc_info):
        # Background placement or recluster tasks started by this run must finish before the
        # library folder disappears; otherwise the next run sees them fail on a missing file.
        stop_background_tasks()
        while self._stack:
            self._stack.pop()()
        return False

    # ------------------------------------------------------------------ HTTP helpers
    def request(self, method: str, path: str, *, allowed=(200,), **kwargs):
        response = self.client.request(method, path, **kwargs)
        self.trace.append(f"    {method} {path} {_short(kwargs)} -> {response.status_code}")
        if response.status_code >= 500:
            raise Violation(f"HTTP {response.status_code} from {method} {path}: {response.text[:300]}")
        if response.status_code not in allowed:
            raise Violation(
                f"unexpected HTTP {response.status_code} from {method} {path} {_short(kwargs)}: {response.text[:300]}",
            )
        return response

    def history(self) -> dict:
        return self.request("GET", "/api/faces/action-history", params={"limit": 50}).json()

    def settle_foreground(self) -> None:
        """Let the background yield rule pass: act as if the user stopped for a moment."""
        with app.photo_work._lock:
            app.photo_work._last_foreground = float("-inf")

    def sql(self, statement, parameters=()):
        with closing(schema.get_conn()) as conn:
            return [tuple(row) for row in conn.execute(statement, parameters)]

    # ------------------------------------------------------------------ the loop
    def run(self, actions) -> None:
        """Run the configured number of random steps; ``actions`` is an ``ActionSet``."""
        for number in range(1, self.steps + 1):
            self.step(number, actions.choose(self))

    def step(self, number: int, perform) -> None:
        before = self.state
        self.context = StepContext()
        header = len(self.trace)
        self.trace.append(f"step {number}:")
        label = perform(self)
        self.trace[header] = f"step {number}: {label}"
        self.sequence += 1
        self.after_step(before)

    def report(self, error: BaseException) -> str:
        return (
            f"\nACTION SEQUENCE FAILED: seed={self.seed} steps={self.steps}\n"
            f"Violated: {error}\n"
            f"Replay:   ACTION_SEQUENCE_SEED={self.seed} ACTION_SEQUENCE_STEPS={self.steps} "
            "python -m unittest backend.tests.test_action_sequences -v\n"
            "Steps:\n" + "\n".join(self.trace)
        )

    # ------------------------------------------------------------------ violations
    def violation(self, message: str, issue: str | None = None) -> None:
        if issue is not None and issue in self.known_issues:
            self.known_hits.append(f"{issue}: {message}")
            return
        raise Violation(message + (f" (open issue {issue})" if issue else ""), issue)

    # ------------------------------------------------------------------ checks after every step
    def after_step(self, before: State) -> None:
        after = capture_state()
        self.state = after
        self.check_integrity()
        if self.context.kind == "mutation" and not self.context.recorded:
            self.taint(before, after)
        elif self.context.kind == "background":
            self.taint_joined_groups(before, after)
        self.check_history(before, after)
        self.check_views(before, after)
        self.check_human_decisions(before, after)
        self.check_read_models(after)

    def check_integrity(self) -> None:
        with closing(schema.get_conn()) as conn:
            problems = conn.execute("PRAGMA foreign_key_check").fetchall()
            if problems:
                self.violation(f"foreign_key_check reports {[tuple(row) for row in problems[:5]]}")
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                self.violation(f"integrity_check reports {result}")
            dangling = conn.execute(
                "SELECT f.id, f.cluster_id FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id "
                "WHERE f.cluster_id IS NOT NULL AND c.id IS NULL"
            ).fetchall()
            if dangling:
                self.violation(f"faces point to missing clusters: {[tuple(row) for row in dangling[:5]]}")
            empty = conn.execute(
                "SELECT c.id FROM cluster c WHERE NOT EXISTS (SELECT 1 FROM face f WHERE f.cluster_id = c.id)"
            ).fetchall()
            if empty:
                self.violation(f"empty groups were left behind: {[row[0] for row in empty[:5]]}")
            hidden_with_person = conn.execute(
                "SELECT f.id FROM face f JOIN cluster c ON c.id = f.cluster_id "
                "WHERE f.review_status != 'active' AND c.person_id IS NOT NULL"
            ).fetchall()
            if hidden_with_person:
                self.violation(f"archived faces still belong to a person: {[row[0] for row in hidden_with_person[:5]]}")
            assigned_but_rejected = conn.execute(
                "SELECT r.face_id, r.person_id FROM face_person_rejection r "
                "JOIN face f ON f.id = r.face_id JOIN cluster c ON c.id = f.cluster_id "
                "WHERE c.person_id = r.person_id AND f.review_status = 'active'"
            ).fetchall()
            if assigned_but_rejected:
                self.violation(
                    f"faces assigned to a person they were rejected for: {[tuple(row) for row in assigned_but_rejected[:5]]}",
                )

    def check_history(self, before: State, after: State) -> None:
        history = self.history()
        if history["revision"] < self.last_revision:
            self.violation(f"history revision went backwards: {self.last_revision} -> {history['revision']}")
        context = self.context
        if (context.kind == "background" or (context.kind == "mutation" and not context.recorded)) and history[
            "revision"
        ] != self.last_revision:
            self.violation(f"a {context.kind} step that records nothing changed the history revision")
        self.last_revision = history["revision"]
        if context.new_entry is not None and (history["undo"] or {}).get("id") != context.new_entry:
            self.violation(f"history head is {history['undo']} instead of the new entry {context.new_entry}")
        known = {entry["id"] for entry in history["entries"]}
        for entry_id in list(self.entries):
            if entry_id not in known:
                del self.entries[entry_id]  # trimmed or discarded as an obsolete redo branch
        for name, flag in (("undo", False), ("redo", True)):
            head = history[name]
            if head is not None and head["id"] not in self.entries:
                self.violation(f"history {name} head {head['action']} {head['id']} was never reported by an action")
            if head is not None and head["undone"] is not flag:
                self.violation(f"history {name} head has undone={head['undone']}")

    def check_views(self, before: State, after: State) -> None:
        context = self.context
        expected = context.expected
        previous = before.views
        for face_id, row in after.faces.items():
            if face_id in context.free:
                continue
            wanted = expected.get(face_id, previous.get(face_id))
            if row.view != wanted:
                self.violation(
                    f"face {face_id} is {row.view} but the step should have left it {wanted}"
                    f" (before: {previous.get(face_id)}){'; ' + context.note if context.note else ''}"
                )
        if set(after.faces) != set(before.faces):
            self.violation(f"faces appeared or vanished: {sorted(set(after.faces) ^ set(before.faces))[:5]}")

    def check_human_decisions(self, before: State, after: State) -> None:
        if self.context.kind != "background":
            return
        if after.separations != before.separations:
            self.violation("a recluster changed recorded face separations")
        if not before.rejections <= after.rejections:
            self.violation(f"a recluster dropped rejections {sorted(before.rejections - after.rejections)[:5]}")
        for face_id, decision in before.decisions.items():
            if after.decisions.get(face_id) != decision:
                self.violation(
                    f"a recluster changed the confirmation of face {face_id}: {decision} -> {after.decisions.get(face_id)}"
                )

    def check_read_models(self, state: State) -> None:
        """Cached read endpoints must show the committed state immediately."""
        persons = {item["id"]: item["name"] for item in self.request("GET", "/api/persons").json()}
        if persons != state.persons:
            self.violation(f"/api/persons is stale: {persons} != {state.persons}")
        summaries = {item["cluster_id"]: item for item in self.request("GET", "/api/clusters").json()}
        members = state.members()
        for cluster_id, (person_id, label) in state.clusters.items():
            active = [face for face in members.get(cluster_id, ()) if state.faces[face].status == "active"]
            item = summaries.get(cluster_id)
            if not active:
                if item is not None:
                    self.violation(f"/api/clusters lists cluster {cluster_id} without active faces")
                continue
            expected_name = state.persons.get(person_id) if person_id is not None else None
            if item is None or item["face_count"] != len(active) or item["person_name"] != expected_name:
                self.violation(
                    f"/api/clusters is stale for cluster {cluster_id}: {item} (database: {expected_name}, {len(active)} faces)"
                )
        extra = set(summaries) - set(state.clusters)
        if extra:
            self.violation(f"/api/clusters lists unknown clusters {sorted(extra)}")
        if state.persons:
            person_id = self.rng_reads.choice(sorted(state.persons))
            listed = {face["id"] for face in self.request("GET", f"/api/persons/{person_id}/faces").json()}
            expected = {
                face for face, row in state.faces.items() if row.person_id == person_id and row.status == "active"
            }
            if listed != expected:
                self.violation(
                    f"/api/persons/{person_id}/faces is stale for {state.persons[person_id]}: "
                    f"{sorted(listed)} != {sorted(expected)}"
                )
        # One more read per step, rotating, keeps the run fast while every endpoint is hit often.
        which = self.rng_reads.choice(("detail", "groups", "directory"))
        if which == "detail" and summaries:
            cluster_id = self.rng_reads.choice(sorted(summaries))
            self.request("GET", f"/api/clusters/{cluster_id}")
            faces = self.request("GET", f"/api/clusters/{cluster_id}/faces").json()["faces"]
            if {face["id"] for face in faces} != {
                face for face in members.get(cluster_id, ()) if state.faces[face].status == "active"
            }:
                self.violation(f"/api/clusters/{cluster_id}/faces does not list the cluster's active faces")
        elif which == "groups":
            groups = {
                item["group_key"]: item["face_count"] for item in self.request("GET", "/api/face-review-groups").json()
            }
            inbox = sum(1 for row in state.faces.values() if row.status == "active" and row.cluster_id is None)
            if groups.get("unassigned") != inbox:
                self.violation(
                    f"/api/face-review-groups counts {groups.get('unassigned')} unassigned faces, database has {inbox}"
                )
        else:
            listed = {
                item["id"]: item
                for item in self.request("GET", "/api/person-directory", params={"limit": 100}).json()["items"]
            }
            if {item["name"] for item in listed.values()} != set(state.persons.values()):
                self.violation("/api/person-directory lists other people than the database")

    # ------------------------------------------------------------------ history bookkeeping
    def register_recorded(self, history_action: dict | None, before: State) -> None:
        """Check and remember the entry a recorded action produced (called by actions)."""
        after = capture_state()
        views_before, views_after = before.views, after.views
        changed = {face for face in views_after if views_after[face] != views_before.get(face)}
        names_changed = before.persons != after.persons
        if history_action is None:
            if changed or names_changed:
                self.violation(
                    f"{self.context.note or 'a recorded action'} changed faces {sorted(changed)[:6]} but returned no history entry"
                    " (it cannot be undone)",
                )
            return
        self.context.new_entry = history_action["id"]
        person_ids = {after.faces[face].person_id for face in changed} | {
            before.faces[face].person_id for face in changed
        }
        if history_action["action"] in ("rename_person", "merge_persons"):
            person_ids |= set(before.persons) ^ set(after.persons)
            person_ids |= {
                pid for pid in before.persons if pid in after.persons and before.persons[pid] != after.persons[pid]
            }
        self.entries[history_action["id"]] = Entry(
            action=history_action["action"],
            faces=frozenset(changed | self.context.selected),
            persons=frozenset(p for p in person_ids if p is not None),
            before={face: views_before[face] for face in changed},
            after={face: views_after[face] for face in changed},
            created_persons=frozenset(set(after.persons) - set(before.persons)),
            born=self.sequence,
            clusters=frozenset(
                cluster
                for face in changed
                for cluster in (before.faces[face].cluster_id, after.faces[face].cluster_id)
                if cluster is not None
            )
            if changed and all(face in before.faces for face in changed)
            else frozenset(),
        )

    def rename_seen(self, person_ids, *, state=None, exclude=None) -> None:
        """A rename of these people stays visible to the face watch of their faces."""
        state = state or self.state
        faces = {face for face, row in state.faces.items() if row.person_id in person_ids}
        for entry_id, entry in self.entries.items():
            if entry_id != exclude and (entry.persons & set(person_ids) or entry.faces & faces):
                entry.renamed = True

    def taint_joined_groups(self, before: State, after: State) -> None:
        """A recluster that adds other faces to a group an entry refers to makes restoring that group ambiguous.

        Renumbering alone must not matter (#275); only a group that kept its id
        but gained faces the entry never touched is a legitimate 409.
        """
        old, new = before.members(), after.members()
        for entry in self.entries.values():
            if any(
                new.get(cluster, frozenset()) != old.get(cluster, frozenset())
                and new.get(cluster, frozenset()) - entry.faces
                for cluster in entry.clusters
            ):
                entry.tainted = True

    def taint(self, before: State, after: State) -> None:
        """An unrecorded change legitimately invalidates history entries it touches."""
        changed = {
            face for face, row in after.faces.items() if before.faces.get(face) is None or row != before.faces[face]
        }
        # Deleting a person also drops the rejections other faces recorded for them.
        changed |= {face for face, _ in before.rejections ^ after.rejections}
        persons = {after.faces[face].person_id for face in changed} | {
            before.faces[face].person_id for face in changed if face in before.faces
        }
        persons |= set(before.persons) ^ set(after.persons)
        persons |= {pid for pid in before.persons if pid in after.persons and before.persons[pid] != after.persons[pid]}
        regrouped = {
            cluster for cluster, identity in before.clusters.items() if after.clusters.get(cluster) != identity
        }
        for entry in self.entries.values():
            if entry.faces & changed or entry.persons & persons or entry.clusters & regrouped:
                entry.tainted = True


def _short(kwargs: dict) -> str:
    text = json.dumps(kwargs.get("json") or kwargs.get("params") or {}, default=str, sort_keys=True)
    return text if len(text) < 260 else text[:257] + "..."
