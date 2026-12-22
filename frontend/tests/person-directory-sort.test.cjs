const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const sort = load("src/components/clusters/personDirectorySort.ts");

const storage = (initial = {}) => {
  const values = { ...initial };
  return {
    getItem: (key) => values[key] ?? null,
    setItem: (key, value) => {
      values[key] = value;
    },
    values,
  };
};

test("the directory sorts by name unless the session remembered another valid order", () => {
  assert.equal(sort.readDirectorySort(undefined), "name");
  assert.equal(sort.readDirectorySort(storage()), "name");
  assert.equal(
    sort.readDirectorySort(storage({ [sort.DIRECTORY_SORT_STORAGE_KEY]: "faces" })),
    "faces",
  );
  assert.equal(
    sort.readDirectorySort(storage({ [sort.DIRECTORY_SORT_STORAGE_KEY]: "random" })),
    "name",
  );
  const blocked = {
    getItem() {
      throw new Error("blocked");
    },
    setItem() {
      throw new Error("blocked");
    },
  };
  assert.equal(sort.readDirectorySort(blocked), "name");
  assert.doesNotThrow(() => sort.writeDirectorySort(blocked, "faces"));
});

test("a chosen order is written to the session and only a non-default order is sent to the server", () => {
  const store = storage();
  sort.writeDirectorySort(store, "faces");
  assert.equal(store.values[sort.DIRECTORY_SORT_STORAGE_KEY], "faces");
  assert.equal(sort.directorySortParam("faces"), "faces");
  assert.equal(sort.directorySortParam("name"), undefined);
  assert.deepEqual(
    sort.DIRECTORY_SORTS.map((option) => option.label),
    ["Name", "Anzahl Gesichter"],
  );
  assert.equal(sort.isDirectorySort("faces"), true);
  assert.equal(sort.isDirectorySort("photos"), false);
});
