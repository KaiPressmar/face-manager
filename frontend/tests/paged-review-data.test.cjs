const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const {
  appendSuggestionPage,
  continueSuggestionList,
  loadSuggestionList,
  withoutSuggestions,
  SUGGESTION_PAGE_SIZE,
} = load("src/utils/personSuggestionPages.ts");
const { loadArchiveFaces, missingArchiveFaces } = load("src/utils/archiveFacePages.ts");

const suggestion = (id, name = `Person ${id}`) => ({
  cluster_id: id,
  person_id: id,
  person_name: name,
  proposal_token: `t${id}`,
  preview_face_ids: [id],
});

/** A server holding `items` in list order, paged by cursor = next index. */
function server(items, { generation = () => "1", library = "lib" } = {}) {
  const requests = [];
  const fetchPage = async ({ limit, cursor }) => {
    requests.push({ limit, cursor });
    const start = cursor ? Number(cursor) : 0;
    const page = items.slice(start, start + limit);
    const next = start + limit < items.length ? String(start + limit) : null;
    return {
      items: page,
      total: items.length,
      generation: generation(),
      nextCursor: next,
      pending: false,
      reviewable: true,
      libraryId: library,
    };
  };
  return { requests, fetchPage };
}

const many = (count) => Array.from({ length: count }, (_, index) => suggestion(index + 1));
const signal = new AbortController().signal;

test("the first load reads one page and keeps the total and cursor", async () => {
  const s = server(many(3592));
  const list = await loadSuggestionList(s.fetchPage, SUGGESTION_PAGE_SIZE, signal);
  assert.equal(list.items.length, 50);
  assert.equal(list.total, 3592);
  assert.equal(list.nextCursor, "50");
  assert.deepEqual(s.requests, [{ limit: 50, cursor: undefined }]);
});

test("loading everything uses the largest pages and reaches the end of the alphabet", async () => {
  const items = many(450);
  items[449] = suggestion(450, "Zora Zuletzt");
  const s = server(items);
  const list = await loadSuggestionList(s.fetchPage, Infinity, signal);
  assert.equal(list.items.length, 450);
  assert.equal(list.nextCursor, null);
  assert.equal(list.items.at(-1).person_name, "Zora Zuletzt");
  assert.deepEqual(
    s.requests.map((request) => request.limit),
    [200, 200, 200],
  );
});

test("a reload reads as many suggestions as were shown", async () => {
  const s = server(many(500));
  const list = await loadSuggestionList(s.fetchPage, 120, signal);
  assert.equal(list.items.length, 120);
  assert.deepEqual(
    s.requests.map((request) => request.limit),
    [120],
  );
});

test("continuing appends the next page; a changed generation starts over", async () => {
  let generation = "1";
  const s = server(many(200), { generation: () => generation });
  const first = await loadSuggestionList(s.fetchPage, 50, signal);
  const second = await continueSuggestionList(s.fetchPage, first, 100, signal);
  assert.equal(second.items.length, 100);
  assert.equal(s.requests[1].cursor, "50");
  generation = "2";
  const third = await continueSuggestionList(s.fetchPage, second, 150, signal);
  assert.equal(third.generation, "2");
  assert.equal(third.items.length, 150);
  assert.deepEqual(
    third.items.map((item) => item.cluster_id),
    many(150).map((item) => item.cluster_id),
  );
  assert.equal(s.requests.at(-1).cursor, undefined, "the changed list is read from its start");
});

test("a list that keeps changing stops after a few restarts instead of looping", async () => {
  let generation = 0;
  const s = server(many(300), { generation: () => String(generation++) });
  const list = await loadSuggestionList(s.fetchPage, Infinity, signal);
  assert.ok(s.requests.length < 12);
  assert.equal(list.nextCursor, null);
});

test("a suggestion listed twice after a rename keeps one place with the newer data", () => {
  const merged = appendSuggestionPage(
    [suggestion(1, "Anna"), suggestion(2, "Bert")],
    [suggestion(1, "Zoe"), suggestion(3)],
  );
  assert.deepEqual(
    merged.map((item) => [item.cluster_id, item.person_name]),
    [
      [1, "Zoe"],
      [2, "Bert"],
      [3, "Person 3"],
    ],
  );
});

test("decided suggestions leave the list and its total", () => {
  const list = {
    items: many(3),
    total: 10,
    generation: "1",
    libraryId: "lib",
    nextCursor: "3",
    pending: false,
  };
  const next = withoutSuggestions(list, (item) => item.cluster_id !== 2);
  assert.deepEqual(
    next.items.map((item) => item.cluster_id),
    [1, 3],
  );
  assert.equal(next.total, 9);
  assert.equal(
    withoutSuggestions(list, () => true),
    list,
  );
});

const face = (id) => ({
  id,
  image_id: id,
  cluster_id: id % 7,
  bbox_x: 0,
  bbox_y: 0,
  bbox_w: 1,
  bbox_h: 1,
});

function archive(total, { paged = true } = {}) {
  const faces = Array.from({ length: total }, (_, index) => face(index + 1));
  const requests = [];
  const fetchPage = async ({ offset, limit }) => {
    requests.push({ offset, limit });
    const base = {
      group_key: "unknown_person",
      label: "Unbekannte Personen",
      face_count: total,
      cluster_count: 1,
    };
    return paged
      ? { ...base, faces: faces.slice(offset, offset + limit), total }
      : { ...base, faces };
  };
  return { requests, fetchPage, faces };
}

test("archive queues load 500 faces at first and more on request", async () => {
  const a = archive(3800);
  const first = await loadArchiveFaces(a.fetchPage, null, 500, 500);
  assert.equal(first.faces.length, 500);
  assert.equal(missingArchiveFaces(first), 3300);
  const more = await loadArchiveFaces(a.fetchPage, first, 1000, 500);
  assert.equal(more.faces.length, 1000);
  assert.deepEqual(a.requests, [
    { offset: 0, limit: 500 },
    { offset: 500, limit: 500 },
  ]);
  const reload = await loadArchiveFaces(a.fetchPage, null, 1000, 500);
  assert.equal(reload.faces.length, 1000, "a reload reads as many faces as were shown");
});

test("a server without paging answers with the whole archive queue", async () => {
  const a = archive(30, { paged: false });
  const details = await loadArchiveFaces(a.fetchPage, null, 500, 500);
  assert.equal(details.faces.length, 30);
  assert.equal(missingArchiveFaces(details), 0);
});

test("faces that moved to the next page after a change are listed once", async () => {
  const a = archive(1000);
  const first = await loadArchiveFaces(a.fetchPage, null, 500, 500);
  a.faces.splice(0, 10);
  const more = await loadArchiveFaces(a.fetchPage, first, 1000, 500);
  assert.equal(new Set(more.faces.map((item) => item.id)).size, more.faces.length);
  assert.equal(more.faces.length, 990);
});
