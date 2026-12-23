const test = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load-typescript.cjs");
const { canShowMoreHistory, describeFaceHistoryAction, describeHistorySource, nextHistoryLimit } =
  load("src/utils/faceHistoryLabel.ts");

const label = (name) => name.split(" ")[0];
const entry = (action, extra = {}) => ({
  action,
  face_count: 3,
  person_name: "Anna Müller",
  ...extra,
});

test("a batch acceptance names the person and the batch suggestion", () => {
  assert.equal(
    describeFaceHistoryAction(entry("accept_person_batch"), label),
    "3 Gesichter „Anna“ aus Sammelvorschlag zugeordnet",
  );
  assert.equal(
    describeFaceHistoryAction(entry("accept_person_batch", { face_count: 1 }), label),
    "1 Gesicht „Anna“ aus Sammelvorschlag zugeordnet",
  );
  assert.equal(
    describeFaceHistoryAction(entry("accept_person_batch", { person_name: null }), label),
    "3 Gesichter „Person“ aus Sammelvorschlag zugeordnet",
  );
});

test("existing actions keep their wording", () => {
  assert.equal(
    describeFaceHistoryAction(entry("assign_person"), label),
    "3 Gesichter „Anna“ zugeordnet",
  );
  assert.equal(
    describeFaceHistoryAction(entry("accept_person_suggestions"), label),
    "3 Gesichter aus bestätigten Vorschlägen zugeordnet",
  );
  assert.equal(
    describeFaceHistoryAction(entry("move_to_unnamed"), label),
    "3 Gesichter zu „Ohne Namen“ verschoben",
  );
  assert.equal(
    describeFaceHistoryAction(entry("mark_not_face"), label),
    "3 Gesichter als „Kein Gesicht“ aussortiert",
  );
  assert.equal(
    describeFaceHistoryAction(entry("mark_unknown_person"), label),
    "3 Gesichter als unbekannt aussortiert",
  );
  assert.equal(
    describeFaceHistoryAction(entry("merge_persons", { previous_name: "Ben" }), label),
    "Personen zusammengeführt: „Ben“ → „Anna Müller“",
  );
  assert.equal(
    describeFaceHistoryAction(entry("rename_person", { previous_name: "Ben" }), label),
    "Person umbenannt: „Ben“ → „Anna Müller“",
  );
});

test("the source people are listed briefly, by the full name the entry recorded", () => {
  assert.equal(describeHistorySource(undefined, label), "");
  assert.equal(describeHistorySource([], label), "");
  assert.equal(describeHistorySource(["Ben Beispiel"], label), "Von „Ben Beispiel“");
  assert.equal(
    describeHistorySource(["Ben Beispiel", "Cem Test", "Ben Beispiel"], label),
    "Von „Ben Beispiel“ und „Cem Test“",
  );
  assert.equal(describeHistorySource(["A", "B", "C"], label), "Von „A“, „B“ und 1 weiteren");
  assert.equal(describeHistorySource(["A", "B", "C", "D"], label), "Von „A“, „B“ und 2 weiteren");
});

test("a nickname set later does not rewrite what older entries say about their source", () => {
  // Today the person is shown as „Annchen“; the entry still names the person it recorded.
  const nickname = (name) => (name === "Anna Müller" ? "Annchen" : label(name));
  assert.equal(describeHistorySource(["Anna Müller"], nickname), "Von „Anna Müller“");
  assert.equal(
    describeHistorySource(["Anna Müller", "Ben Beispiel"], undefined),
    "Von „Anna Müller“ und „Ben Beispiel“",
  );
});

test('"Mehr anzeigen" asks the server for ten more entries, up to the fifty it keeps', () => {
  assert.equal(nextHistoryLimit(10), 20);
  assert.equal(nextHistoryLimit(40), 50);
  assert.equal(nextHistoryLimit(50), 50);
  assert.equal(nextHistoryLimit(3), 20);
});

test("the button appears only after a full page that is below the server maximum", () => {
  assert.equal(canShowMoreHistory(10, 10), true);
  assert.equal(canShowMoreHistory(4, 10), false);
  assert.equal(canShowMoreHistory(20, 20), true);
  assert.equal(canShowMoreHistory(50, 50), false);
});
