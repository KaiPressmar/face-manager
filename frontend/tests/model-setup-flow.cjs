const assert = require("node:assert/strict");

module.exports = async function modelSetupFlow(browser, errors, newPage, webBase) {
  await upgradeSetup(browser, errors, newPage, webBase);
  const page = await newPage(browser, 390, 844, errors, { freshModelSetup: true });
  const actions = [];
  let faceInstalled = false;
  let visualInstalled = false;
  let semanticInstalled = false;
  let faceOperation;
  let visualOperation;
  let finishFace, finishVisual;
  const faceTransfer = new Promise((resolve) => {
    finishFace = resolve;
  });
  const visualTransfer = new Promise((resolve) => {
    finishVisual = resolve;
  });
  const receipt = (operation) => ({
    id: operation.id,
    request_id: operation.request_id,
    method: operation.method,
    state: "completed",
    finished_at: new Date().toISOString(),
  });
  const semanticStatus = () => ({
    enabled: false,
    paused: false,
    indexed: 0,
    total: 0,
    unavailable: 0,
    limit: 50000,
    state: "disabled",
    model_installed: semanticInstalled,
    model_health: semanticInstalled ? "ready" : "missing",
    model_bytes: 377366538,
    model_download_url: "https://example.invalid/siglip.zip",
    encoder_version: "fixture",
  });
  try {
    // Simulate a lost POST response without emitting an unrelated browser console failure.
    await page.addInitScript(() => {
      const fetch = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const response = await fetch(input, init);
        if (typeof input === "string" && input.endsWith("/api/setup/face-model/import")) {
          throw new TypeError("Fixture: lost import response");
        }
        return response;
      };
    });
    await page.route("**/api/updates/check?**", (route) =>
      route.fulfill({ json: { update_available: false } }),
    );
    await page.route("**/api/images?**", (route) =>
      route.fulfill({
        json: { items: [], total: 0, offset: 0, limit: 40, has_more: false, available_persons: [] },
      }),
    );
    await page.route("**/api/setup/face-model", (route) =>
      route.fulfill({ json: { installed: faceInstalled, operation: faceOperation } }),
    );
    await page.route("**/api/setup/face-model/import", async (route) => {
      const request = route.request();
      assert.equal(request.method(), "POST");
      assert.equal(request.headers()["x-face-model-authorized"], "true");
      assert.equal(request.headers()["content-type"], "application/zip");
      const requestId = request.headers()["x-model-setup-request-id"];
      assert.match(requestId, /^[0-9a-f]{32}$/);
      actions.push("face");
      faceOperation = {
        id: "face-fixture",
        request_id: requestId,
        state: "running",
        method: "file",
        phase: "uploading",
        received_bytes: 4000,
        total_bytes: 8000,
      };
      await faceTransfer;
      return route.fulfill({ json: { installed: true } });
    });
    await page.route("**/api/setup/visual-model", (route) =>
      route.fulfill({ json: { installed: visualInstalled, operation: visualOperation } }),
    );
    await page.route("**/api/setup/visual-model/download", async (route) => {
      assert.equal(route.request().headers()["x-model-setup"], "1");
      actions.push("visual");
      visualOperation = {
        id: "visual-fixture",
        state: "running",
        method: "download",
        phase: "downloading",
        received_bytes: 2_000_000,
        total_bytes: 8_000_000,
      };
      await visualTransfer;
      visualInstalled = true;
      visualOperation = receipt(visualOperation);
      return route.fulfill({ json: { installed: true } });
    });
    await page.route("**/api/semantic-search/status", (route) =>
      route.fulfill({ json: semanticStatus() }),
    );
    await page.route("**/api/semantic-search/model/download", (route) => {
      assert.equal(route.request().method(), "POST");
      actions.push("semantic");
      semanticInstalled = true;
      return route.fulfill({ json: semanticStatus() });
    });

    await page.goto(`${webBase}/#/bilder`);
    const dialog = page.getByRole("dialog", { name: "Modelle einrichten", exact: true });
    await dialog.waitFor();
    assert.deepEqual(actions, [], "Merely opening the setup must not download or import a model.");
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
    await dialog.getByText("Suchmodelle einzeln einrichten").click();
    assert.equal(await dialog.getByRole("region").count(), 3);
    await dialog.getByRole("button", { name: "Modell für ähnliche Fotos herunterladen" }).click();
    const visual = dialog.getByRole("region", { name: "Ähnliche Fotos", exact: true });
    const visualProgress = visual.getByRole("progressbar", { name: "Modellübertragung" });
    await visualProgress.waitFor();
    assert.equal(await visualProgress.getAttribute("value"), "25");
    visualOperation = {
      ...visualOperation,
      phase: "verifying",
      received_bytes: null,
      total_bytes: null,
    };
    await visual.getByText("Modellpaket wird geprüft …", { exact: true }).waitFor();
    assert.equal(await visualProgress.count(), 0, "Verification is not a measured transfer");
    finishVisual();
    await visual.getByText("Modell installiert.", { exact: true }).waitFor();
    await dialog
      .getByRole("button", { name: "Modell herunterladen und installieren", exact: true })
      .click();
    await dialog
      .getByRole("region", { name: "Fotos nach Inhalt suchen" })
      .getByRole("button", { name: "Inhaltssuche aktivieren" })
      .waitFor();
    assert.deepEqual(actions, ["visual", "semantic"]);
    const saved = page.waitForResponse(
      (response) =>
        response.url().endsWith("/api/ui-preferences") &&
        response.request().method() === "PATCH" &&
        response.ok(),
    );
    await dialog.getByRole("button", { name: "Später einrichten" }).click();
    await dialog.waitFor({ state: "hidden" });
    await saved;

    await page.reload();
    await page.getByRole("heading", { name: "Deine Fotos an einem Ort" }).waitFor();
    assert.equal(await dialog.count(), 0, "Explicit dismissal must persist across reloads.");
    await page.goto(`${webBase}/#/einstellungen/modelle`);
    const face = page.getByRole("region", { name: "Gesichtserkennung", exact: true });
    await face.waitFor();
    await face.getByLabel("Gesichtsmodell (ZIP)").waitFor({ state: "attached" });
    // Settings is already observing an idle model when a second client starts work.
    faceOperation = { id: "external-face", state: "running", method: "file", phase: "verifying" };
    await page.getByRole("button", { name: /^Aktivitäten(?:$| \()/ }).click();
    const panel = page.getByRole("region", { name: "Aktivitäten", exact: true });
    const external = panel.locator('[data-activity-task="model-package:external-face"]');
    await external.getByText("Modellpaket wird geprüft …", { exact: true }).waitFor();
    faceOperation = {
      ...receipt(faceOperation),
      state: "failed",
      error: "Vorherige Einrichtung abgebrochen.",
    };
    await external.getByText("Nicht abgeschlossen", { exact: true }).waitFor();
    await panel.getByRole("button", { name: "Aktivitäten schließen" }).click();

    const upload = face.getByRole("button", { name: "Gesichtsmodell importieren" });
    await face.getByLabel("Gesichtsmodell (ZIP)").setInputFiles({
      name: "fixture.zip",
      mimeType: "application/zip",
      buffer: Buffer.from("mock archive"),
    });
    assert.equal(await upload.isDisabled(), true, "An archive alone does not authorize an import.");
    await face
      .getByRole("checkbox", { name: "Ich bin zur vorgesehenen Nutzung berechtigt." })
      .check();
    await upload.click();
    await face.getByRole("progressbar", { name: "Modellübertragung" }).waitFor();
    await face.getByRole("button", { name: "In Aktivitäten ansehen", exact: true }).click();
    const activity = panel.locator('[data-activity-task="model-package:face-fixture"]');
    await activity.and(page.locator(":focus")).waitFor();
    assert.equal(await activity.getByRole("progressbar").getAttribute("aria-valuenow"), "50");
    assert.equal(
      await activity.getByRole("link", { name: "Modelleinstellungen öffnen" }).getAttribute("href"),
      "#/einstellungen/modelle",
    );
    faceOperation = {
      ...faceOperation,
      phase: "installing",
      received_bytes: null,
      total_bytes: null,
    };
    await activity.getByText("Modell wird installiert …", { exact: true }).waitFor();
    assert.equal(await activity.getByRole("progressbar").count(), 0);
    finishFace();
    const warning = face.getByText("Die Verbindung wurde unterbrochen.", { exact: false });
    await warning.waitFor();
    const confirmed = receipt(faceOperation);
    faceInstalled = true;
    faceOperation = { ...confirmed, id: "other-receipt", request_id: "0".repeat(32) };
    const otherReceipt = panel.locator('[data-activity-task="model-package:other-receipt"]');
    await otherReceipt.getByText("Installiert", { exact: true }).waitFor();
    assert.equal(
      await warning.isVisible(),
      true,
      "An unrelated successful receipt must not hide a transfer warning.",
    );
    faceOperation = confirmed;
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await warning.waitFor({ state: "hidden" });
    await face.getByText("Modell installiert.", { exact: true }).waitFor();
    await activity.getByText("Installiert", { exact: true }).waitFor();
    await face.getByText("Berechtigtes ZIP-Paket importieren", { exact: true }).waitFor();
    assert.deepEqual(actions, ["visual", "semantic", "face"]);
    console.log(
      "PASS model setup: explicit downloads, skip persists and authorized ZIP import remains in settings",
    );
  } finally {
    finishFace();
    finishVisual();
    await page.close();
  }
};

