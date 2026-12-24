const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { positionPhotos, photosInWindow, GROUP_HEADER_HEIGHT, CARD_GAP } = load(
  "src/components/people/photoGridLayout.ts",
  (source) =>
    source.replace(
      /^import .* from "..\/..\/utils\/api";/m,
      "const imageThumbnailUrl = image => image.image_path;",
    ),
);

const photos = [
  "2025-03-01T00:01:00+12:00",
  "2025-03-01T00:00:00",
  "2025-02-28",
  "2024-12-30",
  null,
  null,
].map((created_at, id) => ({
  id,
  created_at,
  directory: id < 3 ? "/a" : "/b",
  image_width: 100,
  image_height: id === 1 ? 250 : 100,
}));
const layout = (grouping, items = photos) => positionPhotos(items, 206, 2, new Map(), grouping);
const headings = (grouping) =>
  Array.from(layout(grouping).byId.values(), (photo) => photo.heading).filter(Boolean);

test("grouping follows the listed file dates without time zone conversion or reordering", () => {
  assert.deepEqual(headings(), []);
  assert.equal(layout().byId.get(0).top, 0);
  assert.deepEqual(headings("year"), ["2025", "2024", "Ohne Datum"]);
  assert.deepEqual(headings("month"), ["März 2025", "Februar 2025", "Dezember 2024", "Ohne Datum"]);
  assert.deepEqual(headings("day"), [
    "1. März 2025",
    "28. Februar 2025",
    "30. Dezember 2024",
    "Ohne Datum",
  ]);
  assert.deepEqual(headings("folder"), ["/a", "/b"]);
});

test("each header clears every column and is windowed with the first card", () => {
  const { columns, byId } = layout("year");
  const next = byId.get(3);
  assert.equal(next.column, 0);
  const headerTop = byId.get(1).bottom + CARD_GAP;
  assert.equal(next.top, headerTop + GROUP_HEADER_HEIGHT);
  assert.deepEqual(photosInWindow(columns, headerTop, headerTop + 1), [next]);
  assert.equal(byId.get(4).top, byId.get(5).top);
});

test("appending a page continues the last group without another heading", () => {
  const first = layout("month", photos.slice(0, 1));
  const full = layout("month");
  assert.deepEqual(first.byId.get(0), full.byId.get(0));
  assert.equal(full.byId.get(1).heading, undefined);
  assert.equal(full.byId.get(1).column, 1);
});
