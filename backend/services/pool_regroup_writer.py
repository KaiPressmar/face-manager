"""Write a planned regroup of the unnamed pool in short compare-and-set chunks (#294-2).

The global plan of the unnamed pool stays one plan, but its write no longer
needs one long transaction. Each chunk takes the writer for a few dozen
milliseconds, so review writes interleave with it instead of cancelling the
regroup or failing busy.

Every chunk re-checks each face it moves against the state the plan saw (or
the state this run wrote itself): still active, still in the same group, that
group still unnamed with the same label, and no recorded human action on the
face since then. Faces that fail stay exactly where a person, an import or
another writer put them. Faces that were not in the plan are never touched.

Steps are ordered so that every committed chunk is a valid grouping on its
own: a group only ever holds a subset of one old group or of one planned
group. Groups that keep an old ID first move their leaving members into a
fresh holding group when those members are bound for another kept ID that is
written later.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from time import monotonic, sleep

from .assignment_review_metadata import preserve_metadata_during_regrouping
from .face_action_history import pause_face_action_watch
from .inbox_placement import clear_inbox_placement

logger = logging.getLogger("face_manager.pool_regroup_writer")

# One-shot writes measured ~0.18 ms per face on the large library; 400 faces keep
# a chunk well below 100 ms including the compare-and-set read and the commit.
WRITE_CHUNK_FACES = 400
# The UI reloads groups on every progress event; keep them rare while chunks land.
PROGRESS_EVENT_SECONDS = 5.0
# A plan waiting this long for a quiet writer is stale; the next run plans afresh.
MAX_WRITE_STALL_SECONDS = 600.0
WAIT_POLL_SECONDS = 0.25
# Pending light work (e.g. placing an import) may run this often while the plan is computed.
PLANNING_CHECKPOINT_SECONDS = 1.0

_ACTIVE = "active"


@dataclass(frozen=True)
class PoolSnapshot:
    """What the plan saw: each face's group, the groups' labels and the faces' action revisions."""

    source_cluster: Mapping[int, int | None]
    cluster_labels: Mapping[int, str | None]
    watch_revisions: Mapping[int, int] = field(default_factory=dict)


@dataclass(frozen=True)
class PoolWritePlan:
    face_ids: Sequence[int]
    # Planned group per face: an old cluster ID it keeps (> 0) or a new group (< 0).
    labels: Sequence[int]
    reused_cluster_ids: frozenset[int]
    snapshot: PoolSnapshot


@dataclass(frozen=True)
class WriteStep:
    kind: str  # "move" into the planned group, or "evict" leavers of a kept ID into a holding group
    group: int  # planned label for "move", the kept cluster ID for "evict"
    face_ids: tuple[int, ...]


@dataclass
class PoolWriteResult:
    written: int = 0  # faces that passed the compare-and-set (moved or already in place)
    moved: int = 0
    skipped: int = 0
    steps: int = 0
    transactions: int = 0
    completed: bool = False  # every step ran (skips allowed) and the final cleanup committed
    stalled: bool = False
    max_write_seconds: float = 0.0


@dataclass
class _WriteState:
    expected: dict[int, tuple[int | None, str | None]]
    revisions: Mapping[int, int]
    targets: dict[tuple[str, int], tuple[int, str | None]] = field(default_factory=dict)
    touched: set[int] = field(default_factory=set)
    watch_table: bool = False


def read_pool_snapshot(cur, face_table: str, source_cluster: Mapping[int, int]) -> PoolSnapshot:
    """Read the labels and action revisions the chunk writer compares against.

    Must run in the same read snapshot as the plan's inputs.
    """
    labels = {
        int(row[0]): row[1]
        for row in cur.execute(f"""
            SELECT DISTINCT c.id, c.label FROM {face_table} t
            JOIN face f ON f.id = t.id JOIN cluster c ON c.id = f.cluster_id
        """).fetchall()
    }
    revisions = {}
    if _table_exists(cur, "face_action_watch"):
        revisions = {
            int(row[0]): int(row[1])
            for row in cur.execute(f"""
                SELECT w.face_id, w.revision FROM {face_table} t JOIN face_action_watch w ON w.face_id = t.id
                WHERE w.revision <> 0
            """).fetchall()
        }
    return PoolSnapshot(dict(source_cluster), labels, revisions)


