#!/usr/bin/env node
/* Run through scripts/check-ui.sh so the API and Vite use an isolated fixture. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const albumLibraryFlow = require("./album-library-flow.cjs");
const appearanceSettingsFlow = require("./appearance-settings-flow.cjs");
const archiveAssignmentFlow = require("./archive-assignment-flow.cjs");
const assignmentReviewFlow = require("./assignment-review-flow.cjs");
const clusterSafetyFlow = require("./cluster-safety-flow.cjs");
const compactReviewFlow = require("./compact-review-flow.cjs");
const helpTourFlow = require("./help-tour-flow.cjs");
const importSourcesFlow = require("./import-sources-flow.cjs");
const importReviewFlow = require("./import-review-flow.cjs");
const settingsRestoreFlow = require("./settings-restore-flow.cjs");
const manualFaceFlow = require("./manual-face-flow.cjs");
const workspaceNavigationFlow = require("./workspace-navigation-flow.cjs");
const activityNoticeFlow = require("./activity-notice-flow.cjs");
const windowedGalleryFlow = require("./windowed-gallery-flow.cjs");
const motionGalleryFlow = require("./motion-gallery-flow.cjs");
const mapFaceliftFlow = require("./map-facelift-flow.cjs");
const {
  setMapFilters,
  openMapPosition,
  openMapDisplay,
  setMapStyle,
  getMapStyle,
  openPhotoActions,
} = require("./map-controls.cjs");
const guards = require("./browser-guards.cjs");
const { streetTileFixture } = require("./street-tile-fixture.cjs");
const personDirectoryFlow = require("./person-directory-flow.cjs");
const personNamesFlow = require("./person-names-flow.cjs");
const personProfileReviewFlow = require("./person-profile-review-flow.cjs");
const personSuggestionBatchFlow = require("./person-suggestion-batch-flow.cjs");
const personBatchReviewFlow = require("./person-batch-review-flow.cjs");
const reviewPersonSearchFlow = require("./review-person-search-flow.cjs");
const photoSearchFlow = require("./photo-search-flow.cjs");
const savedFiltersFlow = require("./saved-filters-flow.cjs");
const favoritesFlow = require("./favorites-flow.cjs");
const visualSearchFlow = require("./visual-search-flow.cjs");
const semanticSearchFlow = require("./semantic-search-flow.cjs");
const modelSetupFlow = require("./model-setup-flow.cjs");
const ubuntuStatusFlow = require("./ubuntu-status-flow.cjs");
const faceliftWorkspacesFlow = require("./facelift-workspaces-flow.cjs");
const settingsOrderFlow = require("./settings-order-flow.cjs");
let chromium;
try {
  ({ chromium } = require("playwright"));
} catch {
  console.error(
    "Playwright is unavailable. Set NODE_PATH to an external node_modules containing playwright.",
  );
  process.exit(1);
}

const apiBase = process.env.UI_SMOKE_API_BASE;
const webBase = process.env.UI_SMOKE_WEB_BASE;
if (!apiBase || !webBase) {
  console.error(
    "Run this test through scripts/check-ui.sh (or set UI_SMOKE_API_BASE and UI_SMOKE_WEB_BASE).",
  );
  process.exit(1);
}
const screenshotDir = process.env.UI_SMOKE_SCREENSHOT_DIR;
if (screenshotDir) fs.mkdirSync(screenshotDir, { recursive: true });
const screenshot = async (page, name) => {
  if (screenshotDir)
    await page.screenshot({ path: path.join(screenshotDir, `${name}.png`), fullPage: true });
};

async function newPage(
  browser,
  width,
  height,
  errors,
  {
    persistentPreferences = false,
    legacyPersonNames = true,
    freshModelSetup = false,
    defaultMapDetails = false,
    ...options
  } = {},
) {
  const page = await browser.newPage({ viewport: { width, height }, ...options });
  page.setDefaultTimeout(Number(process.env.UI_SMOKE_TIMEOUT_MS) || 12000);
  page.on("pageerror", (error) => errors.push(error.message));
  guards.attachConsoleGuard(page, errors);
  if (legacyPersonNames) {
    // Most flows predate name parts and read full names in the UI. Serve the real list without display
    // names, as an older server would; the person store then falls back to full names. Flows that
    // exercise short names register their own routes.
    await page.route("**/api/persons", async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      try {
        const response = await route.fetch();
        const persons = await response.json();
        await route.fulfill({
          response,
          json: Array.isArray(persons) ? persons.map(({ id, name }) => ({ id, name })) : persons,
        });
      } catch {
        // The page closed while the request was in flight.
      }
    });
  }
  // Most flows review per-group proposals. An empty batch keeps "Vorschläge" in that mode;
  // flows that exercise the batch per person register their own route, which takes precedence.
  await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({
          json: {
            library_id: null,
            generation: null,
            pending: false,
            reviewable: true,
            total: 0,
            offset: 0,
            limit: 10,
            items: [],
          },
        })
      : route.continue(),
  );
  if (!persistentPreferences) {
    // Each flow starts with fresh presentation preferences unless it exercises
    // installation-wide persistence against the actual test backend.
    const preferences = freshModelSetup ? {} : { model_setup_v2_dismissed: true };
    // Only the tile fixture exercises the online default. Other tests stay local.
    if (!defaultMapDetails) preferences.map_online_details = false;
    await page.route("**/api/ui-preferences", (route) => {
      if (route.request().method() === "PATCH") {
        const { values, only_if_absent } = route.request().postDataJSON();
        for (const [key, value] of Object.entries(values)) {
          if (!only_if_absent || !Object.hasOwn(preferences, key)) preferences[key] = value;
        }
      }
      return route.fulfill({ json: preferences });
    });
  }
  return page;
}

async function assertFocusInDialog(page, dialog) {
  assert.ok(
    await dialog.evaluate((element) => element.contains(document.activeElement)),
    "Focus escaped the open dialog",
  );
}

async function assertTabTrap(page, dialog) {
  const focusable = dialog.locator(
    ':is(a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])):visible',
  );
  // A dialog can still add or enable controls while its content loads; test the trap on the settled set.
  const controls = () =>
    focusable.evaluateAll((elements) =>
      elements.map((element) => element.outerHTML.length).join(","),
    );
  let previous = await controls();
  for (let attempt = 0; attempt < 20; attempt += 1) {
    await page.waitForTimeout(100);
    const current = await controls();
    if (current === previous) break;
    previous = current;
  }
  const first = focusable.first();
  const last = focusable.last();
  await first.focus();
  await page.keyboard.press("Shift+Tab");
  assert.ok(
    await last.evaluate((element) => element === document.activeElement),
    "Shift+Tab did not wrap to the last dialog control",
  );
  await page.keyboard.press("Tab");
  assert.ok(
    await first.evaluate((element) => element === document.activeElement),
    "Tab did not wrap to the first dialog control",
  );
}

async function previewFlow(browser, errors) {
  const page = await newPage(browser, 1280, 800, errors);
  const originals = [];
  const delayedOriginal = gate();
  page.on("request", (request) => {
    if (/\/api\/images\/\d+\/file$/.test(new URL(request.url()).pathname)) {
      originals.push(request.url());
    }
  });
  try {
    let firstPreview = true;
    let originalAttempts = 0;
    await page.route(/\/api\/images\/\d+\/thumbnail(?:\?.*)?$/, (route) => {
      if (!firstPreview) return route.continue();
      firstPreview = false;
      return route.fulfill({ status: 422, body: "Invalid preview fixture" });
    });
    await page.route(/\/api\/images\/\d+\/file(?:\?.*)?$/, async (route) => {
      originalAttempts += 1;
      if (originalAttempts === 1) {
        await delayedOriginal.ready;
        return route.fulfill({ status: 404, body: "Original is offline" });
      }
      if (originalAttempts === 2) {
        return route.fulfill({
          status: 200,
          contentType: "image/jpeg",
          body: "Corrupt original fixture",
        });
      }
      return route.continue();
    });
    await page.goto(`${webBase}/#/bilder`);
    const tile = page.locator("[data-image-id]").first();
    await tile.waitFor();
    await page.getByText("Vorschau nicht verfügbar", { exact: true }).waitFor();
    await page.waitForFunction(() =>
      Array.from(document.querySelectorAll("[data-image-id] img")).some(
        (image) => image.naturalWidth > 0 && image.src.includes("/thumbnail"),
      ),
    );
    const failedTile = page
      .locator("[data-image-id]")
      .filter({ hasText: "Vorschau nicht verfügbar" });
    await failedTile.getByRole("button", { name: /Vorschau von .* erneut laden/ }).click();
    await page.locator('[data-image-id] img[src*="retry="]').waitFor();
    await page.getByText("Vorschau nicht verfügbar", { exact: true }).waitFor({ state: "hidden" });
    assert.deepEqual(originals, [], "The library fetched full-size photos before opening a viewer");
    const opener = tile.locator(".image-gallery-card__open");
    const photoId = await tile.getAttribute("data-image-id");
    await opener.click();
    const dialog = page.getByRole("dialog", { name: "Bildansicht" });
    const previewSelector = `img.gallery-image--preview[src*="/api/images/${photoId}/thumbnail"]`;
    const preview = dialog.locator(previewSelector);
    const previewAlert = dialog
      .getByRole("alert")
      .filter({ hasText: "Die lokale Vorschau wird angezeigt." });
    const retry = dialog.getByRole("button", { name: "Original erneut laden" });
    const originalPath = `/api/images/${photoId}/file`;
    const displayedPreview = (selector) => {
      const image = document.querySelector(`.fullscreen-gallery ${selector}`);
      return (
        image?.naturalWidth > 0 &&
        image.getBoundingClientRect().width > 1 &&
        image.checkVisibility({ opacityProperty: true, visibilityProperty: true })
      );
    };
    await page.waitForFunction(displayedPreview, previewSelector);
    assert.equal(originals.length, 1);
    assert.equal(await previewAlert.count(), 0, "A pending original was treated as failed");
    const previewSource = await preview.getAttribute("src");
    delayedOriginal.release();
    await previewAlert.waitFor();

    const corruptOriginal = page.waitForResponse(
      (response) => new URL(response.url()).pathname === originalPath && response.status() === 200,
    );
    await retry.click();
    await (await corruptOriginal).finished();
    await previewAlert.waitFor();
    await page.waitForFunction(displayedPreview, previewSelector);
    assert.equal(
      await preview.getAttribute("src"),
      previewSource,
      "An undecodable original replaced the matching preview",
    );
    await retry.click();

    const displayedOriginal = (excluded = []) =>
      [
        ...document.querySelectorAll(
          ".fullscreen-gallery img.gallery-image:not(.gallery-image--preview)",
        ),
      ].find(
        (photo) =>
          !excluded.includes(photo.src) &&
          photo.naturalWidth > 0 &&
          photo.getBoundingClientRect().width > 1 &&
          photo.checkVisibility({ opacityProperty: true, visibilityProperty: true }),
      )?.src;
    await page.waitForFunction(displayedOriginal);
    assert.equal(
      originals.length,
      3,
      "Opening and retrying should request only the active original",
    );
    assert.ok(
      originals.every((url) => new URL(url).pathname === originalPath),
      "Retry changed the active photo",
    );
    const firstOriginal = await page.evaluate(displayedOriginal);

    // Hold the second image after the browser has decoded its bytes. A late
    // decode callback can then run even if navigation removed its DOM node.
    await page.evaluate(() => {
      const decode = HTMLImageElement.prototype.decode;
      let holdNext = true;
      HTMLImageElement.prototype.decode = function () {
        const decoded = decode.call(this);
        if (
          !holdNext ||
          !this.matches(".fullscreen-gallery img.gallery-image:not(.gallery-image--preview)")
        )
          return decoded;
        holdNext = false;
        HTMLImageElement.prototype.decode = decode;
        return decoded.then(
          () =>
            new Promise((release) => {
              window.heldGalleryDecode = { src: this.src, release };
            }),
        );
      };
    });
    await page.keyboard.press("ArrowRight");
    const heldOriginal = await (
      await page.waitForFunction(() => window.heldGalleryDecode?.src)
    ).jsonValue();
    assert.notEqual(new URL(heldOriginal).pathname, originalPath);
    await page.keyboard.press("ArrowRight");
    const currentOriginal = await (
      await page.waitForFunction(displayedOriginal, [firstOriginal, heldOriginal])
    ).jsonValue();
    await page.evaluate(async () => {
      window.heldGalleryDecode.release();
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    });
    assert.equal(
      await page.evaluate(displayedOriginal),
      currentOriginal,
      "A late decode replaced the current photo",
    );
    await page.keyboard.press("Escape");
    await page.getByRole("dialog", { name: "Bildansicht" }).waitFor({ state: "hidden" });
    // Focus returns to the photo shown last (two steps further), not to the one that opened the gallery.
    const lastShown = page.locator("[data-image-id] .image-gallery-card__open:focus");
    await lastShown.waitFor();
    assert.notEqual(
      await page.evaluate(() =>
        document.activeElement?.closest("[data-image-id]")?.getAttribute("data-image-id"),
      ),
      photoId,
      "Closing the gallery returned focus to the opener instead of the last shown photo",
    );
    await opener.press("Enter");
    await dialog.waitFor();
    const touchPage = await newPage(browser, 390, 844, errors, { hasTouch: true, isMobile: true });
    try {
      await touchPage.goto(`${webBase}/#/bilder`);
      await touchPage.locator(".image-gallery-card__open").first().tap();
      await touchPage.getByRole("dialog", { name: "Bildansicht" }).waitFor();
    } finally {
      await touchPage.close();
    }
    console.log(
      "PASS photos: opening and focus return, preview and original retries, corrupt media and out-of-order decode",
    );
  } finally {
    delayedOriginal.release();
    await page.close();
  }
}

async function firstAssignmentFlow(browser, errors) {
  const page = await newPage(browser, 900, 680, errors);
  const reviewHash = /#\/gesichter-pruefen\/ohne-namen$/;
  try {
    await page.route("**/api/images?**", async (route) => {
      const response = await route.fetch();
      const images = await response.json();
      await route.fulfill({ response, json: { ...images, available_persons: ["Unbekannt"] } });
    });
    await page.goto(`${webBase}/#/bilder`);
    const assign = page.getByRole("button", { name: "Personen zuordnen", exact: true });
    const openTab = page
      .getByRole("button", { name: /^Ohne Namen/ })
      .and(page.locator('[aria-current="page"]'));
    await assign.click();
    await page.waitForURL(reviewHash);
    await openTab.waitFor();
    await page.locator(".cluster-workspace__sidebar").waitFor();
    assert.equal(await page.locator(".cluster-detail-topbar").isVisible(), false);
    await page.reload();
    // The loading placeholder also renders the current tab. Wait for the
    // actual workspace before opening its compact menu.
    await page.locator(".cluster-workspace__sidebar").waitFor();
    await openTab.waitFor();
    const switcher = page.locator("[data-section-switch]:visible");
    if (await switcher.isVisible()) await switcher.click();
    await page.getByRole("button", { name: /^Mögliche Fehler/ }).click();
    await page
      .getByRole("button", { name: /^Mögliche Fehler/ })
      .and(page.locator('[aria-current="page"]'))
      .waitFor();
    await page.goBack();
    await openTab.waitFor();
    await page.goBack();
    await assign.click();
    await page.waitForURL(reviewHash);
    await openTab.waitFor();
    console.log(
      "PASS first assignment: local route, refresh, back and already-mounted review page",
    );
  } finally {
    await page.close();
  }
}

async function returningPhotoSourceFlow(browser, errors) {
  const page = await newPage(browser, 1040, 770, errors, { colorScheme: "dark" });
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "face-manager-photo-source-"));
  const root = path.join(temporary, "Reisefotos");
  const detached = path.join(temporary, "detached");
  fs.mkdirSync(root);
  let source;
  let libraryId;
  let job;
  const post = (url, body) => page.request.post(`${apiBase}${url}`, { data: body });

  try {
    await page.addInitScript(() => {
      const setTimeout = window.setTimeout.bind(window);
      // The manual action must read availability without waiting for the background poll.
      window.setTimeout = (callback, delay, ...args) =>
        setTimeout(callback, delay === 3000 ? 60000 : delay, ...args);
      const RealEventSource = window.EventSource;
      window.EventSource = class TestEventSource extends RealEventSource {
        addEventListener(type, listener, options) {
          if (type !== "photo-sources") return super.addEventListener(type, listener, options);
          return super.addEventListener(
            type,
            (event) => {
              if (!window.ignorePhotoSourceEvents) listener(event);
            },
            options,
          );
        }
      };
    });
    libraryId = (await (await page.request.get(`${apiBase}/library-identity`)).json()).library_id;
    const registered = await post("/import-sources", { folder_path: root, library_id: libraryId });
    assert.equal(registered.status(), 201);
    source = await registered.json();
    fs.renameSync(root, detached);
    const queued = await post("/imports", { folder_path: root });
    assert.equal(queued.status(), 202);
    job = await queued.json();
    assert.equal((await post("/photo-sources/recheck")).status(), 202);
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("button", { name: /Aktivitäten \(Ordner nicht erreichbar\)/ }).click();
    const warning = page.getByRole("region", { name: "Bilderordner nicht erreichbar" });
    await warning.getByText(root, { exact: true }).waitFor();
    await warning.getByText("Der Bilderordner ist nicht erreichbar", { exact: true }).waitFor();
    await page
      .getByText("Der Import wird fortgesetzt, sobald der Ordner wieder erreichbar ist.", {
        exact: true,
      })
      .waitFor();
    if (screenshotDir) {
      await page
        .getByRole("region", { name: "Aktivitäten", exact: true })
        .screenshot({ path: path.join(screenshotDir, "photo-source-unavailable.png") });
    }

    await page.setViewportSize({ width: 390, height: 730 });
    await warning.getByRole("button", { name: "Jetzt erneut prüfen" }).waitFor();
    assert.ok(
      await warning.evaluate((element) => element.getBoundingClientRect().right <= innerWidth),
    );
    if (screenshotDir) {
      await page
        .getByRole("region", { name: "Aktivitäten", exact: true })
        .screenshot({ path: path.join(screenshotDir, "photo-source-unavailable-compact.png") });
    }

    await page.evaluate(() => {
      window.ignorePhotoSourceEvents = true;
    });
    fs.renameSync(detached, root);
    await page.route(
      "**/api/photo-sources/recheck",
      async (route) => {
        const response = await route.fetch();
        assert.equal(response.status(), 202);
        let unavailable;
        // Hold the acknowledgement until the real probe finishes so its immediate read can observe recovery.
        for (let attempt = 0; attempt < 100; attempt++) {
          ({ unavailable } = await (
            await page.request.get(`${apiBase}/photo-sources/availability`)
          ).json());
          if (unavailable.length === 0) break;
          await new Promise((resolve) => setTimeout(resolve, 50));
        }
        assert.deepEqual(unavailable, []);
        await route.fulfill({ response });
      },
      { times: 1 },
    );
    const refreshed = page.waitForResponse((response) =>
      response.url().endsWith("/api/photo-sources/availability"),
    );
    await warning.getByRole("button", { name: "Jetzt erneut prüfen" }).click();
    assert.deepEqual((await (await refreshed).json()).unavailable, []);
    await warning.waitFor({ state: "hidden" });
    await page.waitForFunction(async (id) => {
      const imports = await (await fetch("/api/imports")).json();
      return imports.jobs.some((entry) => entry.id === id && entry.status === "completed");
    }, job.id);
    console.log(
      "PASS photo source recovery: offline reason, immediate compact recheck without SSE or polling, and same import resumes",
    );
  } finally {
    if (job?.id) await page.request.delete(`${apiBase}/imports/${job.id}`).catch(() => {});
    if (source?.id)
      await page.request
        .delete(`${apiBase}/import-sources/${source.id}?library_id=${libraryId}`)
        .catch(() => {});
    await page.close();
    fs.rmSync(temporary, { recursive: true, force: true });
  }
}

