const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { createApiResource } = load("src/utils/apiResource.ts");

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

function harness(options = {}) {
  const handlers = new Map();
  const calls = [];
  const states = [];
  const resource = createApiResource({
    loader: (signal) => {
      const call = { ...deferred(), signal };
      calls.push(call);
      return call.promise;
    },
    subscribe: (topic, handler) => {
      handlers.set(topic, handler);
      return () => handlers.delete(topic);
    },
    onChange: (state) => states.push(state),
    ...options,
  });
  return { resource, handlers, calls, states, last: () => states[states.length - 1] };
}

test("stale response of an older load is ignored", async () => {
  const h = harness();
  h.resource.start();
  h.resource.reload();
  assert.equal(h.calls[0].signal.aborted, true);
  h.calls[1].resolve("new");
  h.calls[0].resolve("old");
  await tick();
  assert.equal(h.last().data, "new");
  assert.equal(h.last().loading, false);
});

test("response after stop never reaches the state", async () => {
  const h = harness();
  h.resource.start();
  const before = h.states.length;
  h.resource.stop();
  h.calls[0].resolve("late");
  await tick();
  assert.equal(h.states.length, before);
  assert.equal(h.handlers.size, 0);
});

test("topic event reloads and keeps previous data while loading", async () => {
  const h = harness({ topics: ["clusters"] });
  h.resource.start();
  h.calls[0].resolve("a");
  await tick();
  h.handlers.get("clusters")({});
  assert.equal(h.calls.length, 2);
  assert.equal(h.last().loading, true);
  assert.equal(h.last().data, "a");
});

test("shouldReload filters payloads and reset clears data", async () => {
  const h = harness({
    topics: ["clusters"],
    shouldReload: (_topic, p) =>
      p.reason === "database_import" ? "reset" : p.reason === "albums_changed",
  });
  h.resource.start();
  h.calls[0].resolve("a");
  await tick();
  h.handlers.get("clusters")({ reason: "other" });
  assert.equal(h.calls.length, 1);
  h.handlers.get("clusters")({ reason: "database_import" });
  assert.equal(h.calls.length, 2);
  assert.equal(h.last().data, undefined);
});

test("bursts of topic events are coalesced into one reload", async () => {
  const h = harness({ topics: ["clusters", "favorites"], debounceMs: 10 });
  h.resource.start();
  h.calls[0].resolve("a");
  await tick();
  for (let i = 0; i < 5; i += 1) h.handlers.get(i % 2 ? "favorites" : "clusters")({});
  assert.equal(h.calls.length, 1);
  await new Promise((resolve) => setTimeout(resolve, 40));
  assert.equal(h.calls.length, 2);
});

test("a library reset invalidates visible and in-flight data before the debounced reload", async () => {
  const h = harness({
    topics: ["clusters"],
    debounceMs: 10,
    shouldReload: (_topic, payload) => (payload.reason === "database_import" ? "reset" : true),
  });
  h.resource.start({ data: "previous library", error: "", loading: false });
  assert.equal(h.last().data, "previous library");
  h.handlers.get("clusters")({ reason: "database_import" });
  assert.equal(h.calls[0].signal.aborted, true);
  assert.deepEqual(h.last(), { data: undefined, error: "", loading: true });
  assert.equal(h.calls.length, 1);

  h.calls[0].resolve("late previous-library result");
  await Promise.resolve();
  assert.equal(h.last().data, undefined);
  assert.equal(h.calls.length, 1);

  h.handlers.get("clusters")({ reason: "albums_changed" });
  await new Promise((resolve) => setTimeout(resolve, 40));
  assert.equal(h.calls.length, 2);
  assert.equal(h.last().data, undefined);
  h.calls[1].resolve("new library");
  await tick();
  assert.deepEqual(h.last(), { data: "new library", error: "", loading: false });
});

test("pending debounce is cancelled by stop", async () => {
  const h = harness({ topics: ["clusters"], debounceMs: 10 });
  h.resource.start();
  h.handlers.get("clusters")({});
  h.resource.stop();
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(h.calls.length, 1);
});

test("stopping after a library reset leaves no delayed reload", async () => {
  const h = harness({
    topics: ["clusters"],
    debounceMs: 10,
    shouldReload: () => "reset",
  });
  h.resource.start({ data: "previous library", error: "", loading: false });
  h.handlers.get("clusters")({ reason: "database_import" });
  h.resource.stop();
  h.calls[0].resolve("late previous-library result");
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(h.calls.length, 1);
  assert.equal(h.last().data, undefined);
});

