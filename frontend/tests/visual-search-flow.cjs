const assert = require("node:assert/strict");

const exampleBytes = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0uUAAAAASUVORK5CYII=",
  "base64",
);

module.exports = async function visualSearchFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1240, 780, errors);
  const requests = [];
  let enabled = false;
  let modelInstalled = false;
  let paused = false;
  let prepare = false;
  let indexCleared = false;
  let failExample = true;
  let storageLimited = false;
  let priorityMode = false;
  let priorityRequests = 0;
  let response;
  const status = () => ({
    enabled,
    paused,
    state: !enabled ? "disabled" : paused ? "paused" : prepare ? "indexing" : "pending",
    indexed: prepare && !indexCleared && (!priorityMode || priorityRequests > 1) ? 12 : 0,
    total: 85,
    unavailable: 0,
    limit: 50000,
    encoder_version: "fixture",
    phase: priorityMode ? "indexing" : undefined,
    storage_limited: storageLimited,
  });
  const gallery = page.getByRole("dialog", { name: "Bildansicht", exact: true });
  const dialog = page.getByRole("dialog", { name: "Ähnliche Fotos suchen", exact: true });
  const openSimilarity = gallery.getByRole("button", { name: "Ähnliche Fotos", exact: true });
  const searchModes = page.getByRole("button", { name: "Sucharten", exact: true });
  const openExampleSearch = async () => {
    await searchModes.click();
    await page.getByRole("button", { name: "Mit Bild suchen", exact: true }).click();
  };
  const visualRoutes = "**/api/visual-search/**";
  let albumId;
  try {
    const sample = await page.request.get(`${webBase}/api/images?all_photos=true&limit=3`);
    const {
      items: [source, first, second],
    } = await sample.json();
    assert.ok(second, "Visual search needs at least three fixture photos");
    const items = [
      { id: first.id, filename: first.filename, score: 0.45, is_variant: true },
      { id: second.id, filename: second.filename, score: 0.85 },
    ];
    response = { items };
    // Long result lists use made-up IDs; their thumbnails reuse one real preview.
    const preview = await (
      await page.request.get(`${webBase}/api/images/${first.id}/thumbnail`)
    ).body();
    await page.route(/\/api\/images\/9\d{5}\/thumbnail/, (route) =>
      route.fulfill({ body: preview, contentType: "image/jpeg" }),
    );
    const generated = (count, base, label, score) =>
      Array.from({ length: count }, (_, index) => ({
        id: base + index,
        filename: `${label} ${String(index + 1).padStart(3, "0")}.jpg`,
        score: score(index),
      }));
    await page.addInitScript(() => {
      window.unrelatedVisualSearchNotices = 0;
      window.addEventListener("face-manager:operation-blocked", () => {
        window.unrelatedVisualSearchNotices += 1;
      });
    });
    await page.route(visualRoutes, async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const endpoint = url.pathname.split("/").at(-1);
      requests.push(`${request.method()} ${endpoint}`);
      if (endpoint === "status") {
        if (request.method() === "PATCH") {
          const change = request.postDataJSON();
          if ("enabled" in change) enabled = change.enabled;
          if ("paused" in change) paused = change.paused;
        }
        return route.fulfill({ json: status() });
      }
      if (endpoint === "index" && request.method() === "DELETE") {
        indexCleared = true;
        paused = true;
        return route.fulfill({ json: status() });
      }
      if (endpoint === "query" && priorityMode && ++priorityRequests === 1) {
        assert.equal(request.postDataJSON().image_id, source.id);
        return route.fulfill({
          status: 409,
          headers: { "X-Face-Manager-Reference-Pending": "1" },
          json: { detail: "Das Referenzfoto wird vorbereitet." },
        });
      }
      if (endpoint === "example") {
        assert.deepEqual(request.postDataBuffer(), exampleBytes);
        assert.equal(request.headers()["content-type"], "image/png");
        if (failExample) {
          failExample = false;
          return route.fulfill({ status: 409, json: { detail: "Eine Bildsuche läuft bereits." } });
        }
      }
      return route.fulfill({ json: { ...response, status: status() } });
    });
    await page.route("**/api/setup/visual-model", (route) =>
      route.fulfill({ json: { installed: modelInstalled } }),
    );
    await page.route("**/api/setup/visual-model/download", (route) => {
      assert.equal(route.request().method(), "POST");
      assert.equal(route.request().headers()["x-model-setup"], "1");
      modelInstalled = true;
      return route.fulfill({ json: { installed: true } });
    });

    await page.goto(`${webBase}/#/bilder`);
    await page
      .getByRole("button", { name: `${source.filename} in Galerie öffnen`, exact: true })
      .click();
    await gallery.waitFor();
    assert.deepEqual(requests, [], "Opening an ordinary photo started visual search");
    await openSimilarity.click();
    const enable = dialog.getByRole("button", { name: "Visuelle Suche aktivieren", exact: true });
    await enable.waitFor();
    assert.ok(
      requests.every((request) => request === "GET status"),
      "Reading the setup started model preparation",
    );
    assert.equal(await page.evaluate(() => window.faceManagerBack()), true);
    await dialog.waitFor({ state: "hidden" });
    await openSimilarity.and(page.locator(":focus")).waitFor();

    await openSimilarity.press("Enter");
    assert.equal(await enable.isDisabled(), true);
    await dialog
      .getByRole("button", { name: "Modell für ähnliche Fotos herunterladen", exact: true })
      .click();
    await enable.click();
    await dialog.getByText("Die Vorbereitung startet", { exact: false }).waitFor();
    prepare = true;
    await dialog.getByRole("heading", { name: "Bildvergleich" }).waitFor();
    await dialog
      .getByRole("button", { name: `${first.filename} Vergleichen`, exact: true })
      .waitFor();
    assert.ok(requests.includes("POST query"));
    await dialog.getByRole("button", { name: "Vorbereitung pausieren" }).click();
    await dialog.getByRole("button", { name: "Vorbereitung fortsetzen" }).waitFor();
    await dialog
      .getByText("Durchsucht wurden die bereits vorbereiteten Fotos.", { exact: false })
      .waitFor();
    const compareSecond = dialog.getByRole("button", {
      name: `${second.filename} Vergleichen`,
      exact: true,
    });
    await compareSecond.click();
    await dialog
      .getByRole("heading", { name: "Bildvergleich" })
      .and(page.locator(":focus"))
      .waitFor();
    await dialog.getByRole("button", { name: "Zur Trefferliste" }).press("Enter");
    await compareSecond.and(page.locator(":focus")).waitFor();

    await dialog
      .locator('input[type="file"]')
      .setInputFiles({ name: "Beispiel.png", mimeType: "image/png", buffer: exampleBytes });
    await dialog.getByRole("alert").filter({ hasText: "Eine Bildsuche läuft bereits." }).waitFor();
    assert.equal(await page.evaluate(() => window.unrelatedVisualSearchNotices), 0);
    await dialog.getByRole("button", { name: "Suche wiederholen" }).click();
    await dialog.getByRole("heading", { name: "Bildvergleich" }).waitFor();
    await dialog.getByText("Beispiel.png", { exact: true }).waitFor();
    await page.setViewportSize({ width: 320, height: 630 });
    assert.equal(
      await dialog.evaluate((element) => element.scrollWidth === element.clientWidth),
      true,
    );

    // A short list needs no reveal button; opening all matches names their exact count.
    assert.equal(
      await dialog.getByRole("button", { name: "Weitere Treffer anzeigen", exact: true }).count(),
      0,
    );
    await dialog
      .getByRole("button", { name: "Alle 2 Treffer in Bilder öffnen", exact: true })
      .waitFor();
    assert.equal(await dialog.getByText("Angezeigt werden die", { exact: false }).count(), 0);

    const matchButton = (label, number) =>
      dialog.getByRole("button", {
        name: `${label} ${String(number).padStart(3, "0")}.jpg Vergleichen`,
        exact: true,
      });
    const more = dialog.getByRole("button", { name: "Weitere Treffer anzeigen", exact: true });
    const weaker = dialog.getByRole("button", {
      name: "Auch schwächere Ergebnisse zeigen",
      exact: true,
    });
    const statusText = (text) => dialog.getByRole("status").filter({ hasText: text });
    const shown = () => dialog.locator(".visual-search-dialog__match").count();
    const capHint = dialog.getByText("Angezeigt werden die 200 ähnlichsten Fotos.", {
      exact: false,
    });
    const searchAgain = async (next) => {
      response = next;
      await dialog
        .getByRole("button", { name: "Anderes Beispielbild wählen", exact: true })
        .waitFor();
      await dialog
        .locator('input[type="file"]')
        .setInputFiles({ name: "Beispiel.png", mimeType: "image/png", buffer: exampleBytes });
    };
    const strong = (count) => generated(count, 940000, "Treffer", (index) => 0.9 - index / 1000);
    const weak = (count) => generated(count, 950000, "Schwach", (index) => 0.5 - index / 1000);
    const examples = () => requests.filter((request) => request === "POST example").length;

    // 60 strong matches reveal step by step; the weaker ones wait until all strong ones are visible.
    const before = examples();
    await searchAgain({ items: [...strong(60), ...weak(30)] });
    await statusText("24 von 60 Treffern angezeigt").waitFor();
    assert.equal(examples(), before + 1);
    assert.equal(await shown(), 24);
    assert.equal(await weaker.count(), 0);
    await dialog
      .getByRole("button", { name: "Alle 60 Treffer in Bilder öffnen", exact: true })
      .waitFor();
    assert.equal(
      await dialog
        .locator("ol.visual-search-dialog__matches-grid + button", {
          hasText: "Weitere Treffer anzeigen",
        })
        .count(),
      1,
    );
    await more.click();
    await matchButton("Treffer", 25).and(page.locator(":focus")).waitFor();
    await statusText("48 von 60 Treffern angezeigt").waitFor();
    await more.click();
    await matchButton("Treffer", 49).and(page.locator(":focus")).waitFor();
    await statusText(/^60 Treffer$/).waitFor();
    assert.equal(await shown(), 60);
    assert.equal(await more.count(), 0);
    assert.equal(await capHint.count(), 0, "Only a truncated result gets the cap hint");
    await weaker.waitFor();
    assert.equal(await examples(), before + 1, "Revealing matches must not search again");
    // Weaker matches continue the list: the revealed ones stay, the first new one gets the focus.
    await weaker.click();
    await matchButton("Schwach", 1).and(page.locator(":focus")).waitFor();
    await statusText("84 von 90 Treffern angezeigt").waitFor();
    assert.equal(await weaker.count(), 0);
    assert.equal(await shown(), 84);
    assert.equal(await matchButton("Treffer", 60).count(), 1);
    await dialog
      .getByRole("button", { name: "Alle 90 Treffer in Bilder öffnen", exact: true })
      .waitFor();
    await more.click();
    await matchButton("Schwach", 25).and(page.locator(":focus")).waitFor();
    await statusText(/^90 Treffer$/).waitFor();
    assert.equal(await more.count(), 0);
    // A new search starts over, also for the weaker matches.
    await searchAgain({ items: [...strong(60), ...weak(30)] });
    await statusText("24 von 60 Treffern angezeigt").waitFor();
    assert.equal(await shown(), 24);
    assert.equal(await weaker.count(), 0);

    // A short strong list still reveals exactly one step, starting at the first weak match.
    await searchAgain({ items: [...strong(3), ...weak(50)] });
    await statusText(/^3 Treffer$/).waitFor();
    await weaker.click();
    await matchButton("Schwach", 1).and(page.locator(":focus")).waitFor();
    await statusText("27 von 53 Treffern angezeigt").waitFor();

    // At the server cap the hint appears only for a last match that is shown at all.
    await searchAgain({ items: [...strong(30), ...weak(170)], truncated: true, candidates: 512 });
    await statusText("24 von 30 Treffern angezeigt").waitFor();
    await more.click();
    await statusText(/^30 Treffer$/).waitFor();
    await weaker.waitFor();
    assert.equal(await capHint.count(), 0, "The last match is weak and hidden");
    await weaker.click();
    await matchButton("Schwach", 1).and(page.locator(":focus")).waitFor();
    await statusText("54 von 200 Treffern angezeigt").waitFor();
    while (await more.count()) {
      assert.equal(await capHint.count(), 0, "The hint waits for the last match");
      await more.click();
    }
    await statusText(/^200 Treffer$/).waitFor();
    await capHint.waitFor();
    assert.equal(
      await dialog.getByRole("status").filter({ hasText: "Angezeigt werden" }).count(),
      0,
      "The cap hint is not a live announcement",
    );
    await searchAgain({ items: strong(200), truncated: true, candidates: 431 });
    await statusText("24 von 200 Treffern angezeigt").waitFor();
    assert.equal(await capHint.count(), 0);
    assert.equal(await weaker.count(), 0);
    for (let revealed = 24; revealed < 192; revealed += 24) {
      await more.click();
      await matchButton("Treffer", revealed + 1)
        .and(page.locator(":focus"))
        .waitFor();
    }
    await statusText("192 von 200 Treffern angezeigt").waitFor();
    assert.equal(await capHint.count(), 0);
    await more.click();
    await matchButton("Treffer", 193).and(page.locator(":focus")).waitFor();
    await statusText(/^200 Treffer$/).waitFor();
    await capHint.waitFor();
    assert.equal(await weaker.count(), 0);

    const openedAll = page.waitForRequest(
      (request) => new URL(request.url()).pathname === "/api/images/search",
    );
    await dialog
      .getByRole("button", { name: "Alle 200 Treffer in Bilder öffnen", exact: true })
      .click();
    assert.deepEqual(
      (await openedAll).postDataJSON().selection.image_ids,
      strong(200).map((item) => item.id),
      "All matches open, not only the revealed ones",
    );
    await dialog.waitFor({ state: "hidden" });
    await gallery.waitFor({ state: "hidden" });
    await page.getByRole("button", { name: "Filter für ähnliche Fotos entfernen" }).waitFor();

    await page.setViewportSize({ width: 1240, height: 780 });
    response = { items };
    priorityMode = true;
    paused = false;
    await page.goto(`${webBase}/#/bilder`);
    await openExampleSearch();
    const examplesBefore = requests.filter((request) => request === "POST example").length;
    await dialog
      .locator('input[type="file"]')
      .setInputFiles({ name: "Beispiel.png", mimeType: "image/png", buffer: exampleBytes });
    await dialog.getByText("Die Suche startet, sobald erste Fotos vorbereitet sind.").waitFor();
    assert.equal(requests.filter((request) => request === "POST example").length, examplesBefore);
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await searchModes.and(page.locator(":focus")).waitFor();
    await page
      .getByRole("button", { name: `${source.filename} in Galerie öffnen`, exact: true })
      .click();
    await openSimilarity.click();
    await dialog
      .getByText("Das Ausgangsfoto wird mit Vorrang vorbereitet.", { exact: false })
      .waitFor();
    await dialog.getByRole("heading", { name: "Bildvergleich" }).waitFor();
    assert.equal(
      priorityRequests,
      2,
      "The registered reference should queue and retry once despite an empty index",
    );
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });
    priorityMode = false;
    const albumName = "Vorlage für die Bildsuche";
    const created = await page.request.post(`${webBase}/api/albums`, {
      data: { name: albumName, image_ids: [source.id, first.id] },
    });
    assert.ok(created.ok(), await created.text());
    albumId = (await created.json()).id;
    await page.getByRole("button", { name: "Albumfilter", exact: true }).click();
    await page.getByRole("button", { name: `Album ${albumName} anzeigen`, exact: true }).click();
    await openExampleSearch();
    await dialog.getByRole("combobox", { name: "Suchbereich", exact: true }).selectOption("scope");
    const scopedExample = page.waitForRequest(
      (request) => new URL(request.url()).searchParams.get("album_id") === albumId,
    );
    await dialog
      .locator('input[type="file"]')
      .setInputFiles({ name: "Albumbeispiel.png", mimeType: "image/png", buffer: exampleBytes });
    await scopedExample;
    await dialog.getByRole("heading", { name: "Bildvergleich" }).waitFor();

    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    const gallerySearch = page.getByRole("searchbox", { name: "Fotos suchen" });
    await gallerySearch.fill(source.filename);
    await gallerySearch.press("Enter");
    await openExampleSearch();
    const range = dialog.getByRole("combobox", { name: "Suchbereich", exact: true });
    assert.equal(await range.inputValue(), "");
    await dialog
      .getByText("Nicht anwendbare Filter der Bilderansicht: Dateiname oder Pfad.")
      .waitFor();
    const beforeChoice = requests.filter((request) => request === "POST example").length;
    await dialog
      .locator('input[type="file"]')
      .setInputFiles({ name: "Albumbeispiel.png", mimeType: "image/png", buffer: exampleBytes });
    await dialog.getByText("Albumbeispiel.png", { exact: true }).waitFor();
    assert.equal(requests.filter((request) => request === "POST example").length, beforeChoice);
    const withRemainingScope = page.waitForRequest(
      (request) => new URL(request.url()).searchParams.get("album_id") === albumId,
    );
    await range.selectOption("scope");
    await withRemainingScope;

    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await page
      .getByRole("navigation", { name: "Hauptnavigation" })
      .getByRole("link", { name: "Personen", exact: true })
      .click();
    const profile = page.locator("[data-directory-person]").first();
    await profile.waitFor();
    const personId = Number(await profile.getAttribute("data-directory-person"));
    await profile.click();
    await page.locator(".person-directory__grid--photos button").first().click();
    const scopedQuery = page.waitForRequest(
      (request) =>
        new URL(request.url()).pathname === "/api/visual-search/query" &&
        request.postDataJSON().person_id === personId,
    );
    await openSimilarity.click();
    await scopedQuery;
    await dialog.getByRole("heading", { name: "Bildvergleich" }).waitFor();

    await dialog.getByText("Visuelle Suche verwalten", { exact: true }).click();
    await dialog.getByRole("button", { name: "Suchindex löschen", exact: true }).click();
    await dialog.getByRole("button", { name: "Suchindex jetzt löschen", exact: true }).click();
    await dialog.getByRole("heading", { name: "Bildvergleich" }).waitFor({ state: "hidden" });
    assert.ok(requests.includes("DELETE index"));
    storageLimited = true;
    await page.goto(`${webBase}/#/einstellungen/daten`);
    const visualSettings = page.getByRole("region", { name: "Bildähnlichkeit", exact: true });
    await visualSettings
      .getByText("Die Vorbereitung wartet auf freien Speicherplatz.", { exact: false })
      .waitFor();
    console.log(
      "PASS visual search: opt-in, partial pause, nested Back, comparison, raw local example, album and person scope, compact results and clear",
    );
  } finally {
    if (albumId) await page.request.delete(`${webBase}/api/albums/${albumId}`);
    await page.close();
  }
};
