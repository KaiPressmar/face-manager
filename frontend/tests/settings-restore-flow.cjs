const assert = require("node:assert/strict");

module.exports = async function settingsRestoreFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  let releaseThemeWrite;
  let releaseExternalRead;
  let releaseBackup;
  try {
    const response = await page.request.get(`${webBase}/api/settings`);
    assert.ok(response.ok());
    const settings = await response.json();
    const previous = {
      ...settings,
      library_id: "previous-library",
      ui_theme: "system",
      ui_accent_color: "#356bd5",
      preview_cache_limit_mib: 768,
      preview_cache_limit_error: false,
    };
    const restored = {
      ...previous,
      library_id: "restored-library",
      ui_theme: "dark",
      ui_accent_color: "#c79824",
      preview_cache_limit_mib: 2048,
    };
    const externalRestore = { ...restored, library_id: "restored-in-another-tab" };
    const retryRestore = { ...restored, library_id: "restored-after-transient-error" };
    let snapshot = previous;
    let verifiedLibraryId = previous.library_id;
    let restoredReads = 0;
    let retryReads = 0;
    let confirmedChecksum;
    const themeWrites = [];
    let noteThemeWrite;
    const themeWriteStarted = new Promise((resolve) => {
      noteThemeWrite = resolve;
    });
    const pendingWrite = new Promise((resolve) => {
      releaseThemeWrite = resolve;
    });
    const pendingExternalRead = new Promise((resolve) => {
      releaseExternalRead = resolve;
    });
    await page.addInitScript(() => {
      window.EventSource = class TestEventSource extends EventTarget {
        constructor() {
          super();
          window.settingsRestoreEvents = this;
          queueMicrotask(() => this.onopen?.(new Event("open")));
        }
        close() {}
      };
    });
    const recoveryError = {
      detail: "Die Bibliothek muss repariert werden.",
      code: "library_recovery_required",
    };
    await page.route("**/api/library-identity", (route) =>
      snapshot === null
        ? route.fulfill({ status: 503, json: recoveryError })
        : route.fulfill({ json: { library_id: verifiedLibraryId } }),
    );
    await page.route("**/api/ui-preferences", (route) =>
      snapshot === null ? route.fulfill({ status: 503, json: recoveryError }) : route.continue(),
    );
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "GET") {
        if (snapshot === null) return route.fulfill({ status: 503, json: recoveryError });
        if (snapshot === restored) restoredReads++;
        if (snapshot === retryRestore && retryReads++ === 0) {
          return route.fulfill({
            status: 503,
            json: { detail: "Einstellungen kurz nicht verfügbar" },
          });
        }
        if (snapshot === externalRestore) {
          await pendingExternalRead;
          return route.fulfill({ json: externalRestore });
        }
        return route.fulfill({ json: snapshot });
      }
      const libraryId = route.request().headers()["x-library-id"];
      const { ui_theme: mode, ui_accent_color: accent } = route.request().postDataJSON();
      themeWrites.push([libraryId, mode, accent]);
      if (snapshot === externalRestore) {
        if (libraryId !== externalRestore.library_id)
          return route.fulfill({ status: 409, json: { detail: "Bibliothek gewechselt" } });
        return route.fulfill({
          json: { ...externalRestore, ui_theme: mode, ui_accent_color: accent },
        });
      }
      noteThemeWrite();
      await pendingWrite;
      return route.fulfill({ json: { ...previous, ui_theme: "light" } });
    });

    await page.route("**/api/database/restore-preview", (route) => {
      if (!route.request().postDataBuffer()?.length) return route.continue();
      return route.fulfill({ json: { photos: 1, people: 0, albums: 0, checksum: "a".repeat(64) } });
    });
    await page.route("**/api/database/import", (route) => {
      confirmedChecksum = route.request().headers()["x-restore-sha256"];
      if (snapshot === null) verifiedLibraryId = restored.library_id;
      snapshot = restored;
      return route.fulfill({ json: { status: "imported" } });
    });

    await page.goto(`${webBase}/#/einstellungen/daten`);
    const cache = page.getByRole("combobox", { name: "Cache-Größe", exact: true });
    const theme = page.getByRole("button", { name: /^Farbschema der Anwendung/ });
    const selectTheme = async (label) => {
      await theme.click();
      await page.getByRole("menuitemradio", { name: label, exact: true }).click();
    };
    await cache.waitFor();
    assert.equal(await cache.inputValue(), "768");
    const backupResponse = new Promise((resolve) => {
      releaseBackup = resolve;
    });
    await page.route("**/api/database/export", async (route) => {
      await backupResponse;
      await route.fulfill({
        contentType: "application/octet-stream",
        body: Buffer.from("backup fixture"),
      });
    });
    await page.getByRole("button", { name: "Sicherung erstellen", exact: true }).click();
    await page.getByRole("link", { name: "Bilder", exact: true }).click();
    await page.getByRole("heading", { name: "Bilder", exact: true }).waitFor();
    await page
      .getByRole("button", { name: /^Aktivitäten/ })
      .first()
      .press("Enter");
    const activityPanel = page.getByRole("region", { name: "Aktivitäten", exact: true });
    const backupTask = activityPanel
      .locator(".activity-task")
      .filter({ hasText: "Bibliothek sichern" });
    await backupTask
      .getByText("Eine Kopie der Bibliothek wird erstellt …", { exact: true })
      .waitFor();
    const download = page.waitForEvent("download");
    releaseBackup();
    assert.equal((await download).suggestedFilename(), "face-manager-database.sqlite");
    await backupTask
      .getByText("Der Download der Sicherung wurde gestartet.", { exact: true })
      .waitFor();
    assert.equal(await backupTask.getByText(/wurde gespeichert/).count(), 0);
    await backupTask.getByRole("link", { name: "Sicherung ansehen" }).click();
    await page.waitForURL("**/#/einstellungen/sicherung");
    await page
      .getByRole("heading", { name: "Daten sichern und wiederherstellen" })
      .and(page.locator(":focus"))
      .waitFor();
    const backupInput = page.locator('input[type=file][accept*=".sqlite"]').first();
    await backupInput.setInputFiles({
      name: "LeereSicherung.sqlite",
      mimeType: "application/octet-stream",
      buffer: Buffer.alloc(0),
    });
    await page.getByText("Die ausgewählte Sicherungsdatei ist leer.", { exact: true }).waitFor();
    assert.equal(
      await page
        .getByRole("dialog", { name: "Bibliothek aus Sicherung wiederherstellen?" })
        .count(),
      0,
    );

    await selectTheme("Hell");
    await themeWriteStarted;
    await selectTheme("System");

    await page
      .locator('input[type=file][accept*=".sqlite"]')
      .first()
      .setInputFiles({
        name: "Beispielsicherung.sqlite",
        mimeType: "application/octet-stream",
        buffer: Buffer.from("fixture"),
      });
    const confirmation = page.getByRole("dialog", {
      name: "Bibliothek aus Sicherung wiederherstellen?",
    });
    await confirmation
      .getByText("Du kannst ihn anschließend über „Vorherige Bibliothek“ speichern.", {
        exact: false,
      })
      .waitFor();
    assert.equal(
      await confirmation.getByText("in einem Wiederherstellungsordner", { exact: false }).count(),
      0,
    );
    await confirmation.getByRole("button", { name: "Bibliothek wiederherstellen" }).click();
    await page.getByText("Die Sicherung wurde wiederhergestellt.", { exact: true }).waitFor();
    assert.ok(restoredReads > 0);
    assert.equal(await cache.inputValue(), "2048");
    assert.equal(await theme.getAttribute("aria-label"), "Farbschema der Anwendung: Dunkel");

    const completedWrite = page.waitForResponse(
      (result) => result.request().method() === "PUT" && result.url().endsWith("/api/settings"),
    );
    releaseThemeWrite();
    await (await completedWrite).finished();
    await page.evaluate(
      () =>
        new Promise((resolve) => {
          requestAnimationFrame(() => requestAnimationFrame(resolve));
        }),
    );
    assert.deepEqual(themeWrites, [["previous-library", "light", "#356bd5"]]);
    assert.equal(await theme.getAttribute("aria-label"), "Farbschema der Anwendung: Dunkel");

    snapshot = externalRestore;
    verifiedLibraryId = externalRestore.library_id;
    const externalReadStarted = page.waitForRequest(
      (request) => request.method() === "GET" && request.url().endsWith("/api/settings"),
    );
    await page.evaluate((libraryId) => {
      window.settingsRestoreEvents.dispatchEvent(
        new MessageEvent("clusters", {
          data: JSON.stringify({ reason: "database_import", library_id: libraryId }),
        }),
      );
    }, verifiedLibraryId);
    await externalReadStarted;
    const externalWrite = page.waitForResponse(
      (result) => result.request().method() === "PUT" && result.url().endsWith("/api/settings"),
    );
    await selectTheme("Hell");
    const externalRead = page.waitForResponse(
      (result) => result.request().method() === "GET" && result.url().endsWith("/api/settings"),
    );
    releaseExternalRead();
    await (await externalRead).finished();
    const persisted = await externalWrite;
    assert.ok(persisted.ok(), "A post-restore theme change wrote against the previous library");
    assert.deepEqual(themeWrites[1], [verifiedLibraryId, "light", "#c79824"]);
    assert.equal(
      await theme.getAttribute("aria-label"),
      "Farbschema der Anwendung: Hell",
      "A later settings read replaced the newly selected theme",
    );

    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("heading", { name: "Bilder", exact: true }).waitFor();
    snapshot = retryRestore;
    verifiedLibraryId = retryRestore.library_id;
    await page.evaluate((libraryId) => {
      window.settingsRestoreEvents.dispatchEvent(
        new MessageEvent("clusters", {
          data: JSON.stringify({ reason: "database_import", library_id: libraryId }),
        }),
      );
    }, verifiedLibraryId);
    await page.waitForFunction(() => document.documentElement.dataset.theme === "dark");
    assert.equal(
      retryReads,
      2,
      "Theme should retry the transient failure without opening Settings",
    );
    assert.equal(await page.evaluate(() => localStorage.getItem("fm-accent-color")), "#c79824");

    snapshot = null;
    confirmedChecksum = undefined;
    await page.reload();
    await page.getByRole("button", { name: "Wiederherstellung öffnen" }).click();
    await page.getByText("Die Bibliothek muss repariert werden.", { exact: true }).waitFor();
    const chooserPromise = page.waitForEvent("filechooser");
    await page.getByRole("button", { name: "Sicherung wiederherstellen", exact: true }).click();
    await (
      await chooserPromise
    ).setFiles({
      name: "ExterneSicherung.sqlite",
      mimeType: "application/octet-stream",
      buffer: Buffer.from("fixture"),
    });
    await confirmation
      .getByText("in einem Wiederherstellungsordner zur späteren Prüfung", { exact: false })
      .waitFor();
    assert.equal(
      await confirmation
        .getByText("Du kannst ihn anschließend über „Vorherige Bibliothek“ speichern.", {
          exact: false,
        })
        .count(),
      0,
    );
    await confirmation
      .getByText("Offene Importe aus der Sicherung bleiben pausiert.", { exact: true })
      .waitFor();
    await confirmation.getByRole("button", { name: "Bibliothek wiederherstellen" }).click();
    await page.getByText("Die Sicherung wurde wiederhergestellt.", { exact: true }).waitFor();
    await cache.waitFor();
    assert.equal(confirmedChecksum, "a".repeat(64));
    console.log(
      "PASS restore settings: restored preferences, stale writes blocked, transient failure retried, and external rescue accessible",
    );
  } finally {
    releaseThemeWrite?.();
    releaseExternalRead?.();
    releaseBackup?.();
    await page.close();
  }
};
