const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const {
  actionTargets,
  assignmentOrigin,
  countFlagged,
  flaggedSummary,
  focusAfterRemoval,
  groupBySuggestion,
  isFlagged,
  keyBelongsToControl,
  moveFocus,
  outlierBadge,
  outlierFeedback,
  outlierKeyAction,
  protectedWarning,
  pruneSelection,
  selectableIds,
  toggleSelection,
} = load("src/utils/personOutliers.ts");

const face = (id, extra = {}) => ({
  face_id: id,
  image_id: id * 10,
  cluster_id: 1,
  score: 1 - id / 100,
  reason: "Weit vom typischen Aussehen",
  reason_code: "atypical",
  suggested_person_id: null,
  suggested_person_name: null,
  related_person_id: null,
  provenance: "automatic",
  is_manual: false,
  is_confirmed: false,
  ...extra,
});
const items = [
  face(1, { reason_code: "other_person", suggested_person_id: 5, suggested_person_name: "Anna" }),
  face(2, {
    reason_code: "closer_to_other",
    suggested_person_id: 5,
    suggested_person_name: "Anna",
    is_manual: true,
    provenance: "manual",
  }),
  face(3, {
    suggested_person_id: 6,
    suggested_person_name: "Ben",
    is_confirmed: true,
    provenance: "accepted",
  }),
  face(4),
];

test("faces another person is close to count as flagged", () => {
  assert.deepEqual(items.map(isFlagged), [true, true, false, false]);
  assert.equal(countFlagged(items), 2);
  assert.equal(
    flaggedSummary(0, 4),
    "Kein Gesicht fällt durch große Ähnlichkeit mit einer anderen Person auf.",
  );
  assert.equal(flaggedSummary(1, 4), "1 Gesicht ähnelt eher einer anderen Person.");
  assert.equal(flaggedSummary(2, 4), "2 Gesichter ähneln eher einer anderen Person.");
  assert.equal(flaggedSummary(0, 0), "");
});

test('manual and confirmed faces are badged and never part of "select all"', () => {
  assert.equal(outlierBadge(items[0]), undefined);
  assert.equal(outlierBadge(items[1]), "Manuell");
  assert.equal(outlierBadge(items[2]), "Bestätigt");
  assert.equal(outlierBadge({ is_manual: true, is_confirmed: true }), "Bestätigt");
  assert.deepEqual(selectableIds(items), [1, 4]);
});

test("the stored assignment origin is derived from the provenance", () => {
  assert.equal(assignmentOrigin({ provenance: "accepted" }), "confirmed");
  assert.equal(assignmentOrigin({ provenance: "manual" }), "manual");
  assert.equal(assignmentOrigin({ provenance: "automatic" }), "automatic");
  assert.equal(assignmentOrigin({ provenance: null }), "unknown");
});

test("selection toggles without mutating and forgets faces that left the list", () => {
  const none = new Set();
  const one = toggleSelection(none, 1);
  assert.deepEqual([...one], [1]);
  assert.equal(none.size, 0);
  assert.equal(toggleSelection(one, 1, true), one);
  assert.deepEqual([...toggleSelection(one, 1)], []);
  const pruned = pruneSelection(new Set([1, 2, 9]), items);
  assert.deepEqual([...pruned], [1, 2]);
  const same = new Set([1]);
  assert.equal(pruneSelection(same, items), same);
});

test("actions use the selection, or the focused face when nothing is selected", () => {
  assert.deepEqual(
    actionTargets(items, new Set([4, 1]), 2).map((item) => item.face_id),
    [1, 4],
  );
  assert.deepEqual(
    actionTargets(items, new Set(), 2).map((item) => item.face_id),
    [2],
  );
  assert.deepEqual(actionTargets(items, new Set(), 99), []);
});

test("faces with a suggestion are grouped by the suggested person", () => {
  const groups = groupBySuggestion(items);
  assert.deepEqual(
    groups.map((group) => [
      group.personId,
      group.personName,
      group.faces.map((item) => item.face_id),
    ]),
    [
      [5, "Anna", [1, 2]],
      [6, "Ben", [3]],
    ],
  );
});

test("J and K move the focus and stop at the ends", () => {
  assert.equal(moveFocus(items, undefined, 1), 1);
  assert.equal(moveFocus(items, undefined, -1), 4);
  assert.equal(moveFocus(items, 2, 1), 3);
  assert.equal(moveFocus(items, 4, 1), 4);
  assert.equal(moveFocus(items, 1, -1), 1);
  assert.equal(moveFocus([], 1, 1), undefined);
});

