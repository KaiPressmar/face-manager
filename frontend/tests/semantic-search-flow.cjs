const assert = require("node:assert/strict");

module.exports = async function semanticSearchFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 320, 690, errors);
  let installed = false;
  let downloadAttempts = 0;
  let activeDownload = false;
  let releaseDownload;
  const downloadResponse = new Promise((resolve) => {
    releaseDownload = resolve;
  });
  let enabled = false;
  let boosted = false;
  let paused = false;
  let indexed = 2;
  let showDiagnostics = false;
  let failNextStatus = false;
  let albumId;
  let query;
  let queries = 0;
  let response;
  let releaseBoost;
  const boostResponse = new Promise((resolve) => {
    releaseBoost = resolve;
  });
  const zip = Buffer.from("mock pack for the upload contract");
  const modelDownloadUrl =
    "https://media.githubusercontent.com/media/example/project/model-assets/model.zip";
  const status = () => ({
    enabled,
    paused,
    state: enabled ? (paused ? "paused" : "indexing") : "disabled",
    indexed: enabled ? indexed : 0,
    total: 85,
    unavailable: 0,
    limit: 50000,
    encoder_version: "fixture",
    model_installed: installed,
    model_bytes: 377366538,
    model_health: installed ? "ready" : "missing",
    model_download_url: modelDownloadUrl,
    ...(activeDownload && {
      model_operation: {
        id: "download-test",
        method: "download",
        phase: "transferring",
        received_bytes: 100000000,
        total_bytes: 377366538,
      },
    }),
    ...(showDiagnostics && {
      phase: "waiting",
      blocked_reason: "model_memory",
      waiting_seconds: 154,
      last_commit_at: 1700000000,
      unavailable: 2,
    }),
  });

  try {
    const photos = await page.request.get(`${webBase}/api/images?all_photos=true&limit=2`);
    const {
      items: [first, second],
    } = await photos.json();
    assert.ok(second);
    const album = await page.request.post(`${webBase}/api/albums`, {
      data: { name: "Inhaltssuche Testalbum", image_ids: [first.id, second.id] },
    });
    assert.ok(album.ok(), await album.text());
    albumId = (await album.json()).id;
    const items = [first, second].map(({ id, filename }) => ({ id, filename, score: 0.23 }));
    // Long result lists use made-up IDs: the dialog never loads anything but thumbnails for them.
    const generated = (count, base) =>
      Array.from({ length: count }, (_, index) => ({
        id: base + index,
        filename: `Treffer ${String(index + 1).padStart(3, "0")}.jpg`,
        score: 0.4 - index / 1000,
      }));
    response = { items, coverage: { indexed: 2, total: 2 } };
    const thumbnail = await (
      await page.request.get(`${webBase}/api/images/${first.id}/thumbnail`)
    ).body();
    await page.route(/\/api\/images\/9\d{5}\/thumbnail/, (route) =>
      route.fulfill({ body: thumbnail, contentType: "image/jpeg" }),
    );

    await page.route("**/api/semantic-search/**", async (route) => {
      const request = route.request();
      const endpoint = new URL(request.url()).pathname.split("/").at(-1);
      if (endpoint === "status" && request.method() === "GET" && failNextStatus) {
        failNextStatus = false;
        indexed = 3;
        return route.fulfill({
          status: 503,
          json: { detail: "Status vorübergehend nicht erreichbar." },
        });
      }
      if (endpoint === "model") {
        assert.equal(request.method(), "POST");
        assert.equal(request.headers()["content-type"], "application/zip");
        assert.deepEqual(request.postDataBuffer(), zip);
        installed = true;
      } else if (endpoint === "download") {
        assert.equal(request.method(), "POST");
        if (++downloadAttempts === 1) {
          activeDownload = true;
          await downloadResponse;
          activeDownload = false;
          return route.fulfill({
            status: 502,
            json: { detail: "Das Modellpaket ist gerade nicht erreichbar." },
          });
        }
        installed = true;
      } else if (endpoint === "query") {
        query = request.postDataJSON();
        queries += 1;
        return route.fulfill({ json: { ...response, status: status() } });
      } else if (request.method() === "PATCH") {
        const change = request.postDataJSON();
        if ("enabled" in change) enabled = change.enabled;
        if ("paused" in change) paused = change.paused;
      }
      return route.fulfill({ json: status() });
    });
    await page.route("**/api/photo-work/**", async (route) => {
      if (route.request().method() === "POST") {
        await boostResponse;
        boosted = true;
      }
      if (route.request().method() === "DELETE") boosted = false;
      return route.fulfill({
        json: {
          boosted,
          workers: boosted ? 4 : 1,
          expires_at: null,
          ...(showDiagnostics && { index_mode: "import", index_lane_limit: 2, active_workers: 1 }),
        },
      });
    });
    await page.route("**/api/runtime", (route) =>
      route.fulfill({
        json: {
          provider_state: "idle",
          provider_reason: "not_checked",
          provider_initialized: false,
        },
      }),
    );
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("button", { name: "Alben", exact: true }).click();
    await page
      .getByRole("button", { name: "Album Inhaltssuche Testalbum anzeigen", exact: true })
      .click();
    await page.getByRole("button", { name: /^Filter und Sortierung/ }).click();
    await page.getByText("Zeitraum", { exact: true }).click();
    await page.getByLabel("Aufgenommen ab").fill("2000-01-01");
    await page.getByLabel("Aufgenommen bis").fill("2090-12-31");
    await page.getByRole("button", { name: "Zeitraum anwenden" }).click();
    await page.getByRole("button", { name: "Aufnahmezeitraum entfernen" }).waitFor();
    const opener = page.getByRole("button", { name: "Fotos nach Inhalt suchen", exact: true });
    const dialog = page.getByRole("dialog", { name: "Fotos nach Inhalt suchen", exact: true });
    const modes = page.getByRole("button", { name: "Sucharten", exact: true });
    await modes.press("Enter");
    await opener.press("Escape");
    await opener.waitFor({ state: "hidden" });
    await modes.and(page.locator(":focus")).waitFor();
    await modes.press("Enter");
    await opener.press("Enter");
    await dialog.getByRole("button", { name: "Modell herunterladen und installieren" }).click();
    await dialog.getByRole("progressbar", { name: "Übertragung des Modellpakets" }).waitFor();
    await dialog.getByRole("button", { name: "In Aktivitäten ansehen" }).click();
    const modelPanel = page.getByRole("region", { name: "Aktivitäten", exact: true });
    const modelTask = modelPanel.locator('[data-activity-task="library:semantic-model"]');
    await modelTask.and(page.locator(":focus")).waitFor();
    await modelTask.getByRole("progressbar").waitFor();
    releaseDownload();
    await modelTask
      .getByText("Das Modellpaket ist gerade nicht erreichbar.", { exact: true })
      .waitFor();
    await modelPanel.getByRole("button", { name: "Aktivitäten schließen" }).click();
    await modes.press("Enter");
    await opener.press("Enter");
    await dialog
      .getByText("Das Modellpaket ist gerade nicht erreichbar.", { exact: true })
      .waitFor();
    await dialog.getByText("Modellpaket manuell installieren", { exact: true }).click();
    const manualDownload = dialog.getByRole("link", {
      name: "passende ZIP-Paket von GitHub laden",
    });
    assert.equal(await manualDownload.getAttribute("href"), modelDownloadUrl);
    assert.ok(await dialog.evaluate((element) => element.scrollWidth <= element.clientWidth + 1));
    await dialog
      .locator('input[type="file"]')
      .setInputFiles({ name: "Modell.zip", mimeType: "application/zip", buffer: zip });
    await dialog.getByRole("button", { name: "Modellpaket installieren" }).click();
    await dialog.getByText("Modell reparieren", { exact: true }).click();
    await dialog.getByRole("button", { name: "Modell herunterladen und installieren" }).click();
    await dialog.getByRole("button", { name: "Inhaltssuche aktivieren" }).click();
    assert.equal(downloadAttempts, 2);
    await dialog.getByText("Inhaltssuche verwalten", { exact: true }).click();
    await dialog.getByText("2 von 85 Fotos erfasst", { exact: false }).waitFor();
    failNextStatus = true;
    await dialog
      .getByRole("alert")
      .filter({ hasText: "Status vorübergehend nicht erreichbar." })
      .waitFor();
    await dialog.getByText("3 von 85 Fotos erfasst", { exact: false }).waitFor();
    assert.equal(await dialog.getByRole("button", { name: "Status erneut laden" }).count(), 0);
    await dialog.getByText("Inhaltssuche verwalten", { exact: true }).click();
    await dialog.getByRole("searchbox", { name: "Fotoinhalt beschreiben" }).fill("Hund am Strand");
    await dialog.getByRole("button", { name: "Nach Inhalt suchen", exact: true }).click();
    await dialog.getByRole("button", { name: first.filename, exact: true }).waitFor();
    assert.deepEqual(query, {
      text: "Hund am Strand",
      album_id: albumId,
      from_date: "2000-01-01",
      to_date: "2090-12-31",
    });
    assert.equal(
      await dialog
        .getByText("Durchsucht wurden die bereits vorbereiteten Fotos.", { exact: false })
        .count(),
      0,
    );
    assert.ok(await dialog.evaluate((element) => element.scrollWidth <= element.clientWidth + 1));
    // A short list needs no reveal button and offers the exact count when opening all matches.
    assert.equal(
      await dialog.getByRole("button", { name: "Weitere Treffer anzeigen", exact: true }).count(),
      0,
    );
    await dialog
      .getByRole("status")
      .filter({ hasText: /^2 Treffer$/ })
      .waitFor();
    await dialog
      .getByRole("button", { name: "Alle 2 Treffer in Bilder öffnen", exact: true })
      .waitFor();

    const search = async (text) => {
      await dialog.getByRole("searchbox", { name: "Fotoinhalt beschreiben" }).fill(text);
      await dialog.getByRole("button", { name: "Nach Inhalt suchen", exact: true }).click();
    };
    const matchButton = (number) =>
      dialog.getByRole("button", {
        name: `Treffer ${String(number).padStart(3, "0")}.jpg`,
        exact: true,
      });
    const more = dialog.getByRole("button", { name: "Weitere Treffer anzeigen", exact: true });
    const statusText = (text) => dialog.getByRole("status").filter({ hasText: text });
    const capHint =
      "Angezeigt werden die 200 passendsten Fotos. Mit einem genaueren Suchbegriff oder einem kleineren Zeitraum findest du gezielter.";
    const field = dialog.getByRole("searchbox", { name: "Fotoinhalt beschreiben" });
    const shown = () => dialog.locator(".visual-search-dialog__match").count();

    response = { items: generated(60, 910000), coverage: { indexed: 85, total: 85 } };
    await search("Katze");
    await matchButton(24).waitFor();
    assert.equal(await shown(), 24);
    await statusText("24 von 60 Treffern angezeigt").waitFor();
    await dialog
      .getByRole("button", { name: "Alle 60 Treffer in Bilder öffnen", exact: true })
      .waitFor();
    assert.equal(await matchButton(25).count(), 0);
    // The reveal button follows the grid directly and never leaves the live status region.
    assert.equal(
      await dialog
        .locator("ol.visual-search-dialog__matches-grid + button", {
          hasText: "Weitere Treffer anzeigen",
        })
        .count(),
      1,
    );
    assert.equal(await dialog.getByText("Angezeigt werden die", { exact: false }).count(), 0);
    const queriesBeforeReveal = queries;
    await more.click();
    await matchButton(25).and(page.locator(":focus")).waitFor();
    await statusText("48 von 60 Treffern angezeigt").waitFor();
    assert.equal(await shown(), 48);
    assert.equal(await field.isEnabled(), true);
    await more.click();
    await matchButton(49).and(page.locator(":focus")).waitFor();
    await statusText(/^60 Treffer$/).waitFor();
    assert.equal(await shown(), 60);
    assert.equal(await more.count(), 0);
    assert.equal(
      await dialog.getByText("Angezeigt werden die", { exact: false }).count(),
      0,
      "Only a truncated result gets the cap hint",
    );
    assert.equal(queries, queriesBeforeReveal, "Revealing matches must not search again");
    // Revealing does not survive a new search.
    await field.fill("Katze im Garten");
    await dialog.getByRole("button", { name: "Nach Inhalt suchen", exact: true }).click();
    await statusText("24 von 60 Treffern angezeigt").waitFor();
    assert.equal(await shown(), 24);

    // Exactly 24 matches fit in one step.
    response = { items: generated(24, 920000), coverage: { indexed: 85, total: 85 } };
    await search("Wiese");
    await statusText(/^24 Treffer$/).waitFor();
    assert.equal(await shown(), 24);
    assert.equal(await more.count(), 0);

    // A truncated result names the cap only after the last match has been revealed.
    response = {
      items: generated(200, 930000),
      truncated: true,
      candidates: 431,
      coverage: { indexed: 85, total: 85 },
    };
    await search("Strand");
    await statusText("24 von 200 Treffern angezeigt").waitFor();
    for (let revealed = 24; revealed < 192; revealed += 24) {
      await more.click();
      await matchButton(revealed + 1)
        .and(page.locator(":focus"))
        .waitFor();
    }
    await statusText("192 von 200 Treffern angezeigt").waitFor();
    assert.equal(await dialog.getByText("Angezeigt werden die", { exact: false }).count(), 0);
    await more.click();
    await matchButton(193).and(page.locator(":focus")).waitFor();
    await statusText(/^200 Treffer$/).waitFor();
    assert.equal(await more.count(), 0);
    await dialog.getByText(capHint, { exact: true }).waitFor();
    assert.equal(
      await dialog.getByRole("status").filter({ hasText: "Angezeigt werden" }).count(),
      0,
      "The cap hint is not a live announcement",
    );
    assert.equal(await shown(), 200);
    const openedAll = page.waitForRequest(
      (request) => new URL(request.url()).pathname === "/api/images/search",
    );
    await dialog
      .getByRole("button", { name: "Alle 200 Treffer in Bilder öffnen", exact: true })
      .click();
    const selected = (await openedAll).postDataJSON().selection.image_ids;
    assert.deepEqual(
      selected,
      generated(200, 930000).map((item) => item.id),
      "All matches open, not only the revealed ones",
    );
    await page.getByRole("button", { name: "Treffer der Inhaltssuche entfernen" }).waitFor();
    assert.equal(await page.evaluate(() => window.faceManagerBack()), true);
    await page.getByRole("button", { name: "Albumfilter entfernen" }).waitFor();
    await page.getByRole("button", { name: "Aufnahmezeitraum entfernen" }).waitFor();
    assert.equal(
      await page.getByRole("button", { name: "Treffer der Inhaltssuche entfernen" }).count(),
      0,
      "Returning restores the search origin, not a combination of origin filters and result IDs",
    );

    // Applying a filename query is not silently allowed to widen the next model query.
    const gallerySearch = page.getByRole("searchbox", { name: "Fotos suchen" });
    await gallerySearch.fill(first.filename);
    await gallerySearch.press("Enter");
    await modes.press("Enter");
    await opener.press("Enter");
    const scope = dialog.getByRole("combobox", { name: "Suchbereich", exact: true });
    await dialog
      .getByText("Nicht anwendbare Filter der Bilderansicht: Dateiname oder Pfad.")
      .waitFor();
    assert.equal(await scope.inputValue(), "");
    await field.fill("Wasser");
    assert.equal(
      await dialog.getByRole("button", { name: "Nach Inhalt suchen" }).isDisabled(),
      true,
    );
    await scope.selectOption("scope");
    await dialog.getByRole("button", { name: "Nach Inhalt suchen" }).click();
    await dialog.getByRole("heading", { name: "Treffer", exact: true }).waitFor();
    assert.equal(query.album_id, albumId);
    assert.equal(query.from_date, "2000-01-01");
    await dialog.getByRole("button", { name: "Schließen", exact: true }).click();

    await page.route("**/api/imports", (route) =>
      route.request().method() === "POST"
        ? route.fulfill({ json: { id: "notice-fixture" } })
        : route.continue(),
    );
    await page.getByRole("button", { name: "Bilder hinzufügen", exact: true }).click();
    const picker = page.getByRole("dialog", { name: "Bilderordner hinzufügen" });
    await picker.getByLabel("Pfad zum Bilderordner").fill("/fotos/aktuell");
    await picker.getByRole("button", { name: "Zur Liste hinzufügen" }).click();
    await picker.getByRole("button", { name: "Ordner importieren", exact: true }).click();
    await page.getByText("1 Ordner eingereiht", { exact: true }).waitFor();
    showDiagnostics = true;
    await page.route("**/api/visual-search/status", (route) =>
      route.fulfill({
        json: {
          enabled: true,
          paused: false,
          state: "indexing",
          phase: "reconciling",
          indexed: 12,
          total: 85,
          unavailable: 0,
          limit: 50000,
          encoder_version: "fixture",
          last_commit_at: 1700000042,
          blocked_reason: "some_future_reason",
        },
      }),
    );
    const activities = page.getByRole("button", { name: /^Aktivitäten(?: \(.+\))?$/ });
    await activities.click();
    await page.getByText("1 Ordner eingereiht", { exact: true }).waitFor({ state: "hidden" });
    const indexActivity = page.getByRole("region", { name: "Fotoindizes", exact: true });
    await indexActivity.getByText("Inhaltssuche · 3 von 85 · Wartet", { exact: true }).waitFor();
    await indexActivity
      .getByText("Bildähnlichkeit · 12 von 85 · Gleicht Bibliothek ab", { exact: true })
      .waitFor();
    await indexActivity
      .getByText("Wartet auf Arbeitsspeicher für das Suchmodell.", { exact: true })
      .waitFor();
    await indexActivity.getByText("2 Min.", { exact: true }).waitFor();
    await indexActivity.getByText("Nicht verfügbar", { exact: true }).waitFor();
    assert.equal(await indexActivity.locator("time[datetime]").count(), 2);
    const activityHeader = page
      .getByRole("region", { name: "Aktivitäten", exact: true })
      .locator(".activity-center__header");
    await activityHeader.getByText("1 läuft · 1 wartet", { exact: true }).waitFor();
    assert.equal(
      await indexActivity.getByRole("listitem").count(),
      2,
      "Index activity has one row per index",
    );
    paused = true;
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await activityHeader.getByText("1 läuft · 1 pausiert", { exact: true }).waitFor();
    await indexActivity.getByText("Inhaltssuche · 3 von 85 · Pausiert", { exact: true }).waitFor();
    paused = false;
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await activityHeader.getByText("1 läuft · 1 wartet", { exact: true }).waitFor();
    assert.equal(await indexActivity.getByText("some_future_reason", { exact: false }).count(), 0);
    assert.ok(
      await indexActivity.evaluate((element) => element.scrollWidth <= element.clientWidth + 1),
    );
    await page.setViewportSize({ width: 1240, height: 780 });
    assert.ok(
      await indexActivity.evaluate((element) => element.scrollWidth <= element.clientWidth + 1),
    );
    await page.setViewportSize({ width: 320, height: 690 });
    const backgroundOptions = indexActivity.getByRole("button", {
      name: "Hintergrundoptionen",
      exact: true,
    });
    await page.waitForFunction(
      () => document.querySelector(".photo-index-activity")?.getBoundingClientRect().width <= 320,
    );
    await backgroundOptions.focus();
    const firstIndexBefore = await indexActivity.getByRole("listitem").first().boundingBox();
    await backgroundOptions.press("Enter");
    const options = indexActivity.getByRole("group", { name: "Hintergrundoptionen" });
    await options
      .getByText("Indexaufgaben · 1 aktiv · 2 gleichzeitig möglich", { exact: true })
      .waitFor();
    assert.deepEqual(
      await indexActivity.getByRole("listitem").first().boundingBox(),
      firstIndexBefore,
    );
    const boostButton = indexActivity.getByRole("button", {
      name: "Fotoindizes vorübergehend beschleunigen",
    });
    await boostButton.press("Enter");
    await boostButton.and(page.locator('[aria-busy="true"]:focus')).waitFor();
    releaseBoost();
    const stopBoost = indexActivity.getByRole("button", { name: "Beschleunigung beenden" });
    await stopBoost.and(page.locator(":focus")).waitFor();
    await stopBoost.press("Enter");
    await indexActivity
      .getByRole("button", { name: "Fotoindizes vorübergehend beschleunigen" })
      .waitFor();
    await page.keyboard.press("Escape");
    await backgroundOptions.and(page.locator(":focus")).waitFor();
    const hardware = page.getByRole("button", {
      name: "Hardwarestatus: Noch nicht geprüft",
      exact: true,
    });
    await hardware.click();
    const diagnostics = page.getByRole("region", { name: "Hardwarestatus", exact: true });
    await diagnostics
      .getByText("Du kannst die Prüfung auch hier starten.", { exact: false })
      .waitFor();
    assert.ok(
      await diagnostics.getByRole("button", { name: "Hardware prüfen", exact: true }).isEnabled(),
    );
    await page.keyboard.press("Escape");
    await page.keyboard.press("Escape");
    await page.getByText("1 Ordner eingereiht", { exact: true }).waitFor();
    console.log(
      "PASS content search: optional setup, exact album scope, compact photo results, index diagnostics, shared boost",
    );
  } finally {
    releaseBoost();
    if (albumId) await page.request.delete(`${webBase}/api/albums/${albumId}`);
    await page.close();
  }
};
