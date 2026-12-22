const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { changesPersonList, changesPersonReview } = load("src/utils/personEvents.ts");

test("background progress never reloads the person list", () => {
  assert.equal(changesPersonList("background_progress"), false);
  assert.equal(changesPersonList("library_identity"), false);
  assert.equal(changesPersonList("image_rename"), false);
});

test("events that can create, rename, merge or delete persons reload it", () => {
  for (const reason of [
    "rename_person",
    "person_names",
    "delete_person",
    "assign_person",
    "undo_face_action",
    "redo_face_action",
    "database_import",
    "faces_batch:assign_person",
    "accept_person_suggestions",
    "new_reason",
    undefined,
  ]) {
    assert.equal(changesPersonList(reason), true, String(reason));
  }
});

test("review previews ignore progress ticks but follow assignment changes", () => {
  assert.equal(changesPersonReview("background_progress"), false);
  assert.equal(changesPersonReview("rename_cluster"), false);
  for (const reason of [
    "assign_person",
    "dismiss_person_suggestion",
    "undo_face_action",
    "autocluster",
    "delete_person",
    undefined,
  ]) {
    assert.equal(changesPersonReview(reason), true, String(reason));
  }
});

test("person list reloads only when the event revision differs from the loaded one", () => {
  const { personListChanged } = load("src/utils/personEvents.ts");
  assert.equal(personListChanged({ reason: "assign_person", persons_revision: "a" }, "a"), false);
  assert.equal(personListChanged({ reason: "assign_person", persons_revision: "b" }, "a"), true);
  // A coalesced progress tick that carries a new revision still reloads.
  assert.equal(
    personListChanged({ reason: "background_progress", persons_revision: "b" }, "a"),
    true,
  );
  assert.equal(
    personListChanged({ reason: "background_progress", persons_revision: "a" }, undefined),
    true,
  );
});

test("events without a revision fall back to the reason deny-list", () => {
  const { personListChanged } = load("src/utils/personEvents.ts");
  assert.equal(personListChanged({ reason: "background_progress" }, "a"), false);
  assert.equal(personListChanged({ reason: "rename_person" }, "a"), true);
  assert.equal(personListChanged(undefined, "a"), true);
});
