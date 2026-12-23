const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { countWithLabel, formatCount } = load("src/utils/germanFormatting.ts");

test("counts use German digit grouping whatever the process locale", () => {
  assert.equal(formatCount(1493), "1.493");
  assert.equal(formatCount(30000), "30.000");
  assert.equal(formatCount(999), "999");
  assert.equal(countWithLabel(1, "Gesicht", "Gesichter"), "1 Gesicht");
  assert.equal(countWithLabel(1493, "Gesicht", "Gesichter"), "1.493 Gesichter");
});