// An existing collection with the previous prompt dismissed still gets one invitation.
async function upgradeSetup(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1440, 900, errors);
  const preferences = { model_setup_v1_dismissed: true };
  const enabled = new Set();
  const downloads = [];
  let finish;
  const transfer = new Promise((resolve) => {
    finish = resolve;
  });
  try {
    await page.route("**/api/ui-preferences", (route) => {
      if (route.request().method() === "PATCH")
        Object.assign(preferences, route.request().postDataJSON().values);
      return route.fulfill({ json: preferences });
    });
    await page.route("**/api/setup/face-model", (route) =>
      route.fulfill({ json: { installed: true } }),
    );
    await page.route("**/api/setup/visual-model", (route) =>
      route.fulfill({ json: { installed: downloads.includes("visual") } }),
    );
    for (const kind of ["visual", "semantic"]) {
      const status = () => ({
        enabled: enabled.has(kind),
        paused: false,
        indexed: 0,
        total: 85,
        unavailable: 0,
        limit: 50000,
        state: enabled.has(kind) ? "pending" : "disabled",
        model_installed: downloads.includes(kind),
        model_health: downloads.includes(kind) ? "ready" : "missing",
        model_bytes: 377366538,
        encoder_version: "fixture",
      });
      await page.route(`**/api/${kind}-search/status`, (route) => {
        if (route.request().method() === "PATCH") {
          assert.deepEqual(route.request().postDataJSON(), { enabled: true });
          enabled.add(kind);
        }
        return route.fulfill({ json: status() });
      });
      await page.route(
        kind === "visual"
          ? "**/api/setup/visual-model/download"
          : "**/api/semantic-search/model/download",
        async (route) => {
          downloads.push(kind);
          await transfer;
          return route.fulfill({ json: kind === "visual" ? { installed: true } : status() });
        },
      );
    }
    await page.goto(`${webBase}/#/bilder`);
    const dialog = page.getByRole("dialog", { name: "Modelle einrichten" });
    await dialog.getByRole("button", { name: "Suchmodelle laden und aktivieren" }).click();
    await dialog.getByRole("button", { name: "Im Hintergrund fortfahren" }).click();
    await dialog.waitFor({ state: "hidden" });
    finish();
    await page.goto(`${webBase}/#/einstellungen/modelle`);
    await page.getByText("Beide Suchen sind aktiviert").waitFor();
    assert.deepEqual(downloads.sort(), ["semantic", "visual"]);
    assert.equal(enabled.size, 2);
    assert.equal(preferences.model_setup_v2_dismissed, true);
  } finally {
    finish();
    await page.close();
  }
}