async function localRecoveryFlow(browser, errors) {
  const page = await newPage(browser, 390, 844, errors);
  const firstBackup = gate();
  const firstEnqueue = gate();
  let restores = 0;
  const retryPaths = [];
  try {
    await page.addInitScript(() => {
      window.EventSource = class TestEventSource extends EventTarget {
        constructor() {
          super();
          window.recoveryTestEvents = this;
          queueMicrotask(() => this.onopen?.(new Event("open")));
        }
        close() {}
      };
    });
    let previews = 0;
    await page.route("**/api/database/restore-preview", async (route) => {
      previews += 1;
      if (previews === 1) {
        await firstBackup.ready;
        return route.fulfill({
          status: 400,
          json: { detail: "Die Testdatei ist keine gültige Sicherung." },
        });
      }
      return route.fulfill({
        json: { photos: 2, people: 1, albums: 1, checksum: "preview-checksum" },
      });
    });
    await page.route("**/api/database/import", async (route) => {
      restores += 1;
      assert.equal(route.request().headers()["x-restore-sha256"], "preview-checksum");
      return route.fulfill({ json: { status: "restored", rename_quarantined_count: 2 } });
    });
    await page.route("**/api/database/restore-backup", (route) =>
      route.fulfill({ json: { available: restores > 0 } }),
    );
    await page.route("**/api/imports", async (route) => {
      if (route.request().method() !== "POST") return route.continue();
      retryPaths.push(route.request().postDataJSON().folder_path);
      if (retryPaths.length === 1) {
        await firstEnqueue.ready;
        return route.fulfill({
          status: 400,
          json: { detail: "Der Testordner ist noch nicht erreichbar." },
        });
      }
      return route.fulfill({ status: 202, json: { id: "retry-job", status: "queued" } });
    });
    await page.goto(`${webBase}/#/einstellungen/daten`);
    const backupCard = page
      .locator(".settings-card")
      .filter({ has: page.getByRole("heading", { name: "Daten sichern und wiederherstellen" }) });
    const storage = backupCard.locator("details").filter({ hasText: "Speicherort der Bibliothek" });
    assert.equal(await storage.getAttribute("open"), null);
    await storage.getByText("Speicherort der Bibliothek", { exact: true }).press("Enter");
    assert.notEqual(await storage.getAttribute("open"), null);
    const backupDownload = page.waitForEvent("download");
    await backupCard.getByRole("button", { name: "Sicherung erstellen", exact: true }).click();
    const backup = await backupDownload;
    assert.equal(backup.suggestedFilename(), "face-manager-database.sqlite");
    const backupBytes = fs.readFileSync(await backup.path());
    assert.equal(backupBytes.subarray(0, 16).toString(), "SQLite format 3\u0000");
    await page.route("**/api/database/restore-backup/file", (route) =>
      route.fulfill({
        contentType: "application/octet-stream",
        body: backupBytes,
      }),
    );
    const fileField = backupCard.locator('input[type="file"]');
    const upload = (body) =>
      fileField.setInputFiles({
        name: "demo.sqlite",
        mimeType: "application/octet-stream",
        buffer: Buffer.from(body),
      });
    await upload("invalid");
    await backupCard
      .getByRole("status")
      .filter({ hasText: "Die ausgewählte Sicherung wird geprüft" })
      .waitFor();
    assert.ok(await backupCard.getByRole("button", { name: "Sicherung erstellen" }).isDisabled());
    firstBackup.release();
    await backupCard
      .getByRole("alert")
      .filter({ hasText: "Die Testdatei ist keine gültige Sicherung." })
      .waitFor();
    assert.ok(
      await backupCard.getByRole("button", { name: "Sicherung wiederherstellen" }).isEnabled(),
    );
    await upload("valid fixture");
    const restoreDialog = page.getByRole("dialog", {
      name: "Bibliothek aus Sicherung wiederherstellen?",
    });
    await restoreDialog.getByText("2 Fotos · 1 Person · 1 Album").waitFor();
    await restoreDialog.getByRole("button", { name: "Abbrechen" }).click();
    assert.equal(restores, 0);
    await upload("valid fixture");
    await restoreDialog.getByRole("button", { name: "Bibliothek wiederherstellen" }).click();
    await backupCard
      .getByRole("status")
      .filter({
        hasText:
          "Die Sicherung wurde wiederhergestellt. Unter Dateinamen findest du 2 offene Umbenennungen zur manuellen Prüfung.",
      })
      .waitFor();
    const previousDownload = page.waitForEvent("download");
    await backupCard.getByRole("button", { name: "Vorherige Bibliothek herunterladen" }).click();
    const previous = await previousDownload;
    assert.equal(previous.suggestedFilename(), "face-manager-vorherige-bibliothek.sqlite");
    assert.deepEqual(fs.readFileSync(await previous.path()), backupBytes);
    assert.equal(restores, 1);

    const libraryFolder = backupCard.getByRole("button", { name: "Bibliotheksordner öffnen" });
    const backupFolder = backupCard.getByRole("button", { name: "Sicherungsordner öffnen" });
    assert.equal(await libraryFolder.count(), 0);
    await page.evaluate(() => {
      const outcomes = [
        { status: "cancelled" },
        { status: "error", message: "Der Zielordner ist schreibgeschützt." },
        { status: "saved", path: "/fixture/Meine Sicherung.sqlite" },
        { status: "saved", path: "/fixture/Vorherige Bibliothek.sqlite" },
      ];
      window.nativeBackupCalls = [];
      window.openFolderCalls = [];
      window.pywebview = {
        api: {
          save_library_backup: async (previous) => {
            window.nativeBackupCalls.push(previous);
            return outcomes.shift();
          },
          open_folder: async (path, isFile) => {
            window.openFolderCalls.push([path, isFile]);
            return window.openFolderCalls.length === 2
              ? { status: "error", message: "Der Ordner ist nicht erreichbar." }
              : { status: "opened" };
          },
        },
      };
      window.dispatchEvent(new Event("pywebviewready"));
    });
    const logFolder = page.getByRole("button", { name: "Protokollordner öffnen" });
    const libraryPath = await storage.locator("code").textContent();
    const logPath = await page
      .locator("details")
      .filter({ hasText: "Speicherort des Fehlerprotokolls" })
      .locator("code")
      .textContent();
    await libraryFolder.click();
    await logFolder.press("Enter");
    await page.getByRole("alert").getByText("Der Ordner ist nicht erreichbar.").waitFor();
    const createBackup = backupCard.getByRole("button", {
      name: "Sicherung erstellen",
      exact: true,
    });
    await createBackup.click();
    await backupCard.getByRole("status").getByText("Speichern abgebrochen.").waitFor();
    assert.equal(await backupFolder.count(), 0);
    await createBackup.click();
    await backupCard.getByRole("alert").getByText("Der Zielordner ist schreibgeschützt.").waitFor();
    await createBackup.click();
    await backupCard
      .getByRole("status")
      .getByText("Die Sicherung wurde gespeichert unter „/fixture/Meine Sicherung.sqlite“.")
      .waitFor();
    await backupFolder.click();
    await backupCard.getByRole("button", { name: "Vorherige Bibliothek speichern" }).click();
    await backupCard
      .getByRole("status")
      .getByText(
        "Die vorherige Bibliothek wurde gespeichert unter „/fixture/Vorherige Bibliothek.sqlite“.",
      )
      .waitFor();
    await backupFolder.click();
    assert.deepEqual(await page.evaluate(() => window.nativeBackupCalls), [
      false,
      false,
      false,
      true,
    ]);
    assert.deepEqual(await page.evaluate(() => window.openFolderCalls), [
      [libraryPath, true],
      [logPath, true],
      ["/fixture/Meine Sicherung.sqlite", true],
      ["/fixture/Vorherige Bibliothek.sqlite", true],
    ]);

    await page.evaluate(() => {
      window.recoveryTestEvents.dispatchEvent(
        new MessageEvent("imports", {
          data: JSON.stringify({
            jobs: [
              {
                id: "cancelled-job",
                folder_path: "/fixtures/cancelled",
                status: "cancelled",
                processed_images: 4,
                total_images: 8,
                finished_at: "2026-01-21T12:00:00Z",
                last_error: "/fixtures/cancelled/kaputt.jpg: cannot identify image file",
              },
            ],
            running_count: 0,
            active_job_ids: [],
          }),
        }),
      );
    });
    await page.locator(".activity-center__trigger").click();
    const historyJob = page.locator("article.activity-task").filter({ hasText: "Abgebrochen" });
    await historyJob
      .getByText("„kaputt.jpg“ konnte nicht als Bild gelesen werden und wurde übersprungen.")
      .waitFor();
    const retry = historyJob.getByRole("button", { name: "Ordner erneut prüfen" });
    await retry.evaluate((button) => {
      button.click();
      button.click();
    });
    firstEnqueue.release();
    await page
      .getByRole("alert")
      .filter({ hasText: "Der Testordner ist noch nicht erreichbar." })
      .waitFor();
    assert.deepEqual(retryPaths, ["/fixtures/cancelled"]);
    await retry.click();
    await page
      .getByRole("status")
      .filter({ hasText: "Ordner erneut zur Prüfung eingereiht." })
      .waitFor();
    assert.deepEqual(retryPaths, ["/fixtures/cancelled", "/fixtures/cancelled"]);
    await historyJob.getByText("Abgebrochen", { exact: true }).waitFor();
    await retry.waitFor({ state: "hidden" });

    let targetedRetries = 0;
    await page.route("**/api/imports/partial-job/retry", (route) => {
      targetedRetries += 1;
      assert.equal(route.request().method(), "POST");
      assert.equal(route.request().postData(), null);
      return route.fulfill({ status: 202, json: { id: "partial-retry", status: "queued" } });
    });
    await page.evaluate(() => {
      window.recoveryTestEvents.dispatchEvent(
        new MessageEvent("imports", {
          data: JSON.stringify({
            jobs: [
              {
                id: "partial-job",
                folder_path: "/fixtures/partial",
                status: "completed",
                processed_images: 8,
                total_images: 8,
                finished_at: "2026-01-21T12:10:00Z",
                can_retry_issues: true,
                issue_counts: { directory_unavailable: 1, image_unreadable: 1 },
                issues: [
                  { path: "/fixtures/partial/Unterordner", kind: "directory_unavailable" },
                  { path: "/fixtures/partial/kaputt.jpg", kind: "image_unreadable" },
                ],
              },
            ],
            running_count: 0,
            active_job_ids: [],
          }),
        }),
      );
    });
    const issuesJob = page
      .locator("article.activity-task")
      .filter({ hasText: "Abgeschlossen mit Hinweisen" });
    await issuesJob.getByText("Betroffene Pfade ansehen", { exact: true }).click();
    await issuesJob.getByText("Ordner nicht erreichbar", { exact: true }).waitFor();
    await issuesJob
      .getByText("Datei kann nicht als Bild gelesen werden", { exact: true })
      .waitFor();
    await issuesJob.getByRole("button", { name: "Ausgelassene Pfade erneut prüfen" }).click();
    await page
      .getByRole("status")
      .filter({ hasText: "Ausgelassene Pfade erneut zur Prüfung eingereiht." })
      .waitFor();
    assert.equal(targetedRetries, 1);
    assert.deepEqual(retryPaths, ["/fixtures/cancelled", "/fixtures/cancelled"]);
    await page.getByRole("button", { name: "Aktivitäten schließen" }).click();
    assert.ok(
      await page
        .locator(".activity-center__trigger")
        .evaluate((button) => button === document.activeElement),
    );
    console.log(
      "PASS recovery feedback: backup, whole folder retry, recorded skipped paths and focus return",
    );
  } finally {
    firstBackup.release();
    firstEnqueue.release();
    await page.close();
  }
}

async function collectSourcesFlow(browser, errors) {
  const page = await newPage(browser, 390, 844, errors);
  const queuedPaths = [];
  const firstSource = "/fixtures/fotos";
  const secondSource = "/fixtures/fotos ";
  try {
    await page.route("**/api/images?**", (route) => {
      const query = new URL(route.request().url()).searchParams;
      return route.fulfill({
        json: {
          items: [],
          total: 0,
          offset: Number(query.get("offset")),
          limit: Number(query.get("limit")),
          has_more: false,
          available_persons: [],
        },
      });
    });
    await page.route("**/api/imports", (route) => {
      if (route.request().method() !== "POST") return route.continue();
      const path = route.request().postDataJSON().folder_path;
      queuedPaths.push(path);
      if (path === secondSource && queuedPaths.length === 2) {
        return route.fulfill({ status: 422, json: { detail: "Das Testlaufwerk fehlt." } });
      }
      return route.fulfill({ status: 202, json: { id: path, status: "queued" } });
    });
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("heading", { name: "Deine Fotos an einem Ort" }).waitFor();
    await page.getByRole("button", { name: "Bilderordner auswählen" }).click();
    const dialog = page.getByRole("dialog", { name: "Bilderordner hinzufügen" });
    const pathInput = dialog.getByRole("textbox", { name: "Pfad zum Bilderordner" });
    await pathInput.fill(firstSource);
    await pathInput.press("Enter");
    await pathInput.fill(secondSource);
    await dialog.getByRole("button", { name: "2 Ordner importieren" }).click();
    await dialog.getByText("Das Testlaufwerk fehlt.").waitFor();
    assert.deepEqual(
      await dialog.locator(".import-sources__source-name > span").allTextContents(),
      [secondSource],
    );
    await dialog.getByRole("button", { name: "Ausstehende Ordner erneut versuchen" }).click();
    await dialog.waitFor({ state: "hidden" });
    assert.deepEqual(queuedPaths, [firstSource, secondSource, secondSource]);
    console.log("PASS collecting photos: onboarding, two sources, partial import retry");
  } finally {
    await page.close();
  }
}

async function collectSingleSourceFlow(browser, errors) {
  // A typed path is imported by the finish button directly, without "Zur Liste hinzufügen" first (#321).
  const page = await newPage(browser, 390, 844, errors);
  const queuedPaths = [];
  const source = "/fixtures/einzeln";
  try {
    await page.route("**/api/images?**", (route) => {
      const query = new URL(route.request().url()).searchParams;
      return route.fulfill({
        json: {
          items: [],
          total: 0,
          offset: Number(query.get("offset")),
          limit: Number(query.get("limit")),
          has_more: false,
          available_persons: [],
        },
      });
    });
    await page.route("**/api/imports", (route) => {
      if (route.request().method() !== "POST") return route.continue();
      queuedPaths.push(route.request().postDataJSON().folder_path);
      return route.fulfill({ status: 202, json: { id: source, status: "queued" } });
    });
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("heading", { name: "Deine Fotos an einem Ort" }).waitFor();
    await page.getByRole("button", { name: "Bilderordner auswählen" }).click();
    const dialog = page.getByRole("dialog", { name: "Bilderordner hinzufügen" });
    const finish = dialog.getByRole("button", { name: "Ordner importieren", exact: true });
    assert.equal(await finish.isDisabled(), true, "The finish button is enabled without a path");
    assert.equal(
      await dialog.getByRole("button", { name: "Bilder hinzufügen", exact: true }).count(),
      0,
    );
    await dialog.getByRole("textbox", { name: "Pfad zum Bilderordner" }).fill(source);
    await finish.click();
    await dialog.waitFor({ state: "hidden" });
    assert.deepEqual(queuedPaths, [source]);
    console.log("PASS collecting photos: a typed path is imported by the finish button");
  } finally {
    await page.close();
  }
}

// The photo grids of the map selection load the next page when scrolled to the end (and keep the
// "Weitere Fotos laden" button as a fallback), so tests wait for the loaded count instead of clicking blindly.
async function loadAllMapPhotos(page, total) {
  const more = page.getByRole("button", { name: "Weitere Fotos laden", exact: true });
  const loaded = () => page.locator(".gps-page__photo").count();
  for (let attempt = 0; attempt < 20 && (await loaded()) < total; attempt += 1) {
    if (await more.isVisible()) await more.click({ timeout: 1500 }).catch(() => {});
    await page.waitForTimeout(250);
  }
  assert.equal(await loaded(), total, "Map photo grid did not load every photo");
}

async function mapFlow(browser, errors) {
  const page = await newPage(browser, 1440, 1000, errors);
  const stalePageFetched = gate();
  const releaseStalePage = gate();
  const stalePageFinished = gate();
  const waitForCount = (count) =>
    page.waitForFunction(
      (expected) =>
        document.querySelector(".gps-page__results-head > span")?.textContent ===
        `${expected} Fotos`,
      count,
    );
  try {
    await page.goto(`${webBase}/#/weltkarte`);
    await waitForCount(85);
    const borders = page.locator(".gps-map__border");
    assert.equal(await borders.count(), 2);
    for (const border of await borders.all()) {
      assert.ok(
        await border.evaluate(
          (path) =>
            path.getTotalLength() > 0 &&
            getComputedStyle(path).pointerEvents === "none" &&
            getComputedStyle(path).vectorEffect === "non-scaling-stroke",
        ),
      );
    }
    const markers = page.locator(".gps-map__marker");
    await markers.first().waitFor();
    assert.ok(
      (await page.locator(".gps-page__photo").count()) >= 36,
      "The first page of the map selection is empty",
    );

    const selectArea = page.getByRole("button", { name: "Bereich zeichnen", exact: true });
    await selectArea.press("Enter");
    await page.locator(".gps-map__svg").press("Escape");
    await selectArea.waitFor();
    await selectArea.press("Enter");
    await page.getByRole("button", { name: "Ausschnitt fixieren" }).press("Enter");
    await waitForCount(85);
    await page.getByRole("button", { name: "Zur Fotoliste springen" }).press("Enter");
    assert.equal(await page.evaluate(() => document.activeElement?.id), "gps-map-results");
    await page.getByRole("button", { name: /^Bereichsfilter entfernen:/ }).click();

    const mapRequest = page.waitForRequest(
      (request) =>
        request.url().includes("/api/map/points?") && request.url().includes("from_date=2025"),
    );
    await page.route("**/api/map/points?**", async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 600));
      await route.continue().catch(() => {});
    });
    await setMapFilters(page);
    await page.getByLabel("Zeitraum", { exact: true }).selectOption("custom");
    await page.getByLabel("Von", { exact: true }).fill("2025-01-01");
    await page.getByLabel("Von", { exact: true }).press("Enter");
    await mapRequest;
    assert.equal(
      await markers.count(),
      0,
      "Markers from the previous filter stayed active during loading",
    );
    await page.getByLabel("Bis", { exact: true }).fill("2024-12-31");
    await page.getByLabel("Bis", { exact: true }).press("Enter");
    await page.getByRole("alert").filter({ hasText: "Enddatum" }).waitFor();
    await markers.first().waitFor();
    await page.getByText("Karte wird aktualisiert …").waitFor({ state: "hidden" });
    await page.unroute("**/api/map/points?**");
    await page.getByRole("button", { name: "Filter zurücksetzen", exact: true }).click();
    await waitForCount(85);
    await markers.first().waitFor();
    await loadAllMapPhotos(page, 85);

    await openMapPosition(page);
    await page.getByLabel("Kartenausschnitt", { exact: true }).selectOption("Europa");
    await waitForCount(29);
    await borders.first().waitFor();
    await setMapFilters(page);
    await page.getByLabel("Zeitraum", { exact: true }).selectOption("custom");
    await page.getByLabel("Von", { exact: true }).fill("2025-01-01");
    await page.getByLabel("Bis", { exact: true }).fill("2025-12-31");
    await page.getByLabel("Bis", { exact: true }).press("Enter");
    await waitForCount(14);
    await page.getByLabel("Bis", { exact: true }).fill("2024-12-31");
    await page.getByLabel("Bis", { exact: true }).press("Enter");
    await page.getByRole("alert").filter({ hasText: "Enddatum" }).waitFor();
    await waitForCount(14);
    await page.getByRole("button", { name: "Filter zurücksetzen", exact: true }).click();
    await waitForCount(29);
    await openMapPosition(page);
    await page.getByLabel("Kartenausschnitt", { exact: true }).selectOption("Welt");
    await waitForCount(85);

    await page.getByRole("button", { name: "Bereich zeichnen", exact: true }).click();
    const box = await page.locator(".gps-map__svg").boundingBox();
    assert.ok(box);
    await page.mouse.move(box.x + (box.width * 170) / 360, box.y + (box.height * 25) / 180);
    await page.mouse.down();
    await page.mouse.move(box.x + (box.width * 215) / 360, box.y + (box.height * 55) / 180, {
      steps: 8,
    });
    await page.mouse.up();
    await waitForCount(29);
    await page.getByRole("button", { name: /^Bereichsfilter entfernen:/ }).click();
    await waitForCount(85);

    await markers.first().waitFor();
    const firstMarker = markers.first();
    const markerLabel = await firstMarker.getAttribute("aria-label");
    const markerCount = Number(markerLabel?.match(/^([\d.]+) Foto/)?.[1].replaceAll(".", ""));
    assert.ok(
      markerCount > 2,
      "Fixture marker needs multiple photos to test the viewer sequence and an uncached original",
    );
    await firstMarker.press("Enter");
    await waitForCount(markerCount);
    const galleryTile = page.locator(".gps-page__photo").first();
    await galleryTile.click();
    const gallery = page.getByRole("dialog", { name: "Bildansicht" });
    await gallery.waitFor();
    await assertFocusInDialog(page, gallery);
    await assertTabTrap(page, gallery);
    const resizedQuery = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return url.pathname === "/api/map/points/selection" && url.searchParams.has("grid_columns");
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await resizedQuery;
    await assertFocusInDialog(page, gallery);
    await waitForCount(markerCount);
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.getByRole("button", { name: "Nächstes Bild", exact: true }).click();
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });
    await page.waitForFunction(() => document.activeElement?.classList.contains("gps-page__photo"));

    await page.route("**/api/images/*/detail", async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      await route.continue().catch(() => {});
    });
    for (const closeWithEscape of [false, true]) {
      await galleryTile.click();
      const loadingDialog = page.getByRole("dialog", { name: "Foto öffnen" });
      await loadingDialog.waitFor();
      if (closeWithEscape) await page.keyboard.press("Escape");
      else await loadingDialog.getByRole("button", { name: "Abbrechen" }).click();
      await loadingDialog.waitFor({ state: "hidden" });
      await page.waitForFunction(() =>
        document.activeElement?.classList.contains("gps-page__photo"),
      );
    }
    await page.waitForTimeout(1100);
    assert.equal(
      await page.getByRole("dialog", { name: "Bildansicht" }).count(),
      0,
      "Cancelled detail request reopened the gallery",
    );
    await page.unroute("**/api/images/*/detail");

    await page.route("**/api/images/*/detail", (route) =>
      route.fulfill({ status: 503, body: "Unavailable detail fixture" }),
    );
    await galleryTile.click();
    const failedDetail = page.getByRole("dialog", { name: "Foto öffnen" });
    await failedDetail.getByRole("alert").waitFor();
    await page.unroute("**/api/images/*/detail");
    await failedDetail.getByRole("button", { name: "Erneut versuchen" }).click();
    await gallery.waitFor();
    await gallery.getByRole("button", { name: "Galerie schließen" }).click();

    const originalFile = /\/api\/images\/\d+\/file(?:\?.*)?$/;
    await page.route(originalFile, (route) =>
      route.fulfill({ status: 404, body: "Missing fixture" }),
    );
    // Open a photo whose original has not already been decoded in this document.
    await page.locator(".gps-page__photo").nth(2).click();
    await gallery
      .getByRole("alert")
      .filter({ hasText: "Die Bilddatei konnte nicht geöffnet werden." })
      .waitFor();
    await gallery.getByRole("button", { name: "Galerie schließen" }).click();
    await page.unroute(originalFile);

    const resetMapFilters = page.getByRole("button", { name: "Filter zurücksetzen", exact: true });
    if (await resetMapFilters.count()) await resetMapFilters.click();
    await openMapPosition(page);
    const viewportRegion = page.getByLabel("Kartenausschnitt", { exact: true });
    await viewportRegion.selectOption("Welt");
    await waitForCount(85);
    await page.route("**/api/map/points?**", (route) =>
      route.fulfill({
        status: 500,
        contentType: "application/json",
        body: '{"detail":"Testfehler Karte"}',
      }),
    );
    await openMapPosition(page);
    await page.getByLabel("Kartenausschnitt", { exact: true }).selectOption("Europa");
    await page.getByRole("alert").filter({ hasText: "Testfehler Karte" }).waitFor();
    assert.equal(
      await markers.count(),
      0,
      "Failed marker request restored markers from another filter",
    );
    await page.unroute("**/api/map/points?**");
    await page.getByRole("button", { name: "Erneut versuchen", exact: true }).click();
    await waitForCount(29);
    await page.getByRole("alert").waitFor({ state: "hidden" });

    await page.route("**/api/map/images?**", (route) => {
      if (!new URL(route.request().url()).searchParams.has("before_id")) return route.continue();
      return route.fulfill({
        status: 500,
        contentType: "application/json",
        body: '{"detail":"Testfehler weitere Fotos"}',
      });
    });
    await openMapPosition(page);
    await viewportRegion.selectOption("Welt");
    await waitForCount(85);
    // The failing route is registered before the grid shows the full selection, so neither the automatic
    // nor the manual load of the next page can succeed.
    const loadedBeforeFailure = await page.locator(".gps-page__photo").count();
    const moreButton = page.getByRole("button", { name: "Weitere Fotos laden", exact: true });
    if (await moreButton.isVisible()) await moreButton.click({ timeout: 1500 }).catch(() => {});
    await page.getByRole("alert").filter({ hasText: "Testfehler weitere Fotos" }).waitFor();
    assert.ok(
      (await page.locator(".gps-page__photo").count()) >= loadedBeforeFailure &&
        (await page.locator(".gps-page__photo").count()) < 85,
      "A failed page load changed the loaded photos",
    );
    await page.unroute("**/api/map/images?**");
    await page.route("**/api/map/images?**", async (route) => {
      if (!new URL(route.request().url()).searchParams.has("before_id")) {
        return route.continue();
      }
      try {
        const response = await route.fetch();
        stalePageFetched.release(response.ok());
        await releaseStalePage.ready;
        await route.fulfill({ response }).catch(() => {});
      } finally {
        stalePageFetched.release(false);
        stalePageFinished.release();
      }
    });
    const paginationRetry = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return url.pathname === "/api/map/images" && url.searchParams.has("before_id");
    });
    await page.getByRole("button", { name: "Weitere Fotos erneut laden", exact: true }).click();
    await paginationRetry;
    assert.ok(
      await stalePageFetched.ready,
      "The previous viewport had a successful pending pagination response",
    );
    await openMapPosition(page);
    await page.getByLabel("Kartenausschnitt", { exact: true }).selectOption("Europa");
    await waitForCount(29);
    releaseStalePage.release();
    await stalePageFinished.ready;
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    );
    assert.equal(await viewportRegion.inputValue(), "Europa");
    assert.equal(await page.locator(".gps-page__results .gps-page__photo").count(), 29);
    await page.unroute("**/api/map/images?**");
    await screenshot(page, "map");
    console.log("PASS map flow: pagination, dates, region, marker, gallery, retry, stale requests");
  } finally {
    releaseStalePage.release();
    await page.close();
  }
}

