const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { placeFaceLabels } = load("src/utils/faceLabels.ts");

const face = (id, x, y) => ({ id, x, y, width: 30, height: 30, labelWidth: 90 });

test("centres labels below faces and flips them above at the bottom edge", () => {
  const labels = placeFaceLabels([face(1, 55, 10), face(2, 170, 170)], 200, 200, 24);
  assert.deepEqual(labels.get(1), { left: 25, top: 47, width: 90, compact: false });
  assert.deepEqual(labels.get(2), { left: 110, top: 139, width: 90, compact: false });
});

test("reserves faces in later rows before placing even the first label", () => {
  const labels = placeFaceLabels([face(1, 0, 40), face(2, 40, 80)], 160, 180, 24);
  assert.equal(labels.get(1).top, 9);
  assert.equal(labels.get(1).left, 0);
  assert.equal(labels.get(2).top, 117);
});

test("first label has priority and nearby labels stagger when only one side fits", () => {
  const labels = placeFaceLabels([face(2, 65, 0), face(1, 20, 0)], 160, 100, 24);
  assert.equal(labels.get(2).top, 37);
  assert.equal(labels.get(1).top, 65);
  assert.equal(labels.get(1).compact, false);
});

test("switches to an icon in a tight row, with the full label restored on resize", () => {
  const faces = [face(1, 0, 0), face(2, 100, 0)];
  const labels = placeFaceLabels(faces, 140, 62, 24);
  assert.deepEqual(labels.get(2), { left: 103, top: 37, width: 24, compact: true });
  assert.equal(
    placeFaceLabels(
      faces.map((f) => ({ ...f, x: f.x * 2, width: f.width * 2 })),
      280,
      62,
      24,
    ).get(2).compact,
    false,
  );
});

test("keeps long labels within narrow pictures even when crowding is unavoidable", () => {
  const labels = placeFaceLabels([face(1, 0, 0), face(2, 0, 0)], 45, 50, 24);
  assert.equal(labels.size, 2);
  for (const label of labels.values()) {
    assert.ok(label.left >= 0 && label.left + label.width <= 45);
    assert.ok(label.top >= 0 && label.top + 24 <= 50);
  }
});