def build_pool_write_plan(partition, reused_cluster_ids, snapshot: PoolSnapshot | None) -> PoolWritePlan:
    """Wrap a partition already relabelled by ``cluster_identity.reuse_cluster_ids``."""
    snapshot = snapshot if snapshot is not None else PoolSnapshot({}, {})
    if partition is None:
        return PoolWritePlan((), (), frozenset(), snapshot)
    face_ids, labels, without_embeddings = partition
    face_ids, labels = [int(face_id) for face_id in face_ids], [int(label) for label in labels]
    # reuse_cluster_ids already folds these into single groups; keep a raw partition writable too.
    next_label = min([0, *labels]) - 1
    for face_id in without_embeddings:
        face_ids.append(int(face_id))
        labels.append(next_label)
        next_label -= 1
    return PoolWritePlan(face_ids, labels, frozenset(int(value) for value in reused_cluster_ids), snapshot)


def _chunks(face_ids: Sequence[int], size: int):
    for start in range(0, len(face_ids), size):
        yield tuple(face_ids[start : start + size])


def plan_write_steps(plan: PoolWritePlan, max_faces: int | None = None) -> list[WriteStep]:
    """Order the plan into chunks whose committed states stay valid groupings.

    New groups come first: they only shrink old groups. Then each kept ID in
    turn: its leavers bound for a kept ID written later go to a holding group,
    then the planned members move in.
    """
    size = max(1, int(max_faces or WRITE_CHUNK_FACES))
    groups: dict[int, list[int]] = {}
    for face_id, label in zip(plan.face_ids, plan.labels):
        groups.setdefault(int(label), []).append(int(face_id))
    kept = [label for label in groups if label in plan.reused_cluster_ids]
    order = {label: index for index, label in enumerate(kept)}
    target = dict(zip(plan.face_ids, plan.labels))
    members_of: dict[int, list[int]] = {}
    for face_id, cluster_id in plan.snapshot.source_cluster.items():
        if cluster_id in order and face_id in target:
            members_of.setdefault(cluster_id, []).append(face_id)

    steps = [
        WriteStep("move", label, chunk)
        for label, members in groups.items()
        if label not in order
        for chunk in _chunks(members, size)
    ]
    for label in kept:
        leavers = sorted(
            face_id
            for face_id in members_of.get(label, ())
            if target[face_id] != label and target[face_id] in order and order[target[face_id]] > order[label]
        )
        steps.extend(WriteStep("evict", label, chunk) for chunk in _chunks(leavers, size))
        steps.extend(WriteStep("move", label, chunk) for chunk in _chunks(groups[label], size))
    return steps


def _table_exists(cur, name: str) -> bool:
    return (
        cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (name,),
        ).fetchone()
        is not None
    )


def _owned_faces(cur, face_ids, state: _WriteState) -> dict[int, int | None]:
    """Return the faces still exactly where the plan (or this run) left them."""
    selection = json.dumps(
        [
            [face_id, *state.expected.get(face_id, (None, None)), state.revisions.get(face_id, 0)]
            for face_id in face_ids
            if face_id in state.expected
        ]
    )
    watch_join = "LEFT JOIN face_action_watch w ON w.face_id = f.id" if state.watch_table else ""
    watch_revision = "COALESCE(w.revision, 0)" if state.watch_table else "0"
    return {
        int(row[0]): row[1]
        for row in cur.execute(
            f"""
        SELECT f.id, f.cluster_id FROM json_each(?) j
        CROSS JOIN face f ON f.id = json_extract(j.value, '$[0]')  -- look faces up by id, never scan them
        LEFT JOIN cluster c ON c.id = f.cluster_id
        {watch_join}
        WHERE f.review_status = ?
          AND f.cluster_id IS json_extract(j.value, '$[1]')
          AND (f.cluster_id IS NULL OR (
              c.id IS NOT NULL AND c.person_id IS NULL AND c.label IS json_extract(j.value, '$[2]')))
          AND {watch_revision} = json_extract(j.value, '$[3]')
    """,
            (selection, _ACTIVE),
        ).fetchall()
    }


