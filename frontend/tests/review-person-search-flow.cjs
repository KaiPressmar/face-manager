const assert = require("node:assert/strict");

const reviewRoot = "#/gesichter-pruefen";
const globalFindings = `${reviewRoot}/zuordnungen`;
const libraryId = "review-person-search-browser-fixture";
const portrait =
  '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';

const anna = { id: 1, name: "Anna Adler" };
const ben = { id: 2, name: "Ben Berg" };
const latePerson = { id: 99, name: "Zora Zander", nickname: "Südwind" };
const people = [
  ...Array.from({ length: 35 }, (_, index) => ({
    id: index + 10,
    name: `Mira Beispiel ${index + 1}`,
  })),
  ben,
  anna,
  latePerson,
];

const proposal = (person) => ({
  cluster_id: person.id + 100,
  person_id: person.id,
  person_name: person.name,
  recommended: true,
  proposal_token: `search-proposal-${person.id}`,
  face_ids: [person.id + 9100],
  preview_face_ids: [person.id + 9100],
  reference_face_ids: [],
  face_count: 1,
  support_count: 1,
});

const finding = (person) => ({
  id: String(person.id).padStart(64, "0"),
  kind: "outlier",
  reason_code: "unusual_cluster",
  person_id: person.id,
  person_name: person.name,
  reference_face_ids: [],
  faces: [
    {
      face_id: person.id + 9200,
      image_id: person.id + 9200,
      cluster_id: person.id + 200,
      person_id: person.id,
      person_name: person.name,
      review_status: "active",
      assignment_origin: "automatic",
      filename: `${person.name.split(" ")[0]}.jpg`,
    },
  ],
});

const personalFindings = (person) => `${reviewRoot}/person/${person.id}/zuordnungen`;