test("after a move the focus goes to the next remaining face, then the previous one", () => {
  assert.equal(focusAfterRemoval(items, new Set([2]), 2), 3);
  assert.equal(focusAfterRemoval(items, new Set([4]), 4), 3);
  assert.equal(focusAfterRemoval(items, new Set([3, 4]), 3), 2);
  assert.equal(focusAfterRemoval(items, new Set([1]), 3), 3);
  assert.equal(focusAfterRemoval(items, new Set([1, 2, 3, 4]), 1), undefined);
});

test("keys map to actions and leave browser shortcuts alone", () => {
  assert.deepEqual(outlierKeyAction({ key: "j" }), { type: "focus", delta: 1 });
  assert.deepEqual(outlierKeyAction({ key: "K" }), { type: "focus", delta: -1 });
  assert.deepEqual(outlierKeyAction({ key: " " }), { type: "toggle" });
  assert.deepEqual(outlierKeyAction({ key: "m" }), { type: "move" });
  assert.deepEqual(outlierKeyAction({ key: "R" }), { type: "remove" });
  assert.deepEqual(outlierKeyAction({ key: "Enter" }), { type: "open" });
  assert.deepEqual(outlierKeyAction({ key: "Escape" }), { type: "clear" });
  assert.equal(outlierKeyAction({ key: "r", ctrlKey: true }), undefined);
  assert.equal(outlierKeyAction({ key: "m", metaKey: true }), undefined);
  assert.equal(outlierKeyAction({ key: "x" }), undefined);
});

test("space and enter keep their meaning on controls; text fields keep every key", () => {
  assert.equal(keyBelongsToControl({ type: "toggle" }, true, false), true);
  assert.equal(keyBelongsToControl({ type: "open" }, true, false), true);
  assert.equal(keyBelongsToControl({ type: "remove" }, true, false), false);
  assert.equal(keyBelongsToControl({ type: "toggle" }, false, false), false);
  assert.equal(keyBelongsToControl({ type: "remove" }, false, true), true);
});

test("feedback and the warning for decided faces read as German sentences", () => {
  assert.equal(outlierFeedback("move", 1, "Anna"), "1 Gesicht zu „Anna“ verschoben.");
  assert.equal(outlierFeedback("assign", 3, "Anna"), "3 Gesichter zu „Anna“ verschoben.");
  assert.equal(
    outlierFeedback("remove", 2),
    "2 Gesichter aus der Person entfernt. Sie liegen jetzt unter „Ohne Namen“.",
  );
  assert.equal(outlierFeedback("not_face", 1), "1 Gesicht als „Kein Gesicht“ aussortiert.");
  assert.equal(protectedWarning([items[0], items[3]]), undefined);
  assert.equal(
    protectedWarning([items[1]]),
    "Dieses Gesicht hast du selbst zugeordnet oder bestätigt.",
  );
  assert.equal(
    protectedWarning([items[1], items[2], items[0]]),
    "2 dieser Gesichter hast du selbst zugeordnet oder bestätigt.",
  );
});

const {
  chunk,
  confirmedWarning,
  foreignGroupSummary,
  groupOutgrowsCore,
  groupTargets,
  visibleGroup,
  visibleGroups,
  withoutGroupFaces,
  GROUP_SIZE_HINT,
  REVIEW_BATCH_LIMIT,
} = load("src/utils/personOutliers.ts");

const group = (extra = {}) => ({
  group_id: "g1",
  cluster_ids: [3],
  face_count: 3,
  face_ids: [10, 11, 12],
  preview_face_ids: [10, 11],
  faces: [
    {
      face_id: 10,
      image_id: 100,
      cluster_id: 3,
      provenance: "manual",
      is_manual: true,
      is_confirmed: false,
    },
    {
      face_id: 11,
      image_id: 110,
      cluster_id: 3,
      provenance: "accepted",
      is_manual: false,
      is_confirmed: true,
    },
    {
      face_id: 12,
      image_id: 120,
      cluster_id: 3,
      provenance: null,
      is_manual: false,
      is_confirmed: false,
    },
  ],
  distance_to_core: 0.7,
  core_face_count: 2,
  nearest_other_person_id: 5,
  nearest_other_person_name: "Anna",
  suggested_person_id: 5,
  suggested_person_name: "Anna",
  contains_confirmed: true,
  confirmed_face_count: 1,
  contains_manual: true,
  manual_face_count: 1,
  reason: "Gruppe passt nicht zu den übrigen Gesichtern",
  reason_code: "foreign_group",
  ...extra,
});