def _usable_target(cur, cluster_id: int, label: str | None) -> bool:
    row = cur.execute("SELECT label, person_id FROM cluster WHERE id = ?", (cluster_id,)).fetchone()
    return row is not None and row[1] is None and row[0] == label


def _resolve_target(cur, step: WriteStep, plan: PoolWritePlan, state: _WriteState) -> tuple[int, str | None]:
    """Use the kept ID, the group this run created, or a new group if a person changed it."""
    key = (step.kind, step.group)
    known = state.targets.get(key)
    if known is None and step.kind == "move" and step.group in plan.reused_cluster_ids:
        known = (step.group, plan.snapshot.cluster_labels.get(step.group))
    if known is not None and _usable_target(cur, *known):
        return known
    cur.execute("INSERT INTO cluster(label, person_id) VALUES (NULL, NULL)")
    created = (int(cur.lastrowid), None)
    state.targets[key] = created
    return created


def _apply_step(cur, step: WriteStep, plan: PoolWritePlan, state: _WriteState):
    """Apply one step; returns ``(owned faces with their previous group, moved count, target)``."""
    owned = _owned_faces(cur, step.face_ids, state)
    if not owned:
        return owned, 0, None
    target, label = _resolve_target(cur, step, plan, state)
    movers = sorted(face_id for face_id, cluster_id in owned.items() if cluster_id != target)
    if movers:
        cur.execute(
            "UPDATE face SET cluster_id = ? WHERE id IN (SELECT value FROM json_each(?))",
            (target, json.dumps(movers)),
        )
        # Later steps of the same transaction compare against this state.
        state.expected.update((face_id, (target, label)) for face_id in movers)
    if step.kind == "move":
        # The pool rebuild compared these faces with the whole pool: nothing is left to place.
        clear_inbox_placement(cur, sorted(owned))
    sources = {owned[face_id] for face_id in movers if owned[face_id] is not None}
    state.touched |= sources
    state.touched.add(target)
    # Empty old groups disappear with the chunk that emptied them; kept IDs and
    # groups this run still writes into stay until the final cleanup.
    sources -= {cluster_id for cluster_id, _ in state.targets.values()}
    sources -= plan.reused_cluster_ids
    if sources:
        cur.execute(
            """
            DELETE FROM cluster WHERE id IN (SELECT value FROM json_each(?))
              AND NOT EXISTS (SELECT 1 FROM face WHERE face.cluster_id = cluster.id)
        """,
            (json.dumps(sorted(sources)),),
        )
    return owned, len(movers), target


def _has_separations(cur) -> bool:
    return _table_exists(cur, "face_pair_separation")


def apply_write_transaction(cur, steps: Sequence[WriteStep], plan: PoolWritePlan, state: _WriteState):
    """Apply consecutive steps inside the caller's write transaction.

    Returns ``(written, moved, skipped)``. Steps keep their order, so the
    committed state is as valid as after each single step. A failed
    transaction ends the run (its state is not reused).
    """
    owned_all: dict[int, int | None] = {}
    targets: set[int] = set()
    written = moved = skipped = 0
    for step in steps:
        owned, step_moved, target = _apply_step(cur, step, plan, state)
        for face_id, cluster_id in owned.items():
            owned_all.setdefault(face_id, cluster_id)
        moved += step_moved
        if target is not None:
            targets.add(target)
        if step.kind == "move":  # evicted faces are counted at their final move
            written += len(owned)
            skipped += len(step.face_ids) - len(owned)
    if targets and _has_separations(cur):
        # Like the one-shot write, every face this run still owns may be isolated,
        # also those written by earlier chunks; faces placed by others never move.
        for face_id, cluster_id in _isolate_separated_faces(cur, targets, state).items():
            # A face isolated by a separation sits alone in a new, unlabelled group.
            state.expected[face_id] = (cluster_id, None)
            state.touched.add(cluster_id)
    return written, moved, skipped


