const test = require("node:test");
const assert = require("node:assert/strict");
const { filterAlbums } = require("./load-typescript.cjs")("src/utils/albumSearch.ts");

test("album searches combine words with trip dates, independently of creation time", () => {
  const holiday = {
    name: "Sommer",
    journey: { title: "Südtirol", from_date: "2025-08-03", to_date: "2025-08-18" },
  };
  const party = { name: "Straßenfest", created_at: "2025-08-03" };
  const albums = [party, holiday];
  assert.deepEqual(filterAlbums(albums, "2025 SÜDTIROL"), [holiday]);
  assert.deepEqual(filterAlbums(albums, "Sommer 18.08.2025"), [holiday]);
  assert.deepEqual(filterAlbums(albums, "strassen"), [party]);
  assert.deepEqual(filterAlbums(albums, "Sommer 2024"), []);
  assert.deepEqual(filterAlbums(albums, "  "), albums);
});