async function existingFlow(browser, errors) {
  const page = await newPage(browser, 1440, 1000, errors);
  try {
    await page.route("**/api/images?**", (route) =>
      route.fulfill({
        status: 503,
        contentType: "application/json",
        body: '{"detail":"Testfehler Bibliothek"}',
      }),
    );
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("alert").waitFor();
    await page.unroute("**/api/images?**");
    // Live library refresh can recover as soon as the route is removed.
    await page
      .getByRole("alert")
      .getByRole("button")
      .dispatchEvent("click")
      .catch(() => {});
    await page.locator("[data-image-id]").first().waitFor();
    await page.getByRole("button", { name: "Filter", exact: true }).click();
    await page
      .getByRole("group", { name: "Nach Personen filtern" })
      .getByRole("button", { name: "Anna Beispiel", exact: true })
      .click();
    await page.waitForFunction(() => document.querySelectorAll("[data-image-id]").length === 4);

    await page.route("**/api/folders", (route) =>
      route.fulfill({
        status: 503,
        contentType: "application/json",
        body: '{"detail":"Testfehler Ordner"}',
      }),
    );
    const folderTrigger = page.getByRole("button", { name: "Ordner", exact: true }).first();
    await folderTrigger.click();
    const folderDialog = page.getByRole("dialog", { name: "Ordner auswählen" });
    await folderDialog.getByRole("alert").waitFor();
    await page.unroute("**/api/folders");
    await folderDialog.getByRole("button", { name: /versuchen/ }).click();
    await page.locator(".folder-select-button").first().waitFor();
    await page.locator(".folder-select-button").first().click();
    assert.equal(
      await page.locator(".folder-select-button").first().getAttribute("aria-pressed"),
      "true",
    );
    const folderSearch = folderDialog.getByPlaceholder("Ordner oder Pfad suchen");
    await folderSearch.fill("Berlin");
    await assertFocusInDialog(page, folderDialog);
    await page.keyboard.press("Escape");
    assert.equal(await folderSearch.inputValue(), "", "Escape clears the folder search first");
    await folderSearch.and(page.locator(":focus")).waitFor();
    await page.keyboard.press("Escape");
    await folderDialog.waitFor({ state: "hidden" });
    assert.ok(
      await folderTrigger.evaluate((element) => element === document.activeElement),
      "Folder dialog did not restore its trigger",
    );

    const importTrigger = page.getByRole("button", { name: "Bilder hinzufügen", exact: true });
    await importTrigger.click();
    const importDialog = page.getByRole("dialog", { name: "Bilderordner hinzufügen" });
    await importDialog.waitFor();
    await page
      .waitForFunction(() => document.activeElement?.id === "development-import-path", null, {
        timeout: 2500,
      })
      .catch(async () => {
        const active = await page.evaluate(() => ({
          tag: document.activeElement?.tagName,
          id: document.activeElement?.id,
          className: document.activeElement?.className,
        }));
        assert.fail(`Import path did not autofocus; active element: ${JSON.stringify(active)}`);
      });
    await assertTabTrap(page, importDialog);
    await page.keyboard.press("Escape");
    await importDialog.waitFor({ state: "hidden" });
    assert.ok(
      await importTrigger.evaluate((element) => element === document.activeElement),
      "Import dialog did not restore its trigger",
    );
    const changelogTrigger = page.getByTitle("Änderungsprotokoll anzeigen");
    await page.route("**/api/changelog", (route) => route.fulfill({ status: 503, json: {} }));
    await changelogTrigger.click();
    const changelog = page.getByRole("dialog", { name: "Änderungsprotokoll" });
    await changelog.waitFor();
    await changelog.getByRole("alert").waitFor();
    await assertFocusInDialog(page, changelog);
    await assertTabTrap(page, changelog);
    await page.unroute("**/api/changelog");
    await changelog.getByRole("button", { name: "Erneut versuchen" }).click();
    await changelog.locator(".whats-new-release").first().waitFor();
    await page.keyboard.press("Escape");
    await changelog.waitFor({ state: "hidden" });
    assert.ok(
      await changelogTrigger.evaluate((element) => element === document.activeElement),
      "Changelog did not restore its trigger",
    );

    const recoveryRequests = [];
    let failRecoveryRead = true;
    await page.route("**/api/image-renames/recovery", (route) => {
      recoveryRequests.push(route.request().method());
      if (failRecoveryRead) {
        return route.fulfill({
          status: 503,
          json: { detail: "Testfehler beim Laden der Umbenennungen." },
        });
      }
      return route.fulfill({ json: { pending_count: 0, pending: [], quarantined_count: 0 } });
    });
    await page
      .getByRole("navigation", { name: "Hauptnavigation" })
      .getByRole("link", { name: "Dateinamen", exact: true })
      .click();
    const recoveryAlert = page
      .getByRole("alert")
      .filter({ hasText: "Testfehler beim Laden der Umbenennungen." });
    await recoveryAlert.waitFor();
    const failedRequests = recoveryRequests.length;
    failRecoveryRead = false;
    await recoveryAlert.getByRole("button", { name: "Status erneut laden" }).click();
    await recoveryAlert.waitFor({ state: "hidden" });
    assert.ok(recoveryRequests.length > failedRequests);
    assert.ok(recoveryRequests.every((method) => method === "GET"));
    await page.unroute("**/api/image-renames/recovery");
    const bulkFileSelection = page
      .getByRole("region", { name: "Dateiauswahl" })
      .getByRole("button", { name: "Auswahl", exact: true });
    await bulkFileSelection.click();
    await page.getByRole("button", { name: "Diese Seite auswählen (8)", exact: true }).click();
    assert.ok(
      await page.getByRole("button", { name: "Umbenennung prüfen", exact: true }).isEnabled(),
    );
    await bulkFileSelection.click();
    await page.getByRole("button", { name: "Auswahl aufheben", exact: true }).click();
    await page.getByRole("button", { name: /Benennungsschema ändern/ }).click();
    await page.waitForURL("**/einstellungen/dateinamen");
    await page
      .getByRole("navigation", { name: "Hauptnavigation" })
      .getByRole("link", { name: "Personen" })
      .click();
    await page.getByRole("button", { name: /^Ohne Namen / }).click();
    // Face crops load in the development build too (StrictMode remounts the tiles).
    await page.waitForFunction(
      () =>
        [...document.querySelectorAll(".face-grid-tile__image")].some(
          (image) => image.complete && image.naturalWidth > 0,
        ),
      null,
      { timeout: 15000 },
    );
    await page.goto(`${webBase}/#/gesichter-pruefen/personen`);
    const personTree = page.getByRole("group", {
      name: "Personen und Gesichtsgruppen",
      exact: true,
    });
    const anna = personTree.locator(".cluster-person-tree__item").filter({
      has: page.getByRole("button", { name: /^Anna Beispiel\b/ }),
    });
    const card = anna.getByRole("group").getByRole("button").first();
    await card.press("Enter");
    await card.and(page.locator('[aria-pressed="true"]')).waitFor();
    await page.getByRole("button", { name: "Person bearbeiten" }).click();
    const personDialog = page.getByRole("dialog", { name: "Person verwalten" });
    await personDialog.waitFor();
    const personInput = personDialog.getByRole("textbox", { name: "Vorname" });
    // The first name field suggests "Neu Beispiel" as the new full name.
    await personInput.fill("Neu");
    await page.route("**/api/persons/*", (route) =>
      route.request().method() === "PATCH"
        ? route.fulfill({
            status: 500,
            contentType: "application/json",
            body: '{"detail":"Testfehler Umbenennen"}',
          })
        : route.continue(),
    );
    await personDialog.getByRole("button", { name: "Name speichern" }).click();
    await personDialog.getByRole("alert").filter({ hasText: "Testfehler Umbenennen" }).waitFor();
    assert.equal(await personInput.inputValue(), "Neu");
    assert.ok(await personDialog.isVisible(), "Failed rename closed the dialog");
    await page.unroute("**/api/persons/*");
    await page.waitForFunction(() => {
      const dialog = document.querySelector(".person-management[role=dialog]");
      return dialog && !dialog.querySelector("button.primary-button")?.disabled;
    });
    await page.keyboard.press("Escape");
    await personDialog.waitFor({ state: "hidden" });

    await page.getByRole("button", { name: "Weitere Aktionen", exact: true }).click();
    await page.getByRole("button", { name: "Gesichtsgruppe umbenennen" }).click();
    const renameDialog = page.getByRole("dialog", { name: "Gesichtsgruppe umbenennen" });
    await renameDialog.waitFor();
    await renameDialog.locator(".cluster-assignment-form__input").fill("Smoke Gruppe");
    await page.keyboard.press("Enter");
    await renameDialog.waitFor({ state: "hidden" });
    await page.getByText("Smoke Gruppe", { exact: true }).first().waitFor();

    await page.getByRole("button", { name: "Person bearbeiten" }).click();
    await personDialog.waitFor();
    await personInput.fill("Neu");
    await personInput.press("Enter");
    await personDialog.waitFor({ state: "hidden" });
    await page.getByText("Neu Beispiel", { exact: true }).first().waitFor();

    await page.getByRole("button", { name: /^Aussortiert/ }).click();
    await screenshot(page, "existing-flows");
    console.log(
      "PASS existing flows: library/folder retry, person filter, import, rename, settings, review tabs",
    );
  } finally {
    await page.close();
  }
}

async function mapWithoutStorageFlow(browser, errors) {
  for (const storageBlocked of [false, true]) {
    const page = await newPage(browser, 1440, 1000, errors);
    try {
      await page.addInitScript((blocked) => {
        if (blocked) {
          Object.defineProperty(window, "localStorage", {
            get() {
              throw new DOMException("Storage is disabled", "SecurityError");
            },
          });
        } else {
          Reflect.deleteProperty(window, "localStorage");
        }
      }, storageBlocked);
      await page.goto(`${webBase}/#/weltkarte`);
      await page.getByRole("group", { name: "Weltkarte mit Fotostandorten" }).waitFor();
      await openMapPosition(page);
      await page.getByLabel("Kartenausschnitt", { exact: true }).selectOption("Europa");
      await openMapDisplay(page);
      const names = page.getByLabel("Ländernamen anzeigen");
      assert.equal(await getMapStyle(page), "standard");
      assert.equal(await names.isChecked(), false);
      await setMapStyle(page, "landscape");
      await page.locator(".gps-map__svg--landscape").waitFor();
      await names.check();
      await page.locator(".gps-map__place-label--country").first().waitFor();
    } finally {
      await page.close();
    }
  }
  console.log("PASS map: defaults and display controls with missing or blocked localStorage");
}

async function onlineMapDetailsFlow(browser, errors) {
  const page = await newPage(browser, 1280, 920, errors, { defaultMapDetails: true });
  const requested = [];
  const image = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a1uoAAAAASUVORK5CYII=",
    "base64",
  );
  let satelliteAvailable = false;
  try {
    await page.route("**/api/map/detail-tiles/**", (route) => {
      const url = new URL(route.request().url());
      const [, source, z, x, y] =
        url.pathname.match(/\/detail-tiles\/(street|landscape|satellite)\/(\d+)\/(\d+)\/(\d+)$/) ??
        [];
      assert.ok(
        source && !url.search,
        "Tile requests must contain only a source and grid coordinates",
      );
      requested.push({ source, z: Number(z), x: Number(x), y: Number(y) });
      if (source === "satellite" && !satelliteAvailable) return route.fulfill({ status: 503 });
      return route.fulfill({
        status: 200,
        contentType: source === "street" ? "application/vnd.mapbox-vector-tile" : "image/png",
        body: source === "street" ? streetTileFixture() : image,
      });
    });
    await page.goto(`${webBase}/#/weltkarte`);
    const maps = page.getByRole("group", { name: "Weltkarte mit Fotostandorten" });
    const online = page.getByRole("checkbox", { name: "Kartendetails online", exact: true });
    await openMapDisplay(page);
    assert.equal(await online.isChecked(), true);
    await setMapStyle(page, "landscape");
    await online.check();
    await page.getByRole("searchbox", { name: "Fotoorte suchen", exact: true }).click();
    await page.getByRole("searchbox", { name: "Fotoorte suchen" }).fill("Berlin");
    const berlin = page.getByRole("button", { name: /^Berlin \d+ Fotos/ });
    await berlin.waitFor();
    assert.equal(requested.length, 0, "The world overview contacted a map provider");
    await openMapDisplay(page);
    await online.uncheck();
    await page.reload();
    await openMapDisplay(page);
    assert.equal(await online.isChecked(), false, "Saved offline preference lost on reload");
    await page.getByRole("searchbox", { name: "Fotoorte suchen", exact: true }).click();
    await page.getByRole("searchbox", { name: "Fotoorte suchen" }).fill("Berlin");
    await berlin.click();
    await page.getByText(/Offline-Übersicht · Straßen/).waitFor();
    assert.equal(requested.length, 0, "Zooming contacted a map provider while disabled");
    await page.getByRole("img", { name: /^Maßstab .* (m|km)$/ }).waitFor();
    await page.getByRole("button", { name: "Online-Kartendetails einblenden" }).click();
    await openMapDisplay(page);
    assert.equal(await online.isChecked(), true);
    await page.keyboard.press("Escape");
    const landscape = maps.locator('[data-map-raster-detail="landscape"] image').first();
    const roads = maps.locator(".gps-map__street-detail path").first();
    await landscape.waitFor();
    await roads.waitFor({ state: "attached" });
    await page.getByRole("link", { name: "OpenFreeMap" }).waitFor();
    assert.ok(requested.some((tile) => tile.source === "street" && tile.z >= 11));

    const layers = maps.locator(".gps-map__street-detail");
    const buildings = layers.locator('[data-street-kind="building"]');
    const controls = page.getByRole("group", { name: "Kartensteuerung" });
    const closer = controls.getByRole("button", { name: "Vergrößern", exact: true });
    const farther = controls.getByRole("button", { name: "Verkleinern", exact: true });
    for (
      let steps = 0;
      (await layers.getAttribute("data-street-level")) !== "street" && steps < 10;
      steps++
    ) {
      await closer.click();
    }
    await buildings.first().waitFor();
    for (
      let steps = 0;
      (await layers.getAttribute("data-street-level")) === "street" && steps < 6;
      steps++
    ) {
      await farther.click();
    }
    await buildings.first().waitFor({ state: "detached" });
    await layers.locator('[data-street-kind="mainRoad"]').first().waitFor({ state: "attached" });

    await setMapStyle(page, "satellite");
    const retry = page.getByRole("button", { name: "Kartendetails erneut laden" });
    await retry.waitFor();
    await roads.waitFor({ state: "attached" });
    await maps
      .locator('.gps-map__satellite:not([visibility="hidden"])')
      .waitFor({ state: "attached" });
    satelliteAvailable = true;
    await retry.click();
    await maps.locator('[data-map-raster-detail="satellite"] image').first().waitFor();
    await page.getByRole("link", { name: /Copernicus/ }).waitFor();
    const satelliteRequests = requested.filter((tile) => tile.source === "satellite");
    assert.ok(satelliteRequests.length > 0 && satelliteRequests.every((tile) => tile.z <= 13));

    await openMapDisplay(page);
    await online.uncheck();
    await page.keyboard.press("Escape");
    await roads.waitFor({ state: "detached" });
    await page.getByText(/Offline-Übersicht · Straßen/).waitFor();
    const count = requested.length;
    const before = await maps.getAttribute("viewBox");
    await maps.dblclick({ position: { x: 30, y: 30 } });
    assert.notEqual(await maps.getAttribute("viewBox"), before, "Double click did not zoom in");
    assert.equal(requested.length, count);
    console.log(
      "PASS online map details: active by default, persistent opt-out, street geometry, both raster styles, offline fallback and retry",
    );
  } finally {
    await page.close();
  }
}

async function durablePreferencesFlow(browser, errors) {
  const options = { persistentPreferences: true };
  const first = await newPage(browser, 1440, 1000, errors, options);
  const waitForPreferenceWrite = (page, status) =>
    page.waitForResponse(
      (response) =>
        response.url().endsWith("/api/ui-preferences") &&
        response.request().method() === "PATCH" &&
        response.status() === status,
    );
  try {
    await first.addInitScript(() => {
      localStorage.setItem("face-manager:map-style", "satellite");
      localStorage.setItem("face-manager:map-country-names", "false");
      localStorage.setItem("face-manager:image-grid-size", "large");
      localStorage.setItem("face-manager:help-introduction-v1", "seen");
    });
    const imported = waitForPreferenceWrite(first, 200);
    await first.goto(`${webBase}/#/weltkarte`);
    assert.deepEqual(await (await imported).json(), {
      map_style: "satellite",
      map_country_names: false,
      image_grid_size: "large",
      help_introduction_seen: true,
    });
    await openMapDisplay(first);
    assert.equal(await getMapStyle(first), "satellite");

    await first.route("**/api/ui-preferences", (route) =>
      route.request().method() === "PATCH"
        ? route.fulfill({ status: 503, json: {} })
        : route.continue(),
    );
    const rejected = waitForPreferenceWrite(first, 503);
    await setMapStyle(first, "landscape");
    await rejected;
    await first.locator(".gps-map__svg--landscape").waitFor();
    await first.unroute("**/api/ui-preferences");
    const retry = first
      .getByRole("alert")
      .filter({ hasText: "Die Ansichts- und Hilfeeinstellungen konnten nicht gespeichert werden." })
      .getByRole("button", { name: "Erneut versuchen", exact: true });
    await retry.waitFor();
    const [retried] = await Promise.all([waitForPreferenceWrite(first, 200), retry.click()]);
    assert.equal((await retried.json()).map_style, "landscape");

    const labels = waitForPreferenceWrite(first, 200);
    await openMapDisplay(first);
    await first.getByLabel("Ländernamen anzeigen").check();
    assert.equal((await (await labels).json()).map_country_names, true);
  } finally {
    await first.close();
  }

  const reopened = await newPage(browser, 1440, 1000, errors, options);
  try {
    await reopened.addInitScript(() => Reflect.deleteProperty(window, "localStorage"));
    await reopened.goto(`${webBase}/#/weltkarte`);
    await reopened.locator(".gps-map__svg--landscape").waitFor();
    await openMapDisplay(reopened);
    assert.equal(await reopened.getByLabel("Ländernamen anzeigen").isChecked(), true);
    await reopened
      .getByRole("navigation", { name: "Hauptnavigation" })
      .getByRole("link", { name: "Bilder", exact: true })
      .click();
    const dismissed = waitForPreferenceWrite(reopened, 200);
    await reopened.getByRole("button", { name: "Später einrichten" }).click();
    assert.equal((await (await dismissed).json()).model_setup_v2_dismissed, true);
    await reopened.getByRole("button", { name: "Ansicht", exact: true }).click();
    assert.equal(
      await reopened
        .getByRole("slider", { name: "Bildgröße im Raster" })
        .getAttribute("aria-valuetext"),
      "Groß",
    );
    assert.equal(
      await reopened.getByText("Möchtest du Face Manager kennenlernen?", { exact: true }).count(),
      0,
    );
  } finally {
    await reopened.close();
  }
  console.log(
    "PASS preferences: import, failed save and retry, persistence across isolated browser contexts with missing storage",
  );
}

