const assert = require("node:assert/strict");

// Batch review per person: keyboard selection, „accept all“ including faces not seen yet,
// „only the seen ones“ judged by what was on screen, a stale batch that keeps the exclusions,
// a person that stays settled after accepting, a partly accepted person that keeps its place,
// a busy library that is retried, „Nicht diese Person“, honest wait text, and a selection above
// the server limit that is saved in steps and stops at a photo conflict.
module.exports = async function personBatchReviewFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1180, 812, errors);
  const portrait =
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';
  const person = (person_id, person_name, token, groups) => ({
    person_id,
    person_name,
    token,
    groups,
    gone: new Set(),
  });
  const range = (start, count) => Array.from({ length: count }, (_, index) => start + index);
  // Anna: 48 faces in 45 groups, so the first page (40 groups) leaves 5 faces unseen.
  const anna = person(1, "Anna Beispiel", "1.1.first", [
    [31, [2001, 2002, 2003]],
    [32, [2004, 2005]],
    [33, [2006]],
    ...range(0, 42).map((index) => [100 + index, [2100 + index]]),
  ]);
  const ben = person(2, "Ben Muster", "1.2.only", [[41, [3101, 3102]]]);
  // Carla: 5.100 faces, more than one call may carry.
  const carla = person(
    3,
    "Carla Test",
    "1.3.only",
    range(0, 51).map((index) => [500 + index, range(10000 + index * 100, 100)]),
  );
  // Dora: 30 single-face groups, so most of them lie below the first screen.
  const dora = person(
    4,
    "Dora Probe",
    "1.4.only",
    range(0, 30).map((index) => [700 + index, [4000 + index]]),
  );
  const people = [anna, ben, carla, dora];
  let serverSortsByCount = false;
  let batchReady = false;
  let suggestionState = "waiting";
  let blocker;
  const entry = (item, groupOffset, groupLimit) => {
    const groups = item.groups
      .map(([cluster_id, ids]) => [cluster_id, ids.filter((id) => !item.gone.has(id))])
      .filter(([, ids]) => ids.length)
      .map(([cluster_id, face_ids]) => ({
        cluster_id,
        face_ids,
        face_confidences: face_ids.map(() => 0.9),
        preview_face_ids: face_ids.slice(0, 6),
        face_count: face_ids.length,
        confidence: 0.9,
        min_confidence: 0.85,
        best_distance: 0.3,
        min_votes: 3,
        min_margin: 0.1,
      }));
    return {
      person_id: item.person_id,
      person_name: item.person_name,
      token: item.token,
      face_count: groups.reduce((sum, group) => sum + group.face_ids.length, 0),
      group_count: groups.length,
      group_offset: groupOffset,
      groups: groups.slice(groupOffset, groupOffset + groupLimit),
    };
  };
  const reads = [];
  const accepts = [];
  const dismissals = [];
  let driftInRemainingAnnaPage = false;
  let dismissAttempts = 0;
  let readsWhenAnnaAccepted = -1;
  let releaseFirstChunk;
  const firstChunk = new Promise((resolve) => {
    releaseFirstChunk = resolve;
  });
  let readsWhenDoraAccepted = -1;
  let releaseDoraWrite;
  const doraWrite = new Promise((resolve) => {
    releaseDoraWrite = resolve;
  });
  let releaseEvaPreview;
  const evaPreview = new Promise((resolve) => {
    releaseEvaPreview = resolve;
  });

  try {
    const library = await (await page.request.get(webBase + "/api/library-identity")).json();
    await page.addInitScript(() => {
      window.EventSource = class TestEventSource extends window.EventSource {
        constructor(url, options) {
          super(url, options);
          window.suggestionTestEvents = this;
        }
      };
    });
    await page.route("**/api/person-suggestions/status", (route) =>
      route.fulfill({
        json: {
          library_id: library.library_id,
          generation: 1,
          state: "idle",
          face_work: { batch: suggestionState, outliers: "idle" },
          ...(suggestionState === "waiting" && {
            reason: "import",
            blocking_import_job_id: blocker,
          }),
        },
      }),
    );
    // Per-group proposals stay empty, so the batch is the only content of "Vorschläge".
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({
        headers: { "X-Person-Suggestions-Pending": "0", "X-Person-Suggestions-Reviewable": "1" },
        json: [],
      }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/\d+\/crop\?/, async (route) => {
      if (new URL(route.request().url()).pathname === "/api/faces/6099/crop") await evaPreview;
      return route.fulfill({ contentType: "image/svg+xml", body: portrait });
    });
    await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, (route) => {
      const params = new URL(route.request().url()).searchParams;
      const personId = Number(params.get("person_id")) || undefined;
      const groupOffset = Number(params.get("group_offset")) || 0;
      const groupLimit = Number(params.get("group_limit")) || 40;
      reads.push({ personId, groupOffset, groupLimit });
      if (!batchReady) {
        return route.fulfill({
          json: {
            library_id: "fixture",
            generation: 1,
            pending: true,
            reviewable: false,
            total: 0,
            offset: 0,
            limit: 10,
            items: [],
          },
        });
      }
      const items = people
        .map((item) => entry(item, groupOffset, groupLimit))
        .filter(
          (item) => item.face_count > 0 && (personId === undefined || item.person_id === personId),
        );
      if (driftInRemainingAnnaPage && personId === 1 && groupOffset === 40 && groupLimit === 200) {
        driftInRemainingAnnaPage = false;
        items[0].groups.pop();
      }
      // The real server lists the persons with the most faces first.
      if (serverSortsByCount) items.sort((left, right) => right.face_count - left.face_count);
      return route.fulfill({
        json: {
          library_id: "fixture",
          generation: 1,
          pending: false,
          reviewable: true,
          total: items.length,
          offset: 0,
          limit: 10,
          items,
        },
      });
    });
    await page.route("**/api/person-batch-suggestions/accept", async (route) => {
      const body = route.request().postDataJSON();
      accepts.push(body);
      const calls = accepts.filter((item) => item.person_id === body.person_id).length;
      const ok = (item) => {
        body.face_ids.forEach((id) => item.gone.add(id));
        return route.fulfill({
          json: {
            status: "ok",
            accepted_count: body.face_ids.length,
            cluster_ids: [],
            history_action: {
              id: `history-${accepts.length}`,
              action: "accept_person_batch",
              face_count: body.face_ids.length,
            },
          },
        });
      };
      if (body.person_id === 1) {
        if (calls === 1) {
          // Someone else changed the proposals meanwhile: the token is outdated.
          anna.token = "1.1.second";
          return route.fulfill({
            status: 409,
            json: { detail: "Die Sammelvorschläge haben sich geändert." },
          });
        }
        readsWhenAnnaAccepted = reads.length;
        return ok(anna);
      }
      if (body.person_id === 4) {
        await doraWrite;
        return ok(dora);
      }
      if (body.person_id === 5) return ok(people.find((item) => item.person_id === 5));
      if (calls === 1) {
        await firstChunk;
        return ok(carla);
      }
      if (calls === 2) {
        return route.fulfill({
          status: 409,
          json: {
            code: "person_suggestion_photo_conflict",
            detail: "Zwei Gesichter stammen aus demselben Foto.",
            conflicts: [[15050, 15051]],
          },
        });
      }
      return ok(carla);
    });
    await page.route("**/api/person-batch-suggestions/dismiss", (route) => {
      dismissAttempts += 1;
      if (dismissAttempts === 1) {
        return route.fulfill({
          status: 503,
          headers: { "Retry-After": "1" },
          json: { detail: "Die Bibliothek ist beschäftigt." },
        });
      }
      const body = route.request().postDataJSON();
      dismissals.push(body);
      body.face_ids.forEach((id) => ben.gone.add(id));
      return route.fulfill({ json: { dismissed_count: body.face_ids.length } });
    });

    // While the suggestions are computed the wait is explained honestly, and announced as a status.
    await page.goto(`${webBase}/#/gesichter-pruefen/vorschlaege`);
    await page.getByRole("button", { name: "Sammelprüfung nach Person" }).click();
    const pending = page.locator(".person-batch-review__pending");
    await pending.getByRole("heading", { name: "Vorschläge sind noch nicht bereit" }).waitFor();
    await pending
      .getByRole("status")
      .filter({ hasText: "Wartet, bis die Importe abgeschlossen sind" })
      .waitFor();
    await pending.getByRole("button", { name: "In Aktivitäten ansehen" }).press("Enter");
    const panel = page.getByRole("region", { name: "Aktivitäten", exact: true });
    const suggestionTask = panel.locator('[data-activity-task="library:person-suggestions"]');
    await suggestionTask.and(page.locator(":focus")).waitFor();
    await suggestionTask
      .getByText("Wartet, bis die Importe abgeschlossen sind.", { exact: true })
      .waitFor();
    assert.equal(
      await suggestionTask.getByRole("button", { name: "Import ansehen", exact: true }).count(),
      0,
    );
    blocker = "fixture-blocking-import";
    await page.evaluate((id) => {
      window.suggestionTestEvents.dispatchEvent(
        new MessageEvent("imports", {
          data: JSON.stringify({
            jobs: [
              {
                id,
                status: "running",
                folder_path: "/Bilder/Reise",
                stage: "processing",
                total_images: 10,
                processed_images: 2,
                added_images: 2,
                processed_faces: 0,
                eta_seconds: null,
              },
            ],
            active_job_ids: [id],
            active_job_id: id,
            running_count: 1,
            queued_count: 0,
            overall_eta_seconds: null,
          }),
        }),
      );
      document.dispatchEvent(new Event("visibilitychange"));
    }, blocker);
    await suggestionTask.getByRole("button", { name: "Import ansehen", exact: true }).click();
    const importTask = panel.locator(`[data-activity-task="import:${blocker}"]`);
    await importTask.and(page.locator(":focus")).waitFor();
    await panel.getByRole("button", { name: "Aktivitäten schließen" }).click();
    await pending.getByRole("button", { name: "Import in Aktivitäten ansehen" }).press("Enter");
    await importTask.and(page.locator(":focus")).waitFor();
    suggestionState = "idle";
    await page.evaluate(() => {
      window.suggestionTestEvents.dispatchEvent(
        new MessageEvent("imports", {
          data: JSON.stringify({
            jobs: [],
            active_job_ids: [],
            active_job_id: null,
            running_count: 0,
            queued_count: 0,
            overall_eta_seconds: null,
          }),
        }),
      );
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await suggestionTask.waitFor({ state: "hidden" });
    await panel.getByRole("button", { name: "Aktivitäten schließen" }).click();
    batchReady = true;
    await pending.getByRole("button", { name: "Status erneut prüfen" }).click();
    const card = page.locator('[data-person-batch="1"]');
    await card
      .getByRole("heading", { name: "Gehören diese Gesichter zu „Anna Beispiel“?" })
      .waitFor();
    const queue = page.getByRole("navigation", { name: "Personen mit Sammelvorschlägen" });
    assert.equal(await queue.getByRole("button").count(), 4);
    const tile = (faceId) => page.locator(`[data-batch-face="${faceId}"]`);
    const checked = async (faceId) => (await tile(faceId).getAttribute("aria-checked")) === "true";
    const seenFaces = (candidate) =>
      candidate
        .locator("[data-batch-face][data-seen]")
        .evaluateAll((tiles) => tiles.map((face) => Number(face.dataset.batchFace)));
    const fullConfirmation = page.getByRole("dialog", { name: "Ganze Auswahl zuordnen?" });
    const fullChoice = async (candidate, count) => {
      await candidate.getByRole("button", { name: "Weitere Vorschlagsaktionen" }).click();
      return candidate.getByRole("button", {
        name: `Alle ${count} der Auswahl zuordnen …`,
        exact: true,
      });
    };
    const confirmAll = async (candidate, count) => {
      await (await fullChoice(candidate, count)).click();
      await fullConfirmation.getByRole("button", { name: `Alle ${count} zuordnen` }).click();
    };
    const accept = (candidate) => candidate.locator(".person-batch-card__actions .primary-button");

    await tile(2001).and(page.locator("[data-seen]")).waitFor();
    await tile(2001).click();
    assert.equal(await checked(2001), false);
    await page.keyboard.press("j");
    await tile(2004).and(page.locator(":focus")).waitFor();
    await page.keyboard.press("x");
    assert.equal(await checked(2004), false);
    assert.equal(await checked(2005), false);

    // Explicit bulk confirmation lists the exact amount, and Escape makes no write.
    await (await fullChoice(card, "45 Gesichter")).click();
    await fullConfirmation.getByText(/^45 Gesichter werden/).waitFor();
    await fullConfirmation
      .getByRole("button", { name: "Abbrechen" })
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("Escape");
    await fullConfirmation.waitFor({ state: "hidden" });
    assert.equal(accepts.length, 0);

    // Enter submits only the previews actually reviewed and keeps explicit exclusions.
    await tile(2001).focus();
    await page.waitForTimeout(800);
    const seenAtAccept = (await seenFaces(card)).filter((id) => ![2001, 2004, 2005].includes(id));
    assert.ok(seenAtAccept.length >= 2 && seenAtAccept.length < 40);
    await page.keyboard.press("Enter");
    await card.getByText(/Deine Abwahl bleibt erhalten\./).waitFor();
    assert.deepEqual(accepts[0], {
      person_id: 1,
      token: "1.1.first",
      face_ids: seenAtAccept,
      record_history: true,
    });
    assert.equal(await checked(2001), false);
    assert.equal(await checked(2004), false);
    // Even an inconsistent later page of the same snapshot must not submit a different amount.
    driftInRemainingAnnaPage = true;
    await confirmAll(card, "45 Gesichter");
    await card
      .getByText("Die Auswahl hat sich geändert. Prüfe den Umfang und bestätige erneut.")
      .waitFor();
    assert.equal(accepts.length, 1, "The changed subset was submitted without confirming it");
    await confirmAll(card, "45 Gesichter");
    await page.getByText("45 Gesichter „Anna Beispiel“ zugeordnet.").waitFor();
    const annaSelection = [2002, 2003, 2006, ...range(2100, 42)];
    assert.ok(
      reads.some(
        (read) => read.personId === 1 && read.groupOffset === 40 && read.groupLimit === 200,
      ),
      "The groups not seen yet were not loaded before accepting",
    );
    assert.equal(accepts.length, 2);
    assert.equal(accepts[1].token, "1.1.second");
    assert.deepEqual(accepts[1].face_ids, annaSelection);

    // The queue moves on. Anna is still listed with the faces left out, but stays settled.
    const benCard = page.locator('[data-person-batch="2"]');
    await benCard
      .getByRole("heading", { name: "Gehören diese Gesichter zu „Ben Muster“?" })
      .waitFor();
    const reloaded = () =>
      reads.slice(readsWhenAnnaAccepted).some((read) => read.personId === undefined);
    for (let attempt = 0; attempt < 50 && !reloaded(); attempt += 1) await page.waitForTimeout(100);
    assert.ok(reloaded(), "The batch did not reload after accepting");
    await page.waitForTimeout(300);
    assert.equal(await card.count(), 0, "The accepted person came back with the faces left out");
    assert.equal(await queue.getByRole("button", { name: /Anna Beispiel/ }).count(), 0);

    await tile(3101).and(page.locator(":focus")).waitFor();
    await tile(3101).and(page.locator("[data-seen]")).waitFor();
    await page.keyboard.press("Space");
    assert.equal(await checked(3101), false);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(
      await benCard.evaluate((section) => section.scrollWidth <= section.clientWidth + 1),
      "The batch card must fit within a compact viewport",
    );

    // A busy library is retried once, with a visible notice.
    await benCard.getByRole("button", { name: "Weitere Vorschlagsaktionen" }).click();
    await benCard.getByRole("button", { name: "1 Gesicht nicht mehr vorschlagen …" }).click();
    await page
      .getByRole("dialog", { name: "Vorschläge ablehnen?" })
      .getByRole("button", { name: "1 Gesicht ablehnen" })
      .click();
    await page
      .locator('.library-busy-notice[role="status"]')
      .getByText("Bibliothek ist kurz beschäftigt – wird wiederholt …")
      .waitFor();
    await page
      .getByText("Ein Gesicht wird dieser Person nicht mehr vorgeschlagen.", { exact: true })
      .waitFor();
    assert.equal(dismissAttempts, 2);
    assert.deepEqual(dismissals, [{ person_id: 2, face_ids: [3101] }]);
    await page.setViewportSize({ width: 1180, height: 812 });

    // Leaving Pro Person keeps the reviewer's place: marks and viewed faces survive „Einzelne Gruppen“
    // and another area (#321), while the hidden card holds no face images (#317).
    await tile(3102).and(page.locator("[data-seen]")).waitFor();
    await tile(3102).click();
    assert.equal(await checked(3102), false);
    await page.waitForTimeout(800);
    await tile(3102).and(page.locator("[data-seen]")).waitFor();
    await page.getByRole("button", { name: "Zur Vorschlagsliste", exact: true }).click();
    await page.locator(".person-batch-review").waitFor({ state: "hidden" });
    // Hidden, the review keeps its place but holds no face images (#317).
    assert.equal(
      await page.locator(".person-batch-review img").count(),
      0,
      "The hidden batch kept its face images",
    );
    // Switching to another area and back keeps the reviewer's marks and what was seen (#321).
    const reviewTabs = page.getByRole("navigation", { name: "Prüfbereiche" });
    await reviewTabs.getByRole("button", { name: /^Ohne Namen/ }).click();
    await page.waitForURL("**/#/gesichter-pruefen/ohne-namen");
    await reviewTabs.getByRole("button", { name: /^Vorschläge/ }).click();
    await page.getByRole("button", { name: "Sammelprüfung nach Person" }).click();
    await benCard.waitFor();
    assert.equal(
      await tile(3102).getAttribute("data-seen"),
      "true",
      "Coming back lost the viewed face",
    );
    assert.equal(
      await checked(3102),
      false,
      "Coming back re-selected a face the reviewer had unchecked",
    );
    await benCard.locator("img").first().waitFor();
    await tile(3102).click();
    assert.equal(await checked(3102), true);

    // More faces than one call carries: saved in steps with progress; a conflict stops it midway.
    await queue.getByRole("button", { name: /Carla Test/ }).click();
    const carlaCard = page.locator('[data-person-batch="3"]');
    await carlaCard
      .getByRole("heading", { name: "Gehören diese Gesichter zu „Carla Test“?" })
      .waitFor();
    // Only groups near the screen render their previews, so a long card stays light (24 shown faces x 51 groups = 1.224).
    await carlaCard.locator("img").first().waitFor();
    await page.waitForTimeout(300);
    const renderedPreviews = await carlaCard.locator("img").count();
    assert.ok(
      renderedPreviews > 0 && renderedPreviews < 400,
      `${renderedPreviews} previews were rendered for 51 groups`,
    );
    assert.equal(
      (await carlaCard.locator("[data-batch-face]").count()) > renderedPreviews,
      true,
      "Tiles and selection stay for every shown face",
    );
    await confirmAll(carlaCard, "5.100 Gesichter");
    await page
      .locator(".person-batch-progress")
      .getByText("0 von 5.100 Gesichtern „Carla Test“ zugeordnet …")
      .waitFor();
    await page.getByRole("progressbar", { name: "Fortschritt für „Carla Test“" }).waitFor();
    releaseFirstChunk();
    await carlaCard
      .getByText("5.000 von 5.100 Gesichtern wurden „Carla Test“ bereits zugeordnet.")
      .waitFor();
    await carlaCard.getByText("Zwei Gesichter stammen aus demselben Foto.").waitFor();
    const carlaCalls = accepts.filter((item) => item.person_id === 3);
    assert.deepEqual(
      carlaCalls.map((item) => item.face_ids.length),
      [5000, 100],
    );
    assert.ok(
      carlaCalls.every((item) => item.token === "1.3.only"),
      "Every step uses the reviewed snapshot",
    );
    assert.deepEqual(carlaCalls[1].face_ids, range(15000, 100));
    // The conflicting group is shown in full, although it was never loaded before.
    await carlaCard.getByRole("button", { name: "Ersten Widerspruch anzeigen" }).click();
    await tile(15050).and(page.locator(":focus")).waitFor();
    await tile(15050).locator("img").waitFor();
    await tile(15050).and(page.locator("[data-seen]")).waitFor();
    await page.keyboard.press("Space");
    await confirmAll(carlaCard, "99 Gesichter");
    await page.getByText("99 Gesichter „Carla Test“ zugeordnet.").waitFor();
    assert.deepEqual(
      accepts.at(-1).face_ids,
      range(15000, 100).filter((id) => id !== 15050),
    );

    // A partial accept keeps the person in place: only the faces seen go, the card shrinks, and the
    // reloaded order (the server lists the biggest card first) does not move it.
    await queue.getByRole("button", { name: /Dora Probe/ }).click();
    const doraCard = page.locator('[data-person-batch="4"]');
    await doraCard
      .getByRole("heading", { name: "Gehören diese Gesichter zu „Dora Probe“?" })
      .waitFor();
    const order = async () =>
      (await queue.getByRole("button").allInnerTexts()).map((text) =>
        text.trim().split(/\s+/).slice(0, 2).join(" "),
      );
    const orderBefore = await order();
    assert.deepEqual(orderBefore, ["Ben Muster", "Dora Probe"]);
    await page.waitForTimeout(800);
    // A held Enter on the main button asks once; the repeats must not answer the question.
    const acceptDora = await fullChoice(doraCard, "30 Gesichter");
    await acceptDora.focus();
    await page.keyboard.down("Enter");
    await page.keyboard.down("Enter");
    await page.keyboard.down("Enter");
    await page.keyboard.up("Enter");
    await fullConfirmation.waitFor();
    assert.equal(
      accepts.filter((item) => item.person_id === 4).length,
      0,
      "A held Enter assigned the faces",
    );
    await page.keyboard.press("Escape");
    await fullConfirmation.waitFor({ state: "detached" });
    const doraSeen = await doraCard
      .locator("[data-batch-face][data-seen]")
      .evaluateAll((tiles) => tiles.map((item) => Number(item.dataset.batchFace)));
    assert.ok(
      doraSeen.length > 0 && doraSeen.length < 30,
      `${doraSeen.length} faces counted as seen`,
    );
    const viewedLabel = `${doraSeen.length} ${doraSeen.length === 1 ? "Gesicht" : "Gesichter"}`;
    // From now on the server lists Dora first. Earlier, unrelated reloads (background events) keep the
    // order, so the check below shows that the partial accept pins it, not that nothing reloaded.
    serverSortsByCount = true;
    await accept(doraCard).click();
    await doraCard
      .getByRole("heading", {
        name: `Gehören diese Gesichter zu „Dora Probe“?`,
      })
      .waitFor();
    await doraCard.getByText("Zuordnung wird gespeichert …").waitFor();
    assert.equal(
      await doraCard.locator(".person-batch-card__actions .primary-button").isDisabled(),
      true,
      "The card was not locked while saving",
    );
    assert.deepEqual(await order(), orderBefore, "The partly accepted person moved");
    assert.deepEqual(accepts.at(-1), {
      person_id: 4,
      token: "1.4.only",
      face_ids: doraSeen,
      record_history: true,
    });
    readsWhenDoraAccepted = reads.length;
    releaseDoraWrite();
    await page.getByText(`${viewedLabel} „Dora Probe“ zugeordnet.`).waitFor();
    const reloadedAfterDora = () =>
      reads.slice(readsWhenDoraAccepted).some((read) => read.personId === undefined);
    for (let attempt = 0; attempt < 50 && !reloadedAfterDora(); attempt += 1)
      await page.waitForTimeout(100);
    assert.ok(reloadedAfterDora(), "The batch did not reload after the partial accept");
    await page.waitForTimeout(400);
    assert.deepEqual(await order(), orderBefore, "The reload moved the partly accepted person");
    await doraCard
      .getByRole("heading", {
        name: `Gehören diese Gesichter zu „Dora Probe“?`,
      })
      .waitFor();
    assert.equal(
      await doraCard.locator(".person-batch-card__actions .primary-button").isDisabled(),
      false,
      "The card stayed locked",
    );
    // Leaving the card releases the order again.
    await queue.getByRole("button", { name: /Ben Muster/ }).click();
    await page.locator('[data-person-batch="2"]').waitFor();

    // Expansion renders a long group but does not mean the reviewer saw the bottom of it.
    const eva = person(5, "Eva Beispiel", "1.5.only", [[801, range(6000, 100)]]);
    people.push(eva);
    await page.reload();
    await page.getByRole("button", { name: "Sammelprüfung nach Person" }).click();
    await page.setViewportSize({ width: 390, height: 640 });
    await queue.getByRole("button", { name: /Eva Beispiel/ }).click();
    const evaCard = page.locator('[data-person-batch="5"]');
    const onlyViewed = accept(evaCard);
    await evaCard.getByRole("button", { name: "+76 weitere anzeigen", exact: true }).click();
    const lastFace = tile(6099);
    assert.ok(
      await lastFace.evaluate(
        (element) => element.getBoundingClientRect().top >= window.innerHeight,
      ),
      "The test requires the last expanded tile to be entirely offscreen",
    );
    await onlyViewed.waitFor();
    const firstViewedRequest = page.waitForRequest(
      (request) =>
        request.method() === "POST" &&
        request.url().endsWith("/api/person-batch-suggestions/accept"),
    );
    await onlyViewed.click();
    const firstViewedIds = (await firstViewedRequest).postDataJSON().face_ids;
    assert.ok(
      firstViewedIds.length > 0 && !firstViewedIds.includes(6099),
      "An offscreen tile was assigned as viewed",
    );
    await evaCard
      .getByRole("heading", {
        name: `Gehören diese Gesichter zu „Eva Beispiel“?`,
      })
      .waitFor();
    await lastFace.evaluate((element) => element.scrollIntoView({ block: "center" }));
    await lastFace.locator("img").waitFor();
    await page.waitForTimeout(500);
    assert.equal(
      await lastFace.getAttribute("data-seen"),
      null,
      "The viewport marked a loading placeholder as seen",
    );
    releaseEvaPreview();
    await lastFace.and(page.locator("[data-seen]")).waitFor();
    const nextViewedRequest = page.waitForRequest(
      (request) =>
        request.method() === "POST" &&
        request.url().endsWith("/api/person-batch-suggestions/accept"),
    );
    await onlyViewed.click();
    assert.ok(
      (await nextViewedRequest).postDataJSON().face_ids.includes(6099),
      "The tile was not assignable after viewing it",
    );

    // The per-group view stays one click away.
    await page.getByRole("button", { name: "Zur Vorschlagsliste", exact: true }).click();
    await page.locator(".person-batch-review").waitFor({ state: "hidden" });
  } finally {
    releaseEvaPreview();
    await page.close();
  }
};
