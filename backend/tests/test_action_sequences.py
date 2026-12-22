"""Seeded, randomized multi-step action sequences against the real HTTP API.

Single example actions pass while a *sequence* (an action, a background
recluster, then undo) breaks: 409s, foreign-key 500s, stale cluster ids and
empty people (#268, #274, #275, #276, #304). This suite drives many random
sequences of the actions the UI offers through the ASGI app on a small library
of realistic shape and checks the invariants of ``action_sequence_support``
after every step. The scripted tests at the end replay the known sequences
deterministically and pin the bugs that are still open.

Environment variables:

* ``ACTION_SEQUENCE_SEED``    run exactly this seed (replay a failure)
* ``ACTION_SEQUENCE_STEPS``   steps per sequence (default 25)
* ``ACTION_SEQUENCE_RUNS``    number of seeds (default 20; raise for a soak run)
* ``ACTION_SEQUENCE_BASE``    first seed of a series (default 1)
* ``ACTION_SEQUENCE_VERBOSE`` print every step (and its HTTP calls) of passing runs too
"""

from __future__ import annotations

import os
import time
import unittest
from contextlib import closing

from backend import app
from backend.db import schema
from backend.services import person_face_scoring, person_suggestions
from backend.services.inbox_placement import count_pending_inbox_placements
from backend.tests.action_sequence_support import (
    ISSUE_EMPTY_PERSON,
    OPEN_ISSUES,
    SequenceRun,
    capture_state,
)

FIRST_NAMES = ("Anna", "Ben", "Clara", "Emil", "Finn", "Greta", "Hugo")
LAST_NAMES = ("Adler", "Brandt", "Conrad", "Dietz", "Engel", "Fuchs", "Graf", "Haas")
DEFAULT_RUNS = 20
DEFAULT_STEPS = 25


# ---------------------------------------------------------------------------
# helpers shared by the operations
# ---------------------------------------------------------------------------


def _rows(state, face_ids):
    """The ``expected_faces`` payload the UI sends: what the user saw when selecting."""
    return [
        {
            "id": face,
            "cluster_id": state.faces[face].cluster_id,
            "review_status": state.faces[face].status,
            "person_name": state.faces[face].person_name,
        }
        for face in face_ids
    ]


def _person_faces(state, person_id):
    return sorted(face for face, row in state.faces.items() if row.person_id == person_id and row.status == "active")


def _expect(run, faces, view):
    run.context.expected.update({face: view for face in faces})


def _batch(run, body):
    run.context.selected = set(body.get("face_ids", ()))
    return run.request("POST", "/api/faces/batch", json=body)


def _recorded(run, response, state):
    run.register_recorded(response.json().get("history_action"), state)
    return response.json().get("history_action")


# ---------------------------------------------------------------------------
# operations: one HTTP call the UI makes, with its expected effect
# ---------------------------------------------------------------------------


def do_assign(run, faces, name, *, guarded=True):
    state = run.state
    run.context.recorded, run.context.note = True, "assign_person"
    _expect(run, faces, ("active", name))
    body = {"action": "assign_person", "face_ids": faces, "person_name": name}
    if guarded:
        body["expected_faces"] = _rows(state, faces)
    _recorded(run, _batch(run, body), state)
    return f"assign faces {faces} to person {name!r}"


def do_archive(run, faces, status, *, guarded=True):
    state = run.state
    action = "mark_not_face" if status == "not_face" else "mark_unknown_person"
    run.context.recorded, run.context.note = True, action
    _expect(run, faces, (status, None))
    body = {"action": action, "face_ids": faces}
    if guarded:
        body["expected_faces"] = _rows(state, faces)
    _recorded(run, _batch(run, body), state)
    return f"{action} {faces}"


def do_restore(run, faces, *, guarded=True):
    """'Erneut prüfen' on archived faces (#274)."""
    state = run.state
    run.context.recorded, run.context.note = True, "restore_to_manual_review"
    _expect(run, faces, ("active", None))
    body = {"action": "restore_to_manual_review", "face_ids": faces}
    if guarded:
        body["expected_faces"] = _rows(state, faces)
    _recorded(run, _batch(run, body), state)
    return f"restore_to_manual_review {faces}"