async function mapSelectionAndJourneyFlow(browser, errors) {
  const page = await newPage(browser, 1440, 1000, errors);
  const localOrigin = new URL(webBase).origin;
  try {
    await page.route("**/*", (route) =>
      new URL(route.request().url()).origin === localOrigin ? route.fallback() : route.abort(),
    );
    const satelliteLoaded = page.waitForResponse(
      (response) => response.url().endsWith("/map/world-satellite.webp") && response.ok(),
    );
    const reliefLoaded = page.waitForResponse(
      (response) => response.url().endsWith("/map/world-relief.webp") && response.ok(),
    );
    await page.goto(`${webBase}/#/weltkarte`);
    const results = page.locator("#gps-map-results");
    await results.getByText("85 Fotos", { exact: true }).waitFor();
    const surface = page.locator(".gps-map__svg").first();
    await surface.press("Shift+Enter");
    const release = page.getByRole("button", { name: "Fixierung lösen" });
    await release.click();
    const box = await surface.boundingBox();
    const original = await surface.getAttribute("viewBox");
    for (const cancel of [true, false]) {
      await page.keyboard.down("Shift");
      await page.mouse.move(box.x + 80, box.y + 55);
      await page.mouse.down();
      await page.mouse.move(box.x + box.width * 0.7, box.y + box.height * 0.8, { steps: 5 });
      await surface.locator(".gps-map__selection--drag").waitFor();
      if (cancel) await page.keyboard.press("Escape");
      await page.mouse.up();
      await page.keyboard.up("Shift");
      await surface.locator(".gps-map__selection--drag").waitFor({ state: "detached" });
      assert.equal(await surface.getAttribute("viewBox"), original);
      if (cancel) assert.equal(await release.count(), 0);
      else await release.click();
    }
    await openMapPosition(page);
    await page.getByLabel("Kartenausschnitt", { exact: true }).selectOption("Europa");
    await openMapDisplay(page);
    await page.getByLabel("Ländernamen anzeigen").check();
    await page.locator(".gps-map__place-label--country").first().waitFor();
    await setMapStyle(page, "landscape");
    await reliefLoaded;
    await page.locator(".gps-map__relief image").waitFor({ state: "attached" });
    await page.getByLabel("Ländernamen anzeigen").uncheck();
    assert.equal(await page.locator(".gps-map__place-label--country").count(), 0);
    assert.equal(await page.locator(".gps-map__relief image").count(), 1);
    await setMapStyle(page, "satellite");
    await satelliteLoaded;
    await page
      .locator('.gps-map__satellite:not([visibility="hidden"])')
      .waitFor({ state: "attached" });
    await page.getByRole("link", { name: /NASA Earth Observatory/ }).waitFor();
    // Leaving the map with the satellite image shown must not leave it visible through other pages.
    await page.evaluate(() => {
      location.hash = "#/bilder";
    });
    await page.locator('[data-workspace-page="people"].page-pane--active').waitFor();
    await guards.assertNoHiddenPaneBleed(page, "after leaving the satellite map");
    await page.evaluate(() => {
      location.hash = "#/weltkarte";
    });
    await page.getByRole("link", { name: /NASA Earth Observatory/ }).waitFor();
    await setMapStyle(page, "landscape");
    await openMapPosition(page);
    await page.getByLabel("Kartenausschnitt", { exact: true }).selectOption("Welt");
    await results.getByText("85 Fotos", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Bereich zeichnen", exact: true }).click();
    await page.getByRole("button", { name: "Ausschnitt fixieren" }).click();
    await openMapPosition(page);
    await page.getByLabel("Kartenausschnitt", { exact: true }).selectOption("Europa");
    await results.getByText("85 Fotos", { exact: true }).waitFor();

    const exportButton = page.getByRole("button", { name: "Fotobuchbild gestalten" });
    const exportBounds = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return (
        url.pathname === "/api/map/points/selection" &&
        url.searchParams.get("grid_columns") === "18"
      );
    });
    await exportButton.click();
    const book = page.getByRole("dialog", { name: "Fotobuchbild erstellen" });
    await book.waitFor();
    const exportRequest = await exportBounds;
    const bounds = new URL(exportRequest.url()).searchParams;
    assert.equal(
      bounds.get("west"),
      "-180",
      "Export uses the camera instead of the fixed selection",
    );
    assert.equal(bounds.get("east"), "180");
    const bookPreview = book.getByRole("img", { name: "Vorschau des Fotobuchbildes" });
    await bookPreview.waitFor();
    await book.getByLabel("Titel", { exact: true }).fill("Sommer & Meer");
    await book.getByText("Schrift und Layout", { exact: true }).click();
    await book.getByLabel("Unterzeile (optional)", { exact: true }).fill("Unser Fotoalbum");
    await book.getByText("Schrift und Layout", { exact: true }).click();
    await book.getByLabel("Format", { exact: true }).selectOption("portrait");
    await book.getByLabel("Farbwelt", { exact: true }).selectOption("coast");
    await book.getByText("Darstellung", { exact: true }).click();
    await book.getByLabel("Kartenstil", { exact: true }).selectOption("standard");
    const visibleBounds = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return (
        url.pathname === "/api/map/points/selection" &&
        url.searchParams.get("grid_columns") === "18" &&
        url.searchParams.get("west") !== "-180"
      );
    });
    await book.getByLabel("Kartenbereich", { exact: true }).selectOption("viewport");
    assert.deepEqual(
      (await visibleBounds).postDataJSON().selection.bounds,
      exportRequest.postDataJSON().selection.bounds,
      "Choosing the current viewport should still restrict exported photos to the fixed selection",
    );
    await book.getByText("Ausschnitt anpassen", { exact: true }).click();
    await book.getByLabel("Bildausschnitt", { exact: true }).selectOption("wide");
    await book.getByLabel("Markerfarbe", { exact: true }).selectOption("ocean");
    await bookPreview.waitFor();
    await page.waitForFunction(
      () => document.querySelector(".gps-album-dialog__preview img")?.naturalWidth === 2480,
    );
    const savedBook = page.waitForEvent("download");
    await book.getByRole("button", { name: "PNG speichern", exact: true }).click();
    const image = fs.readFileSync(await (await savedBook).path());
    assert.equal(image.subarray(1, 4).toString(), "PNG");
    assert.deepEqual([image.readUInt32BE(16), image.readUInt32BE(20)], [2480, 3508]);
    const densityChunk = image.indexOf(Buffer.from("pHYs"));
    assert.ok(densityChunk > 0);
    assert.equal(image.readUInt32BE(densityChunk + 4), 11811);
    await page.keyboard.press("Escape");
    await book.waitFor({ state: "hidden" });
    assert.ok(await exportButton.evaluate((element) => element === document.activeElement));
    assert.equal(await getMapStyle(page), "landscape");

    const opener = results.getByRole("button", { name: "Galerie öffnen", exact: true });
    await opener.click();
    const grid = page.getByRole("dialog", { name: "Fotos der Kartenauswahl" });
    await grid.waitFor();
    // Scrolling to the end replaces the load button with the final photos.
    // Wait for that change before testing focus at both ends of the dialog.
    await grid.locator("[data-gallery-index]").last().scrollIntoViewIfNeeded();
    await grid.locator('[data-gallery-index="84"]').waitFor();
    await assertTabTrap(page, grid);
    const lastTile = grid.locator('[data-gallery-index="35"]');
    await lastTile.click();
    const viewer = page.getByRole("dialog", { name: "Bildansicht" });
    await viewer.getByText("Foto 36 von 85", { exact: true }).waitFor();
    await viewer.getByRole("button", { name: "Nächstes Bild", exact: true }).click();
    await viewer.getByText("Foto 37 von 85", { exact: true }).waitFor();
    await viewer.getByRole("button", { name: "Zurück zur Fotoübersicht" }).click();
    await grid.waitFor();
    await page.waitForFunction(
      () => document.activeElement?.getAttribute("data-gallery-index") === "36",
    );
    const filtered = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === "/api/images" && url.searchParams.get("west") === "-180" && response.ok()
      );
    });
    await grid.getByRole("button", { name: "In Bilder öffnen" }).click();
    assert.equal((await (await filtered).json()).total, 85);
    await page.waitForURL("**/#/bilder/auswahl");
    await page.goBack();
    await results.getByText("85 Fotos", { exact: true }).waitFor();

    const stop = {
      id: "1",
      number: 1,
      section: 1,
      latitude: 52.52,
      longitude: 13.405,
      start: "2024-01-01T12:00:00",
      end: "2024-01-01T12:00:00",
      image_ids: [1],
      uncertain: false,
    };
    const next = {
      ...stop,
      id: "2",
      number: 2,
      latitude: 48.85,
      longitude: 2.35,
      start: "2024-01-01T17:00:00",
      end: "2024-01-01T17:00:00",
      image_ids: [2],
    };
    const revisited = {
      ...stop,
      id: "4",
      number: 3,
      start: "2024-01-02T08:00:00",
      end: "2024-01-02T08:00:00",
      image_ids: [4],
    };
    let journeyRequests = 0;
    await page.route("**/api/map/journey?**", (route) => {
      journeyRequests += 1;
      const indexing = journeyRequests === 1;
      return route.fulfill({
        json: {
          stops: [indexing ? stop : { ...stop, image_ids: [1, 3] }, next, revisited],
          connections: [
            { from: stop, to: next, from_stop_id: stop.id, to_stop_id: next.id },
            { from: next, to: revisited, from_stop_id: next.id, to_stop_id: revisited.id },
          ],
          photo_count: indexing ? 3 : 4,
          missing_location_count: 0,
          missing_time_count: 0,
          uncertain_count: 0,
          indexing,
        },
      });
    });
    await page.getByRole("button", { name: "Verlauf", exact: true }).click();
    await page.locator(".gps-map__journey-line").first().waitFor();
    const activeMarker = page.getByRole("button", {
      name: "2 Stopps an dieser Stelle",
      exact: true,
    });
    await activeMarker.press("Enter");
    const stopList = results.getByRole("list", { name: "Chronologische Stopps" });
    assert.equal(await stopList.getByRole("button").count(), 2);
    await stopList.getByRole("button", { name: /^Stopp 1/ }).click();
    await results.getByRole("heading", { name: "Fotos von Stopp 1" }).waitFor();
    assert.equal(await activeMarker.getAttribute("aria-pressed"), "true");
    await activeMarker.scrollIntoViewIfNeeded();
    assert.equal(
      await activeMarker.evaluate((element) => {
        const { x, y, width, height } = element.getBoundingClientRect();
        return document
          .elementFromPoint(x + width / 2, y + height / 2)
          ?.closest(".gps-map__journey-stop")
          ?.getAttribute("aria-label");
      }),
      "2 Stopps an dieser Stelle",
    );
    const arrows = await page
      .locator(".gps-map__journey-direction")
      .evaluateAll((paths) =>
        paths.map((path) => path.getAttribute("transform")?.split(" scale")[0]),
      );
    assert.equal(new Set(arrows).size, 2, "Return route direction arrows overlap");
    await results.getByRole("button", { name: /^Berlin-000.* öffnen$/ }).waitFor();
    await page.getByRole("button", { name: "Aktionen", exact: true }).click();
    await exportButton.click();
    await book.getByLabel("Layout", { exact: true }).selectOption("list");
    await bookPreview.waitFor();
    const journeyArtwork = await bookPreview.evaluate((image) =>
      fetch(image.src).then((response) => response.text()),
    );
    assert.match(journeyArtwork, /Bei Berlin/);
    assert.match(
      journeyArtwork,
      /Bei Paris/,
      "Selecting a stop restricted the whole journey export",
    );
    await book.getByText("Route gestalten", { exact: true }).click();
    await book
      .getByRole("combobox", { name: /1\. Bei Berlin → 2\. Bei Paris/ })
      .selectOption("plane");
    await book
      .getByRole("combobox", { name: /2\. Bei Paris → 3\. Bei Berlin/ })
      .selectOption("train");
    await book.locator('.gps-album-dialog__preview[aria-busy="false"] img').waitFor();
    await bookPreview.waitFor();
    const customized = await bookPreview.evaluate((image) =>
      fetch(image.src).then((response) => response.text()),
    );
    assert.match(customized, /data-album-transport="plane"/);
    assert.match(customized, /data-album-transport="train"/);
    assert.match(customized, /Anreise: Flugzeug/);
    assert.match(customized, /Anreise: Zug/);
    await book.getByText("Route gestalten", { exact: true }).click();
    await screenshot(page, "map-album");
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Entwurf verwerfen", exact: true }).click();
    await book.waitFor({ state: "hidden" });
    const selectionToggle = page.getByRole("button", { name: "Aktionen", exact: true });
    if ((await selectionToggle.getAttribute("aria-expanded")) === "true")
      await selectionToggle.click();
    await screenshot(page, "map-journey");
    await results.getByRole("button", { name: /^Tokio-002.* öffnen$/ }).waitFor();
    await openPhotoActions(page);
    const [exact] = await Promise.all([
      page.waitForResponse(
        (response) => response.url().includes("/api/images/search?") && response.ok(),
      ),
      results
        .getByRole("button", { name: "In „Bilder“ öffnen", exact: true })
        .click({ timeout: 5000 }),
    ]);
    assert.deepEqual(exact.request().postDataJSON().selection.image_ids, [1, 3]);
    assert.equal((await exact.json()).total, 2);

    await page.route("**/api/map/points?**", async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      await route.continue().catch(() => {});
    });
    await page.goto(`${webBase}/#/weltkarte`);
    await page.reload();
    await page.getByRole("button", { name: "Verlauf", exact: true }).click();
    await page.getByRole("heading", { name: "Chronologische Stopps" }).waitFor();
    assert.equal(await page.locator(".gps-page__stat").count(), 0);
    assert.equal(
      await page.locator(".gps-page__collection").getByText("…", { exact: true }).count(),
      0,
    );
    console.log(
      "PASS map workspace: offline styles, fullscreen cross-page gallery, filter transfer and exact journey stop photos",
    );
  } finally {
    await page.close();
  }
}

async function galleryFaceActions(browser, errors) {
  const page = await newPage(browser, 1140, 800, errors, { reducedMotion: "reduce" });
  const writes = [];
  try {
    await page.route("**/api/faces/batch", (route) => {
      writes.push(route.request().postDataJSON());
      return route.fulfill({ json: { status: "ok", updated_count: 1 } });
    });
    await page.goto(`${webBase}/#/gesichter-pruefen/person/1`);
    await page
      .getByRole("button", { name: /^Foto öffnen:/ })
      .first()
      .press("Enter");
    const gallery = page.getByRole("dialog", { name: "Bildansicht" });
    const overlay = gallery.locator(".hologram-overlay").first();
    const id = Number(await overlay.getAttribute("data-face-id"));
    await overlay.locator("button").press("Enter");
    const edit = page.getByRole("dialog", { name: "Dieses Gesicht bearbeiten" });
    await edit.getByRole("combobox").fill("Ben Beispiel");
    await edit.getByRole("button", { name: "Person zuweisen" }).click();
    const save = edit.getByRole("button", { name: "Änderung speichern" });
    await save.waitFor();
    assert.equal(writes.length, 0);
    await save.click();
    await edit.waitFor({ state: "hidden" });
    assert.deepEqual(writes[0].face_ids, [id]);
    assert.equal(writes[0].action, "assign_person");
    assert.equal(writes[0].expected_target_person_id, 2);
    const clusterId = writes[0].expected_faces[0].cluster_id;
    await gallery.getByRole("button", { name: "Gesichtsmarkierungen", exact: true }).click();
    await gallery.getByRole("button", { name: "Bilddetails", exact: true }).click();
    await gallery
      .getByRole("button", { name: /Dieses Gesicht bearbeiten/ })
      .first()
      .click();
    await edit.getByRole("button", { name: "Als unbekannt markieren" }).click();
    await save.click();
    await edit.waitFor({ state: "hidden" });
    assert.deepEqual(writes[1].face_ids, [id]);
    assert.equal(writes[1].action, "mark_unknown_person");
    await gallery
      .getByRole("button", { name: /Gesichtsgruppe öffnen/ })
      .first()
      .click();
    await page.waitForURL(`**/#/gesichter-pruefen/gruppe/${clusterId}`);
    assert.equal(writes.length, 2);
    console.log(
      "PASS profile gallery: confirmed single face writes, hidden markers and exact group navigation",
    );
  } finally {
    await page.close();
  }
}

async function pagedLibraryFacesFlow(browser, errors) {
  const page = await newPage(browser, 1024, 650, errors);
  const targetIndex = 44;
  const face = {
    id: 1,
    bbox_x: 60,
    bbox_y: 20,
    bbox_w: 10,
    bbox_h: 10,
    cluster_id: null,
    person_name: "Name aus Liste",
    review_status: "unknown_person",
  };
  const photos = Array.from({ length: 240 }, (_, index) => ({
    id: index + 1001,
    filename: `Foto ${index + 1}`,
    directory: "/fixture",
    image_path: `/fixture/${index + 1}.jpg`,
    content_hash: null,
    created_at: null,
    image_width: index === targetIndex ? null : 100,
    image_height: index === targetIndex ? null : 100,
    location_count: 1,
    locations: [],
    faces: index === targetIndex ? [face] : [],
  }));
  const target = photos[targetIndex];
  const image =
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="blue"/></svg>';
  let detailRequests = 0;
  let refreshing = false;
  let releaseRefresh;
  const refreshGate = new Promise((resolve) => {
    releaseRefresh = resolve;
  });
  const refreshPages = [];
  try {
    await page.addInitScript(() => {
      window.EventSource = class TestEventSource extends EventTarget {
        constructor() {
          super();
          window.pagedLibraryEvents = this;
          queueMicrotask(() => this.onopen?.(new Event("open")));
        }
        close() {}
      };
    });
    await page.route("**/api/images?**", async (route) => {
      const params = new URL(route.request().url()).searchParams;
      const offset = Number(params.get("offset"));
      const limit = Number(params.get("limit"));
      if (refreshing && limit > 1) {
        refreshPages.push([offset, limit]);
        await refreshGate;
      }
      const items = photos
        .slice(offset, offset + limit)
        .map((photo) =>
          refreshing && photo.id === 1205 ? { ...photo, filename: "Aktualisiertes Foto" } : photo,
        );
      return route.fulfill({
        json: {
          items,
          offset,
          limit,
          total: photos.length,
          has_more: offset + items.length < photos.length,
          available_persons: [],
        },
      });
    });
    await page.route(/\/api\/images\/\d+\/(thumbnail|file)(\?.*)?$/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: image }),
    );
    await page.route(`**/api/images/${target.id}/detail?resolve_geometry=true`, (route) => {
      detailRequests += 1;
      if (detailRequests === 1) return route.fulfill({ status: 503, json: {} });
      return route.fulfill({
        json: {
          ...target,
          image_width: 100,
          image_height: 100,
          faces: [
            { ...face, bbox_x: 20, person_name: "Name aus Detail" },
            { ...face, id: 2 },
          ],
        },
      });
    });

    await page.goto(`${webBase}/#/bilder`);
    const cards = page.locator("[data-image-id]");
    await cards.first().waitFor();
    // The grid only mounts cards near the viewport: walk the scroll pane until a card is mounted.
    const paneSelector = '[data-workspace-page="people"] > .page-content';
    const scrollToEnd = (id) =>
      page.waitForFunction(
        ({ selector, id }) => {
          const pane = document.querySelector(selector);
          if (!pane) return false;
          if (pane.querySelector(`[data-image-id="${id}"]`)) return true;
          pane.scrollTop = pane.scrollHeight;
          pane.dispatchEvent(new Event("scroll"));
          return false;
        },
        { selector: paneSelector, id },
        { polling: 150 },
      );
    const scrollToCard = (id) =>
      page.waitForFunction(
        ({ selector, id }) => {
          const pane = document.querySelector(selector);
          if (!pane) return false;
          if (pane.querySelector(`[data-image-id="${id}"]`)) return true;
          pane.scrollTop =
            pane.scrollTop >= pane.scrollHeight - pane.clientHeight
              ? 0
              : pane.scrollTop + pane.clientHeight / 2;
          pane.dispatchEvent(new Event("scroll"));
          return false;
        },
        { selector: paneSelector, id },
        { polling: 150 },
      );
    await scrollToCard(target.id);
    const card = page.locator(`[data-image-id="${target.id}"]`);
    await card.scrollIntoViewIfNeeded();
    const box = card.locator(".hologram-box");
    await box.waitFor();
    assert.equal(await box.evaluate((element) => element.style.left), "20%");
    assert.equal(await card.locator(".hologram-overlay").count(), 1);
    assert.equal(await card.locator(".hologram-label").textContent(), "Als unbekannt aussortiert");
    await card.locator(".image-gallery-card__open").click();
    const gallery = page.getByRole("dialog", { name: "Bildansicht" });
    await gallery.locator(".hologram-box").waitFor();
    assert.equal(await gallery.locator(".hologram-box").count(), 1);
    assert.equal(
      await gallery.locator(".hologram-box").evaluate((element) => element.style.left),
      "20%",
    );
    assert.ok(detailRequests >= 2, "Geometry was not retried after the transient failure");
    const visibility = gallery.getByRole("button", { name: "Gesichtsmarkierungen", exact: true });
    await gallery.getByRole("button", { name: "Angezeigte Gesichter" }).click();
    await gallery.getByRole("button", { name: "Nur zugeordnete Gesichter" }).click();
    await visibility.click();
    assert.equal(await gallery.locator(".hologram-box").count(), 0);
    await gallery.getByRole("button", { name: "Galerie schließen" }).click();
    const gridToggle = page.getByRole("button", { name: "Gesichtsmarkierungen", exact: true });
    assert.equal(await gridToggle.getAttribute("aria-pressed"), "false");
    assert.equal(await card.locator(".hologram-box").count(), 0);
    await gridToggle.click();
    await page.getByRole("button", { name: "Angezeigte Gesichter" }).click();
    await page.getByRole("button", { name: "Nur zugeordnete Gesichter", pressed: true }).waitFor();
    await page.getByRole("button", { name: "Alle Gesichter", exact: true }).click();
    await scrollToCard(target.id);
    await card.scrollIntoViewIfNeeded();
    await box.waitFor();

    await scrollToEnd(photos.at(-1).id);
    const pendingRefresh = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return url.pathname === "/api/images" && url.searchParams.get("limit") === "200";
    });
    refreshing = true;
    await page.evaluate(() => {
      window.pagedLibraryEvents.dispatchEvent(
        new MessageEvent("clusters", { data: '{"reason":"assignment"}' }),
      );
    });
    await pendingRefresh;
    const viewport = page.locator('[data-workspace-page="people"] .page-content');
    const desiredScroll = await viewport.evaluate((element) => {
      element.scrollTop = 460;
      return element.scrollTop;
    });
    assert.ok(desiredScroll > 100);
    const lastRefreshPage = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === "/api/images" && url.searchParams.get("offset") === "200" && refreshing
      );
    });
    releaseRefresh();
    await lastRefreshPage;
    await page.evaluate(
      () =>
        new Promise((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve))),
        ),
    );
    assert.ok(
      Math.abs((await viewport.evaluate((element) => element.scrollTop)) - desiredScroll) <= 3,
      "The photo refresh returned to the scroll position from before the request",
    );
    assert.deepEqual(refreshPages, [
      [0, 200],
      [200, 40],
    ]);
    await scrollToCard(1205);
    await page.getByRole("button", { name: "Aktualisiertes Foto in Galerie öffnen" }).waitFor();
    console.log(
      "PASS paged library faces: lazy metadata, gallery, and scroll during refresh beyond 200 photos",
    );
  } finally {
    releaseRefresh();
    await page.close();
  }
}

