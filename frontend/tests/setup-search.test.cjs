const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { setupSearch, searchConfigured } = load("src/components/setup/setupSearch.ts");

const disabled = { enabled: false, paused: false };
const active = { enabled: true, paused: false };
const paused = { enabled: true, paused: true };

test("only a successful download can enable a missing search model", async () => {
  for (const success of [true, false]) {
    const calls = [];
    const result = await setupSearch(
      false,
      disabled,
      async () => {
        calls.push("download");
        return success;
      },
      async (patch) => {
        calls.push(patch);
        return true;
      },
      () => true,
    );
    assert.equal(result, success);
    assert.deepEqual(calls, success ? ["download", { enabled: true }] : ["download"]);
  }
});

test("setup reuses installed models and leaves already running indexes alone", async () => {
  for (const [status, patches] of [
    [disabled, [{ enabled: true }]],
    [paused, [{ paused: false }]],
    [active, []],
  ]) {
    const calls = [];
    assert.equal(searchConfigured(false, status), false);
    assert.equal(searchConfigured(true, status), patches.length === 0);
    await setupSearch(
      true,
      status,
      assert.fail,
      async (patch) => {
        calls.push(patch);
        return true;
      },
      () => true,
    );
    assert.deepEqual(calls, patches);
  }
});

test("a library switch during the download prevents activation", async () => {
  await assert.rejects(
    setupSearch(
      false,
      disabled,
      async () => true,
      assert.fail,
      () => false,
    ),
    /Bibliothek/,
  );
});