def do_move_to_unnamed(run, person_id, faces):
    """'Aus Person entfernen' from the assignment review, with the review metadata the UI loaded."""
    state = run.state
    reviewed = []
    for face in faces:
        shown = run.request(
            "GET",
            "/api/assignment-review",
            params={
                "face_id": face,
                "include_archive": "false",
                "limit": 1,
            },
        ).json()["face"]
        reviewed.append(
            {
                "id": face,
                "cluster_id": shown["cluster_id"],
                "review_status": shown["review_status"],
                "person_name": shown["person_name"],
                "assignment_origin": shown["assignment_origin"],
                "is_trusted": shown["is_trusted"],
            }
        )
    run.context.recorded, run.context.note = True, "move_to_unnamed"
    _expect(run, faces, ("active", None))
    _recorded(
        run,
        _batch(
            run,
            {
                "action": "move_to_unnamed",
                "face_ids": faces,
                "review_source_person_id": person_id,
                "expected_faces": reviewed,
                "expected_library_id": run.library_id,
            },
        ),
        state,
    )
    return f"move_to_unnamed {faces} from {state.persons[person_id]!r}"


def do_assign_cluster(run, cluster_id, name):
    """Name a whole group (unrecorded: it has no history entry)."""
    state = run.state
    active = [
        face for face, row in sorted(state.faces.items()) if row.cluster_id == cluster_id and row.status == "active"
    ]
    run.context.recorded, run.context.note = False, "assign cluster"
    _expect(run, active, ("active", name))
    run.request("POST", f"/api/clusters/{cluster_id}/assign-person", json={"person_name": name})
    return f"assign cluster {cluster_id} to {name!r}"


def do_remove_from_cluster(run, cluster_id, faces, *, legacy=False):
    state = run.state
    run.context.recorded, run.context.note = False, "remove from cluster"
    _expect(run, faces, ("active", None))
    if legacy:
        run.request("POST", f"/api/clusters/{cluster_id}/remove-face/{faces[0]}")
        return f"remove face {faces[0]} from cluster {cluster_id}"
    _batch(
        run,
        {
            "action": "remove_from_cluster",
            "cluster_id": cluster_id,
            "face_ids": faces,
            "expected_faces": _rows(state, faces),
        },
    )
    return f"remove_from_cluster {faces} of cluster {cluster_id}"


def do_create_cluster(run, faces):
    state = run.state
    run.context.recorded, run.context.note = False, "create cluster"
    _expect(run, faces, ("active", None))
    _batch(run, {"action": "create_cluster", "face_ids": faces, "expected_faces": _rows(state, faces)})
    return f"create_cluster from {faces}"


def do_rename(run, person_id, new, *, profile_editor=False):
    state = run.state
    old = state.persons[person_id]
    run.context.recorded, run.context.note = True, "rename_person"
    _expect(run, _person_faces(state, person_id), ("active", new))
    body = {"name": new, "expected_target_person_id": None, "expected_library_id": run.library_id}
    # The profile editor sends the previous name; the rename dialog the previous name of the source.
    body.update({"expected_name": old} if profile_editor else {"expected_source_name": old})
    recorded = _recorded(run, run.request("PATCH", f"/api/persons/{person_id}", json=body), state)
    run.rename_seen({person_id}, state=state, exclude=(recorded or {}).get("id"))
    return f"rename person {old!r} -> {new!r}"


def do_merge(run, source, target, *, profile_editor=False):
    state = run.state
    old, target_name = state.persons[source], state.persons[target]
    run.context.recorded, run.context.note = True, "merge_persons"
    _expect(run, _person_faces(state, source), ("active", target_name))
    body = {
        "name": target_name,
        "expected_target_person_id": target,
        "expected_source_name": old,
        "expected_library_id": run.library_id,
    }
    if profile_editor:
        body["expected_name"] = old
    _recorded(run, run.request("PATCH", f"/api/persons/{source}", json=body), state)
    return f"merge person {old!r} into {target_name!r}"


DELETE_TARGETS = {
    "unassigned": ("active", None),
    "unknown_person": ("unknown_person", None),
    "not_face": ("not_face", None),
}


