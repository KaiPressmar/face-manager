const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { pickReviewStatus } = load("src/components/clusters/reviewStatus.ts");
const { chooseAutoReviewView } = load("src/components/clusters/autoReviewStart.ts");
const limits = load("src/components/clusters/groupSelectionLimits.ts");
const { groupTitle, groupNumberLabel } = load("src/components/clusters/openGroupFilters.ts");
const { isLiveWorkflowFallback, continuationIn, WORKFLOW_FALLBACK_MS } = load(
  "src/components/clusters/useWorkflowFallback.ts",
);

test("the status line shows the most important message", () => {
  const saving = { kind: "saving", text: "Änderung wird gespeichert …" };
  const refreshing = { kind: "refreshing", text: "Hinweise werden aktualisiert …" };
  const success = { kind: "success", text: "9 Gesichter zugeordnet." };
  const error = { kind: "error", text: "Nicht gespeichert." };
  assert.equal(pickReviewStatus([refreshing, saving, success]), success);
  assert.equal(pickReviewStatus([success, error, saving]), error, "Errors stay until handled");
  assert.equal(pickReviewStatus([refreshing, saving]), saving);
  assert.equal(pickReviewStatus([null, false, undefined, refreshing]), refreshing);
  assert.equal(
    pickReviewStatus([{ kind: "error", text: "" }, refreshing]),
    refreshing,
    "An empty text is no message",
  );
  assert.equal(pickReviewStatus([]), undefined);
  const first = { kind: "success", text: "erste" };
  assert.equal(
    pickReviewStatus([first, { kind: "success", text: "zweite" }]),
    first,
    "Equal kinds keep the first",
  );
});

test("the start tab waits for the Pro Person answer within its budget", () => {
  const ready = {
    suggestionsLoading: false,
    suggestionsPending: false,
    suggestionsError: false,
    listLoading: false,
    listReady: true,
    listError: false,
    batchWaiting: false,
    batchBudgetOver: false,
    suggestionCount: 0,
    openCount: 4,
  };
  assert.equal(chooseAutoReviewView(ready), "open");
  assert.equal(chooseAutoReviewView({ ...ready, suggestionCount: 3 }), "suggestions");
  assert.equal(chooseAutoReviewView({ ...ready, openCount: 0 }), "suggestions");
  // Pro Person has not answered: no decision yet, unless other suggestions are already known.
  assert.equal(chooseAutoReviewView({ ...ready, batchWaiting: true }), null);
  assert.equal(
    chooseAutoReviewView({ ...ready, batchWaiting: true, suggestionCount: 2 }),
    "suggestions",
  );
  // The budget is used up: decide with what is known.
  assert.equal(
    chooseAutoReviewView({ ...ready, batchWaiting: true, batchBudgetOver: true }),
    "open",
  );
  // The answer arrives with suggestions in time.
  assert.equal(
    chooseAutoReviewView({ ...ready, batchWaiting: false, suggestionCount: 11 }),
    "suggestions",
  );
  assert.equal(chooseAutoReviewView({ ...ready, suggestionsLoading: true }), null);
  assert.equal(chooseAutoReviewView({ ...ready, listReady: false }), null);
  assert.equal(chooseAutoReviewView({ ...ready, suggestionsError: true }), "open");
  assert.equal(
    chooseAutoReviewView({ ...ready, suggestionsError: true, openCount: 0 }),
    "suggestions",
  );
  assert.equal(chooseAutoReviewView({ ...ready, listReady: false, listError: true }), "open");
  assert.equal(
    chooseAutoReviewView({ ...ready, listReady: false, listError: true, suggestionCount: 1 }),
    "suggestions",
  );
});

