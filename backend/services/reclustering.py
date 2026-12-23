"""Full and scoped re-clustering of faces."""

import logging
import os
from contextlib import closing, contextmanager, nullcontext
from time import monotonic, sleep

from ..db.schema import FACE_REVIEW_STATUS_ACTIVE, get_conn
from .assignment_review_metadata import preserve_metadata_during_regrouping
from .cluster_identity import load_previous_clusters, reuse_cluster_ids
from .cluster_merge import group_merge_threshold, load_merge_constraints
from .comparable_embeddings import comparable_embedding_condition
from .face_action_history import face_action_watch_available, pause_face_action_watch
from .inbox_placement import (
    apply_inbox_placement,
    clear_inbox_placement,
    placement_available,
    plan_inbox_placement,
    read_placement_inputs,
)
from .pool_regroup_writer import (
    PLANNING_CHECKPOINT_SECONDS,
    build_pool_write_plan,
    pool_still_has_ungrouped_faces,
    read_pool_snapshot,
    write_pool_plan,
)
from .storage import (
    UNASSIGNED_DIRTY_SENTINEL,
    _RECLUSTER_FACE_IDS_TABLE,
    _apply_inbox_partition,
    _clustering_recipe_state,
    _count_recluster_group_faces,
    _delete_empty_clusters,
    _ensure_recluster_dirty_table,
    _load_dirty_recluster_scope,
    _load_recluster_candidates,
    _load_recluster_target_rows,
    _plan_fresh_inbox_clusters,
    _plan_incremental_inbox_clusters,
    _plan_review_suggestions,
    _read_review_suggestion_inputs,
    _recluster_active_faces_into_inbox,
    _recluster_capture_projection,
    _replace_recluster_temp_ids,
    _write_clustering_recipe_state,
    _write_review_suggestions,
    get_clustering_profile,
    invalidate_image_query_cache,
    mark_persons_dirty_for_recluster,
    refresh_review_suggestions,
)

logger = logging.getLogger("face_manager.reclustering")


def _clear_dirty_recluster_person(cur, person_id: int | None) -> None:
    """Drop one dirty marker after its group was rebuilt successfully."""
    _ensure_recluster_dirty_table(cur)
    cur.execute(
        "DELETE FROM recluster_dirty_person WHERE person_id = ?",
        (UNASSIGNED_DIRTY_SENTINEL if person_id is None else int(person_id),),
    )


