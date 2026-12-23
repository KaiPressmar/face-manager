const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");
const ts = require("../node_modules/typescript");

/** Loads src/utils/api.ts (or a module importing it) in Node; `import.meta.env` and browser globals are stubbed. */
function loadApi(relative = "../src/utils/api.ts") {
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
  const filename = path.resolve(__dirname, relative);
  const loaded = new Module(filename, module);
  loaded.filename = filename;
  loaded.paths = Module._nodeModulePaths(path.dirname(filename));
  const original = Module._extensions[".ts"];
  Module._extensions[".ts"] = compile;
  const resolveTs = Module._resolveFilename;
  Module._resolveFilename = function resolve(request, parent, ...rest) {
    if (request.startsWith(".") && parent?.filename?.endsWith(".ts")) {
      const candidate = path.resolve(path.dirname(parent.filename), `${request}.ts`);
      if (fs.existsSync(candidate)) return candidate;
    }
    return resolveTs.call(this, request, parent, ...rest);
  };
  try {
    compile(loaded, filename);
  } finally {
    Module._resolveFilename = resolveTs;
    if (original) Module._extensions[".ts"] = original;
    else delete Module._extensions[".ts"];
  }
  return loaded.exports;
}

test("a photo payload with a thumbnail version gets a cacheable URL", () => {
  const api = loadApi();
  assert.equal(
    api.imageThumbnailUrl({ id: 7, thumbnail_version: "0123456789abcdef" }),
    "http://test/api/images/7/thumbnail?v=0123456789abcdef",
  );
});

test("photos without a version keep the revalidated URL", () => {
  const api = loadApi();
  assert.equal(api.imageThumbnailUrl(7), "http://test/api/images/7/thumbnail");
  assert.equal(api.imageThumbnailUrl({ id: 7 }), "http://test/api/images/7/thumbnail");
  assert.equal(
    api.imageThumbnailUrl({ id: 7, thumbnail_version: null }),
    "http://test/api/images/7/thumbnail",
  );
});

test("a retry after a failed load still asks the server again", () => {
  const api = loadApi();
  const photo = { id: 7, thumbnail_version: "abc" };
  assert.equal(
    api.imageThumbnailUrl(photo, 123),
    "http://test/api/images/7/thumbnail?v=abc&retry=123",
  );
  assert.notEqual(api.imageThumbnailUrl(photo, 124), api.imageThumbnailUrl(photo, 123));
  assert.equal(api.imageThumbnailUrl(7, 123), "http://test/api/images/7/thumbnail?retry=123");
});

test("a library change keeps the version and still changes the URL", () => {
  const api = loadApi();
  const photo = { id: 7, thumbnail_version: "abc" };
  const before = api.imageThumbnailUrl(photo);
  api.invalidateLibraryMediaUrls();
  assert.equal(api.imageThumbnailUrl(photo), "http://test/api/images/7/thumbnail?v=abc&library=1");
  assert.notEqual(api.imageThumbnailUrl(photo), before);
});

function jsonResponse(headers = {}) {
  return {
    ok: true,
    status: 200,
    headers: new Headers(headers),
    clone() {
      return this;
    },
    json: async () => ({}),
  };
}

test("face crops revalidate until the server names a media token", async () => {
  const api = loadApi();
  assert.equal(api.faceCropUrl(5), "http://test/api/faces/5/crop?v=2&library=0");
  assert.equal(api.faceCropUrl(5, 3), "http://test/api/faces/5/crop?v=2&library=0&retry=3");
  global.fetch = async () => jsonResponse({ "X-Media-Revision": "abcd1234.7.f00" });
  await api.apiFetch("http://test/api/persons");
  assert.equal(api.faceCropUrl(5), "http://test/api/faces/5/crop?m=abcd1234.7.f00");
  assert.equal(api.faceCropUrl(5, 2), "http://test/api/faces/5/crop?m=abcd1234.7.f00&retry=2");
  global.fetch = async () => jsonResponse();
  await api.apiFetch("http://test/api/images/1/file");
  assert.equal(
    api.currentMediaToken(),
    "abcd1234.7.f00",
    "responses without the header keep the token",
  );
});

test("a changed face box reaches the crop URL with the write that made it", async () => {
  const api = loadApi();
  global.fetch = async () => jsonResponse({ "X-Media-Revision": "abcd1234.7.f00" });
  await api.apiFetch("http://test/api/clusters");
  const before = api.faceCropUrl(5);
  global.fetch = async () => jsonResponse({ "X-Media-Revision": "abcd1234.8.f00" });
  await api.apiFetch("http://test/api/images/1/manual-faces", { method: "POST", body: "{}" });
  assert.notEqual(api.faceCropUrl(5), before);
  assert.equal(api.faceCropUrl(5), "http://test/api/faces/5/crop?m=abcd1234.8.f00");
});

test("a response started before a library switch cannot restore the old token", async () => {
  const api = loadApi();
  global.fetch = async () => jsonResponse({ "X-Media-Revision": "old.1.f00" });
  await api.apiFetch("http://test/api/clusters");
  let answer;
  global.fetch = () =>
    new Promise((resolve) => {
      answer = resolve;
    });
  const late = api.apiFetch("http://test/api/clusters");
  api.resetMediaToken();
  assert.equal(api.currentMediaToken(), null);
  assert.equal(api.faceCropUrl(5), "http://test/api/faces/5/crop?v=2&library=0");
  answer(jsonResponse({ "X-Media-Revision": "old.2.f00" }));
  await late;
  assert.equal(api.currentMediaToken(), null);
  global.fetch = async () => jsonResponse({ "X-Media-Revision": "new.1.f00" });
  await api.apiFetch("http://test/api/clusters");
  assert.equal(api.faceCropUrl(5), "http://test/api/faces/5/crop?m=new.1.f00");
});

test("opening another library forgets the media token", async () => {
  const events = loadApi("../src/utils/events.ts");
  const api = require(path.resolve(__dirname, "../src/utils/api.ts"));
  global.fetch = async () => jsonResponse({ "X-Media-Revision": "first.3.f00" });
  await api.apiFetch("http://test/api/clusters");
  events.publishWorkspaceLibraryId("library-a");
  assert.equal(api.currentMediaToken(), "first.3.f00", "the first identity is no switch");
  events.publishWorkspaceLibraryId("library-b");
  assert.equal(api.currentMediaToken(), null);
  assert.equal(api.faceCropUrl(5), "http://test/api/faces/5/crop?v=2&library=1");
});

test("cluster summaries keep the placement hint", async () => {
  const api = loadApi();
  global.fetch = async () => ({
    ...jsonResponse(),
    json: async () => [
      { cluster_id: 1, face_count: 2, person_name: null, placement_pending: true },
      { cluster_id: 2, face_count: 1, person_name: null },
    ],
  });
  const clusters = await api.fetchClusters();
  assert.deepEqual(
    clusters.map((cluster) => cluster.placement_pending),
    [true, undefined],
  );
});