test("foreign groups count as flagged and carry their own reason code", () => {
  assert.equal(isFlagged({ reason_code: "foreign_group" }), true);
});

test("group faces become correction targets with the stored provenance", () => {
  const targets = groupTargets(group(), new Set());
  assert.deepEqual(
    targets.map((item) => [item.face_id, assignmentOrigin(item), item.is_confirmed]),
    [
      [10, "manual", false],
      [11, "confirmed", true],
      [12, "unknown", false],
    ],
  );
  assert.equal(targets[0].suggested_person_id, 5);
  assert.deepEqual(
    groupTargets(group(), new Set([11])).map((item) => item.face_id),
    [10, 12],
  );
});

test("only confirmed references need a question for a group; manual faces do not", () => {
  assert.equal(confirmedWarning(groupTargets(group(), new Set([11]))), undefined);
  assert.equal(
    confirmedWarning(groupTargets(group(), new Set())),
    "Eines dieser Gesichter hast du als Referenz der Person bestätigt.",
  );
  assert.equal(
    confirmedWarning([{ is_confirmed: true }, { is_confirmed: true }]),
    "2 dieser Gesichter hast du als Referenz der Person bestätigt.",
  );
});

test("a group shrinks as its faces leave and disappears when empty", () => {
  const shrunk = visibleGroup(group(), new Set([10]));
  assert.equal(shrunk.face_count, 2);
  assert.deepEqual(shrunk.face_ids, [11, 12]);
  assert.deepEqual(shrunk.preview_face_ids, [11]);
  assert.equal(shrunk.contains_manual, false);
  assert.equal(shrunk.contains_confirmed, true);
  const untouched = group();
  assert.equal(visibleGroup(untouched, new Set([99])), untouched);
  assert.equal(visibleGroup(untouched, new Set([10, 11, 12])), null);
  assert.deepEqual(
    visibleGroups([untouched, group({ group_id: "g2" })], new Set([10, 11, 12])).length,
    0,
  );
});

test("a group larger than the rest of the person gets the hint", () => {
  assert.equal(groupOutgrowsCore(group({ face_count: 3, core_face_count: 2 })), true);
  assert.equal(groupOutgrowsCore(group({ face_count: 2, core_face_count: 2 })), false);
  assert.equal(
    GROUP_SIZE_HINT,
    "Diese Gruppe ist größer als der Rest – prüfe, welche Seite richtig ist.",
  );
});

test("the overview prefers the foreign-group signal", () => {
  assert.equal(
    foreignGroupSummary(1, 160, "Clara"),
    "1 Gruppe mit 160 Gesichtern passt nicht zu Clara",
  );
  assert.equal(
    foreignGroupSummary(2, 12, "Clara"),
    "2 Gruppen mit 12 Gesichtern passen nicht zu Clara",
  );
  assert.equal(foreignGroupSummary(1, 1, "Clara"), "1 Gruppe mit 1 Gesicht passt nicht zu Clara");
  assert.equal(foreignGroupSummary(0, 0, "Clara"), "");
});