def _isolate_separated_faces(cur, cluster_ids, state: _WriteState) -> dict[int, int]:
    """``enforce_unnamed_pair_separations`` for the run's own faces, without scanning all faces.

    Same rule: per conflicting pair the second face moves out if this run owns
    it, else the first; a face is isolated at most once.
    """
    conflicts = cur.execute(
        """
        SELECT a.id, b.id FROM face_pair_separation s
        CROSS JOIN face a ON a.id = s.first_face_id
        CROSS JOIN face b ON b.id = s.second_face_id AND b.cluster_id = a.cluster_id
        JOIN cluster c ON c.id = a.cluster_id
        WHERE c.person_id IS NULL AND a.review_status = ? AND b.review_status = ?
          AND c.id IN (SELECT value FROM json_each(?))
        ORDER BY a.id, b.id
    """,
        (_ACTIVE, _ACTIVE, json.dumps(sorted(cluster_ids))),
    ).fetchall()
    if not conflicts:
        return {}
    candidates = {int(face_id) for pair in conflicts for face_id in pair}
    owned = _owned_faces(cur, sorted(candidates), state)
    isolated: dict[int, int] = {}
    for first, second in conflicts:
        if first in isolated or second in isolated:
            continue
        face_id = second if second in owned else first if first in owned else None
        if face_id is not None:
            cur.execute("INSERT INTO cluster(label, person_id) VALUES (NULL, NULL)")
            isolated[face_id] = int(cur.lastrowid)
            cur.execute("UPDATE face SET cluster_id = ? WHERE id = ?", (isolated[face_id], face_id))
    return isolated


def _transactions(steps: Sequence[WriteStep], budget: int):
    """Bundle consecutive steps so one transaction moves about ``budget`` faces."""
    batch, size = [], 0
    for step in steps:
        if batch and size + len(step.face_ids) > budget:
            yield batch
            batch, size = [], 0
        batch.append(step)
        size += len(step.face_ids)
    if batch:
        yield batch


def _cancelled(cancel_token) -> bool:
    if cancel_token is None:
        return False
    wait_if_paused = getattr(cancel_token, "wait_if_paused", None)
    if callable(wait_if_paused) and wait_if_paused():
        return True
    return cancel_token.is_set()


def _set_writing(activity, active: bool) -> None:
    if activity is not None:
        activity.writing(active)


def _checkpoint(activity, **options) -> None:
    if activity is not None:
        activity.checkpoint(**options)


