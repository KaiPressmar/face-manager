const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { neighbourGroup, reviewShortcutAction } = load("src/utils/reviewShortcuts.ts");

const free = { textField: false, control: false, ownKeys: false };
const page = { enabled: true, workspaceView: "open", busy: false };
const action = (event, target = free, context = page) =>
  reviewShortcutAction(event, target, context);

test("J, K, X and Space drive the group list", () => {
  assert.deepEqual(action({ key: "j" }), { type: "group", delta: 1 });
  assert.deepEqual(action({ key: "K", shiftKey: true }), { type: "group", delta: -1 });
  assert.deepEqual(action({ key: "x" }), { type: "toggle-marks" });
  assert.deepEqual(action({ key: " " }), { type: "toggle-marks" });
  assert.equal(action({ key: "q" }), undefined);
});

test("plain letters stay out of text fields, own-key cards and other views", () => {
  const typing = { ...free, textField: true };
  for (const key of ["j", "k", "x", " "]) assert.equal(action({ key }, typing), undefined);
  assert.equal(action({ key: "j" }, { ...free, ownKeys: true }), undefined);
  assert.equal(action({ key: "j" }, free, { ...page, workspaceView: "suggestions" }), undefined);
  assert.equal(action({ key: "j" }, free, { ...page, workspaceView: "archive" }), undefined);
  assert.deepEqual(action({ key: "j" }, free, { ...page, workspaceView: "people" }), {
    type: "group",
    delta: 1,
  });
  assert.equal(action({ key: "j" }, free, { ...page, busy: true }), undefined);
  assert.equal(action({ key: "j" }, free, { ...page, enabled: false }), undefined);
  assert.equal(action({ key: "j", isComposing: true }), undefined);
  assert.equal(action({ key: "j", defaultPrevented: true }), undefined);
});

test("Space keeps its meaning on buttons and links", () => {
  assert.equal(action({ key: " " }, { ...free, control: true }), undefined);
  assert.deepEqual(action({ key: "j" }, { ...free, control: true }), { type: "group", delta: 1 });
});

test("modifiers never turn a letter into a group key", () => {
  for (const modifier of ["ctrlKey", "metaKey", "altKey"]) {
    assert.equal(action({ key: "j", [modifier]: true }), undefined);
    assert.equal(action({ key: "x", [modifier]: true }), undefined);
  }
});

test("undo and redo use Strg/Cmd+Z outside text fields only", () => {
  assert.deepEqual(action({ key: "z", ctrlKey: true }), { type: "undo" });
  assert.deepEqual(action({ key: "z", metaKey: true }), { type: "undo" });
  assert.deepEqual(action({ key: "Z", ctrlKey: true, shiftKey: true }), { type: "redo" });
  assert.deepEqual(action({ key: "z", metaKey: true, shiftKey: true }), { type: "redo" });
  assert.equal(action({ key: "z", ctrlKey: true }, { ...free, textField: true }), undefined);
  assert.equal(action({ key: "z", ctrlKey: true, altKey: true }), undefined);
  assert.equal(action({ key: "y", ctrlKey: true }), undefined);
  assert.equal(action({ key: "z", ctrlKey: true }, free, { ...page, busy: true }), undefined);
  assert.deepEqual(
    action({ key: "z", ctrlKey: true }, free, { ...page, workspaceView: "suggestions" }),
    { type: "undo" },
  );
});

test("neighbourGroup moves within the list and stops at its ends", () => {
  const ids = [4, 7, 9];
  assert.equal(neighbourGroup(ids, 4, 1), 7);
  assert.equal(neighbourGroup(ids, 7, -1), 4);
  assert.equal(neighbourGroup(ids, 4, -1), undefined);
  assert.equal(neighbourGroup(ids, 9, 1), undefined);
  assert.equal(neighbourGroup(ids, null, 1), 4);
  assert.equal(neighbourGroup(ids, null, -1), 9);
  assert.equal(neighbourGroup(ids, 99, 1), 4);
  assert.equal(neighbourGroup([], 4, 1), undefined);
});