def count_reclusterable_faces() -> int:
    """Count all active faces rebuilt by a full clustering pass."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS count FROM face WHERE review_status = ?",
            (FACE_REVIEW_STATUS_ACTIVE,),
        ).fetchone()
    finally:
        conn.close()
    return int(row["count"]) if row else 0


def count_scoped_reclusterable_faces() -> int:
    """Count only the faces the next scoped rebuild would actually touch.

    Used as the queue's work estimate so the progress bar reflects the real
    amount of work instead of the whole library.
    """
    with closing(get_conn()) as conn:
        return sum(_count_recluster_group_faces(conn.cursor(), scoped=True).values())


def repair_active_inbox_faces(
    progress_callback=None,
    cancel_token=None,
    work_slot=None,
    observe=lambda _phase, _seconds: None,
    stage_callback=None,
) -> int:
    """Place faces queued by review writes, then recluster legacy faces without a group."""
    options = dict(
        progress_callback=progress_callback,
        cancel_token=cancel_token,
        work_slot=work_slot,
        observe=observe,
        stage_callback=stage_callback,
    )
    placed = place_pending_inbox_faces(**options)
    if _recluster_cancelled(cancel_token):
        return placed
    return placed + _repair_legacy_inbox_faces(**options)


def place_pending_inbox_faces(
    progress_callback=None,
    cancel_token=None,
    work_slot=None,
    observe=lambda _phase, _seconds: None,
    stage_callback=None,
) -> int:
    """Move temporary groups of queued faces into matching unnamed groups (#300).

    Planning reads one snapshot and runs outside the writer. The write then
    checks every temporary group on its own, so a concurrent review change
    only leaves the affected faces queued instead of discarding the plan.
    """
    with closing(get_conn()) as conn:
        conn.isolation_level = None
        cur = conn.cursor()
        if not placement_available(cur):
            return 0
        filename = cur.execute("PRAGMA database_list").fetchone()["file"]
        identity = _recluster_database_identity(filename)
        history_watch_enabled = face_action_watch_available(cur)
        resolved_faces = 0
        for _ in range(3):
            if _recluster_cancelled(cancel_token):
                break
            if stage_callback is not None:
                stage_callback("processing")
            with _recluster_snapshot(cur):
                inputs = read_placement_inputs(cur)
            if inputs is None or not (inputs.units or inputs.settled):
                break
            started = monotonic()
            try:
                plan = _plan_with_recluster_slot(
                    plan_inbox_placement,
                    inputs,
                    lambda: _check_recluster_computation(cancel_token),
                    work_slot=work_slot,
                    cancel_token=cancel_token,
                )
            except _ReclusterInterrupted:
                break
            finally:
                del inputs
            observe("plan", monotonic() - started)
            if _recluster_cancelled(cancel_token):
                break
            if stage_callback is not None:
                stage_callback("saving")
            waiting_since = monotonic()
            cur.execute("BEGIN IMMEDIATE")
            writing_since = monotonic()
            observe("writer_wait", writing_since - waiting_since)
            try:
                if _recluster_database_identity(filename) != identity:
                    raise RuntimeError("Die Bibliothek wurde während der Gruppierung gewechselt.")
                with pause_face_action_watch(cur, enabled=history_watch_enabled):
                    resolved, conflicts = apply_inbox_placement(cur, plan)
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
            observe("write_transaction", monotonic() - writing_since)
            resolved_faces += resolved
            if resolved:
                invalidate_image_query_cache()
            if progress_callback is not None:
                progress_callback(resolved_faces, resolved_faces + conflicts)
            if not conflicts:
                break
            logger.info("Left %s queued faces for the next placement after concurrent changes", conflicts)
        return resolved_faces


def _repair_legacy_inbox_faces(
    progress_callback=None,
    cancel_token=None,
    work_slot=None,
    observe=lambda _phase, _seconds: None,
    stage_callback=None,
) -> int:
    """Recluster active legacy faces still lacking assignments using a validated plan."""
    with closing(get_conn()) as conn:
        conn.isolation_level = None
        cur = conn.cursor()
        filename = cur.execute("PRAGMA database_list").fetchone()["file"]
        identity = _recluster_database_identity(filename)
        capture_projection, image_join = _recluster_capture_projection(cur)
        for _ in range(3):
            if _recluster_cancelled(cancel_token):
                return 0
            if stage_callback is not None:
                stage_callback("processing")
            with _recluster_snapshot(cur) as version:
                face_ids = [
                    row[0]
                    for row in cur.execute(
                        """
                    SELECT id FROM face WHERE review_status = ? AND cluster_id IS NULL ORDER BY id
                """,
                        (FACE_REVIEW_STATUS_ACTIVE,),
                    )
                ]
                if not face_ids:
                    return 0
                _replace_recluster_temp_ids(cur, _RECLUSTER_FACE_IDS_TABLE, face_ids)
                targets = _load_recluster_target_rows(cur, capture_projection, image_join)
                candidates = _load_recluster_candidates(cur, (), capture_projection, image_join)
                profile = get_clustering_profile(cur)

            def report_progress(processed, total):
                _check_recluster_computation(cancel_token)
                if progress_callback is not None and len(face_ids) > 1:
                    progress_callback(min(processed, len(face_ids) - 1), len(face_ids))
                if stage_callback is not None and processed >= total:
                    stage_callback("refining")

            try:
                partition, existing_cluster_ids = _plan_with_recluster_slot(
                    _plan_incremental_inbox_clusters,
                    targets,
                    candidates,
                    profile,
                    report_progress,
                    work_slot=work_slot,
                    cancel_token=cancel_token,
                )
            except _ReclusterInterrupted:
                return 0
            finally:
                del targets, candidates
            if _recluster_cancelled(cancel_token):
                return 0

            if stage_callback is not None:
                stage_callback("saving")
            waiting_since = monotonic()
            cur.execute("BEGIN IMMEDIATE")
            observe("writer_wait", monotonic() - waiting_since)
            try:
                if cancel_token is not None and cancel_token.is_set():
                    cur.execute("ROLLBACK")
                    return 0
                if _recluster_database_identity(filename) != identity:
                    raise RuntimeError("Die Bibliothek wurde während der Gruppierung gewechselt.")
                if cur.execute("PRAGMA main.data_version").fetchone()[0] != version:
                    cur.execute("ROLLBACK")
                    continue
                _apply_inbox_partition(
                    cur,
                    face_ids,
                    partition,
                    enforce_separations=True,
                    existing_cluster_ids=existing_cluster_ids,
                )
                _delete_empty_clusters(cur)
                committing_since = monotonic()
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
            observe("commit", monotonic() - committing_since)
            observe("write_transaction", monotonic() - waiting_since)
            invalidate_image_query_cache()
            if progress_callback is not None:
                progress_callback(len(face_ids), len(face_ids))
            return len(face_ids)

    raise RuntimeError("Die Gesichtsgruppen werden gerade geändert. Starte die Gruppierung erneut.")


def recluster_unassigned_faces(progress_callback=None) -> int:
    """Completely rebuild every active, person-unassigned face cluster.

    This is deliberately not an incremental repair: all matching faces are
    detached first, every now-empty legacy cluster is deleted, and clustering
    restarts from an empty inbox index. Person-owned and hidden-review faces
    remain protected and are never included in the rebuild.
    """
    conn = get_conn()
    cur = conn.cursor()
    rows = cur.execute(
        f"""
        SELECT f.id
        FROM face f
        LEFT JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = ?
          AND (
            f.cluster_id IS NULL
            OR c.person_id IS NULL
          )
          AND {comparable_embedding_condition()}
        ORDER BY f.id ASC
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    face_ids = [int(row["id"]) for row in rows]
    if not face_ids:
        conn.close()
        return 0

    _replace_recluster_temp_ids(cur, _RECLUSTER_FACE_IDS_TABLE, face_ids)
    cur.execute(
        f"""
        UPDATE face
        SET cluster_id = NULL, review_status = ?
        WHERE id IN (SELECT id FROM {_RECLUSTER_FACE_IDS_TABLE})
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    )
    _delete_empty_clusters(cur)
    reclustered_count = _recluster_active_faces_into_inbox(cur, face_ids, progress_callback=progress_callback)
    _delete_empty_clusters(cur)
    refresh_review_suggestions(cur)
    conn.commit()
    conn.close()
    invalidate_image_query_cache()
    return reclustered_count


def _load_recluster_group_face_ids(cur, person_id: int | None) -> list[int]:
    """Read the current members of one rebuild group inside the transaction."""
    if person_id is None:
        rows = cur.execute(
            f"""
            SELECT f.id
            FROM face f
            LEFT JOIN cluster c ON c.id = f.cluster_id
            WHERE f.review_status = ?
              AND (f.cluster_id IS NULL OR c.person_id IS NULL)
              AND {comparable_embedding_condition()}
            ORDER BY f.id ASC
            """,
            (FACE_REVIEW_STATUS_ACTIVE,),
        ).fetchall()
    else:
        rows = cur.execute(
            f"""
            SELECT f.id
            FROM face f
            JOIN cluster c ON c.id = f.cluster_id
            WHERE f.review_status = ?
              AND c.person_id = ?
              AND {comparable_embedding_condition()}
            ORDER BY f.id ASC
            """,
            (FACE_REVIEW_STATUS_ACTIVE, int(person_id)),
        ).fetchall()
    return [int(row["id"]) for row in rows]


def _resolve_recluster_groups(cur, scoped: bool) -> list[int | None]:
    """Decide which groups to rebuild, persons first and the pool last."""
    if scoped:
        person_ids, include_unassigned = _load_dirty_recluster_scope(cur)
        existing = {int(row["id"]) for row in cur.execute("SELECT id FROM person").fetchall()}
        groups: list[int | None] = sorted(person_ids & existing)
        if include_unassigned:
            groups.append(None)
        return groups

    rows = cur.execute(
        """
        SELECT DISTINCT c.person_id AS person_id
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = ? AND c.person_id IS NOT NULL
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    return sorted(int(row["person_id"]) for row in rows) + [None]


class _ReclusterInterrupted(Exception):
    """Stop computing an uncommitted group at a cooperative checkpoint."""


class _ReclusterPaused(Exception):
    """Release the compute slot while pausing an uncommitted plan."""


def _recluster_cancelled(cancel_token) -> bool:
    if cancel_token is None:
        return False
    wait_if_paused = getattr(cancel_token, "wait_if_paused", None)
    if callable(wait_if_paused) and wait_if_paused():
        return True
    return cancel_token.is_set()


def _check_recluster_computation(cancel_token):
    if cancel_token is not None and cancel_token.is_set():
        raise _ReclusterInterrupted()
    if getattr(cancel_token, "paused", False):
        raise _ReclusterPaused()


def _plan_with_recluster_slot(compute, *args, work_slot, cancel_token):
    while not _recluster_cancelled(cancel_token):
        with work_slot() if work_slot is not None else nullcontext(True) as granted:
            if granted:
                try:
                    return compute(*args)
                except _ReclusterPaused:
                    continue
        wait = getattr(cancel_token, "wait", sleep)
        wait(0.1)
    raise _ReclusterInterrupted()


@contextmanager
def _recluster_snapshot(cur):
    cur.execute("BEGIN")
    try:
        # Capture before reading the group. A concurrent commit before the
        # first row is read can cause a harmless retry, never a stale commit.
        yield cur.execute("PRAGMA main.data_version").fetchone()[0]
        cur.execute("COMMIT")
    except Exception:
        cur.execute("ROLLBACK")
        raise


def _recluster_database_identity(filename: str) -> tuple[int, int] | None:
    if filename:
        info = os.stat(filename)
        return info.st_dev, info.st_ino
    return None


def _read_recluster_group(cur, person_id, capture_projection, image_join):
    """Read only one group's clustering inputs; do no main-database writes.

    For the unnamed pool also read what its chunked write compares against.
    """
    with _recluster_snapshot(cur) as version:
        face_ids = _load_recluster_group_face_ids(cur, person_id)
        if not face_ids:
            return version, face_ids, [], None, ({}, {}), None, None
        _replace_recluster_temp_ids(cur, _RECLUSTER_FACE_IDS_TABLE, face_ids)
        rows = _load_recluster_target_rows(cur, capture_projection, image_join, unclaimed_only=False)
        previous = load_previous_clusters(cur, _RECLUSTER_FACE_IDS_TABLE)
        constraints = load_merge_constraints(cur, _RECLUSTER_FACE_IDS_TABLE, unnamed=person_id is None)
        pool_snapshot = read_pool_snapshot(cur, _RECLUSTER_FACE_IDS_TABLE, previous[0]) if person_id is None else None
        return version, face_ids, rows, get_clustering_profile(cur), previous, constraints, pool_snapshot


def _write_recluster_group(cur, person_id, face_ids, partition, *, history_watch_enabled, existing_cluster_ids=()):
    """Apply a validated partition and keep the group's evidence intact.

    ``existing_cluster_ids`` lists old clusters the partition keeps, so an
    unchanged group retains its ID (see ``cluster_identity``).
    """
    if face_ids:
        with pause_face_action_watch(cur, enabled=history_watch_enabled), preserve_metadata_during_regrouping(cur):
            # Every face was checked together with the rest of the snapshot.
            # Write the final membership in one pass so it never needs detaching.
            _apply_inbox_partition(
                cur,
                face_ids,
                partition,
                enforce_separations=person_id is None,
                existing_cluster_ids=existing_cluster_ids,
                person_id=person_id,
                only_unclaimed=False,
            )
            if person_id is None:
                # The rebuild compared these faces with the whole pool; nothing is left to place.
                clear_inbox_placement(cur, face_ids)
    _clear_dirty_recluster_person(cur, person_id)


def recluster_all_active_faces(
    progress_callback=None,
    cancel_token=None,
    scoped: bool = False,
    commit_callback=None,
    work_slot=None,
    observe=lambda _phase, _seconds: None,
    stage_callback=None,
    finalize_pending: bool = False,
    may_write=None,
    regroup_activity=None,
) -> int:
    """Rebuild each person's subclusters and the unassigned pool independently.

    Read the members, capture evidence and profile in a consistent snapshot,
    release it when computing their partition, then revalidate before taking
    ownership of any face. A cancelled or stale group retains its old clusters
    and dirty marker. Committed groups remain safe cancellation boundaries.
    An optional work_slot grants CPU capacity while planning groups and suggestions.
    A resumed recipe may have committed every group but still need finalization.

    The unnamed pool keeps one global plan but is written in short
    compare-and-set chunks (``pool_regroup_writer``): concurrent review writes
    win for the faces they touch and never force the pool to be planned again.
    ``may_write`` holds chunks back while review writes settle;
    ``regroup_activity`` (from the clustering queue) learns when the pool write
    really occupies the writer and may run pending light work at safe points.
    A scoped run that keeps conflicting on a person group keeps its marker and
    returns; only a manual full run reports the conflict.
    """

    def plan(compute, *args):
        return _plan_with_recluster_slot(compute, *args, work_slot=work_slot, cancel_token=cancel_token)

    def stage(name):
        if stage_callback is not None:
            stage_callback(name)

    conn = get_conn()
    conn.isolation_level = None
    cur = conn.cursor()
    completed_faces = 0
    finalize = False
    try:
        filename = cur.execute("PRAGMA database_list").fetchone()["file"]
        identity = _recluster_database_identity(filename)
        history_watch_enabled = face_action_watch_available(cur)
        capture_projection, image_join = _recluster_capture_projection(cur)
        with _recluster_snapshot(cur):
            groups = _resolve_recluster_groups(cur, scoped)
            group_counts = _count_recluster_group_faces(cur, scoped)
        total_faces = sum(group_counts.values())
        reported_faces = 0
        interrupted = False
        conflicted = False
        if progress_callback is not None:
            progress_callback(0, total_faces)

        def check_database_identity():
            if _recluster_database_identity(filename) != identity:
                raise RuntimeError("Die Bibliothek wurde während der Gruppierung gewechselt.")

        previous_group_plan = None

        def plan_group(person_id):
            nonlocal total_faces, reported_faces, previous_group_plan
            stage("processing")
            check_database_identity()
            version, face_ids, rows, profile, previous, constraints, pool_snapshot = _read_recluster_group(
                cur,
                person_id,
                capture_projection,
                image_join,
            )
            previous_total = total_faces
            total_faces += len(face_ids) - group_counts.get(person_id, 0)
            group_counts[person_id] = len(face_ids)
            if progress_callback is not None and (total_faces != previous_total or reported_faces != completed_faces):
                reported_faces = completed_faces
                progress_callback(reported_faces, total_faces)

            next_checkpoint = monotonic()

            def check_computation() -> None:
                nonlocal next_checkpoint
                _check_recluster_computation(cancel_token)
                if person_id is None and regroup_activity is not None and monotonic() >= next_checkpoint:
                    # Placing an import must not wait minutes for the pool plan.
                    regroup_activity.checkpoint(holding_work_slot=True)
                    next_checkpoint = monotonic() + PLANNING_CHECKPOINT_SECONDS
                    _check_recluster_computation(cancel_token)

            def group_progress(processed: int, _group_total: int) -> None:
                nonlocal reported_faces
                check_computation()
                progress = completed_faces + min(processed, len(face_ids) - 1)
                if progress_callback is not None and progress > reported_faces:
                    reported_faces = progress
                    progress_callback(progress, total_faces)

            check_computation()
            if previous_group_plan is not None and (face_ids, rows, profile, constraints) == previous_group_plan[:4]:
                # A database-wide version change can be unrelated to this
                # group. The newly read version still gates publication.
                partition = previous_group_plan[4]
            else:
                previous_group_plan = None
                started = monotonic()
                partition = (
                    _plan_fresh_inbox_clusters(
                        rows,
                        profile,
                        group_progress,
                        stage,
                        check_computation,
                        merge_threshold=group_merge_threshold(profile, person_id),
                        merge_constraints=constraints,
                    )
                    if rows
                    else None
                )
                observe("plan", monotonic() - started)
            previous_group_plan = face_ids, rows, profile, constraints, partition
            # Map identities from this snapshot, not the cached plan's: the
            # old clusters may have changed even when the inputs did not.
            started = monotonic()
            partition, reused_cluster_ids = reuse_cluster_ids(partition, *previous)
            observe("identity", monotonic() - started)
            if person_id is None:
                return (
                    version,
                    face_ids,
                    build_pool_write_plan(
                        partition,
                        reused_cluster_ids,
                        pool_snapshot,
                    )
                    if face_ids
                    else None,
                    reused_cluster_ids,
                )
            return version, face_ids, partition, reused_cluster_ids

        def write_pool(face_ids, pool_plan) -> bool:
            """Write the pool plan in chunks; return whether every chunk ran."""
            nonlocal completed_faces, reported_faces
            if face_ids:
                stage("saving")
            started_faces = completed_faces

            def chunk_progress(written: int) -> None:
                nonlocal completed_faces, reported_faces
                completed_faces = started_faces + written
                if progress_callback is not None and completed_faces > reported_faces:
                    reported_faces = completed_faces
                    progress_callback(reported_faces, total_faces)

            def finish(write_cur) -> None:
                # Faces left without any group (released meanwhile) still need a rebuild.
                if not pool_still_has_ungrouped_faces(write_cur, comparable_embedding_condition("f")):
                    _clear_dirty_recluster_person(write_cur, None)

            result = write_pool_plan(
                conn,
                pool_plan if pool_plan is not None else build_pool_write_plan(None, (), None),
                may_write=may_write,
                cancel_token=cancel_token,
                progress_callback=chunk_progress,
                commit_callback=(lambda _written: commit_callback(completed_faces, total_faces))
                if commit_callback is not None
                else None,
                observe=observe,
                check_identity=check_database_identity,
                activity=regroup_activity,
                history_watch_enabled=history_watch_enabled,
                finish=finish,
            )
            chunk_progress(result.written)
            if result.skipped:
                logger.info("Pool regroup left %s faces where concurrent changes put them", result.skipped)
            return result.completed

        for person_id in groups:
            previous_group_plan = None
            if person_id is None:
                # The pool is planned once and never re-planned for a concurrent write.
                if _recluster_cancelled(cancel_token):
                    interrupted = True
                    break
                try:
                    _version, face_ids, pool_plan, _reused = plan(plan_group, None)
                except _ReclusterInterrupted:
                    interrupted = True
                    break
                if _recluster_cancelled(cancel_token) or not write_pool(face_ids, pool_plan):
                    interrupted = True
                break
            # Retry a transient conflict with a fresh snapshot. A sustained
            # conflict must not be reported as a successful full rebuild.
            for attempt in range(3):
                if _recluster_cancelled(cancel_token):
                    interrupted = True
                    break
                try:
                    # Read only after admission. The group may have changed
                    # while the worker was waiting for several review writes.
                    version, face_ids, partition, reused_cluster_ids = plan(plan_group, person_id)
                except _ReclusterInterrupted:
                    interrupted = True
                    break
                if _recluster_cancelled(cancel_token):
                    interrupted = True
                    break

                if face_ids:
                    stage("saving")
                waiting_since = monotonic()
                cur.execute("BEGIN IMMEDIATE")
                writing_since = monotonic()
                observe("writer_wait", writing_since - waiting_since)
                try:
                    check_database_identity()
                    if cancel_token is not None and cancel_token.is_set():
                        cur.execute("ROLLBACK")
                        interrupted = True
                        break
                    latest_version = cur.execute("PRAGMA main.data_version").fetchone()[0]
                    if latest_version != version:
                        if attempt < 2:
                            cur.execute("ROLLBACK")
                            continue
                        # Full passes may not have had a dirty marker yet.
                        mark_persons_dirty_for_recluster(
                            cur,
                            [person_id],
                            include_unassigned=person_id is None,
                        )
                        cur.execute("COMMIT")
                        conflicted = True
                        logger.info("Kept person %s marked for the next rebuild after concurrent changes", person_id)
                        break
                    _write_recluster_group(
                        cur,
                        person_id,
                        face_ids,
                        partition,
                        history_watch_enabled=history_watch_enabled,
                        existing_cluster_ids=reused_cluster_ids,
                    )
                    committing_since = monotonic()
                    cur.execute("COMMIT")
                    observe("commit", monotonic() - committing_since)
                    observe("write_transaction", monotonic() - writing_since)
                except Exception:
                    cur.execute("ROLLBACK")
                    raise

                completed_faces += len(face_ids)
                if face_ids and progress_callback is not None:
                    reported_faces = completed_faces
                    progress_callback(reported_faces, total_faces)
                if face_ids and commit_callback is not None:
                    try:
                        commit_callback(completed_faces, total_faces)
                    except Exception:  # pragma: no cover - UI notification is optional
                        logger.exception("Recluster commit notification failed")
                break

            if interrupted or conflicted:
                break

        # A retry after the last group may have no faces left but still need
        # to clean clusters and rebuild suggestions before marking the recipe.
        finalize = (
            not (interrupted or conflicted)
            and (completed_faces > 0 or finalize_pending)
            and not _recluster_cancelled(cancel_token)
        )
        if finalize:
            stage("finalizing")
        if completed_faces or finalize:
            cur.execute("BEGIN IMMEDIATE")
            try:
                check_database_identity()
                _delete_empty_clusters(cur)
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
        if finalize:
            # Suggestions are derived from the completed groups. A conflicting
            # suggestion snapshot may be dropped without undoing those groups.
            def plan_suggestions():
                check_database_identity()
                with _recluster_snapshot(cur) as version:
                    inputs = _read_review_suggestion_inputs(cur)
                if inputs is None:
                    return version, None
                return version, _plan_review_suggestions(inputs, lambda: _check_recluster_computation(cancel_token))

            suggestions_finalized = False
            for _ in range(3):
                if _recluster_cancelled(cancel_token):
                    break
                try:
                    version, suggestions = plan(plan_suggestions)
                except _ReclusterInterrupted:
                    break
                if suggestions is None:
                    suggestions_finalized = True
                    break
                if _recluster_cancelled(cancel_token):
                    break
                waiting_since = monotonic()
                cur.execute("BEGIN IMMEDIATE")
                observe("writer_wait", monotonic() - waiting_since)
                try:
                    if cancel_token is not None and cancel_token.is_set():
                        raise _ReclusterInterrupted()
                    check_database_identity()
                    if cur.execute("PRAGMA main.data_version").fetchone()[0] != version:
                        cur.execute("ROLLBACK")
                        continue
                    _write_review_suggestions(cur, suggestions)
                    committing_since = monotonic()
                    cur.execute("COMMIT")
                except _ReclusterInterrupted:
                    cur.execute("ROLLBACK")
                    break
                except Exception:
                    cur.execute("ROLLBACK")
                    raise
                observe("commit", monotonic() - committing_since)
                observe("write_transaction", monotonic() - waiting_since)
                suggestions_finalized = True
                break
            else:
                logger.debug("Review suggestion refresh deferred after concurrent library changes")
            if finalize_pending and suggestions_finalized and not _recluster_cancelled(cancel_token):
                cur.execute("BEGIN IMMEDIATE")
                try:
                    check_database_identity()
                    if _clustering_recipe_state(cur) == "pending" and not _count_recluster_group_faces(
                        cur, scoped=True
                    ):
                        _write_clustering_recipe_state(conn, "finalized")
                    cur.execute("COMMIT")
                except Exception:
                    cur.execute("ROLLBACK")
                    raise
    finally:
        conn.close()
        if completed_faces or finalize:
            invalidate_image_query_cache()

    if conflicted and not scoped:
        # Only a manual rebuild reports it; background runs resume on the next change.
        raise RuntimeError("Die Gesichtsgruppen werden gerade geändert. Starte die Gruppierung erneut.")
    return completed_faces
