const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const {
  navigationHash,
  parseNavigationHash,
  workspaceHistoryMarker,
  workspaceHistoryState,
  workspaceSelectionLimited,
  MAX_HISTORY_PHOTO_IDS,
  MAX_NATIVE_FORWARD_ENTRIES,
} = load("src/utils/navigation.ts");

test("all library pages survive reload via hash routes", () => {
  for (const page of ["people", "map", "albums", "renaming", "review", "settings"]) {
    assert.deepEqual(parseNavigationHash(navigationHash({ page })), { page });
  }
  assert.equal(navigationHash({ page: "map" }), "#/weltkarte");
});

test("folder management links carry a source identifier, never a path", () => {
  const overview = { page: "people", manageFolders: true };
  const entry = { ...overview, importSourceId: "a".repeat(32) };
  assert.equal(navigationHash(overview), "#/bilder/ordner");
  assert.deepEqual(parseNavigationHash(navigationHash(overview)), overview);
  assert.equal(navigationHash(entry), `#/bilder/ordner/${entry.importSourceId}`);
  assert.deepEqual(parseNavigationHash(navigationHash(entry)), entry);
  assert.deepEqual(parseNavigationHash("#/bilder/ordner/%2Fprivate%2Ffolder"), overview);
});

test("review and settings deep links preserve their targets", () => {
  for (const target of [
    { page: "review", clusterId: 42 },
    { page: "review", reviewView: "open" },
    { page: "review", reviewView: "suggestions" },
    { page: "review", reviewView: "suggestions", personId: 12 },
    {
      page: "review",
      reviewView: "suggestions",
      personId: 12,
      proposal: { kind: "person", clusterId: 42 },
    },
    { page: "review", reviewView: "people" },
    { page: "review", reviewView: "archive" },
    { page: "review", reviewView: "shared" },
    { page: "review", reviewView: "assignments" },
    { page: "review", reviewView: "assignments", personId: 12 },
    { page: "review", reviewView: "assignments", personId: 12, assignmentCaseId: "a".repeat(64) },
    { page: "review", reviewView: "assignments", assignmentFaceId: 84 },
    { page: "review", reviewView: "assignments", assignmentMode: "weak_pairs" },
    {
      page: "review",
      reviewView: "assignments",
      assignmentMode: "profile_comparisons",
      assignmentCaseId: "case_test",
    },
    {
      page: "review",
      reviewView: "assignments",
      personId: 12,
      assignmentMode: "profile_comparisons",
    },
    { page: "review", groupKey: "unknown_person" },
    { page: "review", groupKey: "not_face" },
    { page: "review", groupKey: "not_face", archiveClusterId: 87 },
    { page: "settings", settingsSection: "dateinamen" },
    { page: "settings", settingsSection: "updates" },
  ])
    assert.deepEqual(parseNavigationHash(navigationHash(target)), target);
});

test("photo map links restore one valid photo ID without embedding its metadata", () => {
  const entry = { page: "map", mapPhotoId: 107 };
  assert.equal(navigationHash(entry), "#/weltkarte/foto/107");
  assert.deepEqual(parseNavigationHash("#/weltkarte/foto/107"), entry);
  assert.deepEqual(parseNavigationHash("#/weltkarte/foto/-1"), { page: "map" });
  assert.deepEqual(parseNavigationHash("#/weltkarte/foto/9007199254740999"), { page: "map" });
});

test("shared review scopes a registered folder without exposing paths or device names", () => {
  const overview = { page: "review", reviewView: "shared" };
  const base = "#/gesichter-pruefen/abgleich";
  for (const id of ["a".repeat(32), "library"]) {
    const scoped = { ...overview, sharedFolderId: id };
    const hash = `${base}/ordner/${id}`;
    assert.equal(navigationHash(scoped), hash);
    assert.deepEqual(parseNavigationHash(hash), scoped);
    assert.deepEqual(parseNavigationHash(hash + "/extra"), overview);
  }
  assert.equal(navigationHash({ ...overview, sharedFolderId: "/private/folder" }), base);
  assert.deepEqual(parseNavigationHash(base + "/ordner/%2Fprivate%2Ffolder"), overview);
  assert.deepEqual(parseNavigationHash(base + "/ordner/new"), overview);
});

test("the legacy map address opens the world map and is rewritten to the current address", () => {
  assert.deepEqual(parseNavigationHash("#/karte"), { page: "map" });
  assert.deepEqual(parseNavigationHash("#/karte/"), { page: "map" });
  assert.deepEqual(parseNavigationHash("#/karte/foto/107"), { page: "map", mapPhotoId: 107 });
  const albumId = "a".repeat(32);
  assert.deepEqual(parseNavigationHash(`#/karte/album/${albumId}`), {
    page: "map",
    mapAlbumId: albumId,
  });
  assert.equal(navigationHash(parseNavigationHash("#/karte/foto/107")), "#/weltkarte/foto/107");
  assert.deepEqual(parseNavigationHash("#/weltkarte/foto/107"), { page: "map", mapPhotoId: 107 });
  // Unknown segments, including object prototype names, still fall back to the photo list.
  assert.deepEqual(parseNavigationHash("#/karten"), { page: "people" });
  assert.deepEqual(parseNavigationHash("#/constructor"), { page: "people" });
});