async function liveWorkflowFlow(browser, errors) {
  // Keep the initial gallery test separate from speculative grid pagination.
  const page = await newPage(browser, 1100, 650, errors);
  const publishLibraryChange = (reason, source) =>
    page.evaluate(
      ({ reason, source }) => {
        for (let index = 0; index < (source ? 6 : 1); index += 1) {
          window.workflowTestEvents.dispatchEvent(
            new MessageEvent("clusters", {
              data: JSON.stringify({ reason, source }),
            }),
          );
        }
      },
      { reason, source },
    );
  try {
    await page.addInitScript(() => {
      window.EventSource = class TestEventSource extends EventTarget {
        constructor() {
          super();
          window.workflowTestEvents = this;
          queueMicrotask(() => this.onopen?.(new Event("open")));
        }
        close() {}
      };
    });
    await page.goto(`${webBase}/#/bilder`);
    const firstPhoto = page.locator(".image-gallery-card__open:enabled").first();
    await firstPhoto.press("Enter");
    const gallery = page.getByRole("dialog", { name: "Bildansicht" });
    const galleryTitle = gallery.locator(".gallery-title strong");
    await galleryTitle.waitFor();
    const originalTitle = await galleryTitle.textContent();
    await page.bringToFront();
    await page.waitForFunction(() => document.visibilityState === "visible" && document.hasFocus());
    const isVisiblePageRefresh = (url) => {
      const request = new URL(url);
      return (
        request.pathname === "/api/images" &&
        request.searchParams.get("offset") === "0" &&
        request.searchParams.get("limit") !== "1"
      );
    };
    const livePhotoReads = [];
    await page.route("**/api/images?**", async (route) => {
      livePhotoReads.push(new URL(route.request().url()));
      const response = await route.fetch();
      const data = await response.json();
      data.total += 1;
      if (!isVisiblePageRefresh(route.request().url())) return route.fulfill({ json: data });
      data.items = [
        { ...data.items[0], id: 987654321, filename: "Live neu importiert.jpg" },
        ...data.items.slice(0, -1),
      ];
      await route.fulfill({ json: data });
    });
    await publishLibraryChange("background_progress", "import");
    const syntheticPhoto = page.locator('[data-image-id="987654321"]');
    await page.waitForFunction(() => document.body.textContent.includes("1 neues Foto verfügbar"));
    assert.equal(
      livePhotoReads.filter((url) => url.searchParams.get("limit") === "1").length,
      1,
      "Import checkpoints did not coalesce to a single count probe",
    );
    assert.equal(
      livePhotoReads.filter((url) => isVisiblePageRefresh(url.href)).length,
      0,
      "An import checkpoint replaced the active photo view",
    );
    await publishLibraryChange("import_completed");
    assert.equal(
      await syntheticPhoto.count(),
      0,
      "Import changed the gallery before it was requested",
    );
    assert.equal(
      await galleryTitle.textContent(),
      originalTitle,
      "Import changed the active gallery photo",
    );
    await gallery.getByRole("button", { name: "Galerie schließen" }).click();
    await page.getByRole("button", { name: "Anzeigen", exact: true }).click();
    await syntheticPhoto.waitFor();
    await firstPhoto.press("Enter");
    await gallery.waitFor();
    await page.unroute("**/api/images?**");
    await publishLibraryChange("database_import");
    await gallery.waitFor({ state: "hidden" });
    await syntheticPhoto.waitFor({ state: "detached" });
    await firstPhoto.press("Enter");
    await gallery.waitFor();

    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`${webBase}/#/weltkarte`);
    await page.locator("#gps-map-results").getByText("85 Fotos", { exact: true }).waitFor();
    await loadAllMapPhotos(page, 85);
    const removedPhoto = await page.locator(".gps-page__photo").first().getAttribute("aria-label");
    const keptPhoto = await page.locator(".gps-page__photo").nth(36).getAttribute("aria-label");
    const keptTile = page.getByRole("button", { name: keptPhoto, exact: true });
    await keptTile.click();
    await gallery.waitFor();
    await page.route("**/api/map/images?**", async (route) => {
      const url = new URL(route.request().url());
      const limit = Number(url.searchParams.get("limit"));
      const firstPage = !url.searchParams.has("before_id");
      if (firstPage) url.searchParams.set("limit", String(limit + 1));
      const response = await route.fetch({ url: url.href });
      const result = await response.json();
      await route.fulfill({
        response,
        json: { ...result, total: 84, items: firstPage ? result.items.slice(1) : result.items },
      });
    });
    await publishLibraryChange("delete_image");
    await page.locator("#gps-map-results").getByText("84 Fotos", { exact: true }).waitFor();
    assert.equal(
      await page.locator(".gps-page__photo").count(),
      84,
      "Library refresh discarded the loaded extent",
    );
    assert.equal(
      await page.getByRole("button", { name: removedPhoto, exact: true }).count(),
      0,
      "Library refresh kept a deleted photo",
    );
    assert.ok(await gallery.isVisible(), "Library refresh closed the open map gallery");
    await page.keyboard.press("Escape");
    await keptTile.and(page.locator(":focus")).waitFor();
    await page.unroute("**/api/map/images?**");
    await page.locator(".gps-page__photo").first().click();
    await gallery.waitFor();
    const restoredMap = gate();
    await page.route(
      "**/api/map/images?**",
      async (route) => {
        await restoredMap.ready;
        await route.continue();
      },
      { times: 1 },
    );
    try {
      await publishLibraryChange("database_import");
      await gallery.waitFor({ state: "hidden" });
      assert.equal(
        await page.locator(".gps-page__photo").count(),
        0,
        "Photos from the replaced library stayed visible",
      );
    } finally {
      restoredMap.release();
    }
    await page.goto(`${webBase}/#/bilder`);
    await firstPhoto.waitFor();
    assert.equal(await gallery.count(), 0, "A hidden library gallery reopened after restore");

    const reviewClusters = [
      { cluster_id: 1, cluster_label: "Benannte Gruppe", person_name: "Anna", face_count: 4 },
      { cluster_id: 3, cluster_label: "Offene Gruppe", person_name: null, face_count: 4 },
    ];
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters: reviewClusters,
          review_groups: [],
          first_cluster: null,
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: reviewClusters }));
    // Earlier flows can change the real fixture's groups. Keep detail data
    // for the overview consistent with the mocked list when it opens.
    await page.route(/\/api\/clusters\/(1|3)\/faces$/, (route) => {
      const clusterId = Number(new URL(route.request().url()).pathname.split("/")[3]);
      const summary = reviewClusters.find(({ cluster_id }) => cluster_id === clusterId);
      return route.fulfill({ json: { ...summary, faces: [] } });
    });
    await page.goto(`${webBase}/#/gesichter-pruefen/gruppe/987654321`);
    await page
      .getByRole("alert")
      .filter({
        hasText: "Diese Gesichtsgruppe ist nicht mehr verfügbar. Die Übersicht ist geöffnet.",
      })
      .waitFor();
    await page.waitForURL("**/#/gesichter-pruefen");
    const groupRequest = page.waitForRequest((request) =>
      /\/api\/face-review-groups\/unknown_person\/faces/.test(request.url()),
    );
    await page.getByRole("button", { name: /^Aussortiert/ }).click();
    await groupRequest;

    let total = 27;
    const candidates = Array.from({ length: 27 }, (_, index) => ({
      image_id: index + 1,
      location_id: index + 1,
      path: `/fixture/foto-${index + 1}.jpg`,
      current_filename: `foto-${index + 1}.jpg`,
      proposed_filename: `foto-${index + 1} Anna.jpg`,
      detected_person_names: ["Anna"],
      current_suffix_person_names: [],
    }));
    let renameCountRequests = 0;
    const renamePageRequests = [];
    await page.route("**/api/image-renames/count?**", (route) => {
      renameCountRequests += 1;
      return route.fulfill({ json: { total } });
    });
    const nextPageGate = gate();
    let holdNextPage = true;
    await page.route("**/api/image-renames?**", async (route) => {
      const query = new URL(route.request().url()).searchParams;
      const offset = Number(query.get("offset"));
      const limit = Number(query.get("limit"));
      renamePageRequests.push({ offset, limit });
      if (offset === 25 && holdNextPage) {
        holdNextPage = false;
        await nextPageGate.ready;
      }
      return route.fulfill({
        json: {
          items: candidates.slice(0, total).slice(offset, offset + limit),
          offset,
          limit,
          total: null,
          has_more: offset + limit < total,
          available_persons: ["Anna"],
        },
      });
    });
    await page.route("**/api/image-renames/preview", (route) => {
      const { selected_paths: selectedPaths } = route.request().postDataJSON();
      if (selectedPaths.length === 1 && selectedPaths[0] === "/fixture/foto-1.jpg") {
        return route.fulfill({
          json: {
            ready_count: 0,
            skipped_count: 1,
            items: [
              {
                path: selectedPaths[0],
                target_path: selectedPaths[0],
                reason: "already_matches",
                source_token: null,
              },
            ],
          },
        });
      }
      assert.deepEqual(selectedPaths, ["/fixture/foto-26.jpg", "/fixture/foto-27.jpg"]);
      return route.fulfill({
        json: {
          ready_count: 1,
          skipped_count: 1,
          items: [
            {
              path: "/fixture/foto-26.jpg",
              target_path: "/fixture/foto-26 Anna.jpg",
              reason: null,
              source_token: "e".repeat(64),
            },
            {
              path: "/fixture/foto-27.jpg",
              target_path: "/fixture/foto-27 Anna.jpg",
              reason: "target_exists",
              source_token: null,
            },
          ],
        },
      });
    });
    await page.route("**/api/image-renames/apply", (route) => {
      assert.deepEqual(route.request().postDataJSON().confirmed_targets, {
        "/fixture/foto-26.jpg": {
          target_path: "/fixture/foto-26 Anna.jpg",
          source_token: "e".repeat(64),
        },
      });
      total = 25;
      return route.fulfill({
        json: {
          renamed: [],
          skipped: [],
          errors: [],
          renamed_count: 1,
          skipped_count: 0,
          error_count: 0,
        },
      });
    });
    await page.goto(`${webBase}/#/dateinamen`);
    const pagination = page.locator(".rename-pagination--top");
    await pagination.getByText("Seite 1 von 2").waitFor();
    const fileSelection = page.getByRole("region", { name: "Dateiauswahl" });
    const selectionStatus = fileSelection.getByRole("status");
    const bulk = fileSelection.getByRole("button", { name: "Auswahl", exact: true });
    await bulk.click();
    await fileSelection
      .getByRole("button", { name: "Alle Filtertreffer auswählen (27)", exact: true })
      .click();
    await page.getByText("foto-1.jpg", { exact: true }).click();
    assert.equal(
      await page.getByRole("checkbox", { name: "foto-1.jpg auswählen", exact: true }).isChecked(),
      false,
    );
    assert.equal(await selectionStatus.textContent(), "26 von 27 Filtertreffern ausgewählt");
    try {
      const openingNextPage = page.waitForRequest((request) => {
        const url = new URL(request.url());
        return url.pathname === "/api/image-renames" && url.searchParams.get("offset") === "25";
      });
      await pagination.getByRole("button", { name: "Weiter" }).click();
      await openingNextPage;
      const liveRefresh = page.waitForRequest(
        (request) => new URL(request.url()).pathname === "/api/image-renames",
      );
      await publishLibraryChange("import_completed");
      // The live refresh uses the requested page once its foreground load finishes.
      nextPageGate.release();
      const liveOffset = new URL((await liveRefresh).url()).searchParams.get("offset");
      assert.equal(liveOffset, "25", "Live refresh returned to the previous rename page");
    } finally {
      nextPageGate.release();
    }
    const selectPage = fileSelection.getByRole("button", {
      name: "Diese Seite auswählen (2)",
      exact: true,
    });
    const secondPageFile = page.getByRole("checkbox", {
      name: "foto-26.jpg auswählen",
      exact: true,
    });
    await secondPageFile.uncheck();
    assert.equal(await selectionStatus.textContent(), "25 von 27 Filtertreffern ausgewählt");
    await bulk.click();
    await selectPage.click();
    assert.equal(await secondPageFile.isChecked(), true);
    assert.equal(await selectionStatus.textContent(), "26 von 27 Filtertreffern ausgewählt");
    await bulk.click();
    await fileSelection.getByRole("button", { name: "Auswahl aufheben", exact: true }).click();
    await bulk.click();
    await selectPage.click();
    await page.getByRole("button", { name: "Sortierung", exact: true }).click();
    await page.getByRole("button", { name: "Älteste zuerst", exact: true }).click();
    const pageSize = pagination.getByRole("combobox", { name: "Pro Seite", exact: true });
    await pageSize.selectOption("50");
    await pageSize.selectOption("25");
    await page.getByRole("button", { name: "Umbenennung prüfen", exact: true }).click();
    const confirmRename = page.getByRole("dialog", { name: "Dateinamen prüfen" });
    await confirmRename.getByText("foto-26 Anna.jpg", { exact: true }).waitFor();
    await confirmRename.getByText("Zielname bereits belegt", { exact: true }).waitFor();
    await confirmRename.getByRole("status").filter({ hasText: "1 Hindernis" }).waitFor();
    await confirmRename.getByRole("button", { name: /^\d+ (Datei|Dateien) umbenennen$/ }).click();
    await pagination.getByText("Seite 1 von 1").waitFor();
    assert.equal(await page.locator(".rename-row").count(), 25);
    await page.getByRole("checkbox", { name: "foto-1.jpg auswählen", exact: true }).check();
    await page.getByRole("button", { name: "Umbenennung prüfen", exact: true }).click();
    await confirmRename.getByText("Bereits passend benannt", { exact: true }).waitFor();
    await confirmRename.getByRole("status").filter({ hasText: "1 bereits passend" }).waitFor();
    assert.equal(await confirmRename.getByRole("button", { name: /umbenennen$/i }).count(), 0);
    await confirmRename.getByRole("button", { name: "Schließen", exact: true }).click();

    await page.clock.install();
    const requestsBeforeResize = renamePageRequests.length;
    const countsBeforeResize = renameCountRequests;
    const resizedPage = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return url.pathname === "/api/image-renames" && url.searchParams.get("limit") === "50";
    });
    await pagination.getByLabel("Pro Seite").selectOption("50");
    await (await resizedPage).finished();
    await page.clock.runFor(1200);
    assert.deepEqual(
      renamePageRequests.slice(requestsBeforeResize),
      [{ offset: 0, limit: 50 }],
      "Changing the page size triggered an extra background reload",
    );
    assert.equal(
      renameCountRequests,
      countsBeforeResize,
      "Changing the page size refetched the unchanged count",
    );
    console.log(
      "PASS live workflows: stable gallery, map refresh, missing review link, rename page correction",
    );
  } finally {
    await page.close();
  }
}

async function settingsFlow(browser, errors) {
  const page = await newPage(browser, 1440, 1000, errors);
  try {
    await page.route("**/api/settings", (route) => route.fulfill({ status: 503 }));
    await page.goto(`${webBase}/#/einstellungen/darstellung`);
    await page.getByRole("alert").waitFor();
    await page.unroute("**/api/settings");
    await page.getByRole("button", { name: "Erneut versuchen" }).click();
    const themes = page.getByRole("radiogroup", { name: "Darstellung" });
    await themes.waitFor();
    const theme = (label) => themes.getByRole("radio", { name: label, exact: true });
    const canvasColor = () =>
      page.locator("body").evaluate((body) => getComputedStyle(body).backgroundColor);
    await theme("Hell").click();
    await page.waitForFunction(() => document.documentElement.dataset.theme === "light");
    const lightCanvas = await canvasColor();
    await theme("Hell").press("ArrowRight");
    await page.waitForFunction(() => document.documentElement.dataset.theme === "dark");
    assert.ok(await theme("Dunkel").isChecked());
    const darkCanvas = await canvasColor();
    assert.notEqual(lightCanvas, darkCanvas);
    await theme("System").click();
    assert.ok(await theme("System").isChecked());
    await page.emulateMedia({ colorScheme: "light" });
    await page.waitForFunction(() => document.documentElement.dataset.colorScheme === "light");
    assert.equal(await canvasColor(), lightCanvas);
    await page.emulateMedia({ colorScheme: "dark" });
    await page.waitForFunction(() => document.documentElement.dataset.colorScheme === "dark");
    assert.equal(await canvasColor(), darkCanvas);
    await theme("Hell").click();
    await page.waitForFunction(() => document.documentElement.dataset.colorScheme === "light");
    await page.emulateMedia({ colorScheme: "light" });
    await page.emulateMedia({ colorScheme: "dark" });
    assert.equal(await page.locator("html").getAttribute("data-color-scheme"), "light");
    await theme("System").click();

    const themeMenu = page.getByRole("button", { name: /^Farbschema der Anwendung/ });
    const themeChoice = (name) => page.getByRole("menuitemradio", { name, exact: true });
    const failedSave = async (route) => {
      if (route.request().postDataJSON()?.ui_theme === "dark") {
        await route.fulfill({
          status: 503,
          json: { detail: "Einstellung vorübergehend nicht verfügbar." },
        });
      } else {
        await route.continue();
      }
    };
    await page.route("**/api/settings", failedSave);
    await page.clock.setFixedTime(new Date(2027, 5, 1, 12));
    await themeMenu.press("Alt+ArrowDown");
    await themeChoice("System").and(page.locator(":focus")).waitFor();
    await themeChoice("System").press("ArrowUp");
    await themeChoice("Dunkel").and(page.locator(":focus")).waitFor();
    await themeChoice("Dunkel").press("Enter");
    assert.ok(await theme("Dunkel").isChecked());
    const retryTheme = page.getByRole("button", { name: "Darstellung erneut speichern" });
    await retryTheme.waitFor();
    await page.unroute("**/api/settings", failedSave);
    const savedTheme = page.waitForResponse(
      (response) =>
        response.url().endsWith("/api/settings") &&
        response.request().postDataJSON()?.ui_theme === "dark",
    );
    await retryTheme.click();
    assert.equal((await savedTheme).status(), 200);
    await themeMenu.click();
    assert.equal(await themeChoice("Dunkel").getAttribute("aria-checked"), "true");
    await screenshot(page, "theme-menu-dark");
    await themeChoice("Dunkel").press("Escape");
    await themeMenu.and(page.locator(":focus")).waitFor();
    await page.setViewportSize({ width: 390, height: 844 });
    await themeMenu.click();
    const themeBounds = await page
      .getByRole("menu", { name: "Farbschema der Anwendung" })
      .boundingBox();
    assert.ok(themeBounds && themeBounds.x >= 0 && themeBounds.x + themeBounds.width <= 390);
    await screenshot(page, "theme-menu-dark-compact");
    await themeChoice("System").click();
    await page.setViewportSize({ width: 1440, height: 1000 });

    await page.goto(`${webBase}/#/einstellungen/dateinamen`);
    const start = page.locator(
      '.settings-format-presets[aria-label="Beginn des Personen-Anhangs"]',
    );
    const join = page.locator(
      '.settings-format-presets[aria-label="Verbindung zwischen Personennamen"]',
    );
    await start.getByRole("button", { name: /Unterstrich/ }).click();
    await join.getByRole("button", { name: /Und/ }).click();
    const preview = page.locator(".filename-format-result > code");
    assert.equal(await preview.textContent(), "Sommerurlaub_Anna Maria Müller und Tom Schmidt.jpg");
    const nameForms = page.getByRole("group", { name: "Namensform im Dateinamen" });
    await nameForms.getByRole("button", { name: /^Vorname/ }).click();
    assert.equal(await preview.textContent(), "Sommerurlaub_Anna und Tom.jpg");
    await nameForms.getByRole("button", { name: /^Spitzname, sonst Vorname/ }).click();
    assert.equal(await preview.textContent(), "Sommerurlaub_Anni und Tom.jpg");
    await page.getByRole("button", { name: "Dateinamen-Regeln speichern" }).click();
    await page
      .getByText("Einstellungen für Personennamen im Dateinamen gespeichert.", { exact: true })
      .waitFor();
    const response = await page.request.get(`${apiBase}/settings`);
    assert.equal(response.status(), 200);
    const saved = await response.json();
    assert.equal(saved.filename_person_block_separator, "_");
    assert.equal(saved.filename_person_joiner, " und ");
    assert.equal(saved.filename_person_name_form, "nickname");
    assert.equal(saved.filename_person_name_form_default, "full");
    const ruleHeading = await page.locator("#filename-rule-start").boundingBox();
    assert.ok(
      ruleHeading && ruleHeading.width > 180,
      "Filename rule heading is squeezed into the former number column",
    );
    await screenshot(page, "settings");
    console.log("PASS settings: light/dark/system selection and filename preview/save");
  } finally {
    await page.close();
  }
}