def do_delete_person(run, person_id, group):
    """#268: deleting a person whose groups are bound to it, for every reassignment target."""
    state = run.state
    run.context.recorded, run.context.note = False, f"delete person ({group})"
    _expect(run, _person_faces(state, person_id), DELETE_TARGETS[group])
    run.request(
        "DELETE",
        f"/api/persons/{person_id}",
        params={
            "reassignment_group": group,
            "expected_library_id": run.library_id,
        },
    )
    return f"delete person {state.persons[person_id]!r} -> {group}"


def do_replay(run, *, redo):
    """Undo or redo the history head like the UI: with the revision of the history it just loaded.

    Returns ``None`` when there is nothing to replay.
    """
    history = run.history()
    head = history["redo" if redo else "undo"]
    if head is None:
        return None
    verb = "redo" if redo else "undo"
    entry = run.entries.get(head["id"])
    clean = entry is not None and not entry.tainted
    state = run.state
    context = run.context
    context.kind, context.note = "history", f"{verb} of {head['action']}"
    response = run.request(
        "POST",
        f"/api/faces/action-history/{verb}",
        allowed=(200, 409),
        json={
            "action_id": head["id"],
            "library_id": history["library_id"],
            "revision": history["revision"],
        },
    )
    if response.status_code == 409:
        if clean:
            run.violation(
                f"{verb} of the most recent recorded action ({head['action']}, {head['id'][:8]}) failed with 409 "
                f"although nothing touched its faces since: {response.json().get('detail')}",
            )
        return f"{verb} {head['action']} -> 409 (the entry was invalidated by later unrecorded changes)"
    result = response.json()
    if result["action"]["id"] != head["id"] or result["action"]["undone"] is redo:
        run.violation(f"{verb} reported {result['action']}")
    if entry is not None and entry.action == "rename_person":
        # A rename belongs to the person, so every face the person has now follows the name.
        target, current = (
            (head["person_name"], head["previous_name"]) if redo else (head["previous_name"], head["person_name"])
        )
        context.expected.update(
            {
                face: ("active", target)
                for face, row in state.faces.items()
                if row.person_name == current and row.status == "active"
            }
        )
    elif entry is not None:
        if clean:
            context.expected.update(entry.after if redo else entry.before)
        else:
            context.free = set(entry.faces)
    if entry is not None:
        if entry.action == "rename_person":
            run.rename_seen(entry.persons, exclude=head["id"])
        if not redo:
            _check_created_people_removed(run, entry)
    return f"{verb} {head['action']} ({head['face_count']} faces)"


def _check_created_people_removed(run, entry):
    """#304: undoing 'create person and assign' must not leave the new person behind empty."""
    after = capture_state()
    used = {row.person_id for row in after.faces.values() if row.person_id is not None}
    leftovers = sorted(person for person in entry.created_persons if person in after.persons and person not in used)
    if leftovers:
        run.violation(
            f"undo of {entry.action} left the person it created behind without any face: "
            f"{[after.persons[person] for person in leftovers]}",
            issue=ISSUE_EMPTY_PERSON,
        )


def do_roundtrip(run):
    """Undo and immediately redo: the observable state must be exactly what it was."""
    label = do_replay(run, redo=False)
    if label is None or "409" in label:
        return label
    redo_label = do_replay(run, redo=True)
    if redo_label is None:
        run.violation("redo is not available right after a successful undo")
    if "409" in redo_label:
        run.violation("redo failed with 409 right after a successful undo")
    run.context.expected = {}  # nothing may differ from the state before the roundtrip
    run.context.free = set()
    return f"{label}, then {redo_label}"


_QUEUE_SETTLE_SECONDS = 0.2


def _queue_settled(task) -> bool:
    if task is not None and task.get("status") not in ("completed", "failed", "cancelled", "error", "idle"):
        return False
    with closing(schema.get_conn()) as conn:
        return count_pending_inbox_placements(conn) == 0


