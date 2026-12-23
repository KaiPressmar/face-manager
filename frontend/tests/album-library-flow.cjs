const assert = require("node:assert/strict");

async function albumLibraryFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 900, errors);
  const cards = page.locator("[data-image-id]");
  const filters = page.getByRole("region", { name: "Suche und Filter" });
  const library = page.getByRole("dialog", { name: "Alben verwalten" });
  const albumFilter = page.getByRole("dialog", { name: "Fotoalben" });
  const picker = page.getByRole("dialog", { name: "Zum Album hinzufügen" });
  const createDialog = page.getByRole("dialog", { name: "Album erstellen" });
  const gallery = page.getByRole("dialog", { name: "Bildansicht" });
  const albumButton = page.getByRole("button", { name: "Albumfilter", exact: true });
  const selectButton = page.getByRole("button", { name: "Fotos auswählen", exact: true });
  const photoIds = () =>
    cards.evaluateAll((items) => items.map((item) => Number(item.dataset.imageId)));
  const create = async (name) => {
    await picker.getByRole("textbox", { name: "Albumname" }).fill(name);
    await picker.getByRole("button", { name: "Album erstellen", exact: true }).click();
    await picker.waitFor({ state: "hidden" });
  };
  // Rarely used selection actions live in the toolbar's "Mehr" menu.
  const more = page
    .getByRole("group", { name: "Fotoauswahl", exact: true })
    .getByRole("button", { name: "Mehr", exact: true });
  const moreAction = async (name) => {
    if ((await more.getAttribute("aria-expanded")) !== "true") await more.click();
    await page
      .getByRole("group", { name: "Weitere Auswahlaktionen" })
      .getByRole("button", { name, exact: true })
      .click();
  };
  const selectCard = (index) =>
    cards
      .nth(index)
      .getByRole("button", { name: / auswählen$/ })
      .click();
  const edit = (name) =>
    library.getByRole("button", { name: `Album ${name} bearbeiten`, exact: true }).click();

  try {
    const totalResponse = await page.request.get(
      `${webBase}/api/images?limit=3&all_photos=true&sort_by=date&sort_direction=desc`,
    );
    assert.ok(totalResponse.ok());
    const { items: firstPhotos } = await totalResponse.json();
    // Hold the first thumbnail before the gallery can cache it. The comparison
    // should distinguish waiting for that thumbnail from actually displaying it.
    const fallbackId = firstPhotos[0].id;
    const mediaRoute = new RegExp(`/api/images/${fallbackId}/(file|thumbnail)(?:\\?.*)?$`);
    let releasePreview;
    let releaseFailedRetry;
    const pendingPreview = new Promise((resolve) => {
      releasePreview = resolve;
    });
    const pendingFailedRetry = new Promise((resolve) => {
      releaseFailedRetry = resolve;
    });
    let originalAttempts = 0;
    await page.route(mediaRoute, async (route) => {
      const { pathname, searchParams } = new URL(route.request().url());
      if (pathname.endsWith("/thumbnail")) {
        if (searchParams.has("retry")) return route.fulfill({ status: 404 });
        await pendingPreview;
        return route.continue();
      }
      originalAttempts += 1;
      if (originalAttempts === 2) await pendingFailedRetry;
      return originalAttempts <= 2 ? route.fulfill({ status: 404 }) : route.continue();
    });
    await page.goto(`${webBase}/#/bilder`);
    await cards.nth(1).waitFor();
    const chosen = (await photoIds()).slice(0, 2).sort((left, right) => left - right);

    const first = cards.first().getByRole("button", { name: /in Galerie öffnen$/ });
    await first.press("Shift+F10");
    const context = page.getByRole("menu", { name: "Fotoaktionen" });
    await context
      .getByRole("menuitem", { name: "In Galerie öffnen" })
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("ArrowDown");
    await context
      .getByRole("menuitem", { name: "Zum Album hinzufügen" })
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("Escape");
    await context.waitFor({ state: "hidden" });
    await first.and(page.locator(":focus")).waitFor();
    await first.click({ button: "right" });
    await context.getByRole("menuitem", { name: "Im Ordner anzeigen" }).waitFor();
    await page.keyboard.press("Escape");
    await first.and(page.locator(":focus")).waitFor();
    await first.press("Space");
    await page.getByRole("status").filter({ hasText: "1 ausgewählt" }).waitFor();
    await cards
      .first()
      .getByRole("button", { name: / auswählen$/ })
      .press("Escape");
    await selectButton.and(page.locator(":focus")).waitFor();
    await first.press("Control+a");
    await page
      .getByRole("status")
      .filter({ hasText: /[1-9]\d+ ausgewählt/ })
      .waitFor();
    await cards
      .first()
      .getByRole("button", { name: / auswählen$/ })
      .press("Escape");

    await selectButton.click();
    const rangeStart = page.locator(`[data-image-id="${firstPhotos[0].id}"]`);
    const rangeEnd = page.locator(`[data-image-id="${firstPhotos[2].id}"]`);
    await rangeStart.getByRole("button", { name: / auswählen$/ }).click();
    await rangeEnd.getByRole("button", { name: / auswählen$/ }).click({ modifiers: ["Shift"] });
    const preview = rangeEnd.getByRole("button", { name: /in Galerie öffnen$/ });
    await preview.press("Enter");
    await gallery.waitFor();
    await page.keyboard.press("Escape");
    await preview.and(page.locator(":focus")).waitFor();
    await page.getByRole("status").filter({ hasText: "3 ausgewählt" }).waitFor();
    await moreAction("Auswahl aufheben");
    await page.getByRole("status").filter({ hasText: "0 ausgewählt" }).waitFor();
    await selectCard(0);
    await selectCard(1);
    await page.getByRole("status").filter({ hasText: "2 ausgewählt" }).waitFor();
    const comparison = page.getByRole("dialog", { name: "Fotos vergleichen" });
    // One pane can fall back and retry without interrupting the other original.
    try {
      await moreAction("Fotos vergleichen");
      const affected = comparison
        .getByRole("region")
        .filter({ has: page.locator(`img[src*="/images/${fallbackId}/"]`) });
      const affectedName = await affected.getByRole("heading").textContent();
      const affectedPane = comparison.getByRole("region", { name: affectedName, exact: true });
      const sibling = comparison
        .getByRole("region")
        .filter({ hasNot: page.getByRole("heading", { name: affectedName, exact: true }) });
      const fallbackReady = affectedPane.getByText("Original nicht verfügbar · Vorschau", {
        exact: true,
      });
      await affectedPane
        .getByText("Original nicht verfügbar. Vorschau wird geladen …", { exact: true })
        .waitFor();
      assert.equal(await fallbackReady.count(), 0, "The pane reported a preview before it loaded");
      await sibling.getByRole("img").waitFor();
      releasePreview();
      await fallbackReady.waitFor();

      const retryOriginal = affectedPane.getByRole("button", { name: "Original erneut laden" });
      await retryOriginal.press("Enter");
      await affectedPane.getByText("Original wird geladen …", { exact: true }).waitFor();
      await retryOriginal.and(page.locator(":focus")).waitFor();
      await sibling.getByRole("img").waitFor();
      releaseFailedRetry();
      await affectedPane
        .getByText("Original und Vorschau sind nicht verfügbar.", { exact: true })
        .waitFor();
      await retryOriginal.and(page.locator(":focus")).waitFor();
      await retryOriginal.press("Enter");
      await affectedPane.getByRole("img").waitFor();
      await affectedPane
        .getByLabel(/^Bildausschnitt für/)
        .and(page.locator(":focus"))
        .waitFor();
      assert.equal(originalAttempts, 3);

      const zoom = comparison.getByRole("group", { name: /^Zoom für/ });
      const zoomPressed = (pane, label) =>
        pane.getByRole("button", { name: label, exact: true }).getAttribute("aria-pressed");
      await zoom.first().getByRole("button", { name: "150 %", exact: true }).click();
      assert.equal(await zoomPressed(zoom.last(), "Einpassen"), "true");
      await comparison.getByRole("checkbox", { name: "Zoom und Ausschnitt koppeln" }).check();
      const linkedZoom = comparison.getByRole("group", { name: "Zoom für beide Fotos" });
      assert.equal(await zoom.count(), 1);
      await linkedZoom.getByRole("button", { name: "200 %", exact: true }).click();
      await page.setViewportSize({ width: 320, height: 640 });
      await comparison.getByRole("button", { name: "B · Vergleich" }).press("Enter");
      await comparison.getByRole("button", { name: "B · Vergleich", pressed: true }).waitFor();
      assert.equal(await comparison.getByRole("region").count(), 1);
      assert.equal(await zoomPressed(linkedZoom, "200 %"), "true");
      await comparison.getByRole("checkbox", { name: "Zoom und Ausschnitt koppeln" }).uncheck();
      assert.equal(await zoomPressed(zoom, "200 %"), "true");
      assert.equal(await comparison.evaluate((node) => node.scrollWidth - node.clientWidth), 0);

      await page.keyboard.press("Escape");
      await comparison.waitFor({ state: "hidden" });
      await more.and(page.locator(":focus")).waitFor();
      await page.setViewportSize({ width: 1280, height: 900 });
    } finally {
      releasePreview();
      releaseFailedRetry();
      await page.unroute(mediaRoute);
    }

    await page.getByRole("status").filter({ hasText: "2 ausgewählt" }).waitFor();
    // Scroll down first: closing the toolbar after saving must not move the photos on screen.
    const pane = page.locator('[data-workspace-page="people"] > .page-content');
    await pane.evaluate((element) => {
      element.scrollTop = 500;
    });
    const onScreen = () =>
      pane.evaluate((element) => {
        const top = element.getBoundingClientRect().top;
        const card = [...element.querySelectorAll("[data-image-id]")].find(
          (item) => item.getBoundingClientRect().bottom > top + 60,
        );
        return {
          id: card.dataset.imageId,
          offset: Math.round(card.getBoundingClientRect().top - top),
        };
      });
    await page.waitForTimeout(250);
    const beforeSaving = await onScreen();
    await page.getByRole("button", { name: "Zum Album hinzufügen", exact: true }).click();
    await create("Sommerwege");
    await page.getByRole("status").filter({ hasText: "Album „Sommerwege“ erstellt." }).waitFor();
    const afterSaving = await onScreen();
    assert.equal(afterSaving.id, beforeSaving.id, "Saving the album scrolled the photos");
    assert.ok(
      Math.abs(afterSaving.offset - beforeSaving.offset) <= 2,
      `Photos moved by ${afterSaving.offset - beforeSaving.offset}px`,
    );
    // The result is announced where the toolbar was, with a way to open the album.
    const created = page.getByRole("status").filter({ hasText: "Album „Sommerwege“ erstellt." });
    await created.waitFor();
    await created.getByRole("button", { name: "Album anzeigen", exact: true }).click();
    await filters.getByRole("button", { name: "Albumfilter entfernen", exact: true }).waitFor();
    await filters.locator(".filter-bar__result").getByText("2", { exact: true }).waitFor();
    assert.deepEqual(
      (await photoIds()).sort((left, right) => left - right),
      chosen,
    );

    await cards
      .first()
      .getByRole("button", { name: /in Galerie öffnen/ })
      .click();
    await gallery.getByRole("button", { name: "Zum Album", exact: true }).click();
    await picker.getByRole("combobox", { name: "Zielalbum" }).selectOption("");
    await create("Nur ein Foto");
    await gallery
      .getByRole("status")
      .filter({ hasText: "Im Album „Nur ein Foto“ gespeichert" })
      .waitFor();
    await gallery.getByRole("button", { name: "Bilddetails" }).click();
    const removeOriginal = gallery.getByRole("button", {
      name: "Aus Bibliothek entfernen",
      exact: true,
    });
    const libraryRemoval = page.getByRole("dialog", { name: "Foto aus der Bibliothek entfernen?" });
    await page.route(
      /\/api\/images\/\d+$/,
      (route) =>
        route.request().method() === "DELETE"
          ? route.fulfill({
              status: 409,
              json: { detail: "Foto kann gerade nicht entfernt werden." },
            })
          : route.continue(),
      { times: 1 },
    );
    await removeOriginal.click();
    await libraryRemoval
      .getByRole("button", { name: "Abbrechen" })
      .and(page.locator(":focus"))
      .waitFor();
    await libraryRemoval.getByRole("button", { name: "Foto entfernen", exact: true }).click();
    await libraryRemoval
      .getByRole("alert")
      .filter({ hasText: "Foto kann gerade nicht entfernt werden." })
      .waitFor();
    await page.keyboard.press("Escape");
    await libraryRemoval.waitFor({ state: "hidden" });
    await removeOriginal.and(page.locator(":focus")).waitFor();
    const details = gallery.getByRole("region", { name: "Bilddetails" });
    const viewOptions = details.locator("summary", { hasText: "Darstellung" });
    const detailsWidth = details.getByRole("combobox", { name: "Breite der Bilddetails" });
    assert.equal(await detailsWidth.isVisible(), false);
    await viewOptions.click();
    await detailsWidth.selectOption("narrow");
    const narrow = await details.evaluate((panel) => panel.getBoundingClientRect().width);
    await detailsWidth.selectOption("wide");
    assert.ok((await details.evaluate((panel) => panel.getBoundingClientRect().width)) > narrow);
    const rememberDetails = details.getByRole("checkbox", { name: "Details beim Öffnen anzeigen" });
    await rememberDetails.check();
    await gallery.getByRole("button", { name: "Galerie schließen" }).click();
    await cards
      .first()
      .getByRole("button", { name: /in Galerie öffnen/ })
      .click();
    await details.waitFor();
    await viewOptions.click();
    assert.equal(await detailsWidth.inputValue(), "wide");
    await rememberDetails.uncheck();
    await detailsWidth.selectOption("medium");
    await gallery.getByRole("button", { name: "Galerie schließen" }).click();

    await selectButton.click();
    await selectCard(1);
    // The toolbar of an album view needs at most two rows at 1024 × 640, and "Mehr" behaves like a menu button.
    await page.setViewportSize({ width: 1024, height: 640 });
    const toolbar = page.getByRole("group", { name: "Fotoauswahl", exact: true });
    await toolbar.getByText("Album „Sommerwege“", { exact: true }).waitFor();
    assert.equal(await filters.isVisible(), false, "The selection should replace browse tools");
    const rows = await toolbar.evaluate(
      (element) =>
        new Set(
          [...element.querySelectorAll("button")]
            .filter((button) => button.getClientRects().length)
            .map((button) => Math.round(button.getBoundingClientRect().top / 8)),
        ).size,
    );
    assert.ok(rows <= 2, `The selection toolbar uses ${rows} rows`);
    await more.focus();
    await page.keyboard.press("Enter");
    await more.and(page.locator('[aria-expanded="true"]')).waitFor();
    const menu = page.getByRole("group", { name: "Weitere Auswahlaktionen" });
    await menu.getByRole("button", { name: "Auswahl aufheben", exact: true }).focus();
    await page.keyboard.press("Escape");
    await more.and(page.locator('[aria-expanded="false"]')).waitFor();
    await more.and(page.locator(":focus")).waitFor();
    assert.equal(await toolbar.isVisible(), true, "Escape in the menu must not end the selection");
    await page.setViewportSize({ width: 1280, height: 900 });
    await moreAction("Als Titelbild festlegen");
    await page.getByRole("status").filter({ hasText: "Titelbild gespeichert." }).waitFor();
    await selectButton.click();
    await selectCard(0);
    const removePhotos = page.getByRole("button", { name: "Aus Album entfernen", exact: true });
    const removalDialog = page.getByRole("dialog", { name: "Fotos aus dem Album entfernen?" });
    await removePhotos.click();
    await removalDialog
      .getByRole("button", { name: "Abbrechen" })
      .and(page.locator(":focus"))
      .waitFor();
    assert.match(await removalDialog.innerText(), /1 Foto aus „Sommerwege“/);
    await page.keyboard.press("Escape");
    await removalDialog.waitFor({ state: "hidden" });
    await removePhotos.and(page.locator(":focus")).waitFor();
    await page.getByRole("button", { name: "Auswahl beenden", exact: true }).click();
    await selectButton.and(page.locator(":focus")).waitFor();
    await selectButton.click();
    await selectCard(0);
    await removePhotos.click();
    await removalDialog.getByRole("button", { name: "Fotos entfernen", exact: true }).click();
    await removalDialog.waitFor({ state: "hidden" });
    await albumButton.and(page.locator(":focus")).waitFor();
    await filters.locator(".filter-bar__result").getByText("1", { exact: true }).waitFor();

    await page.setViewportSize({ width: 320, height: 315 });
    await albumButton.click();
    const search = albumFilter.getByRole("searchbox", { name: "Album suchen" });
    await search.fill("wege Sommer");
    await albumFilter.getByRole("button", { name: "Album Sommerwege anzeigen" }).waitFor();
    assert.equal(await albumFilter.getByRole("button", { name: /bearbeiten/ }).count(), 0);
    await search.fill("kein solches Album");
    await albumFilter.getByText("Kein passendes Album gefunden.").waitFor();
    await page.keyboard.press("Escape");
    await search.and(page.locator(":focus")).waitFor();
    assert.equal(await search.inputValue(), "", "Escape should clear the current filter first");
    await page.keyboard.press("Escape");
    await albumFilter.waitFor({ state: "hidden" });
    await page.getByRole("button", { name: /^Mehr/ }).first().click();
    await page.getByRole("link", { name: "Alben", exact: true }).click();
    await page.getByRole("button", { name: "Alben verwalten" }).click();
    await edit("Sommerwege");
    const renameField = library.getByRole("textbox", { name: "Albumname" });
    await renameField.fill("Ungespeicherter Name");
    const newAlbum = library.getByRole("button", { name: "Neues Album", exact: true });
    const createName = createDialog.getByRole("textbox", { name: "Albumname" });
    for (const closeWithKeyboard of [true, false]) {
      await newAlbum.focus();
      const previousScroll = await library.evaluate((element) => {
        element.scrollTop = 90;
        return element.scrollTop;
      });
      assert.ok(previousScroll > 0, "Expected the short album library to scroll");
      await page.keyboard.press("Enter");
      await createName.and(page.locator(":focus")).waitFor();
      await library.waitFor({ state: "hidden" });
      assert.equal(await createName.inputValue(), "");
      await createName.fill("Nicht speichern");
      if (closeWithKeyboard) await page.keyboard.press("Escape");
      else await createDialog.getByRole("button", { name: "Schließen", exact: true }).click();
      await createDialog.waitFor({ state: "hidden" });
      await newAlbum.and(page.locator(":focus")).waitFor();
      assert.equal(await renameField.inputValue(), "Ungespeicherter Name");
      assert.equal(await library.evaluate((element) => element.scrollTop), previousScroll);
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await library.getByRole("textbox", { name: "Albumname" }).fill("Sommerstreifzug");
    await library.getByRole("button", { name: "Name speichern" }).click();
    await edit("Sommerstreifzug");
    await library.getByRole("button", { name: "Album löschen …", exact: true }).click();
    await library.getByRole("button", { name: "Album endgültig löschen" }).click();
    await library
      .getByRole("button", { name: "Album Sommerstreifzug bearbeiten" })
      .waitFor({ state: "hidden" });
    await page.setViewportSize({ width: 320, height: 720 });
    await library
      .getByRole("button", { name: "Album Nur ein Foto bearbeiten", exact: true })
      .waitFor();
    assert.equal(await library.evaluate((item) => item.scrollWidth - item.clientWidth), 0);
    assert.equal(
      await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
      0,
    );
    await newAlbum.click();
    await createName.and(page.locator(":focus")).waitFor();
    await createName.fill("Leeres Testalbum");
    await createName.press("Enter");
    await createDialog.waitFor({ state: "hidden" });
    await library.waitFor({ state: "hidden" });
    await page.getByRole("button", { name: "Albumfilter entfernen" }).waitFor();
    await page.getByRole("button", { name: /^Mehr/ }).first().click();
    await page.getByRole("link", { name: "Alben", exact: true }).click();
    const albumSearch = page.getByRole("searchbox", { name: "Album suchen" });
    await albumSearch.fill("Nur ein Foto");
    const cover = page.getByRole("button", { name: "Album Nur ein Foto anzeigen" });
    await cover.waitFor();
    const switcher = page
      .getByRole("navigation", { name: "Sammlungen" })
      .locator("[data-section-switch]");
    await switcher.press("ArrowDown");
    await page.getByRole("button", { name: "Reisealben" }).and(page.locator(":focus")).waitFor();
    await page.keyboard.press("End");
    await page.getByRole("button", { name: "Vorschläge" }).and(page.locator(":focus")).waitFor();
    await page.keyboard.press("ArrowUp");
    await page
      .getByRole("button", { name: "Fotobuchentwürfe" })
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("ArrowUp");
    await page.keyboard.press("Enter");
    await page.getByText("Kein passendes Album gefunden.").waitFor();
    await switcher.click();
    await page.getByRole("button", { name: "Alle Alben", exact: true }).click();
    await cover.click();
    await page.getByRole("heading", { name: "Bilder", exact: true }).waitFor();
    await page.goBack();
    await cover.waitFor();
    assert.equal(await albumSearch.inputValue(), "Nur ein Foto");

    const albumSuggestion = {
      id: "ab".repeat(16),
      kind: "trip",
      possible_vacation: true,
      title: "Testreise",
      from_date: "2025-08-03",
      to_date: "2025-08-08",
      photo_count: 2,
      cover_image_id: firstPhotos[0].id,
      reason: "Aufnahmen an mehreren Tagen",
    };
    const snapshot = await page.request.post(`${webBase}/api/albums/photo-selection`, {
      data: { image_ids: firstPhotos.map(({ id }) => id) },
    });
    assert.ok(snapshot.ok());
    const { expected_library_id } = await snapshot.json();
    await page.route(/\/api\/album-suggestions(?:\/|\?|$)/, (route) => {
      const { pathname } = new URL(route.request().url());
      return route.fulfill({
        json: pathname.endsWith(albumSuggestion.id)
          ? {
              ...albumSuggestion,
              image_ids: firstPhotos.slice(0, 2).map(({ id }) => id),
              inferred_ids: [firstPhotos[1].id],
              optional_images: [
                { id: firstPhotos[2].id, reason: "Ähnliches Motiv zur selben Zeit" },
              ],
              expected_library_id,
            }
          : { year: 2025, years: [2025, 2024], suggestions: [albumSuggestion] },
      });
    });
    await switcher.click();
    await page.getByRole("button", { name: "Vorschläge", exact: true }).click();
    const card = page.getByRole("button", { name: "Vorschlag Testreise prüfen" });
    await card.waitFor();
    const type = page.getByRole("combobox", { name: "Vorschlagstyp" });
    await type.selectOption("event");
    await page.getByText("Keine passenden Albumvorschläge gefunden.").waitFor();
    await type.selectOption("vacation");
    await card.click();
    const review = page.getByRole("dialog", { name: "Testreise" });
    const extra = review.getByRole("checkbox", { name: /Mögliche Ergänzungen/ });
    await extra.waitFor();
    assert.equal(await extra.isChecked(), false);
    await page.keyboard.press("Escape");
    await card.and(page.locator(":focus")).waitFor();
    await card.click();
    await review.getByRole("checkbox", { name: /Nach Aufnahmezeit zugeordnet/ }).uncheck();
    await review.getByRole("button", { name: "Auswahl in Bilder öffnen" }).click();
    await page.getByRole("button", { name: "Albumvorschlag entfernen" }).waitFor();
    await filters.locator(".filter-bar__result").getByText("1", { exact: true }).waitFor();
    assert.deepEqual(await photoIds(), [firstPhotos[0].id]);
    await page.goBack();
    await card.waitFor();
    assert.equal(await type.inputValue(), "vacation");
    await card.click();
    await extra.check();
    await review.getByRole("combobox", { name: "Albumtyp" }).selectOption("vacation");
    await review.getByRole("textbox", { name: "Albumname" }).fill("Urlaub aus Vorschlag");
    await review.getByRole("button", { name: "Album mit 3 Fotos erstellen" }).click();
    await page.getByRole("button", { name: "Albumfilter entfernen" }).waitFor();
    const { albums: savedSuggestions } = await (
      await page.request.get(`${webBase}/api/albums`)
    ).json();
    const savedSuggestion = savedSuggestions.find(
      (album) => album.suggestion_id === albumSuggestion.id,
    );
    assert.equal(savedSuggestion.kind, "vacation");
    assert.equal(savedSuggestion.photo_count, 3);
    await page.goBack();
    const linkedAlbum = page.getByRole("button", { name: "Album Urlaub aus Vorschlag öffnen" });
    await linkedAlbum.waitFor();
    await type.selectOption("trip");
    await page.getByText("Keine passenden Albumvorschläge gefunden.").waitFor();
    await type.selectOption("vacation");
    await page
      .getByRole("searchbox", { name: "Albumvorschlag suchen" })
      .fill("Urlaub aus Vorschlag");
    await linkedAlbum.waitFor();

    console.log(
      "PASS albums: selection, fullscreen addition, cover, edits, suggestions and focus at 320px",
    );
  } finally {
    const response = await page.request.get(`${webBase}/api/albums`);
    if (response.ok()) {
      const { albums } = await response.json();
      for (const { id, name } of albums) {
        if (
          [
            "Sommerwege",
            "Sommerstreifzug",
            "Nur ein Foto",
            "Leeres Testalbum",
            "Urlaub aus Vorschlag",
          ].includes(name)
        ) {
          await page.request.delete(`${webBase}/api/albums/${id}`);
        }
      }
    }
    await page.close();
  }
}

module.exports = albumLibraryFlow;