test("faces of groups are listed apart and large changes are split", () => {
  assert.deepEqual(
    withoutGroupFaces(items, [group({ face_ids: [1, 3] })]).map((item) => item.face_id),
    [2, 4],
  );
  assert.equal(withoutGroupFaces(items, []).length, 4);
  assert.deepEqual(chunk([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]);
  assert.deepEqual(chunk([], 2), []);
  assert.equal(REVIEW_BATCH_LIMIT, 200);
});

// ------------------------------------------------- guessed core and two-phase publication (#294-7, #317)

const core = load("src/utils/personOutlierCore.ts");

const groupFace = (id, extra = {}) => ({
  face_id: id,
  image_id: id * 10,
  cluster_id: 7,
  provenance: "automatic",
  is_manual: false,
  is_confirmed: false,
  can_confirm: true,
  ...extra,
});

test("„Das ist …“ takes at most twelve central faces and never one a decision rules out", () => {
  const faces = [
    groupFace(1, { is_confirmed: true, provenance: "accepted" }),
    groupFace(2, { can_confirm: false }),
    ...Array.from({ length: 14 }, (_, index) => groupFace(10 + index)),
    groupFace(99, { can_confirm: undefined }),
  ];
  const picked = core.referenceCandidates(faces);
  assert.equal(core.REFERENCE_CONFIRM_LIMIT, 12);
  assert.deepEqual(
    picked.map((face) => face.face_id),
    Array.from({ length: 12 }, (_, index) => 10 + index),
  );
  assert.deepEqual(core.referenceCandidates(faces.slice(0, 2)), []);
  assert.deepEqual(
    core.referenceCandidates(faces, 2).map((face) => face.face_id),
    [10, 11],
  );
});

test("the confirmed faces carry what the endpoint compares before it writes", () => {
  const faces = [
    groupFace(3),
    groupFace(4, { provenance: null, is_manual: true }),
    groupFace(5, { provenance: "accepted", cluster_id: null }),
  ];
  assert.deepEqual(core.referenceFaces(faces, { id: 2, name: "Anna" }), [
    {
      face_id: 3,
      image_id: 30,
      cluster_id: 7,
      person_id: 2,
      person_name: "Anna",
      review_status: "active",
      assignment_origin: "automatic",
      is_trusted: false,
    },
    {
      face_id: 4,
      image_id: 40,
      cluster_id: 7,
      person_id: 2,
      person_name: "Anna",
      review_status: "active",
      assignment_origin: "manual",
      is_trusted: false,
    },
    {
      face_id: 5,
      image_id: 50,
      cluster_id: null,
      person_id: 2,
      person_name: "Anna",
      review_status: "active",
      assignment_origin: "confirmed",
      is_trusted: false,
    },
  ]);
});

test("the core counts as a guess only while no face of the person is confirmed", () => {
  const guessed = { face_count: 14, confirmed: false, confirmed_face_count: 0, preview_faces: [] };
  assert.equal(core.coreIsGuess(guessed, [{ contains_confirmed: false }]), true);
  assert.equal(core.coreIsGuess({ ...guessed, confirmed: true }, []), false);
  assert.equal(core.coreIsGuess({ ...guessed, confirmed_face_count: 2 }, []), false);
  assert.equal(core.coreIsGuess(guessed, [{ contains_confirmed: true }]), false);
  assert.equal(core.coreIsGuess(null, []), false);
  assert.equal(core.coreIsGuess(undefined, []), false);
  assert.equal(core.hintEmphasised([{ larger_than_core: false }, {}]), false);
  assert.equal(core.hintEmphasised([{ larger_than_core: true }]), true);
});

test("core texts are German with typographic quotes", () => {
  assert.equal(
    core.coreHint("Anna", { face_count: 14 }),
    "Für Anna ist noch kein Gesicht als Referenz bestätigt. Als typisch gilt deshalb die größte Gruppe (14 Gesichter, Beispiele unten). " +
      "Zeigt sie jemand anderen, bestätige die richtige Gruppe mit „Das ist Anna“.",
  );
  assert.equal(
    core.coreHint("Anna", { face_count: 1 }).includes("(1 Gesicht, Beispiele unten)"),
    true,
  );
  assert.equal(
    core.referenceFeedback(12),
    "12 Gesichter als Referenz bestätigt. Die Einordnung wird neu berechnet …",
  );
  assert.equal(
    core.referenceFeedback(1),
    "1 Gesicht als Referenz bestätigt. Die Einordnung wird neu berechnet …",
  );
  assert.equal(core.confirmLabel("Anna"), "Das ist Anna");
  assert.equal(
    core.confirmDescription("Anna", 12, "group"),
    "Das ist Anna: 12 Gesichter dieser Gruppe als Referenz bestätigen",
  );
  assert.equal(
    core.confirmDescription("Anna", 6, "core"),
    "Das ist Anna: 6 als typisch verwendete Gesichter als Referenz bestätigen",
  );
  assert.equal(
    core.confirmDescription("Anna", 1, "core"),
    "Das ist Anna: 1 als typisch verwendetes Gesicht als Referenz bestätigen",
  );
  assert.equal(core.OUTLIERS_PENDING_TEXT, "Die Reihenfolge wird noch berechnet …");
});