def _wait_for_queue(run):
    """Wait until the queue and its follow-up work are done.

    A finished regroup queues face placement from its success handler, a moment
    after the task reports completion; reading in that gap sees groups that are
    still moving. Settled means: no active task and no queued placement, for the
    same task, over a short quiet window.
    """
    deadline = time.monotonic() + 120
    quiet_since, quiet_task = None, None
    while time.monotonic() < deadline:
        task = app.auto_cluster_queue.snapshot().get("task")
        if task is not None and task.get("status") in ("failed", "error"):
            run.violation(f"background recluster failed: {task.get('last_error')}")
        task_id = task.get("id") if task else None
        if _queue_settled(task):
            if quiet_since is None or quiet_task != task_id:
                quiet_since, quiet_task = time.monotonic(), task_id
            elif time.monotonic() - quiet_since >= _QUEUE_SETTLE_SECONDS:
                return
        else:
            quiet_since = None
        time.sleep(0.01)
    run.violation("background recluster did not finish within 120 s")


def do_recluster(run, *, scoped):
    """Run the idle (scoped) or manual (full) recluster through the real queue and wait for it."""
    before = run.state
    run.context.kind, run.context.note = "background", "recluster"
    run.settle_foreground()
    if scoped:
        scheduled = app._schedule_idle_reclustering("idle:action_sequence")
    else:
        run.request("POST", "/api/clusters/recluster")
        scheduled = True
    if scheduled:
        _wait_for_queue(run)
    app._publish_recluster_progress_throttled.flush()
    after = capture_state()
    # #275/#283: a group whose membership did not change keeps its cluster id.
    rebuilt = {members: cluster for cluster, members in after.members().items()}
    for cluster, members in before.members().items():
        if members in rebuilt and rebuilt[members] != cluster:
            run.violation(
                f"cluster {cluster} kept all its faces {sorted(members)} but got id {rebuilt[members]} after the recluster"
            )
    if not scoped:
        # A rebuild of an already rebuilt library has nothing left to change.
        run.request("POST", "/api/clusters/recluster")
        _wait_for_queue(run)
        again = capture_state()
        if again.members() != after.members() or again.clusters != after.clusters:
            run.violation("a second full recluster changed the groups again (not stable)")
    return f"background recluster ({'idle, scoped to changed people' if scoped else 'manual, full, twice'})"


def do_refresh_suggestions(run):
    """What the suggestion workers do after changes settled."""
    run.context.kind, run.context.note = "background", "refresh suggestions"
    person_suggestions.refresh_pending_person_suggestions()
    person_face_scoring.refresh_person_face_scores()
    return "refresh person suggestions and batch scores"


# ---------------------------------------------------------------------------
# suggestions
# ---------------------------------------------------------------------------


def _suggestions(run):
    """The proposals the UI shows, and whether a refresh was still pending when they were read."""
    for attempt in (0, 1):
        response = run.request("GET", "/api/person-suggestions", params={"fields": "full"})
        pending = response.headers.get("X-Person-Suggestions-Pending") == "1"
        if (response.json() and (pending or attempt == 0)) or attempt == 1:
            return response.json(), pending
        # The suggestion worker refreshes once changes settled, usually before the user looks.
        if run.rng.random() < 0.7:
            person_suggestions.refresh_pending_person_suggestions()


def _refused(run, response, label, *, pending):
    """A 409 is legitimate for a list that was still being refreshed or for a same-photo conflict."""
    body = response.json()
    if body.get("code") != "person_suggestion_photo_conflict" and not pending:
        run.violation(f"a settled suggestion list was refused with 409: {body}")
    return f"{label} -> 409 ({'photo conflict' if body.get('code') else 'list was outdated'})"


def _batches(run):
    """Per-person batch proposals as the UI lists them, and whether they were still being refreshed."""
    for attempt in (0, 1):
        listing = run.request("GET", "/api/person-batch-suggestions").json()
        if (listing["items"] and (listing["pending"] or attempt == 0)) or attempt == 1:
            return listing["items"], listing["pending"]
        if run.rng.random() < 0.7:
            person_face_scoring.refresh_person_face_scores()


# ---------------------------------------------------------------------------
# the random vocabulary: choose arguments, then call the operation
# ---------------------------------------------------------------------------