module.exports = async function reviewPersonSearchFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 844, errors, { legacyPersonNames: false });
  const findingReads = [];
  const archive = {
    items: [],
    total: 0,
    has_more: false,
    checked_backups: 0,
    skipped_conflicts: 0,
    dismissed_count: 0,
    latest_batch: null,
  };
  try {
    await page.route("**/api/person-directory?**", (route) =>
      route.fulfill({
        json: {
          items: [],
          total: people.length,
          review_counts: { open_groups: 45, suggestions: people.length },
        },
      }),
    );
    await page.route("**/api/persons", (route) => route.fulfill({ json: people }));
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({
        headers: {
          "X-Assignment-Library-Id": libraryId,
          "X-Person-Suggestions-Pending": "0",
          "X-Person-Suggestions-Reviewable": "1",
        },
        json: people.map(proposal),
      }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/9[12]\d{2}\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: portrait }),
    );
    await page.route(
      (url) => url.pathname === "/api/assignment-review",
      (route) => {
        const { searchParams } = new URL(route.request().url());
        const personId = Number(searchParams.get("person_id"));
        const sort = searchParams.get("person_sort") ?? "default";
        const offset = Number(searchParams.get("offset"));
        findingReads.push({
          personId,
          sort,
          offset,
          includeArchive: searchParams.get("include_archive"),
        });
        const person = people.find((item) => item.id === personId);
        const cases = person
          ? [person]
          : sort === "asc"
            ? [anna, ben, latePerson]
            : sort === "desc"
              ? [latePerson, ben, anna]
              : [ben, anna, latePerson];
        return route.fulfill({
          json: {
            library_id: libraryId,
            items: cases.slice(offset, offset + 2).map(finding),
            total: cases.length,
            has_more: offset + 2 < cases.length,
            complete: true,
            scanned_count: cases.length,
            person: person ? { id: person.id, name: person.name } : null,
            face: null,
            history_available: true,
            history_blocked_reason: null,
            archive,
          },
        });
      },
    );

    await page.goto(`${webBase}/${reviewRoot}/vorschlaege`);
    const inbox = page.locator(".review-inbox");
    const suggestionSearch = inbox.getByLabel("Person suchen", { exact: true });
    const suggestionSort = inbox.getByRole("group", { name: "Sortieren nach", exact: true });
    const sortToggle = inbox.getByRole("button", { name: /^Sortierung/ });
    const rows = inbox.getByRole("article", { name: /^Personenvorschlag/ });
    await rows.first().waitFor();
    assert.equal(await rows.count(), 18);
    assert.equal(await rows.filter({ hasText: latePerson.name }).count(), 0);
    const preview = rows.first().locator(".review-queue-row__photos img").first();
    const before = (await preview.boundingBox()).width;
    await inbox.getByRole("button", { name: "Ansicht", exact: true }).click();
    await inbox.getByRole("button", { name: "Groß", exact: true }).click();
    assert.ok((await preview.boundingBox()).width > before);
    const searchBox = await suggestionSearch.boundingBox();
    await suggestionSearch.fill("sudwind");
    await rows.filter({ hasText: latePerson.name }).waitFor();
    assert.equal(
      await rows.count(),
      1,
      "Search only inspected loaded rows, or failed to match the nickname",
    );
    await suggestionSearch.fill("Adler");
    await rows.filter({ hasText: anna.name }).waitFor();
    assert.equal(await rows.count(), 1);
    await suggestionSearch.fill("");
    await sortToggle.click();
    await suggestionSort.getByRole("button", { name: "Personen A–Z", exact: true }).click();
    await rows.first().filter({ hasText: anna.name }).waitFor();
    await sortToggle.click();
    await suggestionSort.getByRole("button", { name: "Personen Z–A", exact: true }).click();
    await rows.first().filter({ hasText: latePerson.name }).waitFor();
    await sortToggle.click();
    await suggestionSort.getByRole("button", { name: "Standard", exact: true }).click();
    await rows.first().filter({ hasText: people[0].name }).waitFor();

    await page.goto(`${webBase}/${globalFindings}`);
    const assignmentReview = page.locator(".assignment-review");
    const findingSort = assignmentReview.getByRole("button", { name: "Sortierung", exact: true });
    const findingSearch = assignmentReview.getByRole("combobox", {
      name: "Person suchen",
      exact: true,
    });
    const caseRows = assignmentReview.locator("[data-case-id]");
    await caseRows.filter({ hasText: ben.name }).waitFor();
    assert.equal(await caseRows.count(), 2);
    assert.deepEqual(
      await findingSearch.boundingBox(),
      searchBox,
      "The search field moved between sections",
    );
    const areas = assignmentReview.getByRole("navigation", { name: "Prüfbereiche" });
    await areas.locator("[data-section-switch]").click();
    for (const name of [
      `Alle Personen ${people.length}`,
      `Vorschläge ${people.length}`,
      "Ohne Namen 45",
    ]) {
      await areas.getByRole("button", { name, exact: true }).waitFor();
    }
    await page.keyboard.press("Escape");
    await assignmentReview
      .getByRole("button", { name: "Weitere Hinweise laden", exact: true })
      .click();
    await caseRows.filter({ hasText: latePerson.name }).waitFor();
    assert.ok(findingReads.some(({ personId, offset }) => personId === 0 && offset === 2));
    await findingSort.click();
    await assignmentReview.getByRole("button", { name: "Personen Z–A", exact: true }).click();
    await caseRows.first().filter({ hasText: latePerson.name }).waitFor();
    assert.equal(await caseRows.count(), 2, "Sorting kept cases from the previous page");
    assert.deepEqual(findingReads.at(-1), {
      personId: 0,
      sort: "desc",
      offset: 0,
      includeArchive: null,
    });
    await findingSort.click();
    await assignmentReview.getByRole("button", { name: "Personen A–Z", exact: true }).click();
    await caseRows.first().filter({ hasText: anna.name }).waitFor();
    assert.deepEqual(findingReads.at(-1), {
      personId: 0,
      sort: "asc",
      offset: 0,
      includeArchive: null,
    });
    assert.equal(await caseRows.filter({ hasText: latePerson.name }).count(), 0);
    const globalUrl = page.url();

    await findingSearch.fill("sudwind");
    const personOption = assignmentReview.getByRole("option", { name: /Zora Zander/ });
    await personOption.waitFor();
    assert.equal(page.url(), globalUrl, "Typing changed the person scope without selection");
    assert.equal(
      findingReads.some(({ personId }) => personId === latePerson.id),
      false,
    );
    await personOption.click();
    await page.waitForURL(`${webBase}/${personalFindings(latePerson)}`);
    await caseRows.filter({ hasText: latePerson.name }).waitFor();
    assert.equal(await caseRows.count(), 1);
    assert.deepEqual(findingReads.at(-1), {
      personId: latePerson.id,
      sort: "default",
      offset: 0,
      includeArchive: null,
    });
    const personNavigation = page.getByRole("navigation", { name: "Bereiche der Person" });
    assert.equal(
      await personNavigation
        .getByRole("link", { name: "Zuordnungen prüfen", exact: true })
        .getAttribute("aria-current"),
      "true",
    );
    assert.equal(
      await personNavigation.getByRole("link", { name: "Fotos", exact: true }).getAttribute("href"),
      `${reviewRoot}/person/${latePerson.id}`,
    );
    await page.goBack();
    await page.waitForURL(globalUrl);
    await caseRows.first().filter({ hasText: anna.name }).waitFor();
    await findingSort.click();
    await assignmentReview.getByRole("button", { name: "Personen A–Z", pressed: true }).waitFor();
    assert.deepEqual(findingReads.at(-1), {
      personId: 0,
      sort: "asc",
      offset: 0,
      includeArchive: null,
    });
    console.log(
      "PASS review person search: global name/nickname search and sort, paging reset, scoped findings and Back",
    );
  } finally {
    await page.close();
  }
};
