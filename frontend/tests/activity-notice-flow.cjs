const assert = require("node:assert/strict");
const source = "/fixture/Reisefotos";
const backup = { path: "/fixture", folders: [source] };
const archive = { path: "/archive", folders: ["/archive/Photos"] };
const emptyQueue = {
  jobs: [],
  active_job_id: null,
  active_job_ids: [],
  running_count: 0,
  queued_count: 0,
  paused_count: 0,
};
async function test(browser, errors, newPage, webBase, width, height) {
  const page = await newPage(browser, width, height, errors);
  await page.addInitScript(() => {
    window.EventSource = class extends EventTarget {
      static CONNECTING = 0;
      constructor() {
        super();
        window.eventStream = this;
        queueMicrotask(() => this.onopen?.(new Event("open")));
      }
      close() {}
    };
  });
  const publish = (topic, body) =>
    page.evaluate(
      ({ topic, body }) =>
        window.eventStream.dispatchEvent(new MessageEvent(topic, { data: JSON.stringify(body) })),
      { topic, body },
    );
  let availability = { unavailable: [] };
  const setUnavailable = (...unavailable) => {
    availability = { unavailable };
    return publish("photo-sources", availability);
  };
  let rechecked = 0;
  await page.route("**/api/photo-sources/recheck", (route) => {
    rechecked++;
    return route.fulfill({ status: 202, json: { scheduled: true } });
  });
  await page.route("**/api/photo-sources/availability", (route) =>
    route.fulfill({ json: availability }),
  );
  const library = await (await page.request.get(webBase + "/api/library-identity")).json();
  const managedId = "c".repeat(32);
  await page.route("**/api/import-sources", (route) =>
    route.fulfill({
      json: {
        library_id: library.library_id,
        sources: [{ id: managedId, folder_path: source }],
      },
    }),
  );
  let queuedImportId = "queued-folder";
  await page.route("**/api/imports", (route) =>
    route.request().method() === "POST"
      ? route.fulfill({ status: 202, json: { id: queuedImportId, status: "queued" } })
      : route.fulfill({ json: emptyQueue }),
  );
  try {
    await page.goto(webBase + "/#/bilder");
    const activityTrigger = page.locator(".activity-center__trigger");
    await activityTrigger.click();
    const popup = page.getByRole("region", { name: "Aktivitäten", exact: true });
    const close = popup.getByRole("button", { name: "Aktivitäten schließen" });
    const pointerHits = (button) =>
      button.evaluate((element) => {
        const r = element.getBoundingClientRect();
        return element.contains(
          document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2),
        );
      });
    await close.focus();
    await publish("imports", emptyQueue);
    const task = {
      id: "notice-test",
      folder_path: source,
      status: "completed",
      stage: "completed",
      total_images: 1,
      processed_images: 1,
      added_images: 1,
      known_images: 0,
      total_faces: 0,
      processed_faces: 0,
      started_at: "2026-12-03T08:03:00Z",
      finished_at: "2026-12-03T08:04:00Z",
      issue_counts: {},
      issues: [],
    };
    await publish("imports", { ...emptyQueue, jobs: [task] });
    await setUnavailable(backup);
    const warning = popup.getByRole("region", { name: "Foto-Speicherorte nicht erreichbar" });
    await warning.getByText(backup.path, { exact: true }).waitFor();
    await warning.getByText(source, { exact: true }).waitFor();
    const sourceLink = warning.getByRole("link", {
      name: `Bilderordner ansehen: ${source}`,
      exact: true,
    });
    await sourceLink.waitFor();
    assert.equal(await sourceLink.getAttribute("href"), `#/bilder/ordner/${managedId}`);
    assert.equal(
      await warning.getByRole("link", { name: "Ordner verwalten", exact: true }).count(),
      0,
    );
    assert.equal(await close.evaluate((el) => document.activeElement === el), true);
    assert.equal(await pointerHits(close), true);
    const recheck = warning.getByRole("button", { name: "Jetzt erneut prüfen", exact: true });
    const bounds = await popup.boundingBox();
    assert.ok(bounds && bounds.x >= -1 && bounds.x + bounds.width <= width + 1);
    assert.ok(await pointerHits(recheck));
    assert.equal(await page.locator(".topbar-import-notice").count(), 0);
    await recheck.click();
    assert.equal(rechecked, 1);
    await popup.waitFor();
    assert.ok(await pointerHits(close));

    const hideWarning = warning.getByRole("button", { name: "Warnung ausblenden", exact: true });
    const showWarnings = popup.getByRole("button", {
      name: "Speicherwarnungen wieder anzeigen",
      exact: true,
    });
    const offlineTrigger = page.getByRole("button", {
      name: "Aktivitäten (Speicher nicht erreichbar)",
      exact: true,
    });
    const nextCheck = page.waitForResponse("**/api/photo-sources/availability");
    await hideWarning.click();
    await warning.waitFor({ state: "hidden" });
    await offlineTrigger.waitFor({ state: "hidden" });
    await showWarnings.waitFor();
    await nextCheck;
    await setUnavailable(backup, archive);
    await offlineTrigger.waitFor();
    await warning.getByText(archive.path, { exact: true }).waitFor();
    assert.equal(
      await warning
        .getByRole("link", { name: "Ordner verwalten", exact: true })
        .getAttribute("href"),
      "#/bilder/ordner",
    );
    assert.equal(await warning.getByText(backup.path, { exact: true }).count(), 0);
    await showWarnings.click();
    await warning.getByText(backup.path, { exact: true }).waitFor();
    await hideWarning.click();
    await warning.waitFor({ state: "hidden" });
    await setUnavailable(archive);
    await setUnavailable(backup, archive);
    await warning.getByText(backup.path, { exact: true }).waitFor();
    assert.equal(await warning.getByText(archive.path, { exact: true }).count(), 0);
    await setUnavailable();
    await warning.waitFor({ state: "hidden" });
    await showWarnings.waitFor({ state: "hidden" });

    const activeJob = {
      ...task,
      id: "active-job",
      status: "running",
      stage: "processing",
      photos_available: 1,
      finished_at: null,
    };
    const updateActiveJob = (status) =>
      publish("imports", {
        ...emptyQueue,
        jobs: [{ ...activeJob, status }, task],
        running_count: Number(status === "running"),
        paused_count: Number(status === "paused"),
      });
    await page.route(/\/api\/imports\/active-job\/(pause|resume)$/, (route) =>
      route.fulfill({ json: { status: "ok" } }),
    );
    await setUnavailable(backup);
    await updateActiveJob("running");
    const runningImport = popup.locator('[data-activity-task="import:active-job"]');
    await runningImport.getByRole("link", { name: "Fotos ansehen", exact: true }).waitFor();
    const waitingJobs = Array.from({ length: 6 }, (_, index) => ({
      ...activeJob,
      id: `waiting-${index}`,
      status: "queued",
      stage: null,
      photos_available: 0,
    }));
    await publish("imports", {
      ...emptyQueue,
      jobs: [activeJob, ...waitingJobs, task],
      running_count: 1,
      queued_count: 6,
    });
    const waiting = popup.getByRole("button", { name: "Warteschlange 6" });
    const history = popup.getByRole("button", { name: "Zuletzt beendet 1" });
    await waiting.waitFor();
    assert.equal(await waiting.getAttribute("aria-expanded"), "false");
    assert.equal(await history.getAttribute("aria-expanded"), "false");
    assert.equal(await popup.locator('[data-activity-task^="import:"]').count(), 1);
    await waiting.press("Enter");
    assert.equal(await popup.locator("#activity-queue .activity-task").count(), 6);
    await waiting.press("Space");
    await waiting.and(page.locator(":focus")).waitFor();
    await history.press("Enter");
    await popup.locator('[data-activity-task="import:notice-test"]').waitFor();
    await history.press("Enter");
    await updateActiveJob("running");
    const pause = runningImport.getByRole("button", { name: /pausieren$/ });
    const pauseRequest = page.waitForRequest("**/api/imports/active-job/pause");
    await pause.click();
    await pauseRequest;
    await updateActiveJob("paused");
    const resume = runningImport.getByRole("button", { name: /fortsetzen$/ });
    const resumeRequest = page.waitForRequest("**/api/imports/active-job/resume");
    await resume.click();
    await resumeRequest;
    await updateActiveJob("running");
    await pause.waitFor();
    await publish("imports", { ...emptyQueue, jobs: [task] });
    await setUnavailable();

    await close.click();
    await popup.waitFor({ state: "hidden" });

    // Queue an import, then open activities while the import notice is still visible.
    await page.getByRole("button", { name: "Bilder hinzufügen", exact: true }).click();
    const picker = page.getByRole("dialog", { name: "Bilderordner hinzufügen" });
    const input = picker.getByRole("textbox", { name: "Pfad zum Bilderordner" });
    await input.fill(source);
    await input.press("Enter");
    await picker.getByRole("button", { name: "Ordner importieren", exact: true }).click();
    await picker.waitFor({ state: "hidden" });
    const toast = page.locator(".topbar-import-notice");
    await toast.getByText("1 Ordner eingereiht").waitFor();
    await page.evaluate(() => {
      const framesWithBoth = [];
      let measuring = true;
      function frame() {
        if (!measuring) return;
        const notice = document.querySelector(".topbar-import-notice");
        const popup = document.querySelector(".activity-center__popover");
        if (notice && popup) {
          const a = notice.getBoundingClientRect();
          const b = popup.getBoundingClientRect();
          const left = Math.max(a.left, b.left),
            top = Math.max(a.top, b.top);
          const right = Math.min(a.right, b.right),
            bottom = Math.min(a.bottom, b.bottom);
          const overlap = Math.max(0, right - left) * Math.max(0, bottom - top);
          framesWithBoth.push({
            overlap,
            width: Math.max(0, right - left),
            height: Math.max(0, bottom - top),
            capturesPointer:
              overlap > 0 &&
              notice.contains(document.elementFromPoint((left + right) / 2, (top + bottom) / 2)),
          });
        }
        requestAnimationFrame(frame);
      }
      requestAnimationFrame(frame);
      window.takeActivityFrames = () => {
        measuring = false;
        return framesWithBoth;
      };
    });
    await activityTrigger.click();
    await popup.waitFor();
    await toast.waitFor({ state: "hidden" });
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    );
    assert.deepEqual(
      await page.evaluate(() => window.takeActivityFrames()),
      [],
      "The import notice and activities popover overlapped during opening",
    );
    assert.ok(await pointerHits(close));
    await close.focus();
    await page.keyboard.press("Escape");
    await popup.waitFor({ state: "hidden" });
    await activityTrigger.and(page.locator(":focus")).waitFor();
    await toast.waitFor();
    await toast.getByRole("button", { name: "Aktivitäten öffnen", exact: true }).click();
    await popup.waitFor();
    await activityTrigger.and(page.locator(":focus")).waitFor();
    assert.equal(await toast.count(), 0);
    assert.ok(await pointerHits(close));
    const openBounds = await popup.boundingBox();
    assert.ok(openBounds && openBounds.x > 0, "The popover needs an outside gutter");
    // Stay in the window gutter, not halfway across the photo grid when the popup is right-aligned.
    await page.mouse.click(Math.min(10, openBounds.x / 2), height - 12);
    await popup.waitFor({ state: "hidden" });

    await page.getByRole("button", { name: "Bilder hinzufügen", exact: true }).click();
    await input.fill(source);
    await input.press("Enter");
    await picker.getByRole("button", { name: "Ordner importieren", exact: true }).click();
    await toast.waitFor();
    await publish("imports", { ...emptyQueue, jobs: [{ ...task, id: "queued-folder" }] });
    await toast.waitFor({ state: "hidden" });
    await activityTrigger.click();
    await popup.getByText("Bilder aus „Reisefotos“ hinzufügen", { exact: true }).waitFor();

    await close.click();
    await popup.waitFor({ state: "hidden" });
    queuedImportId = "1".repeat(32);
    const queueImport = async () => {
      await page.getByRole("button", { name: "Bilder hinzufügen", exact: true }).click();
      await input.fill(source);
      await input.press("Enter");
      await picker.getByRole("button", { name: "Ordner importieren", exact: true }).click();
      await toast.waitFor();
      await publish("imports", {
        ...emptyQueue,
        jobs: [{ ...task, id: queuedImportId, status: "queued", stage: null }],
      });
    };
    await queueImport();
    await toast.getByRole("button", { name: "Aktivitäten öffnen", exact: true }).click();
    await popup.locator(`[data-activity-task="import:${queuedImportId}"]:focus`).waitFor();
    await close.click();
    await popup.waitFor({ state: "hidden" });

    queuedImportId = "2".repeat(32);
    await queueImport();
    await toast.getByRole("button", { name: "Ordner verwalten", exact: true }).click();
    await page.waitForURL(`**/#/bilder/ordner/${managedId}`);
    console.log(
      `PASS activity notices ${width}×${height}: live updates, warning dismissal and recovery, hit testing, and completed import notices`,
    );
  } finally {
    await page.close();
  }
}
const clusterTask = (overrides) => ({
  id: "group-task",
  kind: "unassigned_recluster",
  reason: "manual",
  status: "running",
  created_at: "2026-12-03T08:00:00Z",
  started_at: "2026-12-03T08:00:01Z",
  finished_at: null,
  total_faces: 100,
  processed_faces: 10,
  repaired_faces: 0,
  stage: "processing",
  last_error: null,
  elapsed_seconds: 5,
  cancel_reason: null,
  ...overrides,
});