def _pick_faces(run, predicate, *, cross=False):
    """A selection like the UI's: part or all of one group, sometimes spanning groups."""
    rng, state = run.rng, run.state
    groups: dict = {}
    for face_id in sorted(state.faces):
        row = state.faces[face_id]
        if predicate(row):
            groups.setdefault(row.cluster_id if row.cluster_id is not None else ("inbox", face_id), []).append(face_id)
    if not groups:
        return None
    keys = sorted(groups, key=str)
    if cross and rng.random() < 0.3:
        pool = [face for key in keys for face in groups[key]]
        return sorted(rng.sample(pool, rng.randint(1, min(4, len(pool)))))
    members = groups[rng.choice(keys)]
    if rng.random() < 0.5:
        return sorted(members)
    return sorted(rng.sample(members, rng.randint(1, len(members))))


def _fresh_name(run):
    taken = {name.casefold() for name in run.state.persons.values()}
    while True:
        name = f"{run.rng.choice(FIRST_NAMES)} {run.rng.choice(LAST_NAMES)}"
        if name.casefold() not in taken:
            return name


def act_assign_to_person(run):
    if not run.state.persons:
        return None
    faces = _pick_faces(run, lambda row: True, cross=True)
    if faces is None:
        return None
    return do_assign(run, faces, run.rng.choice(sorted(run.state.persons.values())), guarded=run.rng.random() < 0.8)


def act_assign_to_new_person(run):
    faces = _pick_faces(run, lambda row: True, cross=True)
    if faces is None:
        return None
    return do_assign(run, faces, _fresh_name(run), guarded=run.rng.random() < 0.8)


def act_assign_cluster(run):
    state = run.state
    clusters = sorted(
        {row.cluster_id for row in state.faces.values() if row.cluster_id is not None and row.status == "active"}
    )
    if not clusters:
        return None
    existing = sorted(state.persons.values())
    name = _fresh_name(run) if (not existing or run.rng.random() < 0.3) else run.rng.choice(existing)
    return do_assign_cluster(run, run.rng.choice(clusters), name)


def act_archive(run):
    status = run.rng.choice(("not_face", "unknown_person"))
    faces = _pick_faces(run, lambda row: row.status != status, cross=True)
    return None if faces is None else do_archive(run, faces, status, guarded=run.rng.random() < 0.8)


def act_restore_to_review(run):
    archived = run.rng.random() < 0.85  # occasionally on faces that are active anyway
    faces = _pick_faces(run, lambda row: (row.status != "active") == archived, cross=True)
    return None if faces is None else do_restore(run, faces, guarded=run.rng.random() < 0.8)


def act_move_to_unnamed(run):
    state = run.state
    people = sorted(
        {row.person_id for row in state.faces.values() if row.person_id is not None and row.status == "active"}
    )
    if not people:
        return None
    person_id = run.rng.choice(people)
    members = _person_faces(state, person_id)
    return do_move_to_unnamed(run, person_id, sorted(run.rng.sample(members, run.rng.randint(1, min(3, len(members))))))


def act_remove_from_cluster(run):
    faces = _pick_faces(run, lambda row: row.status == "active" and row.cluster_id is not None)
    if faces is None:
        return None
    cluster_id = run.state.faces[faces[0]].cluster_id
    faces = [face for face in faces if run.state.faces[face].cluster_id == cluster_id]
    return do_remove_from_cluster(run, cluster_id, faces, legacy=len(faces) == 1 and run.rng.random() < 0.5)


def act_create_cluster(run):
    faces = _pick_faces(run, lambda row: row.status == "active", cross=True)
    return None if faces is None else do_create_cluster(run, faces)


def act_rename_person(run):
    if not run.state.persons:
        return None
    return do_rename(
        run, run.rng.choice(sorted(run.state.persons)), _fresh_name(run), profile_editor=run.rng.random() < 0.5
    )


def act_merge_persons(run):
    if len(run.state.persons) < 2:
        return None
    source, target = run.rng.sample(sorted(run.state.persons), 2)
    return do_merge(run, source, target, profile_editor=run.rng.random() < 0.5)


def act_delete_person(run):
    if not run.state.persons:
        return None
    return do_delete_person(run, run.rng.choice(sorted(run.state.persons)), run.rng.choice(sorted(DELETE_TARGETS)))


def act_undo(run):
    return do_replay(run, redo=False)


def act_redo(run):
    return do_replay(run, redo=True)


def act_recluster_idle(run):
    return do_recluster(run, scoped=True)


