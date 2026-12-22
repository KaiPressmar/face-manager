const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { rowWindow, loadRange, mayLoad, sameRange, CROP_SETTLE_MS } = load(
  "src/components/clusters/gridWindow.ts",
);

const ROW = 136;

test("DOM window covers viewport plus overscan and is clamped", () => {
  assert.deepEqual(rowWindow(0, 800, ROW, 400, 100), { startRow: 0, endRow: 9 });
  assert.deepEqual(rowWindow(13600, 800, ROW, 400, 100), { startRow: 97, endRow: 100 });
  assert.deepEqual(rowWindow(1e6, 800, ROW, 400, 5), { startRow: 5, endRow: 5 });
});

test("settled load window is the viewport plus one row on each side", () => {
  // 8 columns, 1300 faces, scrolled to row 50 (6800px), 816px viewport = 6 rows
  const range = loadRange(6800, 816, ROW, 1, 8, 1300);
  assert.deepEqual(range, { start: 49 * 8, end: 57 * 8 });
  assert.ok(range.end - range.start <= 72);
  assert.deepEqual(loadRange(0, 816, ROW, 1, 8, 20), { start: 0, end: 20 });
});

test("twenty wheel steps request only the final window, not every row passed", () => {
  // Without settling every step would load its own window; with it only the last counts.
  const windows = Array.from({ length: 20 }, (_, step) =>
    loadRange(step * 300, 816, ROW, 1, 8, 1300),
  );
  const final = windows[windows.length - 1];
  const loaded = new Set();
  for (let index = 0; index < 1300; index += 1) if (mayLoad(index, final, false)) loaded.add(index);
  assert.ok(loaded.size <= 100, `${loaded.size} requests`);
});

test("tiles that already requested their crop keep it", () => {
  assert.equal(mayLoad(5, { start: 100, end: 200 }, true), true);
  assert.equal(mayLoad(5, { start: 100, end: 200 }, false), false);
  assert.equal(mayLoad(100, { start: 100, end: 200 }, false), true);
  assert.equal(mayLoad(200, { start: 100, end: 200 }, false), false);
});

test("range comparison and settle delay", () => {
  assert.ok(sameRange({ start: 1, end: 2 }, { start: 1, end: 2 }));
  assert.ok(!sameRange({ start: 1, end: 2 }, { start: 1, end: 3 }));
  assert.ok(CROP_SETTLE_MS >= 100 && CROP_SETTLE_MS <= 200);
});