// #320-D / #321-E: live announcements, wording of paused and stopped system tasks, hardware panel.
async function liveAndSystemTasks(browser, errors, newPage, webBase, width, height) {
  const page = await newPage(browser, width, height, errors);
  await page.addInitScript(() => {
    window.EventSource = class extends EventTarget {
      static CONNECTING = 0;
      constructor() {
        super();
        window.eventStream = this;
        queueMicrotask(() => this.onopen?.(new Event("open")));
      }
      close() {}
    };
  });
  const publish = (topic, body) =>
    page.evaluate(
      ({ topic, body }) =>
        window.eventStream.dispatchEvent(new MessageEvent(topic, { data: JSON.stringify(body) })),
      { topic, body },
    );
  await page.route("**/api/imports", (route) => route.fulfill({ json: emptyQueue }));
  // The earlier real import can schedule a delayed path scan. Its initial HTTP snapshot
  // would otherwise affect this test even though background events are mocked.
  await page.route("**/api/maintenance/image-paths", (route) =>
    route.fulfill({ json: { status: "idle" } }),
  );
  try {
    await page.goto(webBase + "/#/bilder");
    const trigger = page.locator(".activity-center__trigger");
    const live = page.locator(".activity-center__live");
    await live.waitFor({ state: "attached" });
    assert.equal(await live.getAttribute("aria-live"), "polite");
    assert.equal(await live.textContent(), "");
    assert.equal(await trigger.getAttribute("aria-label"), "Aktivitäten");
    await page.evaluate(() => {
      window.liveMutations = 0;
      new MutationObserver((records) => {
        window.liveMutations += records.length;
      }).observe(document.querySelector(".activity-center__live"), {
        childList: true,
        characterData: true,
        subtree: true,
      });
    });
    await publish("autocluster", { task: clusterTask({}) });
    await page
      .getByText("Hintergrundaufgaben laufen: 1", { exact: true })
      .waitFor({ state: "attached" });
    assert.equal(
      await trigger.getAttribute("aria-label"),
      "Aktivitäten (1 Aufgabe)",
      "The accessible name of the trigger changed",
    );
    const mutations = await page.evaluate(() => window.liveMutations);
    await publish("autocluster", { task: clusterTask({ processed_faces: 40 }) });
    await publish("autocluster", { task: clusterTask({ processed_faces: 70 }) });
    await page.waitForTimeout(300);
    assert.equal(
      await page.evaluate(() => window.liveMutations),
      mutations,
      "A progress update was announced",
    );
    await publish("autocluster", {
      task: clusterTask({
        status: "completed",
        stage: "completed",
        processed_faces: 100,
        finished_at: "2026-12-03T08:01:00Z",
      }),
    });
    await page.waitForTimeout(500);
    assert.equal(
      await live.textContent(),
      "Hintergrundaufgaben laufen: 1",
      "The idle state was announced without the debounce",
    );
    await page
      .getByText("Alle Hintergrundaufgaben abgeschlossen", { exact: true })
      .waitFor({ state: "attached", timeout: 4000 });
    assert.equal(
      await trigger.getAttribute("aria-label"),
      "Aktivitäten",
      "The accessible name of the idle trigger changed",
    );

    // System tasks are stopped, not "cancelled"; imports keep the red "Abbrechen".
    await trigger.click();
    const popup = page.getByRole("region", { name: "Aktivitäten", exact: true });
    await popup.waitFor();
    await publish("autocluster", { task: clusterTask({ id: "running-task" }) });
    const running = popup
      .locator(".activity-task")
      .filter({ hasText: "Neue Gesichtsgruppen ordnen" });
    await running
      .getByRole("button", { name: "Neue Gesichtsgruppen ordnen anhalten", exact: true })
      .waitFor();
    assert.equal(await running.locator("button", { hasText: "Abbrechen" }).count(), 0);
    assert.equal(
      await running
        .locator("button", { hasText: "Anhalten" })
        .evaluate((button) => button.classList.contains("activity-task__action--stop")),
      false,
    );

    await running.getByText("10 %", { exact: true }).waitFor();
    const previews = popup.locator('[data-activity-task="previews:current"]');
    const publishPreviews = (user_paused) =>
      publish("thumbnail-warmup", {
        task: {
          status: "paused",
          user_paused,
          total_faces: 40,
          cycle_scanned_faces: 10,
          cache_complete: false,
        },
      });
    await publishPreviews(false);
    const queued = popup.getByRole("button", { name: /^Warteschlange/ });
    await queued.waitFor();
    assert.equal(await queued.getAttribute("aria-expanded"), "false");
    assert.equal(await previews.count(), 0);
    await queued.press("Enter");
    assert.equal(await queued.getAttribute("aria-expanded"), "true");
    await previews.getByText("Wartet", { exact: true }).waitFor();
    assert.equal(await previews.getByText("Pausiert", { exact: true }).count(), 0);
    assert.equal(await previews.getByRole("progressbar").getAttribute("aria-valuenow"), "25");
    await previews.getByRole("button", { name: /pausieren$/ }).focus();
    await publishPreviews(true);
    await previews.getByText("Pausiert", { exact: true }).waitFor();
    await previews.getByRole("button", { name: /fortsetzen$/ }).waitFor();
    assert.equal(await previews.getByRole("button", { name: /pausieren$/ }).count(), 0);
    assert.ok(await popup.evaluate((node) => node.scrollWidth <= node.clientWidth + 1));
    await publish("thumbnail-warmup", { task: null });

    // A scoped regroup superseded by the user's own change waits; it is neither red nor part of the history.
    await publish("autocluster", {
      task: clusterTask({
        id: "scoped",
        kind: "auto_cluster_repair",
        status: "cancelled",
        stage: "cancelled",
        cancel_reason: "superseded",
        finished_at: "2026-12-03T08:02:00Z",
      }),
    });
    const waiting = popup
      .locator(".activity-center__tasks .activity-task")
      .filter({ hasText: "Gesichtsgruppen aufräumen" });
    await waiting
      .getByText("Nach deiner Änderung geht es automatisch weiter.", { exact: true })
      .waitFor();
    assert.match(await waiting.getAttribute("class"), /activity-task--waiting/);
    assert.equal(await waiting.getByRole("button").count(), 0, "The waiting task offers controls");
    assert.equal(
      await popup
        .locator(".activity-center__history .activity-task")
        .filter({ hasText: "Gesichtsgruppen aufräumen" })
        .count(),
      0,
    );
    assert.equal(
      await trigger.getAttribute("aria-label"),
      "Aktivitäten",
      "A waiting task counted as running work",
    );

    // An interrupted full recluster is not rescheduled, so the text must not promise a restart.
    await publish("autocluster", {
      task: clusterTask({
        id: "full",
        kind: "full_recluster",
        status: "cancelled",
        stage: "cancelled",
        cancel_reason: "superseded",
        finished_at: "2026-12-03T08:03:00Z",
      }),
    });
    const full = popup
      .locator(".activity-center__history .activity-task")
      .filter({ hasText: "Gesichtsgruppen aktualisieren" });
    await full.getByText("Unterbrochen", { exact: true }).waitFor();
    assert.equal(await full.getByText(/automatisch fortgesetzt/).count(), 0);
    await publish("autocluster", {
      task: clusterTask({
        id: "user",
        kind: "full_recluster",
        status: "cancelled",
        stage: "cancelled",
        cancel_reason: "user",
        finished_at: "2026-12-03T08:04:00Z",
      }),
    });
    await popup
      .locator(".activity-center__history .activity-task")
      .filter({ hasText: "Abgebrochen" })
      .waitFor();

    // Hardware panel: normal UI font, new label, inside the window.
    const badge = popup.getByRole("button", { name: /^Hardwarestatus:/ });
    assert.equal(await badge.getByText("Rechenleistung", { exact: true }).count(), 1);
    assert.equal(await badge.getByText("Hardware", { exact: true }).count(), 0);
    assert.doesNotMatch(
      await badge.evaluate(
        (element) => getComputedStyle(element.querySelector("strong")).fontFamily,
      ),
      /mono/i,
    );
    await badge.click();
    const panel = popup.getByRole("region", { name: "Hardwarestatus", exact: true });
    await panel.waitFor();
    await panel.scrollIntoViewIfNeeded();
    const fits = await page.evaluate(() => {
      const popover = document.querySelector(".activity-center__popover").getBoundingClientRect();
      const panelBox = document.querySelector(".runtime-status__panel").getBoundingClientRect();
      const box = document.querySelector(".runtime-status__panel");
      return {
        popoverInside:
          popover.left >= -1 &&
          popover.right <= innerWidth + 1 &&
          popover.top >= -1 &&
          popover.bottom <= innerHeight + 1,
        panelInside: panelBox.left >= popover.left - 1 && panelBox.right <= popover.right + 1,
        panelOverflow: box.scrollWidth > box.clientWidth + 1,
      };
    });
    assert.deepEqual(
      fits,
      { popoverInside: true, panelInside: true, panelOverflow: false },
      "The hardware panel is clipped",
    );
    console.log(`PASS activity live region and system tasks ${width}×${height}`);
  } finally {
    await page.close();
  }
}