def act_recluster_full(run):
    return do_recluster(run, scoped=False)


def act_accept_suggestion(run):
    state = run.state
    proposals, pending = _suggestions(run)
    if not proposals:
        return None
    proposal = run.rng.choice(proposals)
    # Single-face hints can only be confirmed from the detail view; groups also from the card preview.
    scope = "detail" if proposal["proposal_kind"] == "hint" or run.rng.random() < 0.4 else "preview"
    faces = sorted(proposal["face_ids"] if scope == "detail" else proposal["preview_face_ids"])
    if run.rng.random() < 0.5:
        faces = sorted(run.rng.sample(faces, run.rng.randint(1, len(faces))))
    run.context.recorded, run.context.note = True, "accept person suggestion"
    response = run.request(
        "POST",
        "/api/person-suggestions/accept",
        allowed=(200, 409),
        json={
            "record_history": True,
            "assignments": [
                {
                    "cluster_id": proposal["cluster_id"],
                    "person_id": proposal["person_id"],
                    "proposal_token": proposal["proposal_token"],
                    "face_ids": faces,
                    "scope": scope,
                }
            ],
        },
    )
    label = f"accept suggestion cluster {proposal['cluster_id']} -> {proposal['person_name']!r} faces {faces}"
    if response.status_code == 409:
        return _refused(run, response, label, pending=pending)
    _expect(run, faces, ("active", proposal["person_name"]))
    _recorded(run, response, state)
    return label


def act_dismiss_suggestion(run):
    proposals, pending = _suggestions(run)
    if not proposals:
        return None
    proposal = run.rng.choice(proposals)
    run.context.recorded, run.context.note = False, "dismiss person suggestion"
    response = run.request(
        "POST",
        f"/api/person-suggestions/{proposal['cluster_id']}/dismiss",
        allowed=(200, 409),
        json={"proposal_token": proposal["proposal_token"]},
    )
    label = f"dismiss suggestion cluster {proposal['cluster_id']} for {proposal['person_name']!r}"
    return _refused(run, response, label, pending=pending) if response.status_code == 409 else label


def act_accept_batch(run):
    state = run.state
    items, pending = _batches(run)
    if not items:
        return None
    item = run.rng.choice(items)
    faces = sorted(run.rng.choice(item["groups"])["face_ids"])
    run.context.recorded, run.context.note = True, "accept person batch"
    response = run.request(
        "POST",
        "/api/person-batch-suggestions/accept",
        allowed=(200, 409),
        json={
            "person_id": item["person_id"],
            "token": item["token"],
            "face_ids": faces,
            "record_history": True,
        },
    )
    label = f"accept batch of {item['person_name']!r}: faces {faces}"
    if response.status_code == 409:
        return _refused(run, response, label, pending=pending)
    _expect(run, faces, ("active", item["person_name"]))
    _recorded(run, response, state)
    return label


def act_dismiss_batch(run):
    items, pending = _batches(run)
    if not items:
        return None
    item = run.rng.choice(items)
    faces = sorted(run.rng.choice(item["groups"])["face_ids"])
    run.context.recorded, run.context.note = False, "dismiss person batch"
    response = run.request(
        "POST",
        "/api/person-batch-suggestions/dismiss",
        allowed=(200, 409),
        json={"person_id": item["person_id"], "face_ids": faces},
    )
    label = f"dismiss batch faces {faces} for {item['person_name']!r}"
    return _refused(run, response, label, pending=pending) if response.status_code == 409 else label


ACTIONS = (
    (5, act_assign_to_person),
    (3, act_assign_to_new_person),
    (4, act_assign_cluster),
    (4, act_archive),
    (4, act_restore_to_review),
    (3, act_move_to_unnamed),
    (2, act_remove_from_cluster),
    (1, act_create_cluster),
    (4, act_rename_person),
    (3, act_merge_persons),
    (3, act_delete_person),
    (14, act_undo),
    (8, act_redo),
    (4, lambda run: do_roundtrip(run)),
    (6, act_recluster_idle),
    (2, act_recluster_full),
    (3, do_refresh_suggestions),
    (5, act_accept_suggestion),
    (2, act_dismiss_suggestion),
    (4, act_accept_batch),
    (1, act_dismiss_batch),
)


