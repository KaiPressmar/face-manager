const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { collapsedUnnamedFaces, UNNAMED_LABEL_LIMIT } = load("src/utils/faceLabels.ts");

const face = (id, person_name = null) => ({ id, person_name });

test("up to three unnamed faces keep their own labels", () => {
  assert.equal(UNNAMED_LABEL_LIMIT, 3);
  assert.equal(collapsedUnnamedFaces([face(1), face(2), face(3), face(4, "Anna")]), null);
});

test("more than three unnamed faces collapse into one group, named faces stay", () => {
  const collapsed = collapsedUnnamedFaces([face(1), face(2), face(3), face(4), face(5, "Anna")]);
  assert.deepEqual([...collapsed].sort(), [1, 2, 3, 4]);
});

test("the limit can be overridden", () => {
  assert.deepEqual([...collapsedUnnamedFaces([face(1), face(2)], 1)], [1, 2]);
});