async function sharedFolderLinks(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 844, errors);
  const first = "a".repeat(32);
  const second = "b".repeat(32);
  const decision = { kind: "unassigned", device: "Beispielgerät" };
  const makeCase = (folder_id, relative_path) => ({
    id: folder_id,
    revision: 1,
    folder_id,
    relative_path,
    reason: "different_decision",
    can_resolve: false,
    local: decision,
    shared: decision,
  });
  const cases = [makeCase(first, "erste.jpg"), makeCase(second, "zweite.jpg")];
  const folder = (id, name, conflict, resolution_pending = false) => ({
    folder_id: id,
    source_path: "/demo/" + name,
    status: "online",
    available: true,
    conflict_count: 1,
    conflicts: [conflict],
    resolution_pending,
  });
  await page.route("**/api/shared-library", (route) =>
    route.fulfill({
      json: {
        status: "online",
        available: true,
        conflict_count: cases.length,
        conflicts: cases,
        folders: [folder(first, "Reise", cases[0], true), folder(second, "Archiv", cases[1])],
      },
    }),
  );
  try {
    await page.goto(webBase + "/#/bilder");
    await page.locator(".activity-center__trigger").click();
    const popup = page.getByRole("region", { name: "Aktivitäten", exact: true });
    const drilldown = popup.getByRole("link", { name: "Fälle für „Reise“ prüfen" });
    await popup.getByText("Entscheidung zur Prüfung vorgemerkt", { exact: true }).waitFor();
    assert.equal(
      await drilldown.getAttribute("href"),
      "#/gesichter-pruefen/abgleich/ordner/" + first,
    );
    await drilldown.click();
    const scoped = page.getByRole("region", { name: "Abgleich prüfen · Reise" });
    await scoped.getByText("erste.jpg", { exact: true }).waitFor();
    assert.equal(await scoped.getByText("zweite.jpg", { exact: true }).count(), 0);
    await scoped.getByRole("link", { name: "Alle Ordner ansehen" }).click();
    const all = page.getByRole("region", { name: "Abgleich prüfen", exact: true });
    await all.getByText("zweite.jpg", { exact: true }).waitFor();
    await page.goto(webBase + "/#/gesichter-pruefen/abgleich/ordner/" + "c".repeat(32));
    await all.getByText(/Fallliste für diesen Ordner ist nicht verfügbar/).waitFor();
    await all.getByText("erste.jpg", { exact: true }).waitFor();
    console.log(
      "PASS activity links: folder-scoped shared conflicts, queued decision and missing-folder fallback",
    );
  } finally {
    await page.close();
  }
}

module.exports = async function activityNoticeFlow(browser, errors, newPage, webBase) {
  await test(browser, errors, newPage, webBase, 1240, 800);
  await test(browser, errors, newPage, webBase, 390, 844);
  await test(browser, errors, newPage, webBase, 320, 568);
  await liveAndSystemTasks(browser, errors, newPage, webBase, 1366, 768);
  await liveAndSystemTasks(browser, errors, newPage, webBase, 640, 360);
  await sharedFolderLinks(browser, errors, newPage, webBase);
};