class ActionSet:
    """Chooses the next action; an action that does not apply to the current state is skipped."""

    def __init__(self, actions=ACTIONS):
        self.actions = actions

    def choose(self, run):
        keyed = sorted(
            ((run.rng.random() ** (1.0 / weight), action) for weight, action in self.actions),
            key=lambda item: -item[0],
        )

        def perform(current):
            for _, action in keyed:
                label = action(current)
                if label is not None:
                    return label
            return "nothing applicable"

        return perform


def run_sequence(seed, steps, actions=ACTIONS, **options):
    """Run one seeded sequence; return the finished run. Raises ``AssertionError`` with a replay recipe."""
    with SequenceRun(seed, steps, **options) as run:
        try:
            run.run(ActionSet(actions))
        except Exception as error:  # noqa: BLE001 - every failure gets the replay recipe
            raise AssertionError(run.report(error)) from error
        if os.environ.get("ACTION_SEQUENCE_VERBOSE"):
            print(f"\nseed {seed}:\n" + "\n".join(run.trace))
        return run


# ---------------------------------------------------------------------------
# scripted sequences
# ---------------------------------------------------------------------------


def person_id(run, name):
    return next(pid for pid, person in run.state.persons.items() if person == name)


def faces_of(run, name, count=None):
    faces = _person_faces(run.state, person_id(run, name))
    return faces if count is None else faces[:count]


def lookalike_faces(run, name):
    """Unnamed faces the suggestions propose for ``name``: they join that person's own groups when rebuilt."""
    person_suggestions.refresh_pending_person_suggestions()
    proposals = run.request("GET", "/api/person-suggestions", params={"fields": "full"}).json()
    return sorted(next(item["face_ids"] for item in proposals if item["person_name"] == name))


def archived_faces(run, status, count):
    return [face for face, row in sorted(run.state.faces.items()) if row.status == status][:count]


def scripted(steps, *, seed=0, known_issues=OPEN_ISSUES, label="scripted sequence"):
    """Run explicit steps (callables taking the run) with every invariant checked after each one."""
    with SequenceRun(seed, len(steps), known_issues=known_issues) as run:
        try:
            for number, step in enumerate(steps, 1):
                run.step(number, step)
        except Exception as error:  # noqa: BLE001
            raise AssertionError(run.report(error)) from error
        return run


class ActionSequenceTest(unittest.TestCase):
    def setUp(self):
        for throttled in (
            app._publish_recluster_progress_throttled,
            app._publish_autocluster_throttled,
            app._publish_imports_throttled,
            app._publish_background_cluster_progress_throttled,
        ):
            self.addCleanup(throttled.flush)

    def test_random_action_sequences_keep_every_invariant(self):
        steps = int(os.environ.get("ACTION_SEQUENCE_STEPS", DEFAULT_STEPS))
        if "ACTION_SEQUENCE_SEED" in os.environ:
            seeds = [int(os.environ["ACTION_SEQUENCE_SEED"])]
        else:
            base = int(os.environ.get("ACTION_SEQUENCE_BASE", 1))
            seeds = range(base, base + int(os.environ.get("ACTION_SEQUENCE_RUNS", DEFAULT_RUNS)))
        known = []
        for seed in seeds:
            with self.subTest(seed=seed):
                known.extend(f"seed {seed}: {hit}" for hit in run_sequence(seed, steps).known_hits)
        if known:
            print(
                f"\nopen issues seen in randomized runs ({len(known)}): {sorted({hit.split(': ', 2)[1] for hit in known})}"
            )


