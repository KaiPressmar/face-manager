const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");

globalThis.window = Object.assign(new EventTarget(), {
  FACE_MANAGER_API_BASE: "http://test/api",
  location: { origin: "http://test" },
});
const { apiFetch, LIBRARY_BUSY_RETRY_EVENT, previewPersonName } = load(
  "src/utils/api.ts",
  (source) => source.replace(/import\.meta\.env/g, "({ DEV: true })"),
);
const writeUrl = "http://test/api/faces/batch";

function trackRetries(t) {
  const events = [];
  const first = Promise.withResolvers();
  const track = ({ detail }) => {
    events.push(detail);
    first.resolve(detail);
  };
  window.addEventListener(LIBRARY_BUSY_RETRY_EVENT, track);
  t.after(() => window.removeEventListener(LIBRARY_BUSY_RETRY_EVENT, track));
  return { events, first: first.promise };
}

function mockBusyThen(t, retry) {
  const calledAgain = Promise.withResolvers();
  const fetch = t.mock.method(globalThis, "fetch", async (_url, { signal }) => {
    if (fetch.mock.callCount() === 0)
      return Response.json({}, { status: 503, headers: { "Retry-After": "0" } });
    calledAgain.resolve();
    return retry(signal);
  });
  return { fetch, calledAgain: calledAgain.promise };
}

const completion = (ok) => ({ attempt: 0, delayMs: 0, settled: { ok } });

for (const status of [200, 500]) {
  test(`an announced busy retry settles once on HTTP ${status}`, async (t) => {
    t.mock.timers.enable({ apis: ["setTimeout"] });
    const tracking = trackRetries(t);
    mockBusyThen(t, () => Response.json({}, { status }));
    const request = apiFetch(writeUrl, { method: "POST" });
    const retry = await tracking.first;
    assert.equal(retry.attempt, 1);
    assert.deepEqual(tracking.events, [retry]);
    t.mock.timers.tick(retry.delayMs);
    assert.equal((await request).status, status);
    assert.deepEqual(tracking.events, [retry, completion(status === 200)]);
  });
}

test("a network rejection during the retry settles without swallowing the error", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const tracking = trackRetries(t);
  const failure = new TypeError("Network unavailable");
  mockBusyThen(t, () => Promise.reject(failure));
  const rejected = assert.rejects(
    apiFetch(writeUrl, { method: "POST" }),
    (error) => error === failure,
  );
  const retry = await tracking.first;
  t.mock.timers.tick(retry.delayMs);
  await rejected;
  assert.deepEqual(tracking.events, [retry, completion(false)]);
});

for (const abortDuring of ["wait", "retry"]) {
  test(`aborting during the busy ${abortDuring} settles the announcement once`, async (t) => {
    t.mock.timers.enable({ apis: ["setTimeout"] });
    const tracking = trackRetries(t);
    const { fetch, calledAgain } = mockBusyThen(
      t,
      (signal) =>
        new Promise((_resolve, reject) => {
          signal.addEventListener("abort", () => reject(signal.reason), { once: true });
        }),
    );
    const controller = new AbortController();
    const rejected = assert.rejects(
      apiFetch(writeUrl, { method: "POST", signal: controller.signal }),
      { name: "AbortError" },
    );
    const retry = await tracking.first;
    if (abortDuring === "retry") {
      t.mock.timers.tick(retry.delayMs);
      await calledAgain;
    }
    controller.abort();
    await rejected;
    assert.equal(fetch.mock.callCount(), abortDuring === "wait" ? 1 : 2);
    assert.deepEqual(tracking.events, [retry, completion(false)]);
  });
}

test("a first attempt that did not start a retry never settles a retry notice", async (t) => {
  const tracking = trackRetries(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({}));
  assert.equal((await apiFetch(writeUrl, { method: "POST" })).status, 200);
  fetch.mock.mockImplementation(async () => {
    throw new TypeError("Network unavailable");
  });
  await assert.rejects(apiFetch(writeUrl, { method: "POST" }), TypeError);
  assert.deepEqual(tracking.events, []);
});

test("name previews keep valid conflict and affected rows in server order", async (t) => {
  const conflict = { id: 2, name: "Ada Beispiel" };
  const first = { id: 5, name: "Ben Beispiel", label_before: "Ben", label_after: "Ben B." };
  const second = { id: 3, name: "Ben Zweit", label_before: "Ben", label_after: "Ben Z." };
  t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(url, "http://test/api/persons/name-preview");
    assert.equal(init.method, "POST");
    assert.deepEqual(JSON.parse(init.body), { person_id: 1, nickname: null });
    return Response.json({
      label: "Ada",
      name_conflict: conflict,
      affected: [
        null,
        first,
        { ...second, id: "3" },
        { ...second, name: [] },
        second,
        { ...second, label_after: false },
      ],
    });
  });
  assert.deepEqual(await previewPersonName({ personId: 1, nickname: null }), {
    label: "Ada",
    name_conflict: conflict,
    affected: [first, second],
  });
});

test("name previews ignore malformed fields and non-object payloads", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ label: 42, name_conflict: { id: 2, name: null }, affected: {} }),
  );
  const empty = { label: "", name_conflict: null, affected: [] };
  assert.deepEqual(await previewPersonName({}), empty);
  fetch.mock.mockImplementation(async () => Response.json(null));
  assert.deepEqual(await previewPersonName({}), empty);
});
