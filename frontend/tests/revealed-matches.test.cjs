const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { REVEAL_STEP, nextRevealCount, currentReveal, revealMore, revealedCountLabel } = load(
  "src/components/visual-search/useRevealedMatches.ts",
);

const ids = (count) => Array.from({ length: count }, (_, index) => ({ id: index + 1 }));
const fresh = (key) => ({ key, count: REVEAL_STEP });

test("matches are revealed in steps of 24 and never beyond the total", () => {
  assert.equal(REVEAL_STEP, 24);
  assert.equal(nextRevealCount(24, 60), 48);
  assert.equal(nextRevealCount(48, 60), 60);
  assert.equal(nextRevealCount(60, 60), 60);
  assert.equal(nextRevealCount(0, 10), 10);
  assert.equal(nextRevealCount(0, 0), 0);
  assert.equal(nextRevealCount(24, 200), 48);
  assert.equal(nextRevealCount(10, 100, 5), 15);
});

test("boundaries at exactly one and two steps need no further reveal", () => {
  for (const total of [REVEAL_STEP, REVEAL_STEP * 2]) {
    const key = {};
    let state = fresh(key);
    while (currentReveal(state, key, total).count < total) state = revealMore(state, key, total);
    assert.equal(currentReveal(state, key, total).count, total);
  }
  assert.equal(currentReveal(fresh({}), undefined, 24).count, 24);
  assert.equal(currentReveal(fresh("a"), "a", 25).count, 24);
  assert.equal(currentReveal(fresh("a"), "a", 48).count, 24);
});

test("fewer matches than one step are all visible at once", () => {
  const key = {};
  assert.equal(currentReveal(fresh(key), key, 7).count, 7);
  assert.equal(currentReveal(fresh(key), key, 0).count, 0);
  const next = revealMore(fresh(key), key, 7);
  assert.equal(currentReveal(next, key, 7).count, 7);
  assert.equal(currentReveal(next, key, 7).from, undefined);
});

test("the first newly revealed match is reported by index", () => {
  const key = {};
  const list = ids(60);
  let state = revealMore(fresh(key), key, list.length);
  let { count, from } = currentReveal(state, key, list.length);
  assert.deepEqual([count, from, list[from].id], [48, 24, 25]);
  state = revealMore(state, key, list.length);
  ({ count, from } = currentReveal(state, key, list.length));
  assert.deepEqual([count, from, list[from].id], [60, 48, 49]);
});

test("only a different reset key starts over", () => {
  const first = {};
  const second = {};
  const state = revealMore(revealMore(fresh(first), first, 200), first, 200);
  assert.equal(currentReveal(state, first, 200).count, 72);
  // A derived list may change every render; the key (the server result) does not.
  assert.equal(currentReveal(state, first, 180).count, 72);
  assert.deepEqual(currentReveal(state, second, 200), { count: 24, from: undefined });
  assert.deepEqual(currentReveal(state, undefined, 200), { count: 24, from: undefined });
  const restarted = revealMore(state, second, 200);
  assert.deepEqual(currentReveal(restarted, second, 200), { count: 48, from: 24 });
});

test("a longer list continues after the revealed matches without a reset", () => {
  const key = {};
  const state = revealMore(fresh(key), key, 30);
  assert.equal(currentReveal(state, key, 30).count, 30);
  // "Auch schwächere Ergebnisse zeigen": 30 strong matches plus 50 weaker ones.
  const more = revealMore(state, key, 80);
  assert.deepEqual(currentReveal(more, key, 80), { count: 54, from: 30 });
});

test("adding weaker matches starts after the shown strong matches, even below one step", () => {
  const key = {};
  const more = revealMore(fresh(key), key, 53, REVEAL_STEP, 3);
  assert.deepEqual(currentReveal(more, key, 53), { count: 27, from: 3 });
});

test("the count label uses German number formatting", () => {
  assert.equal(revealedCountLabel(24, 60), "24 von 60 Treffern angezeigt");
  assert.equal(revealedCountLabel(1200, 2400), "1.200 von 2.400 Treffern angezeigt");
});
