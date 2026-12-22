const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const {
  busyRetryDelay,
  createSharedRequests,
  isBusyRetryable,
  MAX_BUSY_ATTEMPTS,
  parseRetryAfter,
  waitFor,
} = load("src/utils/requestPolicy.ts");
const { createEchoFilter, changesGroups, changesSuggestions } = load(
  "src/utils/refreshCoalescing.ts",
);

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}
const tick = () => new Promise((resolve) => setImmediate(resolve));

test("only review and person writes with a replayable body are retried", () => {
  assert.equal(isBusyRetryable("POST", "/api/faces/batch", "{}"), true);
  assert.equal(isBusyRetryable("POST", "/api/person-batch-suggestions/accept", "{}"), true);
  assert.equal(isBusyRetryable("POST", "/api/person-suggestions/12/dismiss", "{}"), true);
  assert.equal(isBusyRetryable("PATCH", "/api/clusters/7", "{}"), true);
  assert.equal(isBusyRetryable("DELETE", "/api/persons/3", undefined), true);
  assert.equal(isBusyRetryable("POST", "/api/faces/action-history/undo", "{}"), true);
  assert.equal(isBusyRetryable("GET", "/api/faces/batch"), false, "Reads are not retried here");
  assert.equal(
    isBusyRetryable("POST", "/api/imports", "{}"),
    false,
    "Imports are not known to be repeatable",
  );
  assert.equal(isBusyRetryable("POST", "/api/images/4/manual-faces", "{}"), false);
  assert.equal(
    isBusyRetryable("POST", "/api/faces/batch", new ReadableStream()),
    false,
    "A stream cannot be sent twice",
  );
});

test("Retry-After accepts seconds and HTTP dates", () => {
  assert.equal(parseRetryAfter("2", 0), 2000);
  assert.equal(parseRetryAfter(" 1.5 ", 0), 1500);
  const now = Date.parse("2026-12-11T10:00:00Z");
  assert.equal(parseRetryAfter("Fri, 11 Dec 2026 10:00:03 GMT", now), 3000);
  assert.equal(
    parseRetryAfter("Fri, 11 Dec 2026 09:00:00 GMT", now),
    0,
    "A date in the past means now",
  );
  assert.equal(parseRetryAfter(null, now), null);
  assert.equal(parseRetryAfter("soon", now), null);
});

test("backoff doubles, honours Retry-After and stays bounded", () => {
  assert.equal(MAX_BUSY_ATTEMPTS, 3);
  assert.equal(busyRetryDelay(1, null), 500);
  assert.equal(busyRetryDelay(2, null), 1000);
  assert.equal(busyRetryDelay(1, 2000), 2000, "Never shorter than the server asked for");
  assert.equal(busyRetryDelay(2, 2000), 2000);
  assert.equal(busyRetryDelay(5, 2000), 8000);
  assert.equal(busyRetryDelay(1, 60_000), 8000, "A long Retry-After is capped");
});

test("waiting stops when the request is aborted", async () => {
  const controller = new AbortController();
  const waiting = waitFor(10_000, controller.signal);
  controller.abort();
  await assert.rejects(waiting, { name: "AbortError" });
  await assert.rejects(waitFor(1, controller.signal), { name: "AbortError" });
  await waitFor(1);
});

test("identical reads in flight share one request", async () => {
  const shared = createSharedRequests();
  const calls = [];
  const start = (signal) => {
    const call = { ...deferred(), signal };
    calls.push(call);
    return call.promise;
  };
  const first = shared.run("clusters", undefined, start);
  const second = shared.run("clusters", undefined, start);
  assert.equal(calls.length, 1);
  calls[0].resolve(["a"]);
  assert.deepEqual(await first, ["a"]);
  assert.deepEqual(await second, ["a"]);
  assert.equal(shared.size(), 0);
});

test("a read started before a change is not shared with later callers", async () => {
  const shared = createSharedRequests();
  const calls = [];
  const start = (signal) => {
    const call = { ...deferred(), signal };
    calls.push(call);
    return call.promise;
  };
  const before = shared.run("clusters", undefined, start);
  shared.invalidate();
  const after = shared.run("clusters", undefined, start);
  assert.equal(calls.length, 2);
  calls[1].resolve("new");
  calls[0].resolve("old");
  assert.equal(await before, "old");
  assert.equal(await after, "new");
});

test("the shared request stops only when every caller left", async () => {
  const shared = createSharedRequests();
  const calls = [];
  const start = (signal) => {
    const call = { ...deferred(), signal };
    calls.push(call);
    return call.promise;
  };
  const one = new AbortController();
  const two = new AbortController();
  const first = shared.run("faces", one.signal, start);
  const second = shared.run("faces", two.signal, start);
  one.abort();
  await assert.rejects(first, { name: "AbortError" });
  assert.equal(calls[0].signal.aborted, false, "The remaining caller still needs the answer");
  two.abort();
  await assert.rejects(second, { name: "AbortError" });
  assert.equal(calls[0].signal.aborted, true);
  const third = shared.run("faces", undefined, start);
  assert.equal(calls.length, 2, "An aborted request is not joined");
  calls[1].reject(new Error("offline"));
  await assert.rejects(third, /offline/);
  await tick();
});

test("the echo of an own write is skipped once per consumer", () => {
  let now = 1000;
  const echo = createEchoFilter(() => now);
  const write = echo.begin("faces_batch:assign_person");
  now = 1200;
  echo.settle(write, ["list"]);
  now = 1300;
  echo.note("faces_batch:assign_person");
  assert.equal(echo.shouldSkip("list", "faces_batch:assign_person"), true);
  assert.equal(
    echo.shouldSkip("list", "faces_batch:assign_person"),
    false,
    "Only the first echo is skipped",
  );
  assert.equal(
    echo.shouldSkip("suggestions", "faces_batch:assign_person"),
    false,
    "Other consumers still react",
  );
});

test("an echo that arrived during the write is covered by the reload", () => {
  let now = 1000;
  const echo = createEchoFilter(() => now);
  const write = echo.begin("rename_cluster");
  now = 1050;
  echo.note("rename_cluster");
  now = 1100;
  echo.settle(write, ["list"]);
  assert.equal(
    echo.shouldSkip("list", "rename_cluster"),
    false,
    "A later, unrelated change must still reload",
  );
});

test("an expected echo expires", () => {
  let now = 0;
  const echo = createEchoFilter(() => now);
  echo.settle(echo.begin("rename_cluster"), ["list"]);
  now = 10_000;
  assert.equal(echo.shouldSkip("list", "rename_cluster"), false);
});

test("event reasons that leave groups or suggestions unchanged", () => {
  assert.equal(changesGroups("dismiss_person_batch_suggestions"), false);
  assert.equal(changesGroups("accept_person_batch_suggestions"), true);
  assert.equal(changesGroups(undefined), true, "An unknown change reloads");
  assert.equal(changesSuggestions("rename_cluster"), false);
  assert.equal(changesSuggestions("faces_batch:assign_person"), true);
});