test("choosing groups stops at the first group beyond either limit", () => {
  const groups = [
    { cluster_id: 1, face_count: 2000 },
    { cluster_id: 2, face_count: 2500 },
    { cluster_id: 3, face_count: 600 },
    { cluster_id: 4, face_count: 10 },
  ];
  assert.deepEqual(
    limits.planGroupSelection(groups, new Set(), 0),
    { add: [1, 2], groupCount: 2, faceCount: 4500, limitedBy: "faces" },
    "Group 3 would pass 5.000 faces",
  );
  assert.deepEqual(
    limits.planGroupSelection(groups, new Set([1]), 2000).add,
    [2],
    "Chosen groups count towards the limit",
  );
  assert.deepEqual(limits.planGroupSelection(groups, new Set(), 0, 1).add, [1]);
  assert.equal(limits.planGroupSelection(groups, new Set(), 0, 1).limitedBy, "groups");
  const many = Array.from({ length: 778 }, (_, index) => ({
    cluster_id: index + 1,
    face_count: 1,
  }));
  const plan = limits.planGroupSelection(many, new Set(), 0);
  assert.equal(plan.add.length, limits.MAX_GROUP_SELECTION);
  assert.equal(plan.limitedBy, "groups");
  assert.equal(limits.selectGroupsLabel(778, plan, 0), "Die ersten 500 Gruppen auswählen");
  const small = limits.planGroupSelection(many.slice(0, 12), new Set(), 0);
  assert.equal(limits.selectGroupsLabel(12, small, 0), "Alle 12 sichtbaren Gruppen auswählen");
  assert.equal(
    limits.selectGroupsLabel(1, limits.planGroupSelection(many.slice(0, 1), new Set(), 0), 0),
    "Die sichtbare Gruppe auswählen",
  );
  const rest = limits.planGroupSelection(many.slice(0, 12), new Set([1, 2]), 2);
  assert.equal(
    limits.selectGroupsLabel(12, rest, 2),
    "Die restlichen 10 sichtbaren Gruppen auswählen",
  );
  const big = limits.planGroupSelection([{ cluster_id: 9, face_count: 6000 }], new Set(), 0);
  assert.equal(limits.selectGroupsLabel(1, big, 0), "Keine weitere Gruppe auswählbar");
  assert.equal(
    limits.groupLimitText("faces"),
    "Eine gemeinsame Aktion umfasst höchstens 5.000 Gesichter.",
  );
  assert.equal(
    limits.groupLimitText("groups"),
    "Eine gemeinsame Aktion umfasst höchstens 500 Gruppen.",
  );
  assert.equal(limits.groupSelectionBlock(10, 499, 100), null);
  assert.equal(limits.groupSelectionBlock(10, 500, 100), "groups");
  assert.equal(limits.groupSelectionBlock(10, 3, 4995), "faces");
});

test("groups without an own name are titled by their size", () => {
  assert.equal(groupTitle({ cluster_label: null, face_count: 9 }), "Gruppe mit 9 Gesichtern");
  assert.equal(groupTitle({ cluster_label: "  ", face_count: 1 }), "Gruppe mit 1 Gesicht");
  assert.equal(
    groupTitle({ cluster_label: null, face_count: 1542 }),
    "Gruppe mit 1.542 Gesichtern",
  );
  assert.equal(groupTitle({ cluster_label: "Kindheit", face_count: 9 }), "Kindheit");
  assert.equal(groupNumberLabel(6297), "Gruppe 6297");
});

test("a continuation hint expires and only names existing groups", () => {
  const hint = { ids: [7, 8, 9], at: 1_000 };
  assert.equal(isLiveWorkflowFallback(hint, 1_000 + WORKFLOW_FALLBACK_MS), true);
  assert.equal(
    isLiveWorkflowFallback(hint, 1_001 + WORKFLOW_FALLBACK_MS),
    false,
    "An old hint no longer blocks following a regrouping",
  );
  assert.equal(isLiveWorkflowFallback({ ids: [], at: 1_000 }, 1_000), false);
  assert.equal(isLiveWorkflowFallback(null, 1_000), false);
  assert.equal(
    continuationIn(hint, [{ cluster_id: 9 }, { cluster_id: 8 }]),
    8,
    "Nearest following group first",
  );
  assert.equal(continuationIn(hint, [{ cluster_id: 1 }]), null);
  assert.equal(continuationIn(null, [{ cluster_id: 7 }]), null);
});

test("a name typed for marked faces does not carry over to the whole group", () => {
  const { nextScopeEpoch } = load("src/components/clusters/assignmentScopeEpoch.ts");
  const start = { narrowed: false, epoch: 0 };
  const narrowed = nextScopeEpoch(start, true);
  assert.equal(narrowed.epoch, 0, "Marking faces keeps a name typed for the whole group");
  const widened = nextScopeEpoch(narrowed, false);
  assert.equal(widened.epoch, 1, "Clearing the marks starts a fresh name field");
  assert.equal(nextScopeEpoch(widened, false), widened, "An unchanged scope keeps the field");
});

test("the person reference hint explains missing single-face proposals", () => {
  const { personReferenceHint } = load("src/components/clusters/personReferenceHint.ts");
  const few = { person_id: 4, captures: 3, needed: 7 };
  const base =
    "Für Einzelvorschläge braucht Face Manager mindestens 7 Gesichter von Anna aus verschiedenen Aufnahmen " +
    "(bisher 3; Kopien und Serienbilder zählen einmal).";
  assert.equal(personReferenceHint(few, "Anna", 0), base);
  assert.equal(
    personReferenceHint(few, "Anna", 2),
    `${base} Passende Gruppen findest du unter „Einzelne Gruppen“.`,
  );
  assert.equal(personReferenceHint({ ...few, captures: 7 }, "Anna", 2), null);
  assert.equal(personReferenceHint(null, "Anna", 2), null);
  assert.equal(personReferenceHint(undefined, "Anna", 2), null);
});