class ScriptedSequenceTest(unittest.TestCase):
    """The multi-step sequences that broke by hand, replayed deterministically."""

    def test_deleting_a_person_with_bound_groups_for_every_target(self):
        """#268: the person's groups still referenced it, so the delete failed with a foreign-key error."""
        for group in DELETE_TARGETS:
            with self.subTest(group=group):
                scripted(
                    [
                        lambda run: do_delete_person(run, person_id(run, "Anna Berg"), group),
                        lambda run: do_recluster(run, scoped=True),
                        lambda run: do_delete_person(run, person_id(run, "Ben Vogel"), group),
                        lambda run: do_recluster(run, scoped=False),
                    ]
                )

    def test_restore_to_review_is_undoable_after_other_work(self):
        """#274: 'Erneut prüfen' had no history entry, so undo failed with 409."""
        scripted(
            [
                lambda run: do_archive(run, faces_of(run, "Anna Koch", 2), "not_face"),
                lambda run: do_restore(run, archived_faces(run, "not_face", 3)),
                lambda run: do_recluster(run, scoped=True),
                lambda run: do_replay(run, redo=False),
                lambda run: do_replay(run, redo=True),
                lambda run: do_replay(run, redo=False),
                lambda run: do_replay(run, redo=False),
            ]
        )

    def test_undo_after_a_background_recluster(self):
        """#275: a recluster renumbered the groups, so the next action or undo failed with 409/404."""
        scripted(
            [
                lambda run: do_assign(run, lookalike_faces(run, "Ben Vogel"), "Ben Vogel"),
                lambda run: do_recluster(run, scoped=True),  # Ben's groups merge; the faces get another group id
                lambda run: do_replay(run, redo=False),
                lambda run: do_recluster(run, scoped=True),
                lambda run: do_replay(run, redo=True),
                lambda run: do_recluster(run, scoped=False),
                lambda run: do_replay(run, redo=False),
                lambda run: do_replay(run, redo=True),
            ]
        )

    def test_undo_and_redo_of_a_merge(self):
        """#276: undoing a merge failed on the first try."""
        for profile_editor in (False, True):
            with self.subTest(profile_editor=profile_editor):
                scripted(
                    [
                        lambda run: do_merge(
                            run, person_id(run, "Dora Zeh"), person_id(run, "Ben Vogel"), profile_editor=profile_editor
                        ),
                        lambda run: do_replay(run, redo=False),
                        lambda run: do_replay(run, redo=True),
                        lambda run: do_recluster(run, scoped=True),
                        lambda run: do_replay(run, redo=False),
                        lambda run: do_replay(run, redo=True),
                    ]
                )

    def test_assigning_a_group_to_a_new_person_and_undoing_it(self):
        """The shape of the sequence that left an empty person (#304), with a recluster and a roundtrip in between."""
        scripted(
            [
                lambda run: do_assign(run, faces_of(run, "Emil Ruh"), "Neue Person"),
                lambda run: do_recluster(run, scoped=True),
                lambda run: do_roundtrip(run),
                lambda run: do_replay(run, redo=False),
            ],
            known_issues=(),
        )

    def test_issue_304_undo_of_create_person_and_assign_leaves_no_empty_person(self):
        """#304: undoing 'create person and assign' must not leave the new person behind without any face."""
        scripted(
            [
                lambda run: do_assign(run, faces_of(run, "Emil Ruh"), "Neue Person"),
                lambda run: do_replay(run, redo=False),
            ],
            known_issues=(),
        )

    def test_undoing_a_rename_does_not_block_undoing_the_older_assignment(self):
        """Assign faces to a person, rename that person, then undo twice.

        A rename and its undo do not touch the face watch, so the second undo (of the
        assignment) works once the name is back. Redo likewise: rename, assign, undo,
        undo, redo, redo.
        """
        scripted(
            [
                lambda run: do_assign(run, faces_of(run, "Anna Koch", 1), "Zed Zorn"),
                lambda run: do_rename(run, person_id(run, "Zed Zorn"), "Zed Zahn"),
                lambda run: do_replay(run, redo=False),
                lambda run: do_replay(run, redo=False),
            ],
            known_issues=(),
        )

    def test_redo_after_undoing_and_redoing_an_older_rename(self):
        """Rename, assign, undo, undo, redo, redo (every step works)."""
        scripted(
            [
                lambda run: do_rename(run, person_id(run, "Anna Koch"), "Anna Kolb"),
                lambda run: do_assign(run, faces_of(run, "Anna Kolb", 1), "Ben Vogel"),
                lambda run: do_replay(run, redo=False),
                lambda run: do_replay(run, redo=False),
                lambda run: do_replay(run, redo=True),
                lambda run: do_replay(run, redo=True),
            ],
            known_issues=(),
        )


if __name__ == "__main__":
    unittest.main()