test("errors surface their message and the next load clears them", async () => {
  const h = harness();
  h.resource.start();
  h.calls[0].reject(new Error("Die Alben konnten nicht geladen werden."));
  await tick();
  assert.equal(h.last().error, "Die Alben konnten nicht geladen werden.");
  assert.equal(h.last().loading, false);
  h.resource.reload();
  assert.equal(h.last().error, "");
  h.calls[1].reject("boom");
  await tick();
  assert.equal(h.last().error, "Daten konnten nicht geladen werden.");
});

test("aborted failure of a superseded load is not reported", async () => {
  const h = harness();
  h.resource.start();
  h.resource.reload();
  h.calls[0].reject(new Error("aborted"));
  await tick();
  assert.equal(h.last().error, "");
});

// --- api.ts reads: shared in flight (#317 B2) and paged person suggestions (B9) -------------------
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");
const ts = require("../node_modules/typescript");

/** Loads src/utils/api.ts with a stubbed browser and `fetch`; `import.meta.env` is not available in Node. */
function loadApi(fetchImpl) {
  const compile = (loaded, filename) => {
    const source = fs
      .readFileSync(filename, "utf8")
      .replace(/import\.meta\.env/g, "({ DEV: true })");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        esModuleInterop: true,
      },
      fileName: filename,
    });
    loaded._compile(outputText, filename);
  };
  global.window = {
    FACE_MANAGER_API_BASE: "http://test/api",
    location: { origin: "http://test" },
    dispatchEvent() {},
  };
  global.navigator = { platform: "Linux" };
  global.CustomEvent = class CustomEvent {
    constructor(type, init) {
      this.type = type;
      this.detail = init?.detail;
    }
  };
  global.fetch = fetchImpl;
  const filename = path.resolve(__dirname, "../src/utils/api.ts");
  const loaded = new Module(filename, module);
  loaded.filename = filename;
  loaded.paths = Module._nodeModulePaths(path.dirname(filename));
  const original = Module._extensions[".ts"];
  Module._extensions[".ts"] = compile;
  try {
    compile(loaded, filename);
  } finally {
    if (original) Module._extensions[".ts"] = original;
    else delete Module._extensions[".ts"];
  }
  return loaded.exports;
}

function fetchHarness() {
  const calls = [];
  const fetchImpl = (url, init = {}) => {
    const call = {
      url: String(url),
      method: (init.method || "GET").toUpperCase(),
      signal: init.signal,
      ...deferred(),
    };
    calls.push(call);
    return call.promise;
  };
  const respond = (call, body, { status = 200, headers = {} } = {}) =>
    call.resolve(
      new Response(typeof body === "string" ? body : JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json", ...headers },
      }),
    );
  return { calls, fetchImpl, respond };
}

test("reads asked for at the same time share one request; a later read asks again", async () => {
  const h = fetchHarness();
  const api = loadApi(h.fetchImpl);
  const reads = [
    () => api.fetchSettings(),
    () => api.fetchImagePathCleanup(),
    () => api.fetchImportQueue(),
    () => api.fetchUpdateDownloadState(),
    () => api.fetchUnseenReleaseNotes(),
    () => api.checkForUpdates(),
    () => api.fetchImageRenameCandidateCount(),
  ];
  for (const read of reads) {
    const before = h.calls.length;
    const first = read();
    const second = read();
    assert.equal(h.calls.length, before + 1, `one request for ${h.calls[before].url}`);
    h.respond(h.calls[before], { total: 3, jobs: [] });
    assert.deepEqual(await first, await second);
    // Results are not cached: the next read asks the server again.
    void read().catch(() => undefined);
    assert.equal(h.calls.length, before + 2);
    h.respond(h.calls[before + 1], { total: 3, jobs: [] });
  }
});

test("the rename list is shared per query; a forced update check is never shared", async () => {
  const h = fetchHarness();
  const api = loadApi(h.fetchImpl);
  const first = api.fetchImageRenameCandidates({ folders: ["/a"], limit: 10 });
  const same = api.fetchImageRenameCandidates({ folders: ["/a"], limit: 10 });
  const other = api.fetchImageRenameCandidates({ folders: ["/a"], limit: 10, offset: 10 });
  assert.equal(h.calls.length, 2);
  assert.match(h.calls[1].url, /offset=10/);
  h.calls.forEach((call) => h.respond(call, { items: [] }));
  await Promise.all([first, same, other]);

  const forced = [api.checkForUpdates(true), api.checkForUpdates(true)];
  assert.equal(h.calls.length, 4);
  assert.match(h.calls[2].url, /force=true/);
  h.calls.slice(2).forEach((call) => h.respond(call, { available: false }));
  await Promise.all(forced);
});

