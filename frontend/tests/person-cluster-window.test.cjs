const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { initialPersonClusterRange, personRangeAroundActive, PERSON_CLUSTER_WINDOW } = load(
  "src/utils/personClusterWindow.ts",
);

test("initial window is bounded", () => {
  assert.deepEqual(initialPersonClusterRange(732), { start: 0, end: PERSON_CLUSTER_WINDOW });
  assert.deepEqual(initialPersonClusterRange(10), { start: 0, end: 10 });
});

test("active subgroup is always inside the window and the window stays bounded", () => {
  for (const active of [0, 5, 59, 60, 61, 400, 731]) {
    const r = personRangeAroundActive(initialPersonClusterRange(732), 732, active);
    assert.ok(active >= r.start && active < r.end, `active ${active}`);
    assert.ok(r.end - r.start <= PERSON_CLUSTER_WINDOW);
  }
  assert.deepEqual(personRangeAroundActive({ start: 0, end: 60 }, 732, 61), {
    start: 59,
    end: 119,
  });
});

test("unknown active index leaves a clamped window", () => {
  assert.deepEqual(personRangeAroundActive({ start: 0, end: 60 }, 20, -1), { start: 0, end: 20 });
});