def write_pool_plan(
    conn,
    plan: PoolWritePlan,
    *,
    may_write: Callable[[], bool] | None = None,
    cancel_token=None,
    progress_callback: Callable[[int], None] | None = None,
    commit_callback: Callable[[int], None] | None = None,
    observe: Callable[[str, float], None] = lambda _phase, _seconds: None,
    check_identity: Callable[[], None] = lambda: None,
    activity=None,
    history_watch_enabled: bool = True,
    finish: Callable[[object], None] | None = None,
    max_faces: int | None = None,
    clock: Callable[[], float] = monotonic,
    wait: Callable[[float], object] | None = None,
) -> PoolWriteResult:
    """Write ``plan`` in short chunks; stop between chunks on cancel, pause or a long stall.

    ``may_write`` holds each chunk back while review writes are still settling
    (the regroup then does not count as busy, see ``activity``). ``finish(cur)``
    runs in the final cleanup transaction, only after every step ran.
    """
    cur = conn.cursor()
    wait = wait or getattr(cancel_token, "wait", None) or sleep
    result = PoolWriteResult()
    state = _WriteState(
        expected={
            face_id: (cluster_id, plan.snapshot.cluster_labels.get(cluster_id) if cluster_id is not None else None)
            for face_id, cluster_id in (
                (int(face_id), plan.snapshot.source_cluster.get(int(face_id))) for face_id in plan.face_ids
            )
        },
        revisions=plan.snapshot.watch_revisions,
        watch_table=_table_exists(cur, "face_action_watch"),
    )
    steps = plan_write_steps(plan, max_faces)
    last_event = clock()
    pending_event = False

    def notify(final: bool = False) -> None:
        nonlocal last_event, pending_event
        if commit_callback is None or not pending_event:
            return
        if final or clock() - last_event >= PROGRESS_EVENT_SECONDS:
            last_event, pending_event = clock(), False
            try:
                commit_callback(result.written)
            except Exception:  # pragma: no cover - UI notification is optional
                logger.exception("Pool regroup commit notification failed")

    def await_turn() -> bool:
        stalled_since = None
        while True:
            if getattr(cancel_token, "paused", False):
                _set_writing(activity, False)
            if _cancelled(cancel_token):
                return False
            if may_write is None or may_write():
                _set_writing(activity, True)
                return True
            _set_writing(activity, False)
            # The pending chunk events must not wait for the user to stop working.
            notify(final=True)
            stalled_since = clock() if stalled_since is None else stalled_since
            if clock() - stalled_since >= MAX_WRITE_STALL_SECONDS:
                result.stalled = True
                logger.info("Pool regroup stopped after waiting %.0f s for a quiet writer", clock() - stalled_since)
                return False
            _checkpoint(activity)
            wait(WAIT_POLL_SECONDS)

    def cancel_admitted_write() -> bool:
        # A pause can only wait outside the transaction, where it holds no SQLite lock.
        if cancel_token is None or not cancel_token.is_set():
            return False
        cur.execute("ROLLBACK")
        return True

    try:
        for batch in _transactions(steps, max(1, int(max_faces or WRITE_CHUNK_FACES))):
            if not await_turn():
                return result
            waiting_since = clock()
            cur.execute("BEGIN IMMEDIATE")
            try:
                writing_since = clock()
                observe("writer_wait", writing_since - waiting_since)
                if cancel_admitted_write():
                    return result
                check_identity()
                with (
                    pause_face_action_watch(cur, enabled=history_watch_enabled),
                    preserve_metadata_during_regrouping(cur),
                ):
                    written, moved, skipped = apply_write_transaction(cur, batch, plan, state)
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
            seconds = clock() - writing_since
            observe("write_transaction", seconds)
            result.max_write_seconds = max(result.max_write_seconds, seconds)
            result.steps += len(batch)
            result.transactions += 1
            result.moved += moved
            result.written += written
            result.skipped += skipped
            if written:
                pending_event = True
                if progress_callback is not None:
                    progress_callback(result.written)
            notify()
            _checkpoint(activity)
        if _cancelled(cancel_token):
            return result
        cur.execute("BEGIN IMMEDIATE")
        try:
            if cancel_admitted_write():
                return result
            check_identity()
            if state.touched or state.targets:
                cur.execute(
                    """
                    DELETE FROM cluster WHERE id IN (SELECT value FROM json_each(?))
                      AND NOT EXISTS (SELECT 1 FROM face WHERE face.cluster_id = cluster.id)
                """,
                    (json.dumps(sorted(state.touched | {cluster_id for cluster_id, _ in state.targets.values()})),),
                )
            if finish is not None:
                finish(cur)
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            raise
        result.completed = True
        return result
    finally:
        _set_writing(activity, False)
        notify(final=True)


def pool_still_has_ungrouped_faces(cur, comparable_condition: str) -> bool:
    """Whether active pool faces wait without any group (they need the next rebuild)."""
    return (
        cur.execute(
            f"""
        SELECT 1 FROM face f WHERE f.review_status = ? AND f.cluster_id IS NULL AND {comparable_condition} LIMIT 1
    """,
            (_ACTIVE,),
        ).fetchone()
        is not None
    )


__all__ = [
    "MAX_WRITE_STALL_SECONDS",
    "PLANNING_CHECKPOINT_SECONDS",
    "PROGRESS_EVENT_SECONDS",
    "PoolSnapshot",
    "PoolWritePlan",
    "PoolWriteResult",
    "WRITE_CHUNK_FACES",
    "WriteStep",
    "apply_write_transaction",
    "build_pool_write_plan",
    "plan_write_steps",
    "pool_still_has_ungrouped_faces",
    "read_pool_snapshot",
    "write_pool_plan",
]