async function previewCacheSettingsFlow(browser, errors) {
  const page = await newPage(browser, 320, 765, errors, { hasTouch: true, isMobile: true });
  const firstWrite = gate();
  const firstSave = gate();
  const baseSettings = await (await page.request.get(`${apiBase}/settings`)).json();
  const settings = {
    ...baseSettings,
    preview_cache_limit_mib: 768,
    preview_cache_limit_mib_default: 768,
    preview_cache_limit_error: false,
  };
  const writes = [];
  try {
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "PUT") {
        const payload = route.request().postDataJSON();
        writes.push(payload);
        if (writes.length === 1) {
          firstWrite.release();
          await firstSave.ready;
        }
        settings.preview_cache_limit_mib = payload.preview_cache_limit_mib;
        settings.preview_cache_limit_error = false;
      }
      await route.fulfill({ json: settings });
    });
    await page.goto(`${webBase}/#/einstellungen/daten`);
    const card = page.getByRole("region", { name: "Vorschau-Cache" });
    const choice = card.getByRole("combobox", { name: "Cache-Größe" });
    const save = card.getByRole("button", { name: "Cache-Einstellung speichern" });
    await choice.waitFor();
    assert.equal(await choice.inputValue(), "768");
    assert.deepEqual(await choice.locator("option").allTextContents(), [
      "Standard (768 MiB)",
      "2 GiB",
      "8 GiB",
      "32 GiB",
      "Eigene Größe",
      "Ohne Grenze",
    ]);
    assert.ok(await save.isDisabled());
    await choice.press("End");
    assert.equal(await choice.inputValue(), "unlimited");
    await card.getByText(/Cache kann auf diesem Gerät weiter wachsen/).waitFor();
    assert.deepEqual(writes, []);
    await save.press("Enter");
    await card
      .getByRole("status")
      .filter({ hasText: /wird gespeichert/ })
      .waitFor();
    await firstWrite.ready;
    assert.ok(await save.isDisabled());
    assert.ok(await choice.isDisabled());
    await save.evaluate((button) => button.form.requestSubmit());
    assert.equal(writes.length, 1);
    firstSave.release();
    await card
      .getByRole("status")
      .filter({ hasText: /wurde gespeichert/ })
      .waitFor();
    assert.deepEqual(writes, [{ preview_cache_limit_mib: null }]);

    await page.reload();
    await choice.waitFor();
    assert.equal(await choice.inputValue(), "unlimited");
    await choice.selectOption("custom");
    await card.getByText(/nach 90 Tagen.*auch wenn noch Platz ist/).waitFor();
    const size = card.getByRole("spinbutton", { name: "Eigene Größe in MiB" });
    for (const invalid of ["127", "128.5", "1048577", ""]) {
      await size.fill(invalid);
      assert.equal(await size.getAttribute("aria-invalid"), "true");
      assert.ok(await save.isDisabled());
    }
    assert.equal(writes.length, 1);
    await size.fill("1048576");
    assert.equal(await size.getAttribute("aria-invalid"), "false");
    await size.fill("128");
    await save.tap();
    await card
      .getByRole("status")
      .filter({ hasText: /wurde gespeichert/ })
      .waitFor();
    assert.deepEqual(writes[1], { preview_cache_limit_mib: 128 });
    await page.reload();
    await choice.waitFor();
    assert.equal(await choice.inputValue(), "custom");
    assert.equal(await size.inputValue(), "128");
    assert.ok(
      await card.evaluate((element) => {
        const { right, left } = element.getBoundingClientRect();
        return (
          element.scrollWidth <= element.clientWidth + 1 && left >= 0 && right <= innerWidth + 1
        );
      }),
    );

    settings.preview_cache_limit_mib = null;
    settings.preview_cache_limit_error = true;
    await page.reload();
    await card
      .getByRole("alert")
      .filter({ hasText: /automatische Bereinigung ist pausiert/ })
      .waitFor();
    assert.equal(await choice.inputValue(), "unlimited");
    await save.tap();
    await card
      .getByRole("status")
      .filter({ hasText: /wurde gespeichert/ })
      .waitFor();
    assert.deepEqual(writes[2], { preview_cache_limit_mib: null });
    assert.equal(await card.getByRole("alert").count(), 0);
    assert.ok(await save.isDisabled());
    console.log(
      "PASS preview cache: explicit save, no overlap, keyboard, 320px, custom limits, reload and repair",
    );
  } finally {
    firstSave.release();
    await page.close();
  }
}

async function assertMarkerTouchSize(page, context) {
  const hit = page.locator(".gps-map__marker-hit").first();
  await hit.waitFor();
  // The ResizeObserver updates SVG marker scale after a viewport change.
  await page
    .waitForFunction(
      () => {
        const hit = document.querySelector(".gps-map__marker-hit")?.getBoundingClientRect();
        const core = document.querySelector(".gps-map__marker-core")?.getBoundingClientRect();
        return (
          hit &&
          core &&
          hit.width >= 43.9 &&
          hit.height >= 43.9 &&
          core.width >= 23.9 &&
          core.height >= 23.9
        );
      },
      null,
      { timeout: 2500 },
    )
    .catch(() => {});
  const hitBox = await hit.boundingBox();
  const coreBox = await page.locator(".gps-map__marker-core").first().boundingBox();
  assert.ok(
    hitBox && hitBox.width >= 43.9 && hitBox.height >= 43.9,
    `${context}: marker touch target is ${hitBox?.width.toFixed(1)}×${hitBox?.height.toFixed(1)}px (minimum 44×44px)`,
  );
  assert.ok(
    coreBox && coreBox.width >= 23.9 && coreBox.height >= 23.9,
    `${context}: visible marker is ${coreBox?.width.toFixed(1)}×${coreBox?.height.toFixed(1)}px (minimum 24×24px)`,
  );
  const overlaps = await page.locator(".gps-map__marker-hit").evaluateAll((hits) => {
    const boxes = hits.map((hit) => hit.getBoundingClientRect());
    return boxes.some((box, index) =>
      boxes
        .slice(index + 1)
        .some(
          (other) =>
            box.left < other.right - 0.1 &&
            other.left < box.right - 0.1 &&
            box.top < other.bottom - 0.1 &&
            other.top < box.bottom - 0.1,
        ),
    );
  });
  assert.equal(overlaps, false, `${context}: adjacent clusters have overlapping touch targets`);
}

// A focused control must be reachable: its centre must not lie under a bar or overlay (WCAG 2.4.11).
async function assertFocusNotObscured(page, context = "focused element") {
  const result = await page.evaluate(() => {
    const element = document.activeElement;
    if (!element || element === document.body) return { skipped: true };
    const box = element.getBoundingClientRect();
    if (box.width === 0 || box.height === 0) return { skipped: true };
    const x = Math.min(innerWidth - 1, Math.max(0, box.left + box.width / 2));
    const y = Math.min(innerHeight - 1, Math.max(0, box.top + box.height / 2));
    const hit = document.elementFromPoint(x, y);
    return {
      skipped: false,
      inside: Boolean(hit && (element.contains(hit) || hit.contains(element))),
      label: `${element.tagName.toLowerCase()}.${String(element.className).slice(0, 40)}`,
    };
  });
  if (!result.skipped)
    assert.ok(result.inside, `${context}: ${result.label} is covered by another element`);
}

