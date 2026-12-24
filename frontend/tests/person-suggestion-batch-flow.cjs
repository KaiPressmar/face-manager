const assert = require("node:assert/strict");

module.exports = async function personSuggestionBatchFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1180, 812, errors);
  const portrait =
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';
  const suggestions = Array.from({ length: 26 }, (_, index) => {
    const faceIds = [1000 + index * 2, 1001 + index * 2];
    return {
      cluster_id: index + 10,
      person_id: 1,
      person_name: "Anna Beispiel",
      recommended: index < 25,
      proposal_token: `proposal-${index}`,
      face_ids: faceIds,
      preview_face_ids: faceIds,
      reference_face_ids: [],
      face_count: faceIds.length,
    };
  });
  let listing = suggestions;
  const submissions = [];
  const conflictDetail = "Prüfe die betroffenen Gesichtsausschnitte.";
  const requestedPreviews = new Set();
  let releaseLastPreview;
  const lastPreview = new Promise((resolve) => {
    releaseLastPreview = resolve;
  });

  try {
    const library = await (await page.request.get(webBase + "/api/library-identity")).json();
    await page.route("**/api/person-suggestions/status", (route) =>
      route.fulfill({
        json: { library_id: library.library_id, generation: 1, state: "waiting", reason: "import" },
      }),
    );
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({
        headers: {
          "X-Person-Suggestions-Pending": submissions.length === 1 ? "1" : "0",
          "X-Person-Suggestions-Reviewable": "1",
        },
        json: listing,
      }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/10[0-5]\d\/crop\?/, async (route) => {
      const path = new URL(route.request().url()).pathname;
      requestedPreviews.add(path);
      if (path.endsWith("/1049/crop")) await lastPreview;
      await route.fulfill({ contentType: "image/svg+xml", body: portrait });
    });
    await page.route("**/api/person-suggestions/accept", async (route) => {
      const { assignments } = route.request().postDataJSON();
      submissions.push(assignments);
      if (submissions.length === 1) {
        await route.fulfill({
          status: 409,
          json: {
            code: "person_suggestion_photo_conflict",
            detail: conflictDetail,
            conflicts: [[1000, 1048], [1020]],
          },
        });
        return;
      }
      listing = [suggestions[25]];
      await route.fulfill({ json: { status: "ok", accepted_count: assignments.length } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen`);
    const group = page.getByRole("region", { name: "Vorschläge für Anna Beispiel", exact: true });
    const inbox = page.locator(".review-inbox");
    const bulk = inbox.getByRole("region", { name: "Sammelbestätigung" });
    const open = group.getByRole("button", { name: "Vorschläge für Anna Beispiel auswählen" });
    await open.waitFor();
    await inbox
      .getByRole("status")
      .filter({
        hasText:
          "Neue Vorschläge warten auf den Import. Vorhandene Vorschläge kannst du weiter prüfen.",
      })
      .waitFor();
    assert.equal(await inbox.getByRole("button", { name: "Aktivitäten öffnen" }).isVisible(), true);
    assert.equal(await group.getByRole("article").count(), 18);
    await page.setViewportSize({ width: 1920, height: 1080 });
    const inboxWidth = await inbox.evaluate((element) => element.getBoundingClientRect().width);
    assert.ok(inboxWidth > 1400, `Vorschläge sind auf Full HD nur ${inboxWidth}px breit`);
    const firstPositions = await group
      .getByRole("article")
      .evaluateAll((rows) => rows.slice(0, 3).map((row) => row.getBoundingClientRect().top));
    assert.equal(new Set(firstPositions).size, 1, "Grouped proposals must use multiple columns");
    await page.setViewportSize({ width: 1180, height: 812 });
    await open.click();
    const mark = bulk.getByRole("button", { name: "Alle verfügbaren Empfehlungen markieren" });
    const readyMark = mark.and(bulk.locator("button:enabled"));
    const rowMark = (position) =>
      group.getByRole("checkbox", {
        name: `Vorschlag ${position} für Anna Beispiel markieren`,
        exact: true,
      });
    const waitForReadyRows = (first, last) =>
      Promise.all(
        Array.from({ length: last - first + 1 }, (_, index) =>
          rowMark(first + index)
            .and(group.locator("input:enabled"))
            .waitFor(),
        ),
      );
    assert.equal(await group.getByRole("article").count(), 18);
    await waitForReadyRows(1, 18);
    assert.equal(
      requestedPreviews.size,
      36,
      "The first page requested previews belonging to other pages",
    );
    await readyMark.click();
    await bulk.getByRole("button", { name: "36 Gesichter zuordnen" }).waitFor();

    await inbox.getByRole("button", { name: "Weitere Personenvorschläge anzeigen" }).click();
    assert.equal(await group.getByRole("article").count(), 26);
    assert.equal(
      await inbox.getByRole("button", { name: "Weitere Personenvorschläge anzeigen" }).count(),
      0,
    );
    await waitForReadyRows(19, 24);
    assert.equal(await rowMark(25).isDisabled(), true);
    await readyMark.click();
    await bulk.getByRole("button", { name: "48 Gesichter zuordnen" }).waitFor();
    assert.equal(await rowMark(25).isChecked(), false, "A proposal with a pending crop was marked");
    releaseLastPreview();
    await waitForReadyRows(25, 25);
    assert.equal(
      await rowMark(25).isChecked(),
      false,
      "A newly loaded proposal was silently marked",
    );
    await readyMark.click();
    const save = bulk.getByRole("button", { name: "50 Gesichter zuordnen" });
    await save.click();

    const alert = bulk.getByRole("alert").getByText(conflictDetail);
    await alert.waitFor();
    await inbox
      .getByText(
        "Neue Vorschläge warten auf den Import. Vorhandene Vorschläge kannst du weiter prüfen.",
      )
      .waitFor();
    assert.equal(
      await save.isDisabled(),
      true,
      "An unchanged conflicting selection can be submitted again",
    );
    assert.equal(await save.getAttribute("aria-describedby"), await alert.getAttribute("id"));
    const jump = bulk.getByRole("button", { name: "Ersten Widerspruch anzeigen" });
    await jump.and(page.locator(":focus")).waitFor();
    assert.equal(submissions.length, 1);
    assert.equal(submissions[0].length, 25);
    assert.deepEqual(submissions[0][24].face_ids, [1048, 1049]);
    const affectedCrops = group.locator("[data-review-conflict]");
    const affectedIds = () =>
      affectedCrops.evaluateAll((crops) => crops.map((crop) => crop.dataset.reviewFace));
    assert.deepEqual(await affectedIds(), ["1000", "1020", "1048"]);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(
      await group.evaluate((section) => section.scrollWidth <= section.clientWidth + 1),
      "Grouped selection controls must fit within a compact viewport",
    );
    await jump.press("Enter");
    const firstConflict = group.locator('[data-review-face="1000"] input');
    await firstConflict.and(page.locator(":focus")).waitFor();
    await firstConflict.press("Space");
    assert.deepEqual(await affectedIds(), ["1020"]);
    assert.equal(
      await bulk.getByRole("button", { name: "49 Gesichter zuordnen" }).isDisabled(),
      true,
    );
    await firstConflict.check();
    assert.deepEqual(await affectedIds(), ["1000", "1020", "1048"]);
    assert.equal(await save.isDisabled(), true);
    await firstConflict.uncheck();
    await jump.click();
    const remainingConflict = group.locator('[data-review-face="1020"] input');
    await remainingConflict.and(page.locator(":focus")).waitFor();
    await remainingConflict.uncheck();
    await affectedCrops.first().waitFor({ state: "detached" });
    await alert.waitFor({ state: "hidden" });
    await bulk.getByRole("button", { name: "48 Gesichter zuordnen" }).click();
    await bulk.waitFor({ state: "hidden" });
    const excluded = new Set([1000, 1020]);
    assert.deepEqual(
      submissions[1],
      submissions[0].map((item) => ({
        ...item,
        face_ids: item.face_ids.filter((id) => !excluded.has(id)),
      })),
    );
    console.log(
      "PASS grouped suggestions: ready rows can be marked before remaining previews, and conflicts block resubmission",
    );
  } finally {
    releaseLastPreview();
    await page.close();
  }

  await personSuggestionDetailConflictFlow(
    browser,
    errors,
    newPage,
    webBase,
    portrait,
    conflictDetail,
  );
  await uncertainSuggestionFlow(browser, errors, newPage, webBase, portrait);
};

async function personSuggestionDetailConflictFlow(
  browser,
  errors,
  newPage,
  webBase,
  portrait,
  conflictDetail,
) {
  const page = await newPage(browser, 390, 844, errors);
  const faceIds = [1100, 1101, 1102, 1103];
  const proposal = {
    cluster_id: 3,
    person_id: 1,
    person_name: "Anna Beispiel",
    recommended: true,
    proposal_token: "detail-conflict",
    face_ids: faceIds,
    preview_face_ids: faceIds,
    reference_face_ids: [],
    face_count: faceIds.length,
  };
  const submissions = [];
  let saved = false;
  let releaseLastPreview;
  const lastPreview = new Promise((resolve) => {
    releaseLastPreview = resolve;
  });
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({ json: saved ? [] : [proposal] }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/110[0-3]\/crop\?/, async (route) => {
      if (new URL(route.request().url()).pathname.endsWith("/1103/crop")) await lastPreview;
      await route.fulfill({ contentType: "image/svg+xml", body: portrait });
    });
    await page.route("**/api/person-suggestions/accept", async (route) => {
      submissions.push(route.request().postDataJSON().assignments);
      if (submissions.length === 1) {
        await route.fulfill({
          status: 409,
          json: {
            code: "person_suggestion_photo_conflict",
            detail: conflictDetail,
            conflicts: [[1100, 1101], [1102]],
          },
        });
        return;
      }
      saved = true;
      await route.fulfill({ json: { status: "ok", accepted_count: 1 } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen/vorschlaege/person/3`, {
      waitUntil: "domcontentloaded",
    });
    const detail = page.getByRole("region", { name: "Gruppe prüfen", exact: true });
    const assign = (label) => detail.getByRole("button", { name: label, exact: true });
    const assignThree = assign("3 ausgewählte Gesichter zuordnen");
    await assignThree.waitFor();
    assert.equal(
      await detail.locator('[data-review-face="1103"] input').isDisabled(),
      true,
      "A candidate with no visible preview may not be assigned",
    );
    await assignThree.click();
    await detail.getByText(conflictDetail, { exact: true }).waitFor();
    assert.equal(await assignThree.isDisabled(), true);
    releaseLastPreview();
    const loadedLate = detail.locator('[data-review-face="1103"] input:enabled');
    await loadedLate.waitFor();
    assert.equal(await loadedLate.isChecked(), false, "A newly loaded face was silently selected");
    const affectedCrops = detail.locator("[data-review-conflict]");
    const affectedIds = () =>
      affectedCrops.evaluateAll((crops) => crops.map((crop) => crop.dataset.reviewFace));
    assert.deepEqual(await affectedIds(), ["1100", "1101", "1102"]);
    const jump = detail.getByRole("button", { name: "Ersten Widerspruch anzeigen", exact: true });
    await jump.click();
    const firstConflict = detail.locator('[data-review-face="1100"] input');
    await firstConflict.and(page.locator(":focus")).waitFor();
    await firstConflict.press("Space");
    assert.deepEqual(await affectedIds(), ["1102"]);
    assert.equal(await assign("2 ausgewählte Gesichter zuordnen").isDisabled(), true);
    await detail.locator('[data-review-face="1102"] input').uncheck();
    await assign("1 ausgewähltes Gesicht zuordnen").click();
    await detail.waitFor({ state: "hidden" });
    const decision = (face_ids) => ({
      cluster_id: proposal.cluster_id,
      person_id: proposal.person_id,
      proposal_token: proposal.proposal_token,
      scope: "detail",
      face_ids,
    });
    assert.deepEqual(submissions, [[decision(faceIds.slice(0, 3))], [decision([1101])]]);
    console.log(
      "PASS detail suggestions: loaded-only selection is stable and conflicts can be resolved inline",
    );
  } finally {
    releaseLastPreview();
    await page.close();
  }
}

async function uncertainSuggestionFlow(browser, errors, newPage, webBase, portrait) {
  const page = await newPage(browser, 320, 640, errors);
  const proposal = {
    cluster_id: 3,
    person_id: 1,
    person_name: "Anna Beispiel",
    recommended: false,
    proposal_kind: "hint",
    proposal_token: "weak-pair",
    face_ids: [1100, 1101],
    preview_face_ids: [1100, 1101],
    reference_face_ids: [1102, 1103],
    face_count: 2,
  };
  const writes = [];
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({
        headers: {
          "X-Assignment-Library-Id": "hint-library",
          "X-Person-Suggestions-Reviewable": "1",
        },
        json: [proposal],
      }),
    );
    await page.route("**/api/person-suggestions/3", (route) => route.fulfill({ json: proposal }));
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/persons", (route) =>
      route.fulfill({
        json: [
          { id: 1, name: "Anna Beispiel" },
          { id: 2, name: "Ben Beispiel" },
        ],
      }),
    );
    await page.route(/\/api\/faces\/110[0-3]\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: portrait }),
    );
    await page.route(/\/api\/(faces\/batch|person-suggestions\/accept)$/, (route) => {
      writes.push(route.request().postDataJSON());
      if (writes.length === 2) {
        return route.fulfill({
          status: 409,
          json: { detail: "Die Bibliothek ist gerade beschäftigt." },
        });
      }
      return route.fulfill({ json: { status: "ok", accepted_count: 1, updated_count: 1 } });
    });
    const detail = page.getByRole("region", { name: "Gruppe prüfen", exact: true });
    for (const changePerson of [false, true]) {
      await page.goto(`${webBase}/#/gesichter-pruefen/vorschlaege/person/3`, {
        waitUntil: "domcontentloaded",
      });
      await detail.getByText(/^Unsicherer Vorschlag/).waitFor();
      // The review workspace only selects previews after they have been viewed.
      // An early uncheck of an unseen crop would leave it eligible for auto-selection.
      for (const id of [1100, 1101]) {
        const crop = detail.locator(`[data-review-face="${id}"]`);
        await crop.evaluate((tile) => tile.scrollIntoView({ block: "center" }));
        await crop.locator("input:checked").waitFor();
      }
      await detail.locator('[data-review-face="1100"] input').uncheck();
      const accept = detail.getByRole("button", { name: "1 ausgewähltes Gesicht zuordnen" });
      await accept.waitFor();
      if (changePerson) {
        await detail.getByRole("button", { name: "Andere Person wählen" }).click();
        const dialog = page.getByRole("dialog", { name: "Person zuweisen" });
        const search = dialog.getByRole("combobox");
        await search.fill("Ben");
        await dialog.getByRole("option", { name: "Ben Beispiel" }).click();
        const assign = dialog.getByRole("button", { name: "Person zuweisen", exact: true });
        await assign.click();
        await dialog.getByRole("alert").waitFor();
        assert.equal(await search.inputValue(), "Ben Beispiel");
        await assign.click();
      } else {
        await accept.click();
      }
      await detail.waitFor({ state: "hidden" });
    }
    assert.equal(writes.length, 3);
    assert.deepEqual(writes[2], writes[1], "Retry changed the selected faces or target");
    assert.deepEqual(writes.slice(0, 2), [
      {
        record_history: true,
        assignments: [
          {
            cluster_id: 3,
            person_id: 1,
            proposal_token: "weak-pair",
            face_ids: [1101],
            scope: "detail",
          },
        ],
      },
      {
        action: "assign_person",
        face_ids: [1101],
        person_name: "Ben Beispiel",
        expected_library_id: "hint-library",
        expected_target_person_id: 2,
        expected_faces: [{ id: 1101, cluster_id: 3, review_status: "active", person_name: null }],
      },
    ]);
    console.log(
      "PASS uncertain suggestion: confirm or change person for exactly one selected face at 320px",
    );
  } finally {
    await page.close();
  }
}