test("a write between two reads starts a new request for the second read", async () => {
  const h = fetchHarness();
  const api = loadApi(h.fetchImpl);
  const before = api.fetchSettings();
  const write = api.updateSettings ? api.updateSettings({}) : undefined;
  assert.ok(write, "updateSettings exists");
  h.respond(h.calls[1], {});
  await write.catch(() => undefined);
  const after = api.fetchSettings();
  assert.equal(h.calls.filter((call) => call.method === "GET").length, 2);
  h.calls
    .filter((call) => call.method === "GET")
    .forEach((call) => h.respond(call, { theme: "light" }));
  await Promise.all([before, after]);
});

test("one caller leaving does not abort the read the other caller still waits for", async () => {
  const h = fetchHarness();
  const api = loadApi(h.fetchImpl);
  const leaving = new AbortController();
  const left = api.fetchImportQueue(leaving.signal);
  const staying = api.fetchImportQueue();
  leaving.abort();
  await assert.rejects(left, { name: "AbortError" });
  assert.equal(h.calls[0].signal.aborted, false);
  h.respond(h.calls[0], { jobs: [] });
  assert.deepEqual(await staying, { jobs: [] });
});

test("person suggestion pages ask for summaries and read paging headers", async () => {
  const h = fetchHarness();
  const api = loadApi(h.fetchImpl);
  const page = api.fetchPersonSuggestionPage({ personId: 4, limit: 500, cursor: "abc" });
  const url = new URL(h.calls[0].url);
  assert.equal(url.pathname, "/api/person-suggestions");
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    fields: "summary",
    limit: "200",
    person_id: "4",
    cursor: "abc",
  });
  h.respond(
    h.calls[0],
    [
      {
        cluster_id: 1,
        person_id: 4,
        person_name: "Zora",
        proposal_token: "t1",
        preview_face_ids: [1],
      },
      { cluster_id: 2, person_name: "broken" },
    ],
    {
      headers: {
        "X-Person-Suggestions-Total": "3592",
        "X-Person-Suggestions-Generation": "7",
        "X-Person-Suggestions-Next-Cursor": "next",
        "X-Person-Suggestions-Pending": "0",
        "X-Person-Suggestions-Reviewable": "1",
        "X-Assignment-Library-Id": "lib",
      },
    },
  );
  const result = await page;
  assert.deepEqual(
    result.items.map((item) => item.cluster_id),
    [1],
  );
  assert.equal(result.total, 3592);
  assert.equal(result.generation, "7");
  assert.equal(result.nextCursor, "next");
  assert.equal(result.reviewable, true);
  assert.equal(result.libraryId, "lib");

  // An answer without paging headers (an older server) is the whole list.
  const whole = api.fetchPersonSuggestionPage();
  h.respond(h.calls[1], [
    { cluster_id: 5, person_id: 1, proposal_token: "t", preview_face_ids: [], face_ids: [9] },
  ]);
  const read = await whole;
  assert.equal(read.total, 1);
  assert.equal(read.nextCursor, null);
});

test("one suggestion is read with its faces; a missing one is null", async () => {
  const h = fetchHarness();
  const api = loadApi(h.fetchImpl);
  const found = api.fetchPersonSuggestion(12);
  assert.equal(new URL(h.calls[0].url).pathname, "/api/person-suggestions/12");
  h.respond(h.calls[0], {
    cluster_id: 12,
    person_id: 1,
    proposal_token: "t",
    preview_face_ids: [1],
    face_ids: [1, 2],
  });
  assert.deepEqual((await found).face_ids, [1, 2]);
  const missing = api.fetchPersonSuggestion(13);
  h.respond(h.calls[1], { detail: "gone" }, { status: 404 });
  assert.equal(await missing, null);
});

test("archive faces are read in pages with the queue total", async () => {
  const h = fetchHarness();
  const api = loadApi(h.fetchImpl);
  const page = api.fetchFaceReviewGroupFaces("unknown_person", undefined, {
    offset: 500,
    limit: 500,
  });
  const url = new URL(h.calls[0].url);
  assert.equal(url.pathname, "/api/face-review-groups/unknown_person/faces");
  assert.equal(url.searchParams.get("offset"), "500");
  assert.equal(url.searchParams.get("limit"), "500");
  h.respond(h.calls[0], {
    group_key: "unknown_person",
    face_count: 3800,
    total: 3800,
    offset: 500,
    limit: 500,
    faces: [],
  });
  assert.equal((await page).total, 3800);
  const whole = api.fetchFaceReviewGroupFaces("not_face");
  assert.equal(new URL(h.calls[1].url).search, "");
  h.respond(h.calls[1], { group_key: "not_face", face_count: 0, faces: [] });
  assert.equal((await whole).total, undefined);
});