// #320: at 200 % zoom / landscape phones the bars leave room for the content and every control stays reachable.
async function shortWindowChecks(page) {
  await page.setViewportSize({ width: 640, height: 360 });
  await page.goto(`${webBase}/#/bilder`);
  const firstPhoto = page.locator("[data-image-id]").first();
  await firstPhoto.waitFor();
  const firstRowTop = await firstPhoto.evaluate((element) => element.getBoundingClientRect().top);
  // Name what sits above the photos when the check fails, so a stray notice or banner is easy to find.
  const aboveFirstRow = () =>
    firstPhoto.evaluate((photo) => {
      const top = photo.getBoundingClientRect().top;
      const label = (element) =>
        `${element.tagName.toLowerCase()}.${String(element.className).split(" ")[0]}`;
      const box = (element) => {
        const b = element.getBoundingClientRect();
        return `@${Math.round(b.top)}+${Math.round(b.height)}`;
      };
      const page = document.querySelector('[data-workspace-page="people"] .page-content');
      const shallow = [
        ...document.querySelectorAll(
          '[data-workspace-page="people"] .page-content > *, [data-workspace-page="people"] .page-content > * > *',
        ),
      ]
        .filter((element) => {
          const b = element.getBoundingClientRect();
          return b.height > 0 && b.bottom <= top + 1;
        })
        .map((element) => label(element) + box(element))
        .join(", ");
      // Everything, at any depth, between the filter bar and the photo: the gap is often a nested notice.
      const bar = document.querySelector('[data-workspace-page="people"] .filter-bar');
      const from = bar ? bar.getBoundingClientRect().bottom : 0;
      const gap = [...(page?.querySelectorAll("*") ?? [])]
        .filter((element) => {
          const b = element.getBoundingClientRect();
          return b.height > 0 && b.top >= from - 1 && b.top < top - 1;
        })
        .map(
          (element) =>
            `${label(element)}${box(element)} "${(element.textContent ?? "").trim().slice(0, 40)}"`,
        )
        .slice(0, 10)
        .join(" | ");
      const card = photo.closest(".image-window__card");
      return `${shallow}; in the gap: ${gap || "nothing"}; page scrollTop ${page?.scrollTop}, card top ${card?.style.top}, window ${card?.parentElement ? box(card.parentElement) : "-"}`;
    });
  if (firstRowTop >= 230)
    assert.fail(
      `First photo row starts at ${firstRowTop}px in a 640x360 window; above it: ${await aboveFirstRow()}`,
    );
  if (process.env.UI_SMOKE_LAYOUT_TRACE)
    console.log("TRACE first photo row", firstRowTop, await aboveFirstRow());
  const nothingScrolls = await page.evaluate(
    () => document.documentElement.scrollHeight <= innerHeight + 1,
  );
  assert.ok(nothingScrolls, "The page itself scrolls in a 640x360 window");
  await guards.assertNoHorizontalOverflow(page, { widths: [320, 390], context: "short window" });
  await page.setViewportSize({ width: 640, height: 360 });
  const nav = page.getByRole("navigation", { name: "Hauptnavigation" });
  for (const name of ["Bilder", "Personen", "Karte"]) {
    const box = await nav.getByRole("link", { name }).boundingBox();
    assert.ok(
      box && box.height >= 24 && box.y >= 0 && box.y + box.height <= 360,
      `Navigation target ${name} is not reachable`,
    );
  }
  await page.getByRole("button", { name: /^Mehr/ }).waitFor();
  for (const name of [/^Hilfe$/, /^Aktivitäten/]) {
    const box = await page.getByRole("button", { name }).first().boundingBox();
    assert.ok(
      box && box.height >= 24 && box.y + box.height <= 360,
      `${name} is not reachable at 640x360`,
    );
  }
  await page.getByRole("button", { name: "Hilfe", exact: true }).focus();
  for (let stop = 0; stop < 10; stop += 1) {
    await page.keyboard.press("Tab");
    await assertFocusNotObscured(page, `Tab stop ${stop + 1} at 640x360`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${webBase}/#/einstellungen`);
  await page.locator(".page-pane--active").waitFor();
}

async function responsiveFlow(browser, errors) {
  const page = await newPage(browser, 390, 844, errors);
  try {
    await page.setViewportSize({ width: 320, height: 568 });
    await page.goto(`${webBase}/#/bilder`);
    await page.locator("[data-image-id]").first().waitFor();
    await page.getByText("85 Bilder", { exact: true }).first().waitFor();
    const nav = page.getByRole("navigation", { name: "Hauptnavigation" });
    assert.ok(await nav.evaluate((element) => element.scrollWidth <= element.clientWidth));
    await page.getByRole("button", { name: "Bilder hinzufügen", exact: true }).waitFor();
    for (const width of [320, 390, 768, 901]) {
      await page.setViewportSize({ width, height: 568 });
      await assertReviewFits(
        page,
        [page.locator(".workspace-header")],
        `Compact app header at ${width}px`,
      );
    }
    await page.setViewportSize({ width: 320, height: 568 });
    const filters = page.getByRole("button", { name: "Filter", exact: true });
    assert.equal(await filters.getAttribute("aria-expanded"), "false");
    assert.ok(await page.getByRole("button", { name: "Fotos auswählen", exact: true }).isVisible());
    await filters.press("Enter");
    await page.getByRole("group", { name: "Filteroptionen" }).waitFor();
    assert.equal(await page.getByRole("group", { name: "Sortierung", exact: true }).count(), 0);
    await filters.press("Enter");
    await page.getByRole("group", { name: "Filteroptionen" }).waitFor({ state: "hidden" });
    const viewOptions = page.getByRole("button", { name: "Ansicht", exact: true });
    await viewOptions.press("Enter");
    await page.getByRole("group", { name: "Sortierung", exact: true }).waitFor();
    await page.getByRole("slider", { name: "Bildgröße im Raster" }).press("Escape");
    assert.equal(await viewOptions.getAttribute("aria-expanded"), "false");
    const more = nav.getByRole("button", { name: /^Mehr/ });
    await nav.getByRole("link", { name: "Personen" }).evaluate((button) => {
      button.focus();
      button.click();
      // Simulate moving to the next navigation control before route restoration.
      button.closest("nav").querySelector(".workflow-sidebar__more").focus();
    });
    await page.getByRole("heading", { name: "Personen", exact: true }).waitFor();
    await page.evaluate(
      () =>
        new Promise((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
    assert.ok(
      await more.evaluate((button) => document.activeElement === button),
      "Navigation restored focus after the user moved it",
    );
    await page.keyboard.press("Enter");
    await nav.getByRole("link", { name: "Dateinamen" }).waitFor();
    await page.keyboard.press("Escape");
    assert.equal(await more.getAttribute("aria-expanded"), "false");
    await more.press("Enter");
    await nav.getByRole("link", { name: "Dateinamen" }).click();
    await page.getByRole("heading", { name: "Dateinamen", exact: true }).waitFor();
    const renameFilters = page.getByRole("region", { name: "Suche und Filter" });
    const renameToggle = renameFilters.getByRole("button", {
      name: "Filter",
      exact: true,
    });
    await renameFilters.getByRole("button", { name: "Sortierung", exact: true }).waitFor();
    const renameFolder = renameFilters.getByRole("button", { name: "Ordner", exact: true });
    await renameToggle.press("Enter");
    await renameFolder.waitFor();
    await renameFolder.press("Escape");
    await renameFolder.waitFor({ state: "hidden" });
    assert.ok(
      await renameToggle.evaluate((button) => button === document.activeElement),
      "Closing filters lost focus at 320px",
    );
    const fileSelection = page.getByRole("region", { name: "Dateiauswahl" });
    const bulk = fileSelection.getByRole("button", { name: "Auswahl", exact: true });
    assert.equal(await bulk.getAttribute("aria-expanded"), "false");
    const renamePreviewButton = fileSelection.getByRole("button", { name: "Umbenennung prüfen" });
    await page.locator(".rename-row:not(.rename-row--skeleton)").first().waitFor();
    await bulk.focus();
    const previewBeforeBulk = await renamePreviewButton.boundingBox();
    await bulk.press("Enter");
    await fileSelection.getByRole("button", { name: /Diese Seite auswählen/ }).waitFor();
    assert.deepEqual(await renamePreviewButton.boundingBox(), previewBeforeBulk);
    await page.keyboard.press("Escape");
    await bulk.and(page.locator(":focus")).waitFor();
    const preview = await renamePreviewButton.boundingBox();
    assert.ok(
      preview && preview.y >= 0 && preview.y + preview.height <= 568,
      "Rename review requires scrolling at 320×568",
    );
    await page.setViewportSize({ width: 390, height: 844 });

    for (const route of [
      "weltkarte",
      "bilder",
      "alben",
      "dateinamen",
      "gesichter-pruefen",
      "einstellungen",
    ]) {
      await page.goto(`${webBase}/#/${route}`);
      await page.locator(".page-pane--active").waitFor();
      if (route === "weltkarte") {
        await assertMarkerTouchSize(page, "390px world view");
        await page.getByRole("button", { name: "Vergrößern" }).click();
        await assertMarkerTouchSize(page, "390px zoomed view");
        await page.setViewportSize({ width: 320, height: 844 });
        await assertMarkerTouchSize(page, "320px zoomed view");
        await page.setViewportSize({ width: 390, height: 844 });
      }
      await page.waitForTimeout(400);
      await guards.assertNoHiddenPaneBleed(page, `after opening ${route}`);
      await guards.assertNoHorizontalOverflow(page, { widths: [320, 390], context: route });
      const width = await page.evaluate(() => ({
        page: document.documentElement.scrollWidth,
        viewport: window.innerWidth,
      }));
      assert.ok(
        width.page <= width.viewport + 1,
        `${route}: ${width.page}px document overflows ${width.viewport}px viewport`,
      );
      await screenshot(page, `mobile-${route}`);
    }
    await shortWindowChecks(page);
    const section = page.getByRole("combobox", { name: "Einstellungsbereich" });
    await section.selectOption("daten");
    await page.waitForURL("**/#/einstellungen/daten");
    await page.waitForFunction(() => {
      const switcher = document
        .querySelector(".settings-compact-navigation")
        ?.getBoundingClientRect();
      const data = document.getElementById("settings-daten")?.getBoundingClientRect();
      return switcher && data && data.top >= switcher.bottom && data.top < innerHeight * 0.6;
    });
    await section.selectOption("erkennung");
    await page.waitForURL("**/#/einstellungen/erkennung");
    console.log("PASS responsive: six pages fit 320px and 390px viewports");
  } finally {
    await page.close();
  }
}

async function assertReviewFits(page, regions, context) {
  // setViewportSize can resolve before the resize handler has applied the new layout.
  await page.waitForFunction(
    () =>
      parseFloat(document.documentElement.style.getPropertyValue("--workspace-effective-width")) ===
      window.innerWidth,
  );
  const documentWidth = await page.evaluate(() => document.documentElement.scrollWidth);
  const { width } = page.viewportSize();
  assert.ok(
    documentWidth <= width + 1,
    `${context}: ${documentWidth}px document overflows ${width}px viewport`,
  );
  for (const region of regions) {
    const { content, inner, left, right } = await region.evaluate((element) => {
      const { left, right } = element.getBoundingClientRect();
      return { content: element.scrollWidth, inner: element.clientWidth, left, right };
    });
    assert.ok(
      content <= inner + 1 && left >= -1 && right <= width + 1,
      `${context}: region has ${content}px content, ${inner}px inner width, bounds ${left}–${right}px`,
    );
  }
}

function gate() {
  let release;
  const ready = new Promise((resolve) => {
    release = resolve;
  });
  return { ready, release };
}

async function reviewInboxFlow(browser, errors) {
  const page = await newPage(browser, 390, 844, errors);
  const initialListing = gate();
  const previewCrop = gate();
  const detailCrops = gate();
  const proposal = {
    cluster_id: 3,
    person_id: 1,
    person_name: "Anna Beispiel",
    confidence: 0.91,
    best_distance: 0.15,
    runner_up_margin: 0.35,
    support_count: 5,
    face_count: 6,
    support_ratio: 5 / 6,
    recommended: true,
    proposal_token: "first-snapshot",
    face_ids: [601, 602, 603, 604, 605],
    preview_face_ids: [601, 602],
    reference_face_ids: [701, 702],
  };
  const updated = {
    ...proposal,
    proposal_token: "current-snapshot",
    face_ids: [601, 602, 603, 604, 606],
    preview_face_ids: [601, 606],
  };
  const acceptRequests = [];
  let listing = [proposal];
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, async (route) => {
      await initialListing.ready;
      await route.fulfill({ json: listing });
    });
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/(?:60[1-6]|70[12])\/crop\?/, async (route) => {
      if (/\/601\//.test(route.request().url())) await previewCrop.ready;
      if (/\/60[3-5]\//.test(route.request().url())) await detailCrops.ready;
      await route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>',
      });
    });
    await page.route("**/api/person-suggestions/accept", async (route) => {
      const request = route.request().postDataJSON();
      acceptRequests.push(request);
      if (request.assignments?.[0]?.proposal_token !== updated.proposal_token) {
        listing = [updated];
        await route.fulfill({
          status: 409,
          json: {
            detail: "Der Vorschlag hat sich geändert. Lade ihn neu und prüfe die Auswahl erneut.",
          },
        });
        return;
      }
      listing = [];
      await route.fulfill({ json: { status: "ok", accepted_count: 1 } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen`);
    const inbox = page.locator(".review-inbox");
    await inbox
      .getByRole("status")
      .filter({ hasText: /Vorschläge werden geladen/ })
      .waitFor();
    assert.equal(await inbox.getByRole("article").count(), 0);
    assert.equal(await inbox.getByRole("button", { name: /bestätigen|zuordnen/i }).count(), 0);
    initialListing.release();

    const card = inbox.getByRole("article", { name: "Personenvorschlag für Anna Beispiel" });
    const open = card.getByRole("button", {
      name: "Vorschlag für Anna Beispiel prüfen",
      exact: true,
    });
    await open.waitFor();
    assert.equal(
      await card.getByRole("checkbox").count(),
      0,
      "Ordinary rows must not enter batch mode by default",
    );
    previewCrop.release();
    const viewports = [
      [320, 568],
      [390, 844],
      [768, 1024],
      [1280, 800],
    ];
    for (const [width, height] of viewports) {
      await page.setViewportSize({ width, height });
      await assertReviewFits(page, [inbox, card], `Review inbox at ${width}×${height}`);
      await guards.assertNoBrokenWords(
        page,
        ".person-review-navigation button, .person-review-navigation summary",
        `Review tabs at ${width}×${height}`,
      );
    }

    await open.press("Enter");
    const dialog = page.getByRole("region", { name: "Gruppe prüfen", exact: true });
    const apply = dialog.getByRole("button", { name: /Gesicht(?:er)? zuordnen$/ });
    const faceBoxes = dialog.getByRole("checkbox", { name: /^Gesicht \d+ auswählen$/ });
    await faceBoxes.nth(4).waitFor();
    assert.equal(
      await faceBoxes.count(),
      proposal.face_ids.length,
      "Detail omitted faces from the current proposal snapshot",
    );
    await dialog.locator("header").getByText("5 Gesichter", { exact: true }).waitFor();
    assert.ok(
      await apply.isDisabled(),
      "Detail allowed submission while crop images were still loading",
    );
    assert.deepEqual(acceptRequests, []);
    detailCrops.release();
    await apply.and(dialog.locator("button:enabled")).waitFor();
    const moreActions = dialog.getByRole("button", {
      name: "Weitere Vorschlagsaktionen",
      exact: true,
    });
    await moreActions.scrollIntoViewIfNeeded();
    const beforeMenu = await dialog.evaluate((element) => element.getBoundingClientRect().height);
    await moreActions.press("Enter");
    const popup = dialog.getByRole("group", { name: "Weitere Vorschlagsaktionen", exact: true });
    await popup
      .getByRole("button", { name: "Gesichtsgruppe öffnen" })
      .and(page.locator(":focus"))
      .waitFor();
    assert.equal(
      await dialog.evaluate((element) => element.getBoundingClientRect().height),
      beforeMenu,
    );
    await page.keyboard.press("Escape");
    await popup.waitFor({ state: "hidden" });
    await moreActions.and(page.locator(":focus")).waitFor();

    for (const [width, height] of [...viewports, [640, 400], [390, 360]]) {
      await page.setViewportSize({ width, height });
      await assertReviewFits(page, [dialog], `Review detail at ${width}×${height}`);
    }
    await apply.scrollIntoViewIfNeeded();
    const bounds = await apply.boundingBox();
    assert.ok(
      bounds && bounds.y >= -1 && bounds.y + bounds.height <= 361,
      `Detail action is unreachable at keyboard-height viewport: ${JSON.stringify(bounds)}`,
    );
    assert.ok(
      await apply.evaluate((element) => {
        const { x, y, width, height } = element.getBoundingClientRect();
        return element.contains(document.elementFromPoint(x + width / 2, y + height / 2));
      }),
      "Another element covers the detail action at keyboard-height viewport",
    );
    await apply.focus();
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await open.and(page.locator(":focus")).waitFor();

    await page.setViewportSize({ width: 768, height: 1024 });
    await open.click();
    // Explicitly exclude every face before choosing a subset. Visible previews
    // otherwise become selected while the test is working through the boxes.
    const clearSelection = dialog.getByRole("button", { name: "Auswahl aufheben", exact: true });
    await clearSelection.click();
    await selectReviewFaces(dialog, proposal, []);
    assert.ok(await apply.isDisabled(), "Empty selection could be submitted");
    await selectReviewFaces(dialog, proposal, [1, 3]);
    await apply.click();
    await dialog.getByText(/Der Vorschlag hat sich geändert/).waitFor();
    assert.deepEqual(acceptRequests, [
      {
        record_history: true,
        assignments: [
          {
            person_id: 1,
            cluster_id: 3,
            proposal_token: proposal.proposal_token,
            face_ids: [601, 603],
            scope: "detail",
          },
        ],
      },
    ]);
    assert.ok(
      await apply.isDisabled(),
      "Stale proposal could be sent again without being reloaded",
    );

    await dialog.getByRole("button", { name: "Aktuellen Vorschlag laden" }).click();
    await clearSelection.click();
    await selectReviewFaces(dialog, updated, [5]);
    await apply.click();
    await inbox.getByRole("heading", { name: "Keine Vorschläge offen" }).waitFor();
    assert.deepEqual(acceptRequests[1], {
      record_history: true,
      assignments: [
        {
          person_id: 1,
          cluster_id: 3,
          proposal_token: updated.proposal_token,
          face_ids: [606],
          scope: "detail",
        },
      ],
    });
    assert.equal(
      acceptRequests.length,
      2,
      "Refreshing a stale proposal sent an unexpected mutation",
    );
    console.log(
      "PASS review inbox: 320/390/768/1280px, short viewport, snapshot, subset, load guard, stale retry, keyboard focus",
    );
  } finally {
    initialListing.release();
    previewCrop.release();
    detailCrops.release();
    await page.close();
  }
}

async function selectReviewFaces(dialog, proposal, selection) {
  for (let number = 1; number <= proposal.face_ids.length; number += 1) {
    const checkbox = dialog.getByRole("checkbox", {
      name: `Gesicht ${number} auswählen`,
      exact: true,
    });
    await checkbox.and(dialog.locator("input:enabled")).waitFor();
    await checkbox.setChecked(selection.includes(number));
  }
  assert.equal(await dialog.locator("input:checked").count(), selection.length);
}

async function denseJourneyReview(browser, errors) {
  const page = await newPage(browser, 1420, 1000, errors, { colorScheme: "dark" });
  const scope = page.getByLabel("Verlaufsbereich", { exact: true });
  const results = page.locator("#gps-map-results");
  try {
    await page.goto(`${webBase}/#/weltkarte`);
    await page.getByRole("button", { name: "Verlauf", exact: true }).click();
    const search = results.getByRole("searchbox", { name: "Stoppliste durchsuchen" });
    await search.fill("Paris");
    await results
      .getByRole("button", { name: /Bei Paris/ })
      .first()
      .waitFor();
    assert.ok((await results.getByRole("button", { name: /Bei Paris/ }).count()) >= 8);
    await search.clear();
    const discovery = page.locator(".gps-map-trips");
    await discovery.getByText("Reisen entdecken", { exact: true }).click();
    const proposals = discovery.getByRole("group", { name: "Reisevorschläge", exact: true });
    const proposalDates = proposals.getByRole("button").locator("time:first-child");
    const year = discovery.getByLabel("Reisejahr", { exact: true });
    const order = discovery.getByLabel("Reihenfolge", { exact: true });
    await proposalDates.first().waitFor();
    const newest = await proposalDates.first().getAttribute("datetime");
    const oldestInitiallyVisible = await proposalDates.last().getAttribute("datetime");
    assert.ok(newest > oldestInitiallyVisible);
    const moreTrips = discovery.getByRole("button", { name: "Weitere Reisevorschläge anzeigen" });
    const hasMoreTrips = await moreTrips.isVisible();
    if (process.env.UI_SMOKE_LARGE_JOURNEY === "1")
      assert.ok(hasMoreTrips, "Expected the large fixture to span trip batches");
    if (hasMoreTrips) {
      assert.equal(await proposalDates.count(), 24, "Initial trip batch should be bounded");
      await moreTrips.press("Enter");
      await proposals.getByRole("button").nth(24).and(page.locator(":focus")).waitFor();
      const expandedTripCount = await proposalDates.count();
      assert.ok(expandedTripCount > 24 && expandedTripCount <= 48);
      if (process.env.UI_SMOKE_LARGE_JOURNEY === "1") assert.equal(expandedTripCount, 48);
    }
    await order.selectOption("oldest");
    const oldest = await proposalDates.first().getAttribute("datetime");
    assert.ok(
      oldest <= oldestInitiallyVisible,
      "Sort must consider trips beyond the displayed batch",
    );
    if (hasMoreTrips)
      assert.equal(
        await proposalDates.count(),
        24,
        "Changing sort should reset the displayed batch",
      );
    else assert.equal(oldest, oldestInitiallyVisible);
    await year.selectOption("2024");
    const filteredDates = await proposalDates.evaluateAll((dates) =>
      dates.map((item) => item.dateTime),
    );
    assert.ok(filteredDates.length > 0 && filteredDates.every((value) => value.startsWith("2024")));
    const tripSearch = discovery.getByRole("searchbox", { name: "Reisen suchen" });
    await tripSearch.fill("Unbekanntes Reiseziel");
    await discovery
      .getByRole("status")
      .getByText("Keine Reise passt zu den gewählten Filtern.", { exact: true })
      .waitFor();
    await tripSearch.clear();
    await year.selectOption("");
    await order.selectOption("newest");
    assert.equal(await proposalDates.first().getAttribute("datetime"), newest);
    if (hasMoreTrips) {
      await tripSearch.fill(oldest);
      const olderTrip = proposals.locator(`time:first-child[datetime="${oldest}"]`).first();
      await olderTrip.waitFor();
      await tripSearch.clear();
      assert.equal(
        await proposalDates.count(),
        24,
        "Clearing search should restore the first batch",
      );
    }
    await discovery.getByText("Reisen entdecken", { exact: true }).click();
    await setMapFilters(page);
    await scope.selectOption("Europa");
    await page.getByLabel("Zeitraum", { exact: true }).selectOption("custom");
    await page.getByLabel("Von", { exact: true }).fill("2024-07-13");
    const delivery = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname.endsWith("/map/journey") &&
        url.searchParams.get("to_date") === "2024-07-13" &&
        url.searchParams.has("south") &&
        response.ok()
      );
    });
    await page.getByLabel("Bis", { exact: true }).fill("2024-07-13");
    await page.getByLabel("Bis", { exact: true }).press("Enter");
    const journey = await (await delivery).json();
    assert.deepEqual(
      journey.stops.map(({ image_ids, section }) => [image_ids.length, section]),
      [
        [5, 1],
        [5, 1],
        [5, 2],
      ],
    );
    assert.equal(journey.connections.length, 1, "Area filter bridged the omitted Marrakech visit");
    await page.getByText("3 Stopps · 15 Fotos", { exact: true }).waitFor();
    await results.getByText("Neuer Abschnitt im gewählten Bereich", { exact: true }).waitFor();
    const map = page.getByRole("group", { name: "Weltkarte mit Fotostandorten" });
    await map.press("ArrowRight");
    assert.equal(await scope.inputValue(), "Europa", "Panning changed the fixed area filter");
    await page.getByRole("button", { name: "Filterbereich zeigen" }).click();
    await results.getByRole("button", { name: /Bei Lyon/ }).click();
    await results.getByRole("heading", { name: "Fotos von Stopp 2" }).waitFor();
    await results.getByText("5 Fotos", { exact: true }).waitFor();
    await screenshot(page, "reise-europa");

    await page.setViewportSize({ width: 390, height: 844 });
    await page
      .getByRole("group", { name: "Kartenansicht" })
      .getByRole("button", { name: "Stopps", exact: true })
      .click();
    const selection = page.getByRole("button", { name: "Aktionen", exact: true });
    await selection.click();
    await page.getByRole("button", { name: "Fotobuchbild gestalten" }).click();
    const album = page.getByRole("dialog", { name: "Fotobuchbild erstellen" });
    await album.getByRole("button", { name: "Gestaltung", exact: true }).click();
    assert.equal(await album.getByLabel("Layout", { exact: true }).inputValue(), "map");
    assert.equal(await album.getByLabel("Format", { exact: true }).inputValue(), "book-landscape");
    assert.equal(await album.getByLabel("Farbwelt", { exact: true }).inputValue(), "sand");
    await album.getByText("Darstellung", { exact: true }).click();
    assert.equal(await album.getByLabel("Kartenstil", { exact: true }).inputValue(), "landscape");
    await album.getByText("Darstellung", { exact: true }).click();
    await album.getByLabel("Layout", { exact: true }).selectOption("list");
    await album.getByLabel("Format", { exact: true }).selectOption({ label: "Eigene Größe" });
    await album.getByLabel("Breite (px)", { exact: true }).fill("2400");
    await album.getByLabel("Höhe (px)", { exact: true }).fill("1600");
    await album.getByText("Bildgröße und Auflösung", { exact: true }).click();
    await album.getByLabel("Druckauflösung", { exact: true }).selectOption("240");
    await album.getByText("Eigene Farben", { exact: true }).click();
    await album.getByLabel("Akzentfarbe auswählen", { exact: true }).fill("#6b2540");
    await album.getByRole("button", { name: "Vorschau", exact: true }).click();
    const preview = album.locator('.gps-album-dialog__preview[aria-busy="false"] img');
    await preview.waitFor();
    const artwork = await preview.evaluate((image) =>
      fetch(image.src).then((response) => response.text()),
    );
    assert.match(artwork, /#6b2540/);
    assert.match(artwork, /Bei Paris/);
    assert.match(artwork, /Bei Marseille/);
    assert.doesNotMatch(artwork, /Marrakech/);
    assert.equal(await album.evaluate((element) => element.scrollWidth - element.clientWidth), 0);
    const multiPage = await album.getByRole("group", { name: "Fotobuchseiten" }).isVisible();
    const download = page.waitForEvent("download");
    await album
      .getByRole("button", { name: /^(PNG speichern|Diese Seite als PNG speichern)$/ })
      .click();
    const png = fs.readFileSync(await (await download).path());
    assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [2400, 1600]);
    assert.equal(png.readUInt32BE(png.indexOf(Buffer.from("pHYs")) + 4), 9449);
    await album.getByText("PNG-Download wurde gestartet.", { exact: true }).waitFor();
    await page.keyboard.press("Escape");
    if (multiPage)
      await page.getByRole("button", { name: "Entwurf verwerfen", exact: true }).click();
    await album.waitFor({ state: "hidden" });
    const filters = page.getByRole("button", { name: "Kartenfilter", exact: true });
    await filters.click();
    await scope.selectOption("Asien");
    await filters.click();
    await results
      .getByText("Keine Stopps in diesem Bereich und Zeitraum.", { exact: true })
      .waitFor();
    await results.getByRole("button", { name: "Bereich entfernen" }).click();
    await selection.click();
    await page.getByText("4 Stopps · 20 Fotos", { exact: true }).waitFor();
    await page.setViewportSize({ width: 1420, height: 1000 });
    await setMapFilters(page);
    await scope.selectOption("Europa");
    // The Europe response frames the route and changes the map coordinates.
    await page.getByText("3 Stopps · 15 Fotos", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Bereich zeichnen", exact: true }).click();
    await map.scrollIntoViewIfNeeded();
    const box = await map.boundingBox();
    const [mapX, mapY, mapWidth, mapHeight] = (await map.getAttribute("viewBox"))
      .split(" ")
      .map(Number);
    const lyonX = box.x + (box.width * (((4.8357 + 180) / 360) * 1000 - mapX)) / mapWidth;
    const lyonY = box.y + (box.height * (((90 - 45.764) / 180) * 500 - mapY)) / mapHeight;
    await page.mouse.move(lyonX - 16, lyonY - 16);
    await page.mouse.down();
    await page.mouse.move(lyonX + 16, lyonY + 16, { steps: 8 });
    await page.mouse.up();
    await page.getByText("1 Stopp · 5 Fotos", { exact: true }).waitFor();
    assert.equal(await scope.inputValue(), "custom");
    await setMapFilters(page);
    await scope.selectOption("Europa");
    await page.getByLabel("Bis", { exact: true }).fill("2026-09-22");
    await page.getByLabel("Von", { exact: true }).fill("2026-09-22");
    await page.getByLabel("Von", { exact: true }).press("Enter");
    await setMapFilters(page, false);
    await page.getByLabel("Stoppabstand", { exact: true }).selectOption("city");
    await page.getByText("7 Stopps · 35 Fotos", { exact: true }).waitFor();
    await results
      .getByRole("list", { name: "Chronologische Stopps" })
      .getByRole("button")
      .nth(1)
      .click();
    const inferredPhoto = results.getByRole("button", {
      name: "Reise-09-02-3-Stephansplatz.jpg öffnen",
    });
    await inferredPhoto.waitFor();
    const includeInferred = results.getByRole("checkbox", {
      name: "Passende Fotos ohne Standort einbeziehen",
    });
    await includeInferred.uncheck();
    await page.getByText("7 Stopps · 34 Fotos", { exact: true }).waitFor();
    await inferredPhoto.waitFor({ state: "hidden" });
    await includeInferred.check();
    await inferredPhoto.waitFor();
    await results.getByText("Nach Aufnahmezeit zugeordnet", { exact: true }).waitFor();
    await results.getByRole("button", { name: "Stopp auf Karte zeigen", exact: true }).click();
    const cityView = (await map.getAttribute("viewBox")).split(" ").map(Number);
    assert.ok(cityView[2] < 1, "City stop did not zoom below a district-wide view");
    await page.getByRole("button", { name: "Bereich zeichnen", exact: true }).click();
    await page.getByRole("button", { name: "Ausschnitt fixieren", exact: true }).click();
    await page.getByText("5 Stopps · 25 Fotos", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Fotobuchbild gestalten" }).click();
    await album.getByText("Route gestalten", { exact: true }).click();
    const suggestion = album
      .getByRole("button", { name: /Zu Fuß für Etappe .* übernehmen/ })
      .first();
    await suggestion.waitFor();
    const draftLeg = album
      .getByRole("group", { name: "Verkehrsmittel pro Etappe" })
      .getByRole("combobox")
      .first();
    assert.equal(
      await draftLeg.inputValue(),
      "",
      "Transport suggestion was applied without confirmation",
    );
    await suggestion.click();
    assert.equal(await draftLeg.inputValue(), "walk");
    await draftLeg.selectOption({ label: "Motorrad" });
    assert.equal(await draftLeg.inputValue(), "motorcycle");
    await album.locator(".gps-album-dialog__transport-select svg").first().waitFor();
    await album.locator('.gps-album-dialog__preview[aria-busy="false"] img').waitFor();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Entwurf verwerfen", exact: true }).click();
    await album.waitFor({ state: "hidden" });
    await page.getByRole("button", { name: "Bereichsfilter entfernen" }).click();
    await page.getByText("7 Stopps · 35 Fotos", { exact: true }).waitFor();
    await page.getByRole("searchbox", { name: "Fotoorte suchen", exact: true }).click();
    await page.getByRole("searchbox", { name: "Fotoorte suchen" }).fill("Berlin");
    await page.getByRole("button", { name: "Berlin als Heimatort wählen" }).click();
    await page.getByText("Reisen entdecken", { exact: true }).click();
    await discovery.getByRole("button", { name: /5 Stopps/ }).click();
    await page.getByText("5 Stopps · 25 Fotos", { exact: true }).waitFor();
    await page
      .getByRole("region", { name: "Ausgewählte Reise" })
      .getByRole("button", { name: "Zurück zu den Reisen" })
      .waitFor();
    await results
      .getByText(/Luftlinie/)
      .first()
      .waitFor();
    await screenshot(page, "ausgewaehlte-reiseroute");
    await discovery.locator("summary").click();
    await discovery.getByLabel("Anreise einbeziehen").check();
    await page.getByText("6 Stopps · 30 Fotos", { exact: true }).waitFor();
    await discovery.getByLabel("Rückreise einbeziehen").check();
    await page.getByText("7 Stopps · 35 Fotos", { exact: true }).waitFor();
    await discovery.getByLabel("Rückreise einbeziehen").uncheck();
    await discovery.getByLabel("Anreise einbeziehen").uncheck();
    await page.getByText("5 Stopps · 25 Fotos", { exact: true }).waitFor();
    await discovery.getByRole("button", { name: "Reisealbum erstellen" }).click();
    const travelPicker = page.getByRole("dialog", { name: "Reisealbum erstellen" });
    await travelPicker.getByLabel("Albumname", { exact: true }).fill("Wien zu Fuß");
    await travelPicker.getByRole("button", { name: "Reisealbum erstellen", exact: true }).click();
    await page.getByRole("button", { name: "Reisealbum öffnen", exact: true }).click();
    await page.getByText("5 Stopps · 25 Fotos", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Fotobuchbild gestalten" }).click();
    await album.getByLabel("Titel", { exact: true }).fill("Wiener Spaziergang");
    await album.getByRole("button", { name: "Entwurf im Album speichern", exact: true }).click();
    await album.getByText("Entwurf im Album gespeichert.", { exact: true }).waitFor();
    await page.keyboard.press("Escape");
    await album.waitFor({ state: "hidden" });
    await page.getByRole("button", { name: "Fotobuchentwurf öffnen" }).click();
    assert.equal(
      await album.getByLabel("Titel", { exact: true }).inputValue(),
      "Wiener Spaziergang",
    );
    await album.getByLabel("Format", { exact: true }).selectOption("book-landscape");
    await album.getByLabel("Farbwelt", { exact: true }).selectOption("ink");
    await album.getByLabel("Layout", { exact: true }).selectOption("list");
    await album.getByText("Stopps beschriften", { exact: true }).click();
    const printStop = album.getByLabel("Stopp", { exact: true });
    await printStop.selectOption({ index: 1 });
    const movedId = await printStop.inputValue();
    await album.getByLabel("Eigener Ortsname").fill("Unser Wiener Kaffeehaus");
    await album.getByLabel("Breitengrad").fill("48,21");
    await album.getByLabel("Längengrad").fill("16,37");
    await album.getByRole("button", { name: "Position übernehmen" }).click();
    await printStop.selectOption({ index: 2 });
    const hiddenId = await printStop.inputValue();
    await album.getByRole("checkbox", { name: "Stopp im Fotobuch ausblenden" }).check();
    await album.getByText("4 von 4 Stopps im Kartenausschnitt", { exact: true }).waitFor();
    await preview.waitFor();
    const printSvg = await preview.evaluate((image) =>
      fetch(image.src).then((response) => response.text()),
    );
    assert.match(printSvg, /Unser Wiener Kaffeehaus/);
    assert.equal(
      (printSvg.match(/data-album-connection=/g) ?? []).length,
      2,
      "The print view should omit both incident lines without bridging the hidden stop",
    );
    let detailAvailability = "offline";
    let firstDetailUrl;
    await page.route("**/api/map/detail-tiles/street/**", (route) => {
      const url = route.request().url();
      if (detailAvailability === "partial") firstDetailUrl ??= url;
      return detailAvailability === "ready" ||
        (detailAvailability === "partial" && url === firstDetailUrl)
        ? route.fulfill({
            contentType: "application/vnd.mapbox-vector-tile",
            body: streetTileFixture(),
          })
        : route.fulfill({ status: 503 });
    });
    await album.getByText("Darstellung", { exact: true }).click();
    const printDetails = album.getByRole("checkbox", { name: "Straßen und Gebäude einbetten" });
    assert.equal(await printDetails.isChecked(), false);
    await printDetails.check();
    const retryDetails = album.getByRole("button", { name: "Online-Kartendetails erneut laden" });
    await retryDetails.waitFor();
    detailAvailability = "partial";
    await retryDetails.click();
    await album.locator('[data-print-online-detail="partial"][aria-busy="false"] img').waitFor();
    await album
      .getByText("Einige Online-Kartendetails fehlen. Lücken zeigt die Offline-Karte.", {
        exact: false,
      })
      .waitFor();
    detailAvailability = "ready";
    await retryDetails.click();
    const onlineArtwork = album.locator(
      '[data-print-online-detail="ready"][aria-busy="false"] img',
    );
    await onlineArtwork.waitFor();
    const onlineSvg = await onlineArtwork.evaluate((image) =>
      fetch(image.src).then((response) => response.text()),
    );
    assert.match(onlineSvg, /data-album-online-detail/);
    assert.match(onlineSvg, /openstreetmap.org\/copyright/);
    assert.match(onlineSvg, /OpenMapTiles/);
    await screenshot(page, "fotobuch-reisekarte-korrigiert");
    const printed = page.waitForEvent("download");
    await album.getByRole("button", { name: "PNG speichern", exact: true }).click();
    const printPng = fs.readFileSync(await (await printed).path());
    assert.deepEqual([printPng.readUInt32BE(16), printPng.readUInt32BE(20)], [3307, 2480]);
    assert.equal(printPng.readUInt32BE(printPng.indexOf(Buffer.from("pHYs")) + 4), 11811);
    await printDetails.uncheck();
    const printStyle = album.getByLabel("Kartenstil", { exact: true });
    const satelliteDetails = album.getByRole("checkbox", {
      name: "Hochauflösende Satellitendetails einbetten",
    });
    const satelliteImage = Buffer.from(
      await page.evaluate(() => {
        const tile = document.createElement("canvas");
        tile.width = tile.height = 1024;
        const paint = tile.getContext("2d");
        paint.fillStyle = "#778d70";
        paint.fillRect(0, 0, tile.width, tile.height);
        return tile.toDataURL("image/png").split(",")[1];
      }),
      "base64",
    );
    let satelliteRequests = 0;
    let satelliteAvailable = false;
    await page.route("**/api/map/detail-tiles/satellite/**", (route) => {
      satelliteRequests++;
      const request = new URL(route.request().url());
      assert.deepEqual([...request.searchParams], [["pixels", "1024"]]);
      return satelliteAvailable
        ? route.fulfill({ contentType: "image/png", body: satelliteImage })
        : route.fulfill({ status: 503 });
    });
    await printStyle.selectOption("satellite");
    assert.equal(await satelliteDetails.isChecked(), false);
    await album
      .getByText("Die Offline-Satellitenübersicht wirkt bei dieser Vergrößerung weich.", {
        exact: false,
      })
      .waitFor();
    assert.equal(satelliteRequests, 0);
    await satelliteDetails.check();
    const retrySatellite = album.getByRole("button", { name: "Satellitendetails erneut laden" });
    await retrySatellite.waitFor();
    satelliteAvailable = true;
    await retrySatellite.click();
    const satellitePreview = album.locator(
      '[data-print-online-satellite="ready"][aria-busy="false"] img',
    );
    await satellitePreview.waitFor();
    const satelliteSvg = await satellitePreview.evaluate((image) =>
      fetch(image.src).then((response) => response.text()),
    );
    assert.match(satelliteSvg, /data-album-online-satellite="true"/);
    assert.match(satelliteSvg, /data:image\/png;base64,/);
    assert.match(satelliteSvg, /Copernicus-Sentinel-Daten 2016\/2017/);
    assert.match(satelliteSvg, /creativecommons.org\/licenses\/by\/4.0/);
    assert.doesNotMatch(satelliteSvg, /\/api\/map\/detail-tiles\/satellite/);
    const satelliteDownload = page.waitForEvent("download");
    await album.getByRole("button", { name: "PNG speichern", exact: true }).click();
    const satellitePng = fs.readFileSync(await (await satelliteDownload).path());
    assert.deepEqual([satellitePng.readUInt32BE(16), satellitePng.readUInt32BE(20)], [3307, 2480]);
    assert.equal(satellitePng.readUInt32BE(satellitePng.indexOf(Buffer.from("pHYs")) + 4), 11811);
    await album.getByRole("button", { name: "Entwurf im Album speichern", exact: true }).click();
    await album.getByText("Entwurf im Album gespeichert.", { exact: true }).waitFor();
    await page.keyboard.press("Escape");
    await album.waitFor({ state: "hidden" });
    await page.getByText("5 Stopps · 25 Fotos", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Fotobuchentwurf öffnen" }).click();
    await album.getByText("Stopps beschriften", { exact: true }).click();
    await album.getByText("Darstellung", { exact: true }).click();
    assert.equal(await printDetails.isChecked(), false);
    assert.equal(await satelliteDetails.isChecked(), false);
    await printStop.selectOption(movedId);
    assert.equal(await album.getByLabel("Breitengrad").inputValue(), "48.21");
    assert.equal(
      await album.getByLabel("Eigener Ortsname").inputValue(),
      "Unser Wiener Kaffeehaus",
    );
    await printStop.selectOption(hiddenId);
    assert.equal(
      await album.getByRole("checkbox", { name: "Stopp im Fotobuch ausblenden" }).isChecked(),
      true,
    );
    console.log(
      "PASS dense journey fixture: sorting, year, inferred photo, transfers, photo album, corrected print route and PNG",
    );
  } finally {
    await page.close();
  }
}

async function backgroundActivitiesFlow(browser, errors) {
  const page = await newPage(browser, 1280, 800, errors);
  try {
    // The seeded library can still have pending reviews. Keep their real
    // library identity but isolate the single metadata task counted below.
    await page.route("**/api/person-suggestions/status", async (route) => {
      const { library_id, generation } = await (await route.fetch()).json();
      await route.fulfill({ json: { library_id, generation, state: "idle" } });
    });
    await page.route("**/api/assignment-review/activity", async (route) => {
      const { library_id } = await (await route.fetch()).json();
      await route.fulfill({ json: { library_id, phase: "idle", checked_faces: 0 } });
    });
    await page.addInitScript(() => {
      window.EventSource = class ActivityEvents extends EventTarget {
        constructor() {
          super();
          window.activityTestEvents = this;
        }
        close() {}
      };
    });
    await page.goto(`${webBase}/#/bilder`);
    const trigger = page.getByRole("button", { name: /^Aktivitäten/ });
    const popover = page.getByRole("region", { name: "Aktivitäten", exact: true });
    await trigger.hover();
    await trigger.focus();
    assert.equal(await trigger.getAttribute("aria-expanded"), "false");
    const publish = (status, processed, unavailable) =>
      page.evaluate(
        ({ status, processed, unavailable }) => {
          window.activityTestEvents.dispatchEvent(
            new MessageEvent("background-activities", {
              data: JSON.stringify({
                activities: [
                  {
                    id: "metadata-test",
                    kind: "photo-metadata",
                    status,
                    processed,
                    total: 10,
                    unavailable,
                    finished_at: status === "running" ? null : new Date().toISOString(),
                  },
                ],
              }),
            }),
          );
        },
        { status, processed, unavailable },
      );
    await publish("running", 3, 0);
    await page.getByRole("button", { name: "Aktivitäten (1 Aufgabe)", exact: true }).waitFor();
    assert.equal(await popover.count(), 0, "Background task opened the panel without a click");
    await trigger.press("Enter");
    const task = popover
      .locator("article")
      .filter({ hasText: "Fotostandorte und Aufnahmezeiten prüfen" });
    await task.getByText("3 von 10 Fotos geprüft", { exact: true }).waitFor();
    assert.equal(await task.getByRole("progressbar").getAttribute("aria-valuenow"), "30");
    assert.equal(await task.getByRole("button").count(), 0);
    await publish("completed", 10, 2);
    await task
      .getByText("10 geprüfte Fotos · 2 Dateien nicht erreichbar", { exact: true })
      .waitFor();
    await task.getByRole("button", { name: /aus der Historie löschen/ }).focus();
    await page.keyboard.press("Escape");
    assert.equal(await trigger.getAttribute("aria-expanded"), "false");
    assert.ok(await trigger.evaluate((item) => item === document.activeElement));
    console.log(
      "PASS background activities: quiet trigger, accessible progress, completion and focus return",
    );
  } finally {
    await page.close();
  }
}

async function freshInstallFlow(browser, errors) {
  const page = await newPage(browser, 320, 680, errors);
  try {
    await page.route("**/api/changelog/current", (route) =>
      route.fulfill({
        json: { seen: false, fresh_install: true, versions: [{ version: "0.17.1", sections: [] }] },
      }),
    );
    await page.route("**/api/changelog/current/acknowledge", (route) =>
      route.fulfill({ json: { seen: true } }),
    );
    const acknowledgement = page.waitForResponse(
      (response) => response.url().endsWith("/api/changelog/current/acknowledge") && response.ok(),
    );
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("heading", { name: "Bilder", exact: true }).waitFor();
    await acknowledgement;
    await page.waitForFunction(
      () => !document.querySelector('[aria-labelledby="whats-new-title"]'),
    );
    assert.equal(await page.getByRole("dialog", { name: /Neu in Face Manager/ }).count(), 0);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
    await page.unroute("**/api/changelog/current");
    await page.route("**/api/changelog/current", (route) =>
      route.fulfill({
        json: {
          seen: false,
          fresh_install: false,
          versions: [
            {
              version: "0.17.1",
              date: null,
              sections: [{ title: "Verbessert", items: ["Fotos einfacher finden."] }],
            },
          ],
        },
      }),
    );
    await page.unroute("**/api/changelog/current/acknowledge");
    let acknowledgementAttempts = 0;
    await page.route("**/api/changelog/current/acknowledge", (route) => {
      acknowledgementAttempts += 1;
      if (acknowledgementAttempts === 1)
        return route.fulfill({
          status: 503,
          headers: { "Retry-After": "2" },
          json: {
            detail: "Die Bibliothek speichert gerade andere Änderungen. Versuche es gleich erneut.",
          },
        });
      return route.fulfill({ json: { seen: true } });
    });
    await page.reload();
    const news = page.getByRole("button", { name: "Was ist neu?" });
    await news.waitFor();
    assert.equal(await page.getByRole("dialog", { name: /Neu in Face Manager/ }).count(), 0);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
    await news.click();
    const release = page.getByRole("dialog", { name: /Neu in Face Manager/ });
    await release.waitFor();
    await release.getByRole("button", { name: "Gesamtes Änderungsprotokoll anzeigen" }).click();
    const changelog = page.getByRole("dialog", { name: "Änderungsprotokoll" });
    await changelog.waitFor();
    await page.keyboard.press("Escape");
    await changelog.waitFor({ state: "hidden" });
    await page.locator("#app-workspace:focus").waitFor();
    const notice = page.getByRole("complementary", { name: "Neue Version" });
    await notice
      .getByRole("alert")
      .getByText("Die Bibliothek speichert gerade andere Änderungen. Versuche es gleich erneut.")
      .waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
    await notice.getByRole("button", { name: "Erneut versuchen", exact: true }).click();
    await news.waitFor({ state: "hidden" });
    assert.equal(acknowledgementAttempts, 2);
    const activity = page.getByRole("button", { name: /^Aktivitäten(?: \(\d+ Aufgaben?\))?$/ });
    await activity.click();
    await page.getByRole("button", { name: /^Hardwarestatus:/ }).click();
    const hardware = page.getByRole("region", { name: "Hardwarestatus" });
    await hardware.waitFor();
    await page.keyboard.press("Escape");
    await hardware.waitFor({ state: "hidden" });
    assert.equal(await activity.getAttribute("aria-expanded"), "true");
    await page.keyboard.press("Escape");
    assert.equal(await activity.getAttribute("aria-expanded"), "false");
    console.log(
      "PASS startup at 320px: non-blocking release notes, activity diagnostics and nested Escape",
    );
  } finally {
    await page.close();
  }
}

async function suggestionRefreshFlow(browser, errors) {
  const page = await newPage(browser, 520, 740, errors);
  const proposals = Array.from({ length: 15 }, (_, index) => ({
    cluster_id: index + 1,
    person_id: index + 1,
    person_name: `Person ${index + 1}`,
    confidence: 0.95,
    support_count: 1,
    face_count: 1,
    recommended: true,
    proposal_token: `proposal-${index + 1}`,
    face_ids: [601],
    preview_face_ids: [601],
    reference_face_ids: [],
  }));
  let pending = false;
  const accepted = new Set();
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({
        headers: {
          "X-Person-Suggestions-Pending": pending ? "1" : "0",
          "X-Assignment-Library-Id": "fixture",
        },
        json: pending ? [] : proposals.filter((item) => !accepted.has(item.cluster_id)),
      }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/601\/crop\?/, (route) =>
      route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>',
      }),
    );
    await page.route("**/api/person-suggestions/accept", (route) => {
      accepted.add(route.request().postDataJSON().assignments[0].cluster_id);
      pending = true;
      return route.fulfill({ json: { accepted_count: 1 } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen`);
    const counter = page.getByRole("button", { name: /^Vorschläge / }).locator("b");
    const row = page.getByRole("button", { name: "Vorschlag für Person 14 prüfen", exact: true });
    const survivor = page.getByRole("button", {
      name: "Vorschlag für Person 15 prüfen",
      exact: true,
    });
    const detail = page.getByRole("region", { name: "Gruppe prüfen" });
    const action = detail.getByRole("button", { name: /Gesicht(?:er)? zuordnen$/ });
    const scroller = page.locator('[data-workspace-page="review"] .page-content');
    await row.scrollIntoViewIfNeeded();
    const startingScroll = await scroller.evaluate((element) => element.scrollTop);
    assert.ok(startingScroll > 100);
    await row.click();
    await action.and(detail.locator("button:enabled")).waitFor();
    const pendingResponse = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/person-suggestions" &&
        response.headers()["x-person-suggestions-pending"] === "1",
    );
    await action.click();
    await (await pendingResponse).finished();
    await page
      .getByText("Vorschläge werden aktualisiert. Vorhandene Vorschläge kannst du weiter prüfen.", {
        exact: true,
      })
      .waitFor();
    await survivor.waitFor();
    assert.equal(await counter.textContent(), "14");
    assert.equal(await page.getByRole("heading", { name: "Keine Vorschläge offen" }).count(), 0);
    await page.waitForFunction(
      () => document.querySelector('[data-workspace-page="review"] .page-content').scrollTop > 100,
    );
    await survivor.click();
    await action.and(detail.locator("button:enabled")).waitFor();
    await action.click();
    await survivor.waitFor({ state: "hidden" });
    assert.deepEqual([...accepted], [14, 15]);

    pending = false;
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    assert.equal(await counter.textContent(), "13");
    assert.equal(await row.count(), 0);
    await page.waitForFunction(
      () => document.querySelector('[data-workspace-page="review"] .page-content').scrollTop > 100,
    );
    console.log(
      "PASS suggestion refresh: completed card removed, pending list retained, count and scroll stable",
    );
  } finally {
    await page.close();
  }
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  const errors = [];
  try {
    const flows =
      process.env.UI_SMOKE_JOURNEY_ONLY === "1"
        ? {
            denseJourneyReview,
            backgroundActivitiesFlow,
            helpTourJourney: (browser, errors) =>
              helpTourFlow.journeyFlow(browser, errors, newPage, webBase),
          }
        : {
            ...(process.env.UI_SMOKE_FAMILY === "1"
              ? {
                  familyVisits: (browser, errors) =>
                    require("./family-visits-flow.cjs")(
                      browser,
                      errors,
                      newPage,
                      webBase,
                      screenshot,
                    ),
                }
              : {}),
            galleryFaceActions,
            galleryHint: (browser, errors) =>
              require("./face-correction-flow.cjs").galleryHint(
                browser,
                errors,
                newPage,
                webBase,
                apiBase,
              ),
            workspaceNavigation: (browser, errors) =>
              workspaceNavigationFlow(browser, errors, newPage, webBase, true),
            durablePreferencesFlow,
            mapWithoutStorageFlow,
            onlineMapDetailsFlow,
            previewFlow,
            photoSearch: (browser, errors) => photoSearchFlow(browser, errors, newPage, webBase),
            savedFilters: (browser, errors) => savedFiltersFlow(browser, errors, newPage, webBase),
            favorites: (browser, errors) => favoritesFlow(browser, errors, newPage, webBase),
            visualSearch: (browser, errors) => visualSearchFlow(browser, errors, newPage, webBase),
            semanticSearch: (browser, errors) =>
              semanticSearchFlow(browser, errors, newPage, webBase),
            modelSetup: (browser, errors) => modelSetupFlow(browser, errors, newPage, webBase),
            firstAssignmentFlow,
            collectSourcesFlow,
            collectSingleSourceFlow,
            returningPhotoSourceFlow,
            activityNotice: (browser, errors) =>
              activityNoticeFlow(browser, errors, newPage, webBase),
            localRecoveryFlow,
            mapFlow,
            mapSelectionAndJourneyFlow,
            archiveAssignment: (browser, errors) =>
              archiveAssignmentFlow(browser, errors, newPage, webBase),
            compactReview: (browser, errors) =>
              compactReviewFlow(browser, errors, newPage, webBase),
            pagedLibraryFacesFlow,
            windowedGallery: (browser, errors) =>
              windowedGalleryFlow(browser, errors, newPage, webBase),
            motionGallery: (browser, errors) =>
              motionGalleryFlow(browser, errors, newPage, webBase),
            liveWorkflowFlow,
            personDirectory: (browser, errors) =>
              personDirectoryFlow(browser, errors, newPage, webBase),
            personProfileReview: (browser, errors) =>
              personProfileReviewFlow(browser, errors, newPage, webBase),
            personNames: (browser, errors) => personNamesFlow(browser, errors, newPage, webBase),
            assignmentReview: (browser, errors) =>
              assignmentReviewFlow(browser, errors, newPage, webBase, screenshot),
            clusterSafety: (browser, errors) =>
              clusterSafetyFlow(browser, errors, newPage, webBase),
            existingFlow,
            settingsFlow,
            settingsOrder: (browser, errors) =>
              settingsOrderFlow(browser, errors, newPage, webBase),
            appearanceSettings: (browser, errors) =>
              appearanceSettingsFlow(browser, errors, newPage, webBase),
            ubuntuStatus: (browser, errors) => ubuntuStatusFlow(browser, errors, newPage, webBase),
            settingsRestore: (browser, errors) =>
              settingsRestoreFlow(browser, errors, newPage, webBase),
            previewCacheSettingsFlow,
            responsiveFlow,
            reviewInboxFlow,
            personSuggestionBatch: (browser, errors) =>
              personSuggestionBatchFlow(browser, errors, newPage, webBase),
            personBatchReview: (browser, errors) =>
              personBatchReviewFlow(browser, errors, newPage, webBase),
            reviewPersonSearch: (browser, errors) =>
              reviewPersonSearchFlow(browser, errors, newPage, webBase),
            suggestionRefreshFlow,
            albumLibrary: (browser, errors) => albumLibraryFlow(browser, errors, newPage, webBase),
            importReview: (browser, errors) => importReviewFlow(browser, errors, newPage, webBase),
            faceOriginalAssignment: (browser, errors) =>
              require("./face-original-assignment-flow.cjs")(
                browser,
                errors,
                newPage,
                webBase,
                screenshot,
              ),
            importSources: (browser, errors) =>
              importSourcesFlow(browser, errors, newPage, webBase),
            helpTour: (browser, errors) => helpTourFlow(browser, errors, newPage, webBase),
            mapFacelift: (browser, errors) =>
              mapFaceliftFlow(browser, errors, newPage, webBase, apiBase, screenshot),
            faceliftWorkspaces: (browser, errors) =>
              faceliftWorkspacesFlow(browser, errors, newPage, webBase),
            freshInstallFlow,
            manualFace: (browser, errors) =>
              manualFaceFlow(browser, errors, newPage, webBase, apiBase, screenshot),
            faceCorrection: (browser, errors) =>
              require("./face-correction-flow.cjs")(browser, errors, newPage, webBase, apiBase),
          };
    // UI_SMOKE_ONLY=responsiveFlow,reviewInboxFlow limits a run to some flows while developing.
    const only = (process.env.UI_SMOKE_ONLY || "").split(",").filter(Boolean);
    for (const [name, flow] of Object.entries(flows)) {
      if (only.length && !only.includes(name)) continue;
      console.log(`START browser smoke: ${name}`);
      await flow(browser, errors);
    }
    assert.deepEqual(errors, [], `Browser page or console errors: ${errors.join("; ")}`);
    console.log("PASS browser smoke: no uncaught page errors or unexpected console messages");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
