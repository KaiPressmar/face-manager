const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const {
  SECTION_BATCH_SIZE,
  SECTION_MAX,
  initialSectionRange,
  clampSectionRange,
  rangeAroundActive,
  extendRangeUp,
  extendRangeDown,
} = load("src/utils/sectionWindow.ts");

const size = (range) => range.end - range.start;

test("a small scope renders completely and an active group near the top keeps the first batch", () => {
  assert.deepEqual(rangeAroundActive(initialSectionRange(), 10, 3), { start: 0, end: 10 });
  assert.deepEqual(rangeAroundActive(initialSectionRange(), 30_000, 3), {
    start: 0,
    end: SECTION_BATCH_SIZE,
  });
  assert.deepEqual(
    rangeAroundActive(initialSectionRange(), 0, -1),
    initialSectionRange(),
    "No active group leaves the window alone",
  );
});

test("an active group slightly behind the batch extends the window", () => {
  assert.deepEqual(rangeAroundActive(initialSectionRange(), 100, 30), { start: 0, end: 31 });
});

test("a deep active group renders a bounded window around it, whatever its index", () => {
  for (const active of [100, 5_000, 29_999]) {
    const range = rangeAroundActive(initialSectionRange(), 30_000, active);
    assert.equal(range.start, active - 2);
    assert.ok(range.start <= active && active < range.end);
    assert.ok(size(range) <= SECTION_MAX);
  }
});

test("the window is clamped at the end of the list", () => {
  const range = rangeAroundActive(initialSectionRange(), 5_010, 5_009);
  assert.deepEqual(range, { start: 5_007, end: 5_010 });
});

test("stepping to the next group extends instead of jumping", () => {
  let range = rangeAroundActive(initialSectionRange(), 30_000, 1_000);
  const first = range.start;
  range = rangeAroundActive(range, 30_000, 1_010);
  assert.equal(range.start, first);
  assert.equal(range.end, 1_011 > first + SECTION_BATCH_SIZE ? 1_011 : first + SECTION_BATCH_SIZE);
});

test("an active group above the window pulls the start up", () => {
  const range = rangeAroundActive({ start: 500, end: 525 }, 30_000, 495);
  assert.equal(range.start, 493);
  assert.ok(range.end >= 525);
});

test("earlier and later steps are bounded and never leave the list", () => {
  let range = { start: 100, end: 125 };
  for (let step = 0; step < 10; step += 1) {
    range = extendRangeUp(range, 30_000);
    assert.ok(size(range) <= SECTION_MAX);
  }
  assert.equal(range.start, 0);
  for (let step = 0; step < 10; step += 1) {
    range = extendRangeDown(range, 300);
    assert.ok(size(range) <= SECTION_MAX);
  }
  assert.equal(range.end, 300);
});

test("a shrinking list clamps the window", () => {
  assert.deepEqual(clampSectionRange({ start: 40, end: 70 }, 50), { start: 40, end: 50 });
  assert.deepEqual(clampSectionRange({ start: 80, end: 90 }, 50), { start: 50, end: 50 });
});