test("a saved map album draft can open directly without placing draft metadata in the address", () => {
  const albumId = "a".repeat(32);
  const entry = { page: "map", mapAlbumId: albumId, mapAlbumDraft: true };
  const path = `#/weltkarte/album/${albumId}/entwurf`;
  assert.equal(navigationHash(entry), path);
  assert.deepEqual(parseNavigationHash(path), entry);
  assert.deepEqual(parseNavigationHash(path + "/extra"), { page: "map", mapAlbumId: albumId });
  assert.deepEqual(parseNavigationHash("#/weltkarte/album/missing/entwurf"), { page: "map" });
});

test("photo list links can preselect one person by name", () => {
  for (const personName of ["Anna", "Dr. Anna Müller / Schmidt", "100% Ärger #1", "Tante Berta?"]) {
    const entry = { page: "people", personName };
    const hash = navigationHash(entry);
    assert.match(hash, /^#\/bilder\/person\/[^/]+$/);
    assert.deepEqual(parseNavigationHash(hash), entry);
  }
  assert.equal(
    navigationHash({ page: "people", personName: "Anna Schmidt" }),
    "#/bilder/person/Anna%20Schmidt",
  );
  assert.deepEqual(parseNavigationHash("#/bilder/person/%E0%A4%A"), { page: "people" });
  assert.deepEqual(parseNavigationHash("#/bilder/person/"), { page: "people" });
  assert.equal(navigationHash({ page: "people", personName: "" }), "#/bilder");
  // Other photo routes keep priority over the person filter.
  assert.equal(
    navigationHash({ page: "people", importJobId: "a".repeat(32), personName: "Anna" }),
    `#/bilder/import/${"a".repeat(32)}`,
  );
});

test("browser metadata identifies each workspace and bounds durable selection size", () => {
  const ordinary = {
    from_date: "2025-01-01",
    album_id: "a".repeat(32),
    bounds: { west: 0, east: 1, south: 2, north: 3 },
  };
  const route = { page: "people", geoSelection: { ...ordinary, image_ids: [2, 100, 301] } };
  const first = {
    id: "a",
    position: 1,
    generation: 5,
    hasForward: true,
    nativeForwardEntries: ["b"],
  };
  const second = { id: "b", position: 2, generation: 5 };
  const firstState = workspaceHistoryState(route, first);
  const secondState = workspaceHistoryState(route, second);
  assert.deepEqual(workspaceHistoryMarker(firstState), first);
  assert.deepEqual(workspaceHistoryMarker(secondState), second);
  assert.deepEqual(parseNavigationHash(navigationHash(route), firstState), {
    ...route,
    geoSelectionEpoch: first.generation,
  });
  const oversized = {
    page: "people",
    geoSelection: {
      ...ordinary,
      image_ids: Array.from({ length: MAX_HISTORY_PHOTO_IDS + 1 }, (_, index) => index + 1),
    },
  };
  const limitedState = workspaceHistoryState(oversized, second);
  assert.equal(workspaceSelectionLimited(limitedState), true);
  assert.deepEqual(parseNavigationHash(navigationHash(oversized), limitedState), {
    page: "people",
    geoSelection: ordinary,
    geoSelectionEpoch: second.generation,
  });
  assert.equal("geoSelection" in workspaceHistoryState({ page: "people" }, first), false);
  assert.equal(
    workspaceHistoryMarker({ faceManagerWorkspace: { ...first, position: -1 } }),
    undefined,
  );
  assert.equal(
    workspaceHistoryMarker({ faceManagerWorkspace: { ...first, generation: 2.5 } }),
    undefined,
  );
  assert.equal(
    workspaceHistoryMarker({ faceManagerWorkspace: { ...first, hasForward: "true" } }),
    undefined,
  );
  assert.equal(
    workspaceHistoryMarker({ faceManagerWorkspace: { ...first, nativeForwardEntries: [23] } }),
    undefined,
  );
  assert.equal(
    workspaceHistoryMarker({
      faceManagerWorkspace: {
        ...first,
        nativeForwardEntries: Array(MAX_NATIVE_FORWARD_ENTRIES + 1).fill("b"),
      },
    }),
    undefined,
  );
});

test("image selection survives browser history without putting photo IDs in the URL", () => {
  const entry = {
    page: "people",
    geoSelection: { image_ids: [2, 100], from_date: "2025-06-01" },
    geoSelectionEpoch: 3,
  };
  const hash = navigationHash(entry);
  assert.equal(hash, "#/bilder/auswahl");
  assert.deepEqual(parseNavigationHash(hash, entry), entry);
  assert.deepEqual(parseNavigationHash(hash), { page: "people" });
  assert.deepEqual(parseNavigationHash("#/bilder", entry), { page: "people" });
});

test("favorites filter survives browser history state, also without the oversized photo IDs", () => {
  const marker = { id: "f", position: 3, generation: 7 };
  const favorites = {
    page: "people",
    geoSelection: { favorites_only: true, album_id: "a".repeat(32) },
  };
  const state = workspaceHistoryState(favorites, marker);
  assert.equal(state.geoSelection.favorites_only, true);
  assert.deepEqual(parseNavigationHash(navigationHash(favorites), state), {
    ...favorites,
    geoSelectionEpoch: marker.generation,
  });
  const only = { page: "people", geoSelection: { favorites_only: true } };
  assert.deepEqual(parseNavigationHash(navigationHash(only), workspaceHistoryState(only, marker)), {
    ...only,
    geoSelectionEpoch: marker.generation,
  });
  const ids = Array.from({ length: MAX_HISTORY_PHOTO_IDS + 1 }, (_, index) => index + 1);
  const oversized = {
    page: "people",
    geoSelection: { favorites_only: true, image_ids: ids, visual_search: true },
  };
  const limited = workspaceHistoryState(oversized, marker);
  assert.equal(workspaceSelectionLimited(limited), true);
  assert.equal("image_ids" in limited.geoSelection, false);
  assert.deepEqual(parseNavigationHash(navigationHash(oversized), limited), {
    page: "people",
    geoSelection: { favorites_only: true, visual_search: true },
    geoSelectionEpoch: marker.generation,
  });
  const idsOnly = workspaceHistoryState(
    { page: "people", geoSelection: { image_ids: ids } },
    marker,
  );
  assert.equal("geoSelection" in idsOnly, false);
  const bounded = {
    page: "people",
    geoSelection: { favorites_only: true, image_ids: [4, 5], visual_search: "semantic" },
  };
  assert.deepEqual(
    parseNavigationHash(navigationHash(bounded), workspaceHistoryState(bounded, marker)),
    { ...bounded, geoSelectionEpoch: marker.generation },
  );
});

test("malformed group IDs never silently navigate to another group", () => {
  for (const id of ["1oops", "1.5", "-1", "0", "Infinity", "9007199254740992", "1e2", ""]) {
    assert.deepEqual(parseNavigationHash(`#/gesichter-pruefen/gruppe/${id}`), { page: "review" });
    assert.deepEqual(parseNavigationHash(`#/gesichter-pruefen/zuordnungen/gesicht/${id}`), {
      page: "review",
    });
    assert.deepEqual(
      parseNavigationHash(`#/gesichter-pruefen/person/12/vorschlaege/gruppe/${id}`),
      { page: "review", reviewView: "suggestions", personId: 12 },
    );
  }
  assert.deepEqual(parseNavigationHash("#/unknown"), { page: "people" });
});

test("inherited object keys are not application routes", () => {
  for (const name of ["constructor", "__proto__", "toString"]) {
    assert.deepEqual(parseNavigationHash(`#/${name}`), { page: "people" });
  }
});

test("the outlier view is a person-scoped assignment route", () => {
  const entry = {
    page: "review",
    reviewView: "assignments",
    personId: 7,
    assignmentMode: "outliers",
  };
  assert.equal(navigationHash(entry), "#/gesichter-pruefen/person/7/zuordnungen/auffaelligste");
  assert.deepEqual(
    parseNavigationHash("#/gesichter-pruefen/person/7/zuordnungen/auffaelligste"),
    entry,
  );
  // Without a person there is nothing to rank: the general review stays the default.
  assert.equal(
    navigationHash({ page: "review", reviewView: "assignments", assignmentMode: "outliers" }),
    "#/gesichter-pruefen/zuordnungen",
  );
  assert.deepEqual(parseNavigationHash("#/gesichter-pruefen/zuordnungen/auffaelligste"), {
    page: "review",
    reviewView: "assignments",
  });
});

test("a full search result of 200 photos stays durable in history, one more is limited", () => {
  const marker = { id: "s", position: 1, generation: 4 };
  const ids = (count) => Array.from({ length: count }, (_, index) => index + 1);
  const full = { page: "people", geoSelection: { image_ids: ids(200), visual_search: true } };
  const state = workspaceHistoryState(full, marker);
  assert.equal(MAX_HISTORY_PHOTO_IDS, 200);
  assert.equal(workspaceSelectionLimited(state), false);
  assert.deepEqual(state.geoSelection.image_ids, ids(200));
  const over = workspaceHistoryState(
    { page: "people", geoSelection: { image_ids: ids(201), visual_search: true } },
    marker,
  );
  assert.equal(workspaceSelectionLimited(over), true);
  assert.equal("image_ids" in over.geoSelection, false);
});
