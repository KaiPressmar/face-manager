const assert = require("node:assert/strict");

module.exports = async function importReviewFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1920, 1080, errors);
  const jobId = "c0ffee1234567890c0ffee1234567890";
  const completedJobId = "2".repeat(32);
  const reviewHash = "#/gesichter-pruefen/ohne-namen/import/" + jobId;
  const newFaceIds = [101, 102, 103];
  const oldFaceIds = Array.from({ length: 12 }, (_, index) => 104 + index);
  let pendingFaceAnalysis = true;
  let analyzeRequests = 0;
  let ready = false;
  let assigned = false;
  let requestedImportPhotos = false;
  let reviewReads = 0;
  let partialWrites = 0;
  let holdNextReview = false;
  let reviewStarted;
  let releaseReview;
  const heldReview = new Promise((resolve) => {
    releaseReview = resolve;
  });
  const heldReviewStarted = new Promise((resolve) => {
    reviewStarted = resolve;
  });
  let historyDeletes = 0;
  let historyRemoved = false;
  let showImportedGroup;
  const groupPublished = new Promise((resolve) => {
    showImportedGroup = resolve;
  });
  const writes = [];
  const snapshot = () => ({
    jobs: [
      {
        id: jobId,
        folder_path: "/fotos/Urlaubsfotos mit einem besonders langen Ordnernamen",
        status: pendingFaceAnalysis ? "paused" : "running",
        created_at: "2025-06-12T10:00:00Z",
        stage: "finalizing",
        total_images: 3,
        processed_images: 3,
        added_images: 3,
        total_faces: pendingFaceAnalysis ? 0 : 3,
        processed_faces: pendingFaceAnalysis ? 0 : 3,
        pending_face_analysis: pendingFaceAnalysis ? 3 : 0,
        face_analysis_only: pendingFaceAnalysis,
        photos_available: 3,
        review_ready: ready,
        review_face_count: ready && !assigned ? 3 : 0,
      },
      {
        id: completedJobId,
        folder_path: "/fotos/Andere Bildformate",
        status: "completed",
        created_at: "2025-06-11T10:00:00Z",
        stage: "completed",
        total_images: 0,
        processed_images: 0,
        added_images: 0,
        total_faces: 0,
        processed_faces: 0,
        unsupported_format_scan: { counts: { heic: 1, webp: 2 }, scope: "folder", complete: true },
      },
    ].filter((job) => job.id !== completedJobId || !historyRemoved),
    active_job_id: pendingFaceAnalysis ? null : jobId,
    running_count: pendingFaceAnalysis ? 0 : 1,
    queued_count: 0,
    paused_count: pendingFaceAnalysis ? 1 : 0,
  });
  const unrelated = {
    cluster_id: 78,
    cluster_label: "Ältere offene Gruppe",
    person_name: null,
    face_count: 1,
  };
  const group = () => ({
    cluster_id: 77,
    cluster_label: "Gemischte Gruppe",
    person_name: null,
    face_count: assigned ? 12 : 15,
  });
  const makeFace = (id, clusterId) => ({
    id,
    image_id: 1,
    cluster_id: clusterId,
    review_status: "active",
    person_name: null,
    bbox_x: 5,
    bbox_y: 5,
    bbox_w: 25,
    bbox_h: 25,
  });

  try {
    await page.addInitScript(() => {
      window.EventSource = class TestImportEvents extends EventTarget {
        static CONNECTING = 0;
        readyState = 0;
        constructor() {
          super();
          window.testImportEvents = this;
          queueMicrotask(() => this.onopen?.(new Event("open")));
        }
        close() {}
      };
    });
    await page.route("**/api/imports", (route) => route.fulfill({ json: snapshot() }));
    await page.route(`**/api/imports/${jobId}/resume`, (route) => {
      assert.equal(route.request().method(), "POST");
      analyzeRequests += 1;
      pendingFaceAnalysis = false;
      return route.fulfill({ json: { id: jobId, status: "queued" } });
    });
    await page.route(`**/api/imports/${completedJobId}/history`, (route) => {
      assert.equal(route.request().method(), "DELETE");
      historyDeletes += 1;
      if (historyDeletes === 1) {
        return route.fulfill({
          status: 503,
          json: { detail: "Eintrag derzeit nicht erreichbar." },
        });
      }
      historyRemoved = true;
      return route.fulfill({ json: { status: "removed" } });
    });
    const reviewEndpoint = `**/api/imports/${jobId}/review`;
    await page.route(reviewEndpoint, async (route) => {
      reviewReads += 1;
      if (holdNextReview) {
        holdNextReview = false;
        reviewStarted();
        await heldReview;
      }
      return route.fulfill({
        json: {
          review_ready: ready,
          face_ids: ready && !assigned ? newFaceIds : [],
          group_counts: ready && !assigned ? { 77: 3 } : {},
        },
      });
    });
    await page.route(/\/api\/images\?/, async (route) => {
      const url = new URL(route.request().url());
      if (url.searchParams.get("import_job_id") !== jobId) return route.continue();
      assert.equal(url.searchParams.get("all_photos"), "true");
      requestedImportPhotos = true;
      url.searchParams.delete("import_job_id");
      url.searchParams.set("limit", "3");
      const response = await route.fetch({ url: url.href });
      const json = await response.json();
      const items = pendingFaceAnalysis
        ? json.items.map((image) => ({ ...image, faces: [], face_analysis_pending: true }))
        : json.items;
      return route.fulfill({ json: { ...json, items, total: 3, has_more: false } });
    });
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters: [unrelated],
          review_groups: [],
          first_cluster: null,
        },
      }),
    );
    await page.route("**/api/clusters", async (route) => {
      await groupPublished;
      return route.fulfill({ json: [group(), unrelated] });
    });
    await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/clusters/77/faces", (route) =>
      route.fulfill({
        json: {
          ...group(),
          assignment_library_id: "import-review-fixture",
          faces: (assigned ? oldFaceIds : [...newFaceIds, ...oldFaceIds]).map((id) =>
            makeFace(id, 77),
          ),
        },
      }),
    );
    await page.route("**/api/clusters/78/faces", (route) =>
      route.fulfill({
        json: {
          ...unrelated,
          assignment_library_id: "import-review-fixture",
          faces: [makeFace(201, 78)],
        },
      }),
    );
    await page.route("**/api/persons", (route) =>
      route.fulfill({ json: [{ id: 1, name: "Anna Beispiel" }] }),
    );
    await page.route("**/api/faces/batch", (route) => {
      writes.push(route.request().postDataJSON());
      assigned = true;
      return route.fulfill({ json: { status: "ok", updated_count: 3 } });
    });
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>',
      }),
    );

    await page.goto(`${webBase}/#/bilder`);
    const activities = page.getByRole("button", { name: /^Aktivitäten(?: \(.+\))?$/ });
    const panel = page.getByRole("region", { name: "Aktivitäten", exact: true });
    const publishImports = () =>
      page.evaluate(
        (data) =>
          window.testImportEvents.dispatchEvent(
            new MessageEvent("imports", { data: JSON.stringify(data) }),
          ),
        snapshot(),
      );
    await page.waitForFunction(() => window.testImportEvents);
    await publishImports();
    await activities.click();
    const pendingTask = panel.locator(`[data-activity-task="import:${jobId}"]`);
    await pendingTask.getByText("Gesichtsanalyse ausstehend: 3 Fotos", { exact: true }).waitFor();
    assert.equal(await pendingTask.getByText("Keine Prüfung nötig", { exact: true }).count(), 0);
    assert.equal(
      await pendingTask.getByText("Gesichter werden verarbeitet", { exact: true }).count(),
      0,
    );
    const setup = pendingTask.getByRole("link", {
      name: "Modelleinstellungen öffnen",
      exact: true,
    });
    assert.equal(await setup.getAttribute("href"), "#/einstellungen/modelle");
    await pendingTask.getByRole("link", { name: "Fotos ansehen", exact: true }).click();
    await page.waitForURL(`**/#/bilder/import/${jobId}`);
    await page
      .locator(".image-gallery-card")
      .getByText("Gesichtsanalyse ausstehend", { exact: true })
      .first()
      .waitFor();
    assert.ok(
      requestedImportPhotos,
      "Pending photos must remain available through their import scope",
    );
    assert.equal(analyzeRequests, 0, "Viewing the imported pictures may not start face analysis");
    await page.goto(`${webBase}/#/bilder`);
    await activities.click();
    await Promise.all([
      page.waitForResponse(`**/api/imports/${jobId}/resume`),
      pendingTask.getByRole("button", { name: /gesichter analysieren/i }).click(),
    ]);
    assert.equal(analyzeRequests, 1, "Explicit analysis reuses the import resume endpoint");
    requestedImportPhotos = false;
    await publishImports();
    await panel.getByText("Gesichter werden verarbeitet", { exact: true }).waitFor();
    const formatResult = panel.locator("article").filter({ hasText: "Andere Bildformate" });
    await formatResult.getByText("Abgeschlossen mit Hinweisen", { exact: true }).waitFor();
    assert.equal(
      await formatResult.locator("[data-import-format-summary]").textContent(),
      "1 HEIC-Datei und 2 WebP-Dateien wurden wegen nicht unterstützter Formate übersprungen.",
    );
    assert.equal(await formatResult.getByRole("button", { name: /erneut prüfen/ }).count(), 0);
    const removeHistoryEntry = formatResult.getByRole("button", {
      name: /aus der Historie löschen/,
    });
    const confirmation = page.getByRole("dialog", { name: "Eintrag aus der Historie löschen?" });
    const cancel = confirmation.getByRole("button", { name: "Abbrechen", exact: true });
    const remove = confirmation.getByRole("button", { name: "Eintrag löschen", exact: true });
    await removeHistoryEntry.press("Enter");
    await cancel.and(page.locator(":focus")).waitFor();
    await page.keyboard.press("Escape");
    await removeHistoryEntry.and(page.locator(":focus")).waitFor();
    assert.equal(await activities.getAttribute("aria-expanded"), "true");
    assert.equal(historyDeletes, 0);
    await removeHistoryEntry.click();
    await page.mouse.click(2, 2);
    await confirmation.waitFor({ state: "hidden" });
    assert.equal(await activities.getAttribute("aria-expanded"), "true");
    assert.equal(historyDeletes, 0);
    await removeHistoryEntry.click();
    await remove.click();
    await confirmation.getByRole("alert").getByText("Eintrag derzeit nicht erreichbar.").waitFor();
    await remove.click();
    await confirmation.waitFor({ state: "hidden" });
    const focusedActivitiesClose = panel
      .getByRole("button", { name: "Aktivitäten schließen", exact: true })
      .and(page.locator(":focus"));
    await focusedActivitiesClose.waitFor();
    await publishImports();
    await formatResult.waitFor({ state: "hidden" });
    await focusedActivitiesClose.waitFor();
    assert.equal(historyDeletes, 2);

    let previewHistoryDeletes = 0;
    let clusterHistoryDeletes = 0;
    const clusterTask = {
      id: "bulk-history-fixture",
      kind: "full_recluster",
      status: "completed",
      total_faces: 3,
      processed_faces: 3,
      finished_at: "2025-06-11T12:00:00Z",
    };
    const previewTask = {
      status: "idle",
      cache_complete: true,
      last_run_at: "2025-06-11T12:15:00Z",
    };
    await page.route("**/api/imports/history", (route) =>
      route.fulfill({ json: { status: "removed" } }),
    );
    await page.route("**/api/autocluster-tasks/bulk-history-fixture", (route) => {
      assert.equal(route.request().method(), "DELETE");
      clusterHistoryDeletes++;
      return route.fulfill({ json: { status: "removed" } });
    });
    await page.route("**/api/thumbnail-warmup/history", (route) => {
      assert.equal(route.request().method(), "DELETE");
      previewHistoryDeletes++;
      return previewHistoryDeletes === 1
        ? route.fulfill({ status: 503 })
        : route.fulfill({ json: { status: "removed" } });
    });
    await page.evaluate(
      ({ clusterTask, previewTask }) => {
        window.testImportEvents.dispatchEvent(
          new MessageEvent("autocluster", { data: JSON.stringify({ task: clusterTask }) }),
        );
        window.testImportEvents.dispatchEvent(
          new MessageEvent("thumbnail-warmup", { data: JSON.stringify({ task: previewTask }) }),
        );
      },
      { clusterTask, previewTask },
    );
    const clusterHistory = panel.getByText("Gesichtsgruppen aktualisieren", { exact: true });
    const previewHistory = panel.getByText("Bildvorschauen vorbereiten", { exact: true });
    const finished = panel.getByRole("button", { name: "Zuletzt beendet 2" });
    await finished.waitFor();
    assert.equal(await finished.getAttribute("aria-expanded"), "false");
    await finished.press("Enter");
    await clusterHistory.waitFor();
    await previewHistory.waitFor();
    await panel
      .getByRole("button", { name: "Gesamte Aktivitäten-Historie löschen", exact: true })
      .click();
    const clearConfirmation = page.getByRole("dialog", { name: "Aktivitäten-Historie löschen?" });
    const clear = clearConfirmation.getByRole("button", { name: "Historie löschen", exact: true });
    await clear.click();
    await clearConfirmation
      .getByRole("alert")
      .getByText("Einige Einträge konnten nicht gelöscht werden. Versuche es erneut.")
      .waitFor();
    await clusterHistory.waitFor({ state: "hidden" });
    await previewHistory.waitFor();
    await clear.click();
    await clearConfirmation.waitFor({ state: "hidden" });
    await previewHistory.waitFor({ state: "hidden" });
    assert.equal(
      clusterHistoryDeletes,
      1,
      "Clearing the remaining history repeated a successful deletion",
    );
    assert.equal(previewHistoryDeletes, 2);

    await page.setViewportSize({ width: 1100, height: 800 });
    assert.ok(
      await panel.evaluate((element) => element.scrollWidth <= element.clientWidth + 1),
      "Activity results overflow the narrowed window",
    );
    await page.setViewportSize({ width: 1920, height: 1080 });
    assert.equal(await panel.getByRole("link", { name: "Neue Gesichter prüfen" }).count(), 0);
    const activeReview = panel.getByRole("link", { name: "Verarbeitete Gesichter prüfen" });
    await activeReview.waitFor();
    assert.equal(await activeReview.getAttribute("href"), reviewHash);
    await panel.getByRole("link", { name: "Fotos ansehen" }).click();
    await page.waitForURL(`**/#/bilder/import/${jobId}`);
    await page.getByText("3 Bilder", { exact: true }).waitFor();
    assert.ok(requestedImportPhotos, "The gallery did not request photos scoped to this import");

    const partialPage = await newPage(browser, 390, 844, errors);
    await partialPage.addInitScript(() => {
      window.EventSource = class TestPartialImportEvents extends EventTarget {
        static CONNECTING = 0;
        readyState = 0;
        constructor() {
          super();
          queueMicrotask(() => this.onopen?.(new Event("open")));
        }
        close() {}
      };
    });
    await partialPage.route(/\/api\/faces\/40[12]\/crop/, (route) =>
      route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>',
      }),
    );
    await partialPage.route(/\/api\/images\/501\/(file|thumbnail)/, (route) =>
      route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>',
      }),
    );
    await partialPage.route("**/api/images/501/detail?*", (route) =>
      route.fulfill({
        json: {
          id: 501,
          image_path: "/fotos/Gruppe.jpg",
          location_count: 1,
          locations: [],
          image_width: 100,
          image_height: 100,
          faces: [makeFace(401, 77), { ...makeFace(402, 78), bbox_x: 50 }],
        },
      }),
    );
    await partialPage.route(`**/api/imports/${jobId}/review`, (route) =>
      route.fulfill({ json: { review_ready: false, face_ids: [], group_counts: {} } }),
    );
    await partialPage.route("**/api/imports", (route) => route.fulfill({ json: snapshot() }));
    await partialPage.route("**/api/library-identity", (route) =>
      route.fulfill({ json: { library_id: "import-review-fixture" } }),
    );
    await partialPage.route("**/api/persons", (route) =>
      route.fulfill({ json: [{ id: 1, name: "Anna Beispiel" }] }),
    );
    await partialPage.route(`**/api/imports/${jobId}/review/partial`, (route) => {
      if (route.request().method() === "GET")
        return route.fulfill({
          json: {
            library_id: "import-review-fixture",
            review_ready: false,
            items: [
              ...(partialWrites < 2 ? [{ id: 401, image_id: 501, revision: "first" }] : []),
              ...(partialWrites < 3 ? [{ id: 402, image_id: 501, revision: "second" }] : []),
            ],
            next_after: null,
          },
        });
      partialWrites += 1;
      assert.deepEqual(
        route.request().postDataJSON(),
        partialWrites < 3
          ? {
              library_id: "import-review-fixture",
              action: "assign_person",
              person_name: "Anna Beispiel",
              expected_target_person_id: 1,
              faces: [{ id: 401, revision: "first" }],
            }
          : {
              library_id: "import-review-fixture",
              action: "mark_unknown_person",
              faces: [{ id: 402, revision: "second" }],
            },
      );
      return partialWrites === 1
        ? route.fulfill({ status: 503, json: { detail: "Speicherzugriff belegt." } })
        : route.fulfill({ json: { status: "ok", updated_count: 1 } });
    });
    try {
      await partialPage.goto(`${webBase}/${reviewHash}`);
      const partial = partialPage.getByRole("region", { name: "Verarbeitete Gesichter prüfen" });
      const face = partial.getByRole("checkbox", { name: "Gesicht 1" });
      await face.waitFor();
      const crop = await partial
        .getByRole("button", { name: "Original zu Gesicht 1 ansehen" })
        .boundingBox();
      assert.ok(crop && crop.y < 375, "Die Importvorschau beginnt erst unter den Werkzeugen");
      assert.equal(await face.isChecked(), false);
      await face.check();
      await partial.getByRole("checkbox", { name: "Gesicht 2" }).check();
      const original = partial.getByRole("button", { name: "Original zu Gesicht 1 ansehen" });
      await original.click();
      const viewer = partialPage.getByRole("dialog", { name: "Bildansicht" });
      await viewer
        .locator(".hologram-overlay--highlighted[data-face-id='401'] .hologram-box")
        .waitFor();
      assert.equal(await viewer.locator(".hologram-overlay--highlighted").count(), 1);
      await viewer.getByRole("button", { name: "Galerie schließen" }).click();
      await original.and(partialPage.locator(":focus")).waitFor();
      assert.equal(await face.isChecked(), true);
      await original.click();
      await viewer.getByRole("button", { name: "Person zuweisen", exact: true }).click();
      const picker = partialPage.getByRole("dialog", { name: "Person zuweisen" });
      await picker.getByRole("combobox").fill("Anna Beispiel");
      await picker.getByRole("option", { name: "Anna Beispiel" }).click();
      const save = picker.getByRole("button", { name: "Person zuweisen", exact: true });
      await save.click();
      await picker.getByRole("alert").getByText("Speicherzugriff belegt.").waitFor();
      await save.click();
      await viewer.getByText("Gesicht „Anna Beispiel“ zugeordnet.").waitFor();
      await viewer.getByRole("button", { name: "Galerie schließen" }).click();
      await partial
        .getByRole("button", { name: "Original zu Gesicht 2 ansehen" })
        .waitFor({ state: "detached" });
      assert.equal(
        await face.isChecked(),
        true,
        "Zuordnung im Original änderte die übrige Auswahl",
      );
      await partial.getByRole("button", { name: "Aussortieren…", exact: true }).click();
      await partial.getByRole("button", { name: "Als unbekannte Person aussortieren" }).click();
      await partial.getByText("1 Gesicht als unbekannte Person aussortiert.").waitFor();
      assert.equal(ready, false, "Manual review should work before import completion");
    } finally {
      await partialPage.close();
    }

    ready = true;
    await publishImports();
    await activities.click();
    await panel.getByRole("link", { name: "Neue Gesichter prüfen" }).click();
    await page.waitForURL(`**/${reviewHash}`);

    const sidebar = page.getByRole("complementary", { name: "Gesichtsgruppen und Suche" });
    const mixedGroup = sidebar.getByRole("button", {
      name: /Gemischte Gruppe 15 Gesichter · 3 neu/,
    });
    const filter = page.getByRole("combobox", { name: "Gesichtsgruppen filtern", exact: true });
    const openImportFilter = async () => {
      if (!(await filter.isVisible()))
        await sidebar.getByRole("button", { name: /^Filter/ }).click();
      await filter.waitFor();
    };
    await page.getByText("Gesichtsgruppen werden geladen …", { exact: true }).waitFor();
    assert.equal(
      await page.getByText("Keine offenen Gesichter aus diesem Import.", { exact: true }).count(),
      0,
    );
    showImportedGroup();
    await mixedGroup.waitFor();
    await openImportFilter();
    assert.equal(await filter.inputValue(), jobId);
    await page.keyboard.press("Escape");
    assert.equal(await sidebar.getByRole("button", { name: /Ältere offene Gruppe/ }).count(), 0);

    const publishReviewEvent = (reason, source) =>
      page.evaluate(
        ({ reason, source }) => {
          for (let index = 0; index < 6; index += 1) {
            window.testImportEvents.dispatchEvent(
              new MessageEvent("clusters", {
                data: JSON.stringify({ reason, source }),
              }),
            );
          }
        },
        { reason, source },
      );
    await page.clock.install();
    await page.clock.runFor(500);
    const beforeProgress = reviewReads;
    await publishReviewEvent("background_progress", "import");
    await publishReviewEvent("library_identity");
    await page.clock.runFor(500);
    assert.equal(reviewReads, beforeProgress, "Unchanged import progress queried the review scope");
    holdNextReview = true;
    await publishReviewEvent("assignment");
    await page.clock.runFor(400);
    await heldReviewStarted;
    await publishReviewEvent("assignment");
    await publishReviewEvent("import_completed");
    await page.clock.runFor(500);
    assert.equal(
      reviewReads,
      beforeProgress + 1,
      "A slow review response was superseded by another request",
    );
    const trailingReview = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/api/imports/${jobId}/review`) &&
        reviewReads >= beforeProgress + 2,
    );
    releaseReview();
    await (await trailingReview).finished();
    await page.clock.runFor(500);
    assert.equal(
      reviewReads,
      beforeProgress + 2,
      "The changed scope did not converge with a single trailing request",
    );

    const publishReclusterStatus = (status) =>
      page.evaluate(
        (task) =>
          window.testImportEvents.dispatchEvent(
            new MessageEvent("autocluster", { data: JSON.stringify({ task }) }),
          ),
        { ...clusterTask, id: "performance-test", status, stage: "processing", finished_at: null },
      );
    await publishReclusterStatus("running");
    await publishReviewEvent("background_progress", "recluster");
    await page.clock.runFor(500);
    assert.equal(
      reviewReads,
      beforeProgress + 2,
      "While running, recluster checkpoints queried the import review scope",
    );
    const pausedRecluster = page.waitForResponse(reviewEndpoint);
    await publishReclusterStatus("paused");
    await (await pausedRecluster).finished();
    assert.equal(
      reviewReads,
      beforeProgress + 3,
      "Pausing reclustering did not reconcile the import review scope",
    );

    const reconnected = page.waitForResponse(reviewEndpoint);
    await page.evaluate(() => {
      window.testImportEvents.onerror?.(new Event("error"));
      window.testImportEvents.onopen?.(new Event("open"));
    });
    await (await reconnected).finished();
    assert.equal(
      reviewReads,
      beforeProgress + 4,
      "Reconnecting did not reconcile the import review scope",
    );
    const assertReflow = async () => {
      const widths = await page
        .locator('[data-workspace-page="review"] > .page-content')
        .evaluate((element) => [
          document.documentElement.scrollWidth - window.innerWidth,
          element.scrollWidth - element.clientWidth,
        ]);
      assert.ok(
        widths.every((extra) => extra <= 1),
        `Import review overflows by ${widths} pixels`,
      );
    };
    await assertReflow();

    await page.setViewportSize({ width: 1024, height: 800 });
    await mixedGroup.click();
    await page.waitForURL(`**/${reviewHash}/77`);
    await page.getByRole("button", { name: "Zur Gruppenliste" }).click();
    await mixedGroup.and(page.locator(":focus")).waitFor();
    await openImportFilter();
    assert.equal(await filter.inputValue(), jobId);
    await page.keyboard.press("Escape");
    await mixedGroup.click();
    await assertReflow();

    const groupCard = page.locator(".cluster-group-card");
    await page.getByRole("button", { name: "Gesichter auswählen", exact: true }).click();
    const firstNew = groupCard.getByRole("checkbox", { name: "Neues Gesicht 101 auswählen" });
    await firstNew.waitFor();
    assert.equal(await groupCard.getByText("Neu", { exact: true }).count(), 3);
    await page.getByRole("button", { name: "Nur neue auswählen (3 Gesichter)" }).click();
    assert.equal(await groupCard.getByRole("checkbox", { checked: true }).count(), 3);
    assert.equal(
      await groupCard.getByRole("checkbox", { name: "Gesicht 104 auswählen" }).isChecked(),
      false,
    );
    await page
      .locator(".cluster-detail-topbar")
      .getByRole("button", { name: "Person zuweisen", exact: true })
      .click();
    await page
      .getByRole("combobox", { name: "Person suchen oder neuen Namen eingeben" })
      .fill("Anna Beispiel");
    await page.getByRole("option", { name: "Anna Beispiel" }).click();
    const assignment = page.getByRole("dialog", { name: "Person zuweisen" });
    await assignment.getByText("Auswahl · 3 Gesichter", { exact: true }).waitFor();
    const assign = assignment.getByRole("button", { name: "Person zuweisen", exact: true });
    await assign.waitFor();
    await assertReflow();
    await assign.click();
    await page.getByText("Keine offenen Gesichter aus diesem Import.", { exact: true }).waitFor();
    assert.deepEqual(
      writes.map(({ face_ids, person_name }) => ({ face_ids, person_name })),
      [{ face_ids: newFaceIds, person_name: "Anna Beispiel" }],
    );
    const backToQueue = page.getByRole("button", { name: "Zur Gruppenliste", exact: true });
    if (await backToQueue.isVisible()) await backToQueue.click();
    await sidebar.waitFor();
    await openImportFilter();
    await filter.selectOption("");
    await sidebar.getByRole("button", { name: /Gemischte Gruppe 12 Gesichter/ }).waitFor();
    await sidebar.getByRole("button", { name: /Ältere offene Gruppe/ }).waitFor();
    console.log(
      "PASS import review: activity statuses, scoped photos, responsive review, preserved old faces and return to all",
    );
  } finally {
    showImportedGroup();
    releaseReview();
    await page.close();
  }
};
