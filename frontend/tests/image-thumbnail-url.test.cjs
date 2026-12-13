const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const ts = require('../node_modules/typescript');

/** Loads src/utils/api.ts in Node; `import.meta.env` and the browser globals are stubbed. */
function loadApi() {
  const compile = (loaded, filename) => {
    const source = fs.readFileSync(filename, 'utf8').replace(/import\.meta\.env/g, '({ DEV: true })');
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
      fileName: filename,
    });
    loaded._compile(outputText, filename);
  };
  global.window = { FACE_MANAGER_API_BASE: 'http://test/api', location: { origin: 'http://test' }, dispatchEvent() {} };
  global.navigator = { platform: 'Linux' };
  const filename = path.resolve(__dirname, '../src/utils/api.ts');
  const loaded = new Module(filename, module);
  loaded.filename = filename;
  loaded.paths = Module._nodeModulePaths(path.dirname(filename));
  const original = Module._extensions['.ts'];
  Module._extensions['.ts'] = compile;
  try {
    compile(loaded, filename);
  } finally {
    if (original) Module._extensions['.ts'] = original;
    else delete Module._extensions['.ts'];
  }
  return loaded.exports;
}

test('a photo payload with a thumbnail version gets a cacheable URL', () => {
  const api = loadApi();
  assert.equal(api.imageThumbnailUrl({ id: 7, thumbnail_version: '0123456789abcdef' }),
    'http://test/api/images/7/thumbnail?v=0123456789abcdef');
});

test('photos without a version keep the revalidated URL', () => {
  const api = loadApi();
  assert.equal(api.imageThumbnailUrl(7), 'http://test/api/images/7/thumbnail');
  assert.equal(api.imageThumbnailUrl({ id: 7 }), 'http://test/api/images/7/thumbnail');
  assert.equal(api.imageThumbnailUrl({ id: 7, thumbnail_version: null }), 'http://test/api/images/7/thumbnail');
});

test('a retry after a failed load still asks the server again', () => {
  const api = loadApi();
  const photo = { id: 7, thumbnail_version: 'abc' };
  assert.equal(api.imageThumbnailUrl(photo, 123), 'http://test/api/images/7/thumbnail?v=abc&retry=123');
  assert.notEqual(api.imageThumbnailUrl(photo, 124), api.imageThumbnailUrl(photo, 123));
  assert.equal(api.imageThumbnailUrl(7, 123), 'http://test/api/images/7/thumbnail?retry=123');
});

test('a library change keeps the version and still changes the URL', () => {
  const api = loadApi();
  const photo = { id: 7, thumbnail_version: 'abc' };
  const before = api.imageThumbnailUrl(photo);
  api.invalidateLibraryMediaUrls();
  assert.equal(api.imageThumbnailUrl(photo), 'http://test/api/images/7/thumbnail?v=abc&library=1');
  assert.notEqual(api.imageThumbnailUrl(photo), before);
});
