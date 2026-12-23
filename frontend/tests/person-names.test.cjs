const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const {
  PersonIndex,
  comparePersons,
  matchesPerson,
  personAccessibleName,
  personInitials,
  personKey,
  personMatchRank,
  searchPersons,
  toPersonRecord,
} = load("src/utils/personNameCore.ts");

const anna = toPersonRecord({
  id: 1,
  name: "Anna Müller",
  first_name: "Anna",
  last_name: "Müller",
  nickname: null,
  name_needs_review: false,
  label: "Anna M.",
});
const hanni = toPersonRecord({
  id: 2,
  name: "Johanna Schmidt",
  first_name: "Johanna",
  last_name: "Schmidt",
  nickname: "Hanni",
  label: "Hanni",
});
const oma = toPersonRecord({
  id: 3,
  name: "Oma Gerda",
  first_name: "Gerda",
  last_name: null,
  nickname: "Oma Gerda",
  name_needs_review: true,
});

test("records fall back to the full name when the server sends no parts", () => {
  const legacy = toPersonRecord({ id: 9, name: "Ben Beispiel" });
  assert.equal(legacy.label, "Ben Beispiel");
  assert.equal(legacy.fullName, "Ben Beispiel");
  assert.equal(legacy.firstName, null);
  assert.equal(legacy.needsReview, false);
  assert.equal(oma.needsReview, true);
});

test("matchesPerson requires every word in some name part, ignoring case and accents", () => {
  assert.ok(matchesPerson(anna, "an mü"));
  assert.ok(matchesPerson(anna, "ANNA muller"));
  assert.ok(matchesPerson(anna, "ller"));
  assert.ok(!matchesPerson(anna, "anna schmidt"));
  assert.ok(matchesPerson(hanni, "hanni"));
  assert.ok(matchesPerson(hanni, "johanna"));
  assert.ok(matchesPerson(hanni, ""));
  assert.ok(!matchesPerson(hanni, "xyz"));
});

test("word-start matches rank before inner matches", () => {
  assert.equal(personMatchRank(anna, "mü"), 0);
  assert.equal(personMatchRank(anna, "ller"), 1);
  const inner = toPersonRecord({
    id: 4,
    name: "Johanna Maier",
    first_name: "Johanna",
    last_name: "Maier",
  });
  const result = searchPersons([inner, anna], "anna");
  assert.deepEqual(
    result.map(({ id }) => id),
    [1, 4],
  );
  assert.deepEqual(
    searchPersons([anna, hanni], "").map(({ id }) => id),
    [1, 2],
  );
});

test("comparePersons sorts by display name, German collation, base sensitivity", () => {
  const umlaut = toPersonRecord({ id: 5, name: "Änne Wolf", label: "Änne" });
  const sorted = [hanni, umlaut, anna].sort(comparePersons).map(({ label }) => label);
  assert.deepEqual(sorted, ["Anna M.", "Änne", "Hanni"]);
  const same = [
    toPersonRecord({ id: 7, name: "b", label: "Eva" }),
    toPersonRecord({ id: 6, name: "a", label: "eva" }),
  ];
  assert.deepEqual(
    same.sort(comparePersons).map(({ name }) => name),
    ["a", "b"],
  );
});

test("the store index finds people by exact name, then by normalised key", () => {
  const index = new PersonIndex([anna, hanni]);
  assert.equal(index.find("Anna Müller"), anna);
  assert.equal(index.find("  anna müller "), anna);
  assert.equal(index.find("Anna Müller"), anna);
  assert.equal(index.find("Unbekannt"), undefined);
  assert.equal(index.find(null), undefined);
  assert.equal(index.label("Anna Müller"), "Anna M.");
  assert.equal(index.label("Fremde Person"), "Fremde Person");
  const exact = new PersonIndex([
    toPersonRecord({ id: 1, name: "anna", label: "A1" }),
    toPersonRecord({ id: 2, name: "Anna", label: "A2" }),
  ]);
  assert.equal(exact.find("Anna").id, 2);
  assert.equal(exact.find("ANNA").id, 1);
});

test("placeholder bypasses even a person with that name", () => {
  const index = new PersonIndex([
    toPersonRecord({ id: 1, name: "Unbekannt", label: "Unbekannt (1)" }),
  ]);
  assert.equal(index.label("Unbekannt"), "Unbekannt");
});

test("accessible names and initials", () => {
  assert.equal(personAccessibleName("Anna M.", "Anna Müller"), "Anna M., Anna Müller");
  assert.equal(personAccessibleName("Anna", "Anna"), "Anna");
  assert.equal(personInitials(anna), "AM");
  assert.equal(personInitials(hanni), "JS");
  assert.equal(personInitials(oma), "OM");
  assert.equal(personInitials({ name: "Familie Meier", nickname: "Familie Meier" }), "FA");
  assert.equal(personKey(" Anna "), "anna");
});

test("assignment target: matches without an exact person never default to creating a new one", () => {
  const { resolveAssignmentTarget } = load("src/utils/personNameCore.ts");
  const andreasK = toPersonRecord({
    id: 1,
    name: "Andreas Kurtz",
    first_name: "Andreas",
    last_name: "Kurtz",
    label: "Andreas K.",
  });
  const andreasL = toPersonRecord({
    id: 2,
    name: "Andreas Lemberger",
    first_name: "Andreas",
    last_name: "Lemberger",
    label: "Andreas L.",
  });
  const anna = toPersonRecord({
    id: 3,
    name: "Anna Müller",
    first_name: "Anna",
    last_name: "Müller",
    label: "Anna",
  });
  const people = [andreasK, andreasL, anna];
  // A first name shared by two people: no exact target, both are offered.
  const shared = resolveAssignmentTarget(people, " andreas ");
  assert.equal(shared.exact, undefined);
  assert.deepEqual(
    shared.candidates.map(({ id }) => id),
    [1, 2],
  );
  // Full name and unique short name resolve to one person.
  assert.equal(resolveAssignmentTarget(people, "Andreas Kurtz").exact.id, 1);
  assert.equal(resolveAssignmentTarget(people, "anna").exact.id, 3);
  // Nothing matches: creating is the only sensible target.
  assert.deepEqual(resolveAssignmentTarget(people, "Neue Person"), {
    exact: undefined,
    candidates: [],
  });
  assert.deepEqual(resolveAssignmentTarget(people, "   "), { exact: undefined, candidates: [] });
});

test("recent people come first in recency order, the rest keeps its order", () => {
  const { orderWithRecent, pushRecentPersonId } = load("src/utils/personNameCore.ts");
  const people = [anna, hanni, oma];
  assert.deepEqual(
    orderWithRecent(people, [3, 1]).map((p) => p.id),
    [3, 1, 2],
  );
  assert.deepEqual(
    orderWithRecent(people, [99, 2, 2]).map((p) => p.id),
    [2, 1, 3],
  );
  assert.deepEqual(
    orderWithRecent(people, []).map((p) => p.id),
    [1, 2, 3],
  );
  assert.deepEqual(
    orderWithRecent(people, [99]).map((p) => p.id),
    [1, 2, 3],
  );
  assert.deepEqual(pushRecentPersonId([1, 2, 3, 4, 5], 3), [3, 1, 2, 4, 5]);
  assert.deepEqual(pushRecentPersonId([1, 2, 3, 4, 5], 9), [9, 1, 2, 3, 4]);
});
