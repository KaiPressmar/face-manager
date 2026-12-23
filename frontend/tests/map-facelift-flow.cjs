const assert = require("node:assert/strict");
const { readFile } = require("node:fs/promises");
const albumDraftAnnotationsFlow = require("./album-draft-annotations-flow.cjs");
const { setMapFilters, openMapPosition, openPhotoActions } = require("./map-controls.cjs");

async function checkExactMapPhotoSelection(browser, errors, newPage, webBase, apiBase, screenshot) {
  const page = await newPage(browser, 320, 568, errors);
  let createdId;
  try {
    await page.goto(`${webBase}/#/weltkarte`);
    const heading = page.locator(".gps-page__header h1");
    await heading.waitFor();
    assert.ok(
      await heading.evaluate(
        (el) => el.offsetHeight <= parseFloat(getComputedStyle(el).fontSize) * 1.6,
      ),
      "Fotokarte must fit on one line",
    );
    await page.keyboard.press("Control+f");
    await page.locator(".map-search-field input:focus").waitFor();
    await page.keyboard.press("Escape");
    await page
      .getByRole("group", { name: "Kartenansicht" })
      .getByRole("button", { name: "Fotos", exact: true })
      .click();
    const opener = page.getByRole("button", { name: "Fotos auswählen", exact: true });
    await opener.click();
    const gallery = page.getByRole("dialog", { name: "Fotos der Kartenauswahl" });
    const tiles = gallery.locator(".gps-page__photo-tile");
    const [first, second] = await Promise.all([
      tiles.first().boundingBox(),
      tiles.nth(1).boundingBox(),
    ]);
    assert.ok(
      first.y < 150 && Math.abs(first.y - second.y) < 1,
      `The narrow gallery should show two photos on its first row: ${JSON.stringify({ first, second })}`,
    );
    await gallery.getByText("0 Fotos ausgewählt", { exact: true }).waitFor();
    const chooseAlbum = gallery.getByRole("button", { name: "Zum Album hinzufügen", exact: true });
    const openImages = gallery.getByRole("button", { name: "In Bilder öffnen", exact: true });
    assert.ok(
      (await chooseAlbum.isDisabled()) && (await openImages.isDisabled()),
      "An empty selection must not fall back to all map photos",
    );
    await tiles.first().getByRole("checkbox").check();
    await page.keyboard.press("Escape");
    await gallery
      .getByRole("button", { name: "Fotos auswählen", exact: true })
      .and(page.locator(":focus"))
      .waitFor();
    await gallery.getByRole("button", { name: "Fotos auswählen", exact: true }).click();
    assert.equal(await gallery.locator("input:checked").count(), 0);
    const selected = [tiles.first(), tiles.nth(2)];
    for (const tile of selected) await tile.getByRole("checkbox").check();
    const expected = await Promise.all(
      selected.map(async (tile) => Number(await tile.getAttribute("data-image-id"))),
    );
    await gallery.getByText("2 Fotos ausgewählt", { exact: true }).waitFor();
    await screenshot(page, "kartengalerie-fotoauswahl-schmal");
    await chooseAlbum.click();
    const picker = page.getByRole("dialog", { name: "Zum Album hinzufügen" });
    await picker.getByLabel("Zielalbum", { exact: true }).selectOption("");
    await picker.getByLabel("Albumname", { exact: true }).fill("Gezielte Kartenauswahl");
    const [created] = await Promise.all([
      page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === "/api/albums" &&
          response.request().method() === "POST",
      ),
      picker.getByRole("button", { name: "Album erstellen", exact: true }).click(),
    ]);
    assert.ok(created.ok(), await created.text());
    createdId = (await created.json()).id;
    assert.deepEqual(
      created.request().postDataJSON().image_ids.sort(),
      expected.sort(),
      "An album must only receive the marked photos",
    );
    await picker.waitFor({ state: "hidden" });
    await chooseAlbum.and(page.locator(":focus")).waitFor();
    const filtered = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/images/search" &&
        response.request().method() === "POST" &&
        response.ok(),
    );
    await openImages.click();
    const transferred = await filtered;
    assert.deepEqual(transferred.request().postDataJSON().selection.image_ids.sort(), expected);
    assert.equal((await transferred.json()).total, 2, "In Bilder must show only the marked photos");
    await page.waitForURL("**/#/bilder/auswahl");
    console.log(
      `PASS map gallery at 320×568: 2 columns at y=${first.y}, Escape/focus, exact two-photo album and gallery transfer`,
    );
  } finally {
    if (createdId) await page.request.delete(`${apiBase}/albums/${createdId}`);
    await page.close();
  }
}

module.exports = async function mapFaceliftFlow(
  browser,
  errors,
  newPage,
  webBase,
  apiBase,
  screenshot = async () => {},
) {
  await checkExactMapPhotoSelection(browser, errors, newPage, webBase, apiBase, screenshot);
  await checkCompactMap(browser, errors, newPage, webBase, screenshot);
  await albumDraftAnnotationsFlow(browser, errors, newPage, webBase, apiBase);
  const page = await newPage(browser, 1212, 799, errors);
  let albumId;
  try {
    await page.addInitScript(() =>
      localStorage.setItem("face-manager:help-introduction-v1", "seen"),
    );
    await page.addInitScript(() => {
      const NativeEventSource = window.EventSource;
      window.EventSource = class extends NativeEventSource {
        constructor(url) {
          super(url);
          window.mapTestEvents = this;
        }
      };
    });
    const photosResponse = await page.request.get(
      `${apiBase}/map/images?west=-180&east=180&south=-90&north=90&limit=12`,
    );
    assert.ok(photosResponse.ok());
    const { items } = await photosResponse.json();
    assert.ok(items.length >= 12);
    await verifyPhotoMapRoute(
      page,
      webBase,
      items.find(({ captured_at }) => captured_at),
      screenshot,
    );
    await verifyPlaceJourneyScope(page, webBase);
    const created = await page.request.post(`${apiBase}/albums`, {
      data: {
        name: "Reiseroute im Verlaufstest",
        image_ids: items.map(({ id }) => id),
        journey: { from_date: "2025-01-01", to_date: "2025-12-31", detail: "trip" },
      },
    });
    assert.equal(created.status(), 201, await created.text());
    albumId = (await created.json()).id;

    const route = `#/weltkarte/album/${albumId}`;
    await page.goto(`${webBase}/${route}`);
    await page.getByRole("button", { name: "Zurück zum Album", exact: true }).click();
    await page.getByRole("button", { name: "Albumfilter entfernen", exact: true }).waitFor();
    const albumOriginId = await page.evaluate(() => history.state.faceManagerWorkspace.id);
    await page.getByRole("button", { name: "Auf Karte zeigen", exact: true }).click();
    await page.getByRole("button", { name: "Zurück zum Album", exact: true }).click();
    await page.waitForFunction(
      (id) => history.state?.faceManagerWorkspace?.id === id,
      albumOriginId,
    );
    await page.getByRole("button", { name: "Albumfilter entfernen", exact: true }).waitFor();
    await page.goto(`${webBase}/${route}`);
    const map = page.getByRole("group", { name: "Weltkarte mit Fotostandorten" });
    const locations = page.getByRole("button", { name: "Standorte", exact: true });
    const journey = page.getByRole("button", { name: "Verlauf", exact: true });
    const from = page.getByLabel("Von", { exact: true });
    await journey.and(page.locator("[aria-pressed=true]")).waitFor();
    assert.equal(await from.inputValue(), "01.01.2025");
    await locations.click();
    assert.equal(new URL(page.url()).hash, route);
    await page.getByRole("button", { name: "Filter zurücksetzen", exact: true }).click();
    await page.waitForFunction(() => location.hash === "#/weltkarte");
    assert.equal(await from.count(), 0);
    await page.getByRole("button", { name: "Zurück", exact: true }).click();
    await page.waitForFunction((hash) => location.hash === hash, route);
    await locations.and(page.locator("[aria-pressed=true]")).waitFor();
    assert.equal(await from.inputValue(), "01.01.2025");
    await page.getByRole("button", { name: "Zurück", exact: true }).click();
    await journey.and(page.locator("[aria-pressed=true]")).waitFor();
    assert.equal(new URL(page.url()).hash, route);
    await page.getByRole("button", { name: "Vorwärts", exact: true }).click();
    await locations.and(page.locator("[aria-pressed=true]")).waitFor();
    assert.equal(await from.inputValue(), "01.01.2025");
    await page
      .getByRole("navigation", { name: "Hauptnavigation" })
      .getByRole("link", { name: "Karte", exact: true })
      .click();
    await page.waitForFunction(() => location.hash === "#/weltkarte");
    await locations.and(page.locator("[aria-pressed=true]")).waitFor();
    assert.equal(await from.count(), 0);
    await page.reload();
    await locations.and(page.locator("[aria-pressed=true]")).waitFor();
    assert.equal(new URL(page.url()).hash, "#/weltkarte");
    await page.locator(".gps-map__marker").first().waitFor();
    const worldBox = await map.getAttribute("viewBox");
    await map.dispatchEvent("wheel", { deltaY: -120, cancelable: true, bubbles: true });
    assert.equal(await map.getAttribute("viewBox"), worldBox, "Plain wheel must keep map scale");
    const mapBounds = await map.boundingBox();
    await map.dispatchEvent("wheel", {
      ctrlKey: true,
      deltaY: -120,
      cancelable: true,
      bubbles: true,
      clientX: mapBounds.x + mapBounds.width * 0.7,
      clientY: mapBounds.y + mapBounds.height / 2,
    });
    await page.waitForFunction(
      (initial) => document.querySelector("[data-map-zoom]").getAttribute("viewBox") !== initial,
      worldBox,
    );
    const [left, , width] = (await map.getAttribute("viewBox")).split(" ").map(Number);
    assert.ok(
      Math.abs(left + 0.7 * width - 700) < 1,
      "Modified wheel must preserve the world point under the cursor",
    );
    await page.getByRole("button", { name: "Weltkarte anzeigen", exact: true }).click();
    const mapMarks = map.locator("[data-map-marker]");
    const firstMarker = mapMarks.first();
    await firstMarker.focus();
    assert.equal(
      await mapMarks.and(page.locator('[tabindex="0"]')).count(),
      1,
      "Map markers all entered the Tab order",
    );
    if ((await mapMarks.count()) > 1) {
      await firstMarker.press("End");
      assert.ok(await mapMarks.last().evaluate((element) => document.activeElement === element));
      await mapMarks.last().press("Home");
      assert.ok(await firstMarker.evaluate((element) => document.activeElement === element));
    }
    await screenshot(page, "kompakte-fotokarte");
    const mapTop = await map.evaluate((element) => Math.round(element.getBoundingClientRect().top));
    assert.ok(mapTop < 540, `The compact map starts at ${mapTop}px`);
    await checkMapRefresh(page);
    await verifyEmptyMapReset(page);

    const stops = items.slice(0, 11).map((image, index) => ({
      id: `review-${index}`,
      number: index + 1,
      section: 1,
      latitude: image.latitude,
      longitude: image.longitude,
      start: "2026-04-11T11:00:00",
      end: "2026-04-11T11:20:00",
      uncertain: false,
      image_ids: index ? [image.id] : [image.id, items[11].id],
      inferred_image_ids: index ? [] : [items[11].id],
    }));
    await page.route("**/api/map/journey**", (request) =>
      request.fulfill({
        json: {
          stops,
          connections: [],
          photo_count: 12,
          missing_location_count: 0,
          inferred_location_count: 1,
          missing_time_count: 0,
          uncertain_count: 0,
          indexing: false,
        },
      }),
    );
    await page.setViewportSize({ width: 1024, height: 768 });
    await journey.click();
    await setMapFilters(page, false);
    const stopList = page.getByRole("list", { name: "Chronologische Stopps" });
    const results = page.locator("#gps-map-results");
    const mapPanel = page.getByRole("region", { name: "Fotostandorte auf der Weltkarte" });
    const firstStop = stopList
      .getByRole("button", { name: /nach Aufnahmezeit zugeordnet/ })
      .first();
    await firstStop.waitFor();
    const canvas = await map.boundingBox();
    assert.ok(
      canvas && canvas.y <= 340 && canvas.height >= 292,
      `The laptop must show the map before the fold: ${JSON.stringify(canvas)}`,
    );
    const [mapBox, stopBox] = await Promise.all([mapPanel.boundingBox(), results.boundingBox()]);
    assert.ok(
      mapBox &&
        stopBox &&
        mapBox.x + mapBox.width <= stopBox.x &&
        Math.abs(mapBox.y - stopBox.y) <= 1,
      "The laptop layout must keep the map and chronological stops side by side",
    );
    await screenshot(page, "reiseroute-laptop");
    await firstStop.press("Enter");
    const provenance = (scope) => scope.getByText("Nach Aufnahmezeit zugeordnet", { exact: true });
    const sourceFitsTile = (element) => {
      const note = element.getBoundingClientRect();
      const tile = element.closest("button").getBoundingClientRect();
      return note.height > 0 && note.top >= tile.top && note.bottom <= tile.bottom;
    };
    await provenance(results).waitFor();
    assert.equal(await results.getByText("Reisen entdecken", { exact: true }).count(), 0);
    assert.equal(
      await results.getByRole("button", { name: "Verlauf in Bilder öffnen" }).count(),
      0,
    );
    assert.ok(
      await provenance(results).evaluate(sourceFitsTile),
      "Inferred photo provenance is clipped in results",
    );
    await openPhotoActions(page);
    await results.getByRole("button", { name: "Galerie öffnen", exact: true }).click();
    const gallery = page.getByRole("dialog", { name: "Fotos der Kartenauswahl" });
    assert.ok(
      await provenance(gallery).evaluate(sourceFitsTile),
      "Inferred photo provenance is clipped in map gallery",
    );
    await gallery.getByRole("button", { name: "Zurück zur Karte", exact: true }).click();

    await page.setViewportSize({ width: 768, height: 680 });
    const compactPanes = page.getByRole("group", { name: "Kartenansicht" });
    const mapPane = compactPanes.getByRole("button", { name: "Karte", exact: true });
    const stopsPane = compactPanes.getByRole("button", { name: "Stopps", exact: true });
    await stopsPane.click();
    await results
      .getByRole("button", { name: "Stopp auf Karte zeigen", exact: true })
      .press("Enter");
    await map.waitFor();
    await mapPane.and(page.locator(":focus")).waitFor();
    await page.setViewportSize({ width: 320, height: 680 });
    await stopsPane.click();
    await page.route("**/api/imports", (route) =>
      route.request().method() === "POST"
        ? route.fulfill({ status: 202, json: { id: "photobook-import-test", status: "queued" } })
        : route.continue(),
    );
    await page.getByRole("button", { name: "Bilder hinzufügen", exact: true }).click();
    const picker = page.getByRole("dialog", { name: "Bilderordner hinzufügen" });
    await picker
      .getByRole("textbox", { name: "Pfad zum Bilderordner" })
      .fill("/fixture/Reisefotos");
    await picker.getByRole("button", { name: "Ordner importieren", exact: true }).click();
    const notice = page.locator(".topbar-import-notice");
    await notice.waitFor();
    await page.getByRole("button", { name: "Aktionen", exact: true }).click();
    await page.getByRole("button", { name: "Fotobuchbild gestalten", exact: true }).click();
    const book = page.getByRole("dialog", { name: "Fotobuchbild erstellen" });
    await book.waitFor();
    const bookTitle = await book
      .getByRole("heading", { name: "Fotobuchbild erstellen", exact: true })
      .boundingBox();
    assert.ok(bookTitle?.width >= 180, "Photobook title is squeezed by the section menu");
    assert.ok(
      await notice.evaluate((element) => {
        const { x, y, width, height } = element.getBoundingClientRect();
        return Boolean(
          document.elementFromPoint(x + width / 2, y + height / 2)?.closest(".gps-album-overlay"),
        );
      }),
      "The import notice intercepts pointer input above the photobook dialog",
    );
    const preview = book.locator('.gps-album-dialog__preview[aria-busy="false"] img');
    await preview.waitFor();
    const design = book.getByRole("region", { name: "Fotobuchgestaltung", exact: true });
    const showDesign = book.getByRole("button", { name: "Gestaltung", exact: true });
    const showPreview = book.getByRole("button", { name: "Vorschau", exact: true });
    assert.ok(await design.isHidden());
    assert.ok(
      await book.evaluate((element) => {
        const preview = element.querySelector("img").getBoundingClientRect();
        return (
          preview.height >= 44 &&
          preview.bottom <= element.getBoundingClientRect().bottom &&
          element.clientWidth === element.scrollWidth
        );
      }),
      "The print preview does not fit in the initial narrow dialog",
    );
    const proof = book.getByRole("button", { name: "Vorschau in Originalgröße" });
    await proof.click();
    const enlarged = book.getByRole("region", { name: "Vergrößerte Vorschau" });
    await enlarged.and(page.locator(":focus")).waitFor();
    assert.ok(
      await enlarged.evaluate((el) => el.scrollWidth > el.clientWidth && el.scrollLeft > 0),
    );
    await enlarged.press("Escape");
    await proof.and(page.locator(":focus")).waitFor();
    assert.equal(await proof.getAttribute("aria-pressed"), "false");
    const exportPng = book
      .getByRole("group", { name: "Datei exportieren" })
      .getByRole("button", { name: "PNG speichern", exact: true });
    await showDesign.click();
    await design.waitFor();
    assert.equal(await showDesign.getAttribute("aria-pressed"), "true");
    assert.ok(await preview.isHidden());
    await book.getByLabel("Layout", { exact: true }).waitFor();
    assert.ok(
      await exportPng.evaluate((button) => {
        const bounds = button.getBoundingClientRect();
        return (
          document.elementFromPoint(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2) ===
          button
        );
      }),
      "The compact export action should remain reachable while editing",
    );
    await showPreview.click();
    await preview.waitFor();
    await screenshot(page, "druckvorschau-schmal");
    await showDesign.click();
    assert.equal(await book.getByLabel("Layout", { exact: true }).inputValue(), "map");
    const printFormat = book.getByLabel("Format", { exact: true });
    const originalFormat = await printFormat.inputValue();
    await printFormat.selectOption("book-spread");
    await showPreview.click();
    await book.getByText("560 × 210 mm · 300 dpi · 6614 × 2480 px").waitFor();
    await book.locator(".gps-album-dialog__fold-guide").waitFor();
    await page.waitForFunction(
      () => document.querySelector(".gps-album-dialog__preview img")?.naturalWidth === 6614,
    );
    const spread = await preview.evaluate((image) =>
      fetch(image.src).then((response) => response.text()),
    );
    assert.doesNotMatch(spread, /fold-guide|Falzzone/);
    await showDesign.click();
    await book.getByRole("checkbox", { name: "Falzzone anzeigen" }).uncheck();
    await showPreview.click();
    await book.locator(".gps-album-dialog__fold-guide").waitFor({ state: "detached" });
    await showDesign.click();
    await printFormat.selectOption(originalFormat);
    await book.getByLabel("Layout", { exact: true }).selectOption("list");
    await showPreview.click();
    await book.getByRole("button", { name: "Nächste Seite", exact: true }).click();
    const pages = book.getByRole("group", { name: "Fotobuchseiten" });
    await pages.getByText(/Seite 2 von /).waitFor();
    await verifyBrowserExports(page, book);
    await showDesign.click();
    const title = book.getByLabel("Titel", { exact: true });
    await title.fill("Geändertes Fotobuch");
    await showPreview.click();
    assert.ok(
      await pages.getByText(/Seite 2 von /).isVisible(),
      "Pagination disappeared while replacing the preview",
    );

    const discard = page.getByRole("dialog", { name: "Änderungen am Fotobuch verwerfen?" });
    await page.evaluate(() => history.back());
    await discard.waitFor();
    await discard.getByRole("button", { name: "Weiter bearbeiten", exact: true }).click();
    await showDesign.click();
    assert.equal(await title.inputValue(), "Geändertes Fotobuch");
    await page.keyboard.press("Escape");
    await discard.getByRole("button", { name: "Entwurf verwerfen", exact: true }).click();
    await book.waitFor({ state: "hidden" });
    await page
      .getByRole("button", { name: "Fotobuchbild gestalten", exact: true })
      .and(page.locator(":focus"))
      .waitFor();
    assert.equal(new URL(page.url()).hash, "#/weltkarte");
    await page
      .getByRole("button", { name: /^Aktivitäten/ })
      .first()
      .press("Enter");
    const activities = page.getByRole("region", { name: "Aktivitäten", exact: true });
    await activities.getByText("PNG-Download wurde gestartet.", { exact: true }).waitFor();
    await activities.getByText("ZIP-Download wurde gestartet.", { exact: true }).waitFor();
    await activities.getByRole("button", { name: "Aktivitäten schließen" }).click();
    await journey.and(page.locator("[aria-pressed=true]")).waitFor();
    await page.setViewportSize({ width: 1212, height: 799 });
    await verifyDraftSaveAndClose(page, webBase, apiBase, route, albumId);
    await verifyTravelDraftShortcut(page, webBase, apiBase);
    await verifySavedMapScope(page, webBase, apiBase);
    console.log(
      "PASS compact map, album history and reset, stable map refresh, visible provenance, narrow print preview and draft Back",
    );
  } finally {
    if (albumId) await page.request.delete(`${apiBase}/albums/${albumId}`);
    await page.close();
  }
};

async function verifyPhotoMapRoute(page, webBase, photo, screenshot) {
  assert.ok(photo);
  const route = `#/weltkarte/foto/${photo.id}`;
  await page.goto(`${webBase}/${route}`);
  await page.getByRole("button", { name: "In „Bilder“ öffnen", exact: true }).click();
  await page.locator(`[data-image-id="${photo.id}"] .image-gallery-card__open`).click();
  const gallery = page.getByRole("dialog");
  // The gallery looks up the location after a short debounce; wait for it before holding the next lookup back.
  await gallery.getByRole("button", { name: "Auf Karte zeigen", exact: true }).waitFor();
  let allowPhotoLocation;
  let photoFrame;
  const photoLocationReady = new Promise((resolve) => {
    allowPhotoLocation = resolve;
  });
  await page.route(
    "**/api/map/images/selection?limit=1",
    async (request) => {
      await photoLocationReady;
      await request.continue();
    },
    { times: 1 },
  );
  try {
    await gallery.getByRole("button", { name: "Auf Karte zeigen", exact: true }).click();
    await page.waitForFunction((hash) => location.hash === hash, route);
    await page.getByText("Aufnahmeort wird geladen …", { exact: true }).waitFor();
    photoFrame = await page.locator(".gps-map__canvas").boundingBox();
    assert.equal(
      await page
        .locator('#gps-map-results[aria-busy="true"] .gps-page__skeletons .loading-placeholder')
        .count(),
      6,
    );

    assert.equal(
      await page.getByRole("button", { name: "Reisen um den Aufnahmetag", exact: true }).count(),
      0,
    );
  } finally {
    allowPhotoLocation();
  }
  await page.getByText(`Aufnahmeort von ${photo.filename}`, { exact: true }).waitFor();
  const map = page.getByRole("group", { name: "Weltkarte mit Fotostandorten" });
  assert.deepEqual(
    await page.locator(".gps-map__canvas").boundingBox(),
    photoFrame,
    "The photo lookup moved the map",
  );
  const view = await map.getAttribute("viewBox");
  const [year, month, day] = photo.captured_at.slice(0, 10).split("-");
  assert.equal(
    await page.getByLabel("Von", { exact: true }).inputValue(),
    `${day}.${month}.${year}`,
  );
  await page.getByRole("button", { name: "Verlauf", exact: true }).click();
  await page.getByText("Fester Bereichsfilter", { exact: true }).waitFor();
  await page.getByRole("button", { name: "Standorte", exact: true }).click();
  await page
    .getByRole("region", { name: "Kartenkontext" })
    .getByText("Sichtbarer Kartenausschnitt", { exact: true })
    .waitFor();
  assert.equal(await map.getAttribute("viewBox"), view);
  await page.getByRole("button", { name: "Verlauf", exact: true }).click();
  await page.getByRole("button", { name: "Reisen um den Aufnahmetag", exact: true }).click();
  await page.getByText("Verlauf in allen Regionen", { exact: true }).waitFor();
  assert.notEqual(
    await page.getByLabel("Von", { exact: true }).inputValue(),
    `${day}.${month}.${year}`,
  );
  assert.equal(await page.locator("details.gps-map-trips").getAttribute("open"), "");
  await screenshot(page, "kartenreise-vom-foto");
  await page.getByRole("button", { name: "Zurück zum Foto", exact: true }).click();
  await gallery.getByRole("button", { name: "Auf Karte zeigen", exact: true }).waitFor();
  assert.equal(new URL(page.url()).hash, "#/bilder/auswahl");
  await gallery.getByRole("button", { name: "Galerie schließen", exact: true }).click();
  await page.goto(`${webBase}/${route}`);
  await page.getByText(`Aufnahmeort von ${photo.filename}`, { exact: true }).waitFor();
}

async function verifyPlaceJourneyScope(page, webBase) {
  await page.goto(`${webBase}/#/weltkarte`);
  const finder = page.getByRole("searchbox", { name: "Fotoorte suchen", exact: true });
  const canvas = page.locator(".gps-map__canvas");
  await canvas.waitFor();
  const initialFrame = await canvas.boundingBox();
  await finder.fill("05.07.2025");
  await finder.press("Enter");
  await page
    .getByRole("button", { name: "Zeitfilter entfernen: 05.07.2025", exact: true })
    .waitFor();
  assert.deepEqual(await canvas.boundingBox(), initialFrame, "The first date chip moved the map");
  await page.getByRole("button", { name: "Zeitfilter entfernen: 05.07.2025", exact: true }).click();
  await finder.click();
  const menu = page.getByRole("region", { name: "Kartensuche", exact: true });
  const menuBox = await menu.boundingBox();
  const fieldBox = await finder.boundingBox();
  assert.ok(
    Math.abs(menuBox.x - fieldBox.x) < 2 && Math.abs(menuBox.y - fieldBox.y - fieldBox.height) < 10,
    "Search suggestions must sit directly below the field",
  );
  const day = page.getByLabel("Aufnahmetag", { exact: true });
  assert.equal(await day.count(), 0);
  await menu.getByRole("button", { name: "Tag", exact: true }).click();
  assert.equal(await menu.locator(".gps-observed-places__main").count(), 0);
  await day.fill("2025-07-06");
  await day.press("Enter");
  await page.getByRole("button", { name: "Zeitfilter entfernen: 06.07.2025", exact: true }).click();
  let releaseJourney;
  const journeyGate = new Promise((resolve) => {
    releaseJourney = resolve;
  });
  await page.route(
    "**/api/map/journey?**",
    async (route) => {
      await journeyGate;
      await route.continue();
    },
    { times: 1 },
  );
  await finder.fill("Paris 2025");
  await menu
    .locator(".gps-observed-places__main")
    .filter({ hasText: /Paris.*2025/ })
    .first()
    .waitFor();
  try {
    await menu.getByRole("button", { name: "Reise", exact: true }).click();
    assert.equal(await menu.locator(".gps-observed-places__main").count(), 0);
    assert.equal(await finder.inputValue(), "Paris 2025");
    await finder.press("Enter");
    await page.getByText("Standortverlauf wird geladen …", { exact: true }).waitFor();
    assert.ok(
      await page
        .locator('#gps-map-results[aria-busy="true"] .gps-page__pending-stops .loading-placeholder')
        .first()
        .isVisible(),
    );
    assert.deepEqual(await canvas.boundingBox(), initialFrame, "Opening the journey moved the map");
  } finally {
    releaseJourney();
  }

  const trips = page.getByRole("searchbox", { name: "Reisen suchen", exact: true });
  await trips.waitFor();
  assert.equal(await trips.inputValue(), "Paris 2025");
  await page
    .getByText("Standortverlauf wird geladen …", { exact: true })
    .waitFor({ state: "hidden" });
  assert.deepEqual(await canvas.boundingBox(), initialFrame, "Journey totals moved the map");
  await page.getByRole("button", { name: "Standorte", exact: true }).click();
  await setMapFilters(page);
  await page.getByLabel("Zeitraum", { exact: true }).selectOption("year-2025");
  await page.getByRole("searchbox", { name: "Fotoorte suchen", exact: true }).click();
  await page.getByRole("searchbox", { name: "Fotoorte suchen" }).fill("Paris");
  const result = page.locator(".gps-observed-places__main").filter({ hasText: "Paris" });
  await result.waitFor();
  await finder.press("ArrowDown");
  await result.and(page.locator(":focus")).waitFor();
  await result.press("ArrowUp");
  await finder.and(page.locator(":focus")).waitFor();
  await finder.press("Escape");
  assert.equal(await finder.inputValue(), "");
  assert.ok(await menu.isVisible());
  await finder.press("Escape");
  await menu.waitFor({ state: "hidden" });
  await finder.press("ArrowDown");
  await menu.waitFor();
  await finder.fill("Paris");
  await result.waitFor();
  await finder.press("Enter");
  const mode = page.getByRole("group", { name: "Kartenmodus" });
  const showJourney = mode.getByRole("button", { name: "Verlauf", exact: true });
  assert.match(await showJourney.getAttribute("aria-description"), /Paris.*2025/);
  assert.equal(
    await page.getByRole("button", { name: "Verlauf in Paris", exact: true }).count(),
    0,
  );
  const journeyRequest = page.waitForRequest(
    (request) => new URL(request.url()).pathname === "/api/map/journey",
  );
  await showJourney.click();
  const paris = new URL((await journeyRequest).url()).searchParams;
  assert.equal(paris.get("from_date"), "2025-01-01");
  assert.equal(paris.get("to_date"), "2025-12-31");
  assert.ok(
    Number(paris.get("west")) < 2.36 &&
      Number(paris.get("east")) > 2.34 &&
      Number(paris.get("north")) > 48.84,
    "The selected area did not include Paris",
  );
  await page.getByText("Fester Bereichsfilter", { exact: true }).waitFor();
  assert.equal(await page.getByLabel("Zeitraum", { exact: true }).inputValue(), "year-2025");
  await page.getByRole("button", { name: "Reisen im Zeitraum (alle Orte)", exact: true }).click();
  await page.getByText("Verlauf in allen Regionen", { exact: true }).waitFor();
  assert.equal(await page.getByLabel("Zeitraum", { exact: true }).inputValue(), "year-2025");
  await page.getByRole("button", { name: "Zurück zum Verlauf in Paris", exact: true }).click();
  await page.getByText("Fester Bereichsfilter", { exact: true }).waitFor();
  await mode.getByRole("button", { name: "Standorte", exact: true }).click();
  await page
    .getByRole("button", { name: "Bereichsfilter entfernen: Paris", exact: true })
    .waitFor();
}

async function verifyEmptyMapReset(page) {
  await openMapPosition(page);
  const viewport = page.getByLabel("Kartenausschnitt", { exact: true });
  const period = page.getByLabel("Zeitraum", { exact: true });
  await viewport.selectOption("Afrika");
  await setMapFilters(page);
  await period.selectOption("year-2024");
  await page.getByRole("button", { name: "Weltweit suchen", exact: true }).click();
  assert.equal(await viewport.inputValue(), "Welt");
  assert.equal(await period.inputValue(), "year-2024");
  await openMapPosition(page);
  await viewport.selectOption("Afrika");
  await page.getByRole("button", { name: "Alle Standorte anzeigen", exact: true }).click();
  assert.equal(await viewport.inputValue(), "Welt");
  assert.equal(await period.inputValue(), "all");
  await page.locator("#gps-map-results .gps-page__photo").first().waitFor();
}

async function verifyTravelDraftShortcut(page, webBase, apiBase) {
  await page.goto(`${webBase}/#/weltkarte`);
  await page.getByRole("button", { name: "Verlauf", exact: true }).click();
  const openedSelection = page.waitForResponse(
    (response) => response.url().endsWith("/api/albums/photo-selection") && response.ok(),
  );
  await page
    .locator("#gps-map-results")
    .getByRole("button", { name: "Reisealbum erstellen", exact: true })
    .click();
  const photoSnapshot = await (await openedSelection).json();
  assert.ok(photoSnapshot.image_ids.length > 0);
  const picker = page.getByRole("dialog", { name: "Reisealbum erstellen" });
  const name = "Reisealbum mit gespeichertem Entwurf";
  await picker.getByLabel("Albumname", { exact: true }).fill(name);
  const created = page.waitForResponse(
    (response) => response.url().endsWith("/api/albums") && response.request().method() === "POST",
  );
  await picker.getByRole("button", { name: "Reisealbum erstellen", exact: true }).click();
  const saved = await created;
  const request = saved.request().postDataJSON();
  assert.deepEqual(request.image_ids, photoSnapshot.image_ids);
  assert.equal(request.expected_library_id, photoSnapshot.expected_library_id);
  assert.equal(request.selection, undefined);
  const { id } = await saved.json();
  try {
    const shortcut = page.getByRole("button", {
      name: "Zum Fotobuch des Reisealbums",
      exact: true,
    });
    const book = page.getByRole("dialog", { name: "Fotobuchbild erstellen" });
    await shortcut.click();
    await book.locator(".gps-album-dialog__preview img").waitFor();
    await book.getByRole("button", { name: "Zum Gestaltungsabschnitt springen" }).click();
    await book.getByRole("button", { name: "Ausschnitt", exact: true }).click();
    await book
      .getByRole("heading", { name: "Ausschnitt", exact: true })
      .and(page.locator(":focus"))
      .waitFor();
    await book.getByLabel("Titel", { exact: true }).fill("Individueller Entwurf der Reise");
    await book.getByRole("button", { name: "Schließen", exact: true }).click();
    await page
      .getByRole("button", { name: "Entwurf speichern und schließen", exact: true })
      .click();
    await book.waitFor({ state: "hidden" });
    await shortcut.click();
    assert.equal(
      await book.getByLabel("Titel", { exact: true }).inputValue(),
      "Individueller Entwurf der Reise",
    );
    await book.getByText("Entwurf im Album gespeichert.", { exact: true }).waitFor();
    assert.equal(
      await book
        .getByRole("button", { name: "Entwurf im Album speichern", exact: true })
        .isEnabled(),
      false,
    );
    await book.getByRole("button", { name: "Schließen", exact: true }).click();
  } finally {
    if (id) await page.request.delete(`${apiBase}/albums/${id}`);
  }
}

async function verifySavedMapScope(page, webBase, apiBase) {
  const findPhoto = async (bounds) => {
    const response = await page.request.get(
      `${apiBase}/map/images?${new URLSearchParams({ ...bounds, limit: 1 })}`,
    );
    assert.ok(response.ok(), await response.text());
    const { items } = await response.json();
    assert.ok(items.length, "The map fixture must have a photo in each test continent");
    return items[0];
  };
  const [northAmerica, europe] = await Promise.all([
    findPhoto({ west: -145, east: -55, south: 18, north: 62 }),
    findPhoto({ west: -16, east: 34, south: 40, north: 72 }),
  ]);
  const name = "Ausschnitt aus zwei Kontinenten";
  const catalogue = await (await page.request.get(`${apiBase}/albums`)).json();
  const albumList = (url) => url.pathname === "/api/albums";
  const serveStaleList = (request) => request.fulfill({ json: catalogue });
  await page.route(albumList, serveStaleList);
  const response = await page.request.post(`${apiBase}/albums`, {
    data: { name, image_ids: [northAmerica.id, europe.id] },
  });
  assert.equal(response.status(), 201, await response.text());
  const { id } = await response.json();
  try {
    const hash = `#/weltkarte/album/${id}`;
    const albumDetail = (url) => url.pathname === `/api/albums/${id}`;
    let albumUnavailable = true;
    let releaseAlbum;
    const albumGate = new Promise((resolve) => {
      releaseAlbum = resolve;
    });
    await page.route(albumDetail, async (request) =>
      albumUnavailable
        ? request.fulfill({
            status: 503,
            json: { detail: "Album vorübergehend nicht erreichbar." },
          })
        : albumGate.then(() => request.continue()),
    );
    await page.goto(`${webBase}/?stale-album-catalogue=1${hash}`);
    const loadError = page
      .getByRole("alert")
      .filter({ hasText: "Album vorübergehend nicht erreichbar." });
    await loadError.waitFor();
    assert.equal(
      new URL(page.url()).hash,
      hash,
      "A temporary album lookup failure discarded the direct link",
    );
    albumUnavailable = false;
    let albumFrame;
    try {
      await loadError.getByRole("button", { name: "Erneut versuchen", exact: true }).click();
      await page.getByText("Album wird geladen …", { exact: true }).waitFor();
      albumFrame = await page.locator(".gps-map__canvas").boundingBox();
    } finally {
      releaseAlbum();
    }
    await page
      .getByRole("button", { name: `Albumfilter entfernen: ${name}`, exact: true })
      .waitFor();
    assert.equal(
      new URL(page.url()).hash,
      hash,
      "The old album catalogue discarded a newly saved album link",
    );
    assert.deepEqual(
      await page.locator(".gps-map__canvas").boundingBox(),
      albumFrame,
      "Loading the album changed the map position",
    );
    await page.unroute(albumList, serveStaleList);
    await openMapPosition(page);
    await page.getByLabel("Kartenausschnitt", { exact: true }).selectOption("Nordamerika");
    await page.locator("#gps-map-results").getByText("1 Foto", { exact: true }).waitFor();
    const journeyRequest = page.waitForRequest(
      (request) => new URL(request.url()).pathname === "/api/map/journey",
    );
    await page.getByRole("button", { name: "Verlauf", exact: true }).click();
    const albumScope = new URL((await journeyRequest).url()).searchParams;
    assert.equal(albumScope.get("album_id"), String(id));
    assert.ok(
      albumScope.has("east") && Number(albumScope.get("east")) < 0,
      "Journey should stay in the visible North American viewport",
    );
    await page.getByRole("button", { name: "Standorte", exact: true }).click();
    await page.locator("#gps-map-results").getByText("1 Foto", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Fotobuchbild gestalten", exact: true }).click();
    const book = page.getByRole("dialog", { name: "Fotobuchbild erstellen" });
    await book.getByText("1 Foto im Kartenausschnitt", { exact: true }).waitFor();
    await book.getByLabel("Titel", { exact: true }).fill("Nordamerika");
    await book.getByRole("button", { name: "Schließen", exact: true }).click();
    await page
      .getByRole("button", { name: "Entwurf speichern und schließen", exact: true })
      .click();
    await book.waitFor({ state: "hidden" });
    await page.getByRole("link", { name: "Alben", exact: true }).click();
    await page
      .getByRole("button", { name: `Fotobuchentwurf öffnen · ${name}`, exact: true })
      .click();
    await book.getByText("1 Foto im Kartenausschnitt", { exact: true }).waitFor();
    assert.equal(await book.getByLabel("Titel", { exact: true }).inputValue(), "Nordamerika");
    const saved = await page.request.get(`${apiBase}/albums/${id}`);
    assert.ok(saved.ok());
    const { layout_draft: draft } = await saved.json();
    assert.equal(draft.source.hasSelection, false);
    assert.ok(
      draft.source.bounds.west < northAmerica.longitude &&
        northAmerica.longitude < draft.source.bounds.east,
    );
    assert.ok(europe.longitude > draft.source.bounds.east);
    await book.getByRole("button", { name: "Schließen", exact: true }).click();
  } finally {
    await page.unroute(albumList, serveStaleList);
    await page.request.delete(`${apiBase}/albums/${id}`);
  }
}

async function verifyDraftSaveAndClose(page, webBase, apiBase, albumRoute, albumId) {
  const draftRoute = `${albumRoute}/entwurf`;
  await page.goto(`${webBase}/${draftRoute}`);
  await page
    .getByText("In diesem Album ist kein Fotobuchentwurf mehr gespeichert.", { exact: true })
    .waitFor();
  await page.waitForURL(`**/${albumRoute}`);
  await page.getByRole("button", { name: "Fotobuchbild gestalten", exact: true }).click();
  const book = page.getByRole("dialog", { name: "Fotobuchbild erstellen" });
  await page.evaluate(() => {
    window.pywebview = { api: { save_album_png: async () => ({ status: "saved" }) } };
  });
  const title = "Gespeichertes Reisebuch";
  await book.getByLabel("Titel", { exact: true }).fill(title);
  const draft = book.getByRole("region", { name: "Entwurf im Album" });
  await draft.getByRole("button", { name: "Entwurf im Album speichern", exact: true }).waitFor();
  await book
    .getByRole("group", { name: "Datei exportieren" })
    .getByRole("button", { name: "PNG speichern", exact: true })
    .click();
  await book.getByText("PNG gespeichert.", { exact: true }).waitFor();
  await draft
    .getByText("Änderungen am Entwurf sind noch nicht gespeichert.", { exact: true })
    .waitFor();
  await book.getByRole("button", { name: "Schließen", exact: true }).click();
  const unsaved = page.getByRole("dialog", { name: "Ungespeicherte Änderungen am Fotobuch" });
  const save = unsaved.getByRole("button", { name: "Entwurf speichern und schließen" });
  await unsaved
    .getByText("Bereits exportierte Dateien bleiben erhalten.", { exact: true })
    .waitFor();

  const pattern = `**/api/albums/${albumId}`;
  const rejectSave = (route) =>
    route.fulfill({ status: 409, json: { detail: "Speichern im Test fehlgeschlagen." } });
  await page.route(pattern, rejectSave, { times: 1 });
  await save.click();
  await unsaved
    .getByRole("alert")
    .getByText("Speichern im Test fehlgeschlagen.", { exact: true })
    .waitFor();
  await save.click();
  await unsaved.waitFor({ state: "hidden" });
  await book.waitFor({ state: "hidden" });
  const response = await page.request.get(`${apiBase}/albums/${albumId}`);
  assert.ok(response.ok());
  const album = await response.json();
  assert.equal(album.layout_draft.title, title);

  const activities = page.getByRole("region", { name: "Aktivitäten", exact: true });
  const openActivities = () => page.locator(".activity-center__trigger").click();
  const closeActivities = () =>
    activities.getByRole("button", { name: "Aktivitäten schließen", exact: true }).click();
  await openActivities();
  const albumLink = activities.getByRole("link", { name: "Karte zum Album öffnen", exact: true });
  assert.equal(await albumLink.getAttribute("href"), albumRoute);
  await closeActivities();

  await page.getByRole("link", { name: "Bilder", exact: true }).click();
  await page.locator(".topbar-import-notice").waitFor({ state: "hidden" });
  await page.getByRole("button", { name: "Albumfilter", exact: true }).click();
  const library = page.getByRole("dialog", { name: "Fotoalben" });
  await library.getByText("Reise · 12 Fotos · 01.01.2025 – 31.12.2025", { exact: true }).waitFor();
  assert.equal(await library.getByRole("button", { name: /Fotobuchentwurf öffnen/ }).count(), 0);
  await page.keyboard.press("Escape");
  await page.getByRole("link", { name: "Alben", exact: true }).click();
  await page
    .getByRole("button", { name: `Fotobuchentwurf öffnen · ${album.name}`, exact: true })
    .click();
  await book.waitFor();
  assert.equal(await book.getByLabel("Titel", { exact: true }).inputValue(), title);
  await book
    .getByRole("group", { name: "Datei exportieren" })
    .getByRole("button", { name: "PNG speichern", exact: true })
    .click();
  await book.getByText("PNG gespeichert.", { exact: true }).waitFor();
  await book.getByRole("button", { name: "Schließen", exact: true }).click();
  await book.waitFor({ state: "hidden" });

  await openActivities();
  const draftLink = activities.getByRole("link", {
    name: "Gespeicherten Entwurf öffnen",
    exact: true,
  });
  assert.equal(await draftLink.getAttribute("href"), draftRoute);
  await draftLink.click();
  await book.waitFor();
  assert.equal(await book.getByLabel("Titel", { exact: true }).inputValue(), title);
  await book.getByRole("button", { name: "Schließen", exact: true }).click();
  await book.waitFor({ state: "hidden" });
}

async function verifyBrowserExports(page, book) {
  const pngDownload = page.waitForEvent("download");
  await book.getByRole("button", { name: "Diese Seite als PNG speichern", exact: true }).click();
  const png = await pngDownload;
  await book.getByText("PNG-Download wurde gestartet.", { exact: true }).waitFor();
  assert.match(png.suggestedFilename(), /-02\.png$/);
  assert.equal((await readFile(await png.path())).readUInt32BE(0), 0x89504e47);

  const zipDownload = page.waitForEvent("download", { timeout: 45_000 });
  await book.getByRole("button", { name: "Alle Seiten als ZIP speichern", exact: true }).click();
  const zip = await zipDownload;
  await book.getByText("ZIP-Download wurde gestartet.", { exact: true }).waitFor();
  assert.match(zip.suggestedFilename(), /\.zip$/);
  assert.equal((await readFile(await zip.path())).readUInt32BE(0), 0x504b0304);
}

async function checkCompactMap(browser, errors, newPage, webBase, screenshot) {
  const page = await newPage(browser, 320, 760, errors, { isMobile: true, hasTouch: true });
  try {
    await page.addInitScript(() =>
      localStorage.setItem("face-manager:help-introduction-v1", "seen"),
    );
    await page.goto(`${webBase}/#/weltkarte`);
    const panes = page.getByRole("group", { name: "Kartenansicht" });
    const mapButton = panes.getByRole("button", { name: "Karte", exact: true });
    const photoButton = panes.getByRole("button", { name: "Fotos", exact: true });
    const filters = page.getByRole("button", { name: "Kartenfilter", exact: true });
    const selection = page.getByRole("button", { name: "Aktionen", exact: true });
    const map = page.getByRole("group", { name: "Weltkarte mit Fotostandorten" });
    const results = page.locator("#gps-map-results");
    await map.waitFor();
    await page.locator('.gps-map__preview[opacity="1"]').first().waitFor();
    await page.getByRole("button", { name: "Alle Fototreffer anzeigen" }).click();
    await results.waitFor();
    await mapButton.click();
    await map.waitFor();
    await page
      .locator(".gps-page__selection-scope")
      .filter({ hasText: /Sichtbarer Kartenausschnitt/ })
      .waitFor();
    assert.equal(await mapButton.getAttribute("aria-pressed"), "true");
    assert.equal(await results.isHidden(), true);
    assert.equal(await filters.getAttribute("aria-expanded"), "false");
    assert.equal(await selection.getAttribute("aria-expanded"), "false");
    const journeyMode = page.getByRole("button", { name: "Verlauf", exact: true });
    assert.equal(await journeyMode.count(), 1);
    assert.ok((await journeyMode.boundingBox()).height >= 44);
    const wideFont = await page.addStyleTag({
      content: '.gps-page { font-family: "DejaVu Sans Mono", monospace; }',
    });
    const frame = await map.boundingBox();
    const viewport = page.viewportSize();
    assert.ok(
      frame && frame.height <= frame.width * 0.56,
      "A compact world map should keep nearly the same proportions as the desktop projection",
    );
    if (
      !frame ||
      frame.x < 0 ||
      frame.y < 0 ||
      frame.x + frame.width > viewport.width ||
      frame.y + frame.height > viewport.height
    ) {
      const layout = await page.evaluate(() =>
        Object.fromEntries(
          [
            ".sidebar",
            ".workspace-header",
            ".topbar",
            ".page-content",
            ".gps-page__header",
            ".gps-page__workspace-controls",
            ".gps-page__query-controls",
            ".gps-page__current-selection",
            ".gps-page__map-head",
            ".gps-page__map-actions",
            ".gps-map__controls",
          ].map((selector) => {
            const element = document.querySelector(selector);
            const rect = element?.getBoundingClientRect();
            return [
              selector,
              rect
                ? { y: rect.y, height: rect.height, font: getComputedStyle(element).fontFamily }
                : null,
            ];
          }),
        ),
      );
      assert.fail(
        `The map does not fit in the initial compact workspace: ${JSON.stringify({ frame, viewport, layout })}`,
      );
    }
    await wideFont.evaluate((element) => element.remove());
    await page.setViewportSize({ width: 320, height: 568 });
    const visiblePixels = (locator) =>
      locator.evaluate((element) => {
        const bounds = element.getBoundingClientRect();
        return Math.min(innerHeight, bounds.bottom) - Math.max(0, bounds.top);
      });
    assert.ok((await visiblePixels(map)) >= 44, "The map should appear before scrolling");
    await photoButton.click();
    const photo = results.locator(".gps-page__photo").first();
    await photo.waitFor();
    assert.ok(
      (await visiblePixels(photo)) >= 44,
      "The selected results should show a photo before scrolling",
    );
    await mapButton.click();
    await screenshot(page, "fotokarte-schmal");
    const beforeSelection = await map.boundingBox();
    await selection.click();
    const selectionBook = page.getByRole("button", { name: "Fotobuchbild gestalten", exact: true });
    await selectionBook.waitFor();
    assert.equal(
      await page.getByRole("button", { name: "Verlauf anzeigen", exact: true }).count(),
      0,
    );
    assert.deepEqual(await map.boundingBox(), beforeSelection, "Selection tools moved the map");
    await selectionBook.press("Escape");
    await selection.and(page.locator(":focus")).waitFor();
    await page.setViewportSize({ width: 320, height: 760 });
    const beforeFilters = await map.boundingBox();
    const directSearch = page.getByRole("button", { name: "Fotoorte suchen", exact: true });
    for (const tool of [directSearch, filters, selection]) {
      const icon = await tool.locator("svg").boundingBox();
      const bounds = await tool.boundingBox();
      assert.ok(
        icon?.width && bounds?.width >= 44 && bounds?.height >= 44,
        "Compact map tools need visible icons and touch targets",
      );
    }
    await directSearch.press("Enter");
    const placeField = page.getByRole("searchbox", { name: "Fotoorte suchen" });
    await placeField.and(page.locator(":focus")).waitFor();
    assert.deepEqual(await map.boundingBox(), beforeFilters, "Direct search moved the map");
    assert.equal(await filters.getAttribute("aria-expanded"), "false");
    await placeField.fill("Berlin");
    await page.getByRole("button", { name: /Fotoorte suchen .*Suche leeren/ }).click();
    assert.equal(await placeField.inputValue(), "");
    await placeField.press("Escape");
    await directSearch.and(page.locator(":focus")).waitFor();
    await filters.click();
    const filterPanel = page.getByRole("region", { name: "Kartenfilter" });
    await filterPanel.waitFor();
    assert.deepEqual(await map.boundingBox(), beforeFilters, "Filters moved the map");
    assert.equal(
      await filterPanel.getByRole("searchbox").count(),
      0,
      "Filters duplicate the place search",
    );
    await filterPanel.press("Escape");
    await filters.and(page.locator(":focus")).waitFor();
    await filterPanel.waitFor({ state: "hidden" });

    await filters.click();
    const compactPeriod = filterPanel.getByRole("combobox", { name: "Zeitraum", exact: true });
    await compactPeriod.selectOption("last-year");
    await filterPanel.getByRole("button", { name: "Fertig", exact: true }).click();
    await filters.and(page.locator(":focus")).waitFor();
    assert.equal(await filters.getAttribute("aria-describedby"), "gps-map-active-filters");
    assert.match(await filters.innerText(), /Kartenfilter\s*\(1\)/);
    await photoButton.click();
    await mapButton.click();
    await filters.click();
    assert.equal(
      await compactPeriod.inputValue(),
      "last-year",
      "Switching panes must keep the active date filter",
    );
    await compactPeriod.selectOption("all");
    await filterPanel.getByRole("button", { name: "Fertig", exact: true }).click();

    const moveMap = page.getByRole("button", { name: "Karte positionieren", exact: true });
    const positioning = page.getByRole("group", { name: "Karte positionieren", exact: true });
    const beforeTools = await map.boundingBox();
    const mapViewport = positioning.getByLabel("Kartenausschnitt", { exact: true });
    const country = positioning.getByLabel("Land auf Karte finden", { exact: true });
    await mapViewport.waitFor({ state: "hidden" });
    await moveMap.press("Enter");
    await country.waitFor();
    await mapViewport.selectOption("Europa");
    assert.equal(
      await map.locator(".gps-map__selection").count(),
      0,
      "Positioning should not activate an area filter",
    );
    await mapViewport.selectOption("Welt");
    await country.press("Escape");
    await moveMap.and(page.locator(":focus")).waitFor();
    assert.deepEqual(await map.boundingBox(), beforeTools, "Positioning moved the canvas");
    const display = page.getByRole("button", { name: "Kartendarstellung", exact: true });
    await display.press("Enter");
    const styles = page.getByRole("group", { name: "Kartenstil", exact: true });
    await styles.waitFor();
    assert.deepEqual(await map.boundingBox(), beforeTools, "Map style choices moved the canvas");
    assert.equal(await styles.getByRole("button").count(), 3);
    await styles.getByRole("button").first().press("Escape");
    await display.and(page.locator(":focus")).waitFor();

    const mapControls = page.getByRole("group", { name: "Kartensteuerung" });
    const resetMap = mapControls.getByRole("button", { name: "Weltkarte anzeigen" });
    await mapControls.getByRole("button", { name: "Vergrößern" }).click();
    await verifyGestureFrames(map);
    await resetMap.click();
    const touch = await page.context().newCDPSession(page);
    await verifyPinch(page, map, touch);
    assert.equal(
      await mapButton.getAttribute("aria-pressed"),
      "true",
      "Pinching activated a map marker",
    );
    await resetMap.click();

    await page.getByRole("button", { name: "Bereich zeichnen", exact: true }).click();
    await verifyPinch(page, map, touch);
    assert.equal(
      await map.locator(".gps-map__selection").count(),
      0,
      "Pinching selected a photo area",
    );
    const zoomedFrame = await map.boundingBox();
    const contact = (x, y) => [
      {
        id: 3,
        x: zoomedFrame.x + x * zoomedFrame.width,
        y: zoomedFrame.y + y * zoomedFrame.height,
      },
    ];
    await touch.send("Input.dispatchTouchEvent", {
      type: "touchStart",
      touchPoints: contact(0.2, 0.25),
    });
    await touch.send("Input.dispatchTouchEvent", {
      type: "touchMove",
      touchPoints: contact(0.8, 0.75),
    });
    await touch.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    await map.locator(".gps-map__selection").waitFor();
    await page.getByRole("button", { name: "Fixierung lösen", exact: true }).click();
    await resetMap.click();
    await touch.detach();

    const pan = moveMap;
    const east = mapControls.getByRole("button", { name: "Nach Osten verschieben" });
    assert.equal(await east.count(), 0);
    await mapControls.getByRole("button", { name: "Vergrößern" }).click();
    const zoomed = await map.getAttribute("viewBox");
    await pan.click();
    await east.press("Enter");
    assert.notEqual(await map.getAttribute("viewBox"), zoomed);
    await pan.click();
    await resetMap.click();
    const activeMarker = map.locator("[data-map-marker]").first();
    await activeMarker.waitFor();

    await filters.click();
    const period = page.getByLabel("Zeitraum", { exact: true });
    await period.selectOption("custom");
    const from = page.getByLabel("Von", { exact: true });
    await from.waitFor();
    await from.press("Escape");
    assert.equal(await filters.getAttribute("aria-expanded"), "false");
    assert.ok(await filters.evaluate((element) => document.activeElement === element));
    await filters.click();
    assert.equal(
      await from.isVisible(),
      false,
      "Closing filters should cancel the pending date range",
    );
    await period.selectOption("custom");
    await from.fill("31.02.2025");
    await from.press("Enter");
    await page
      .getByText("Bis zur Korrektur gilt der letzte gültige Zeitraum.", { exact: false })
      .waitFor();
    await activeMarker.waitFor();
    await from.press("Escape");
    await filters.and(page.locator(":focus")).waitFor();
    await filters.click();
    await period.selectOption("all");
    await filters.click();

    await photoButton.click();
    await results.getByText("85 Fotos", { exact: true }).waitFor();
    assert.equal(await map.count(), 0);
    await screenshot(page, "kartenfotos-schmal");
    const scroller = page.locator(".page-pane--active .page-content");
    const scroll = await scroller.evaluate((element) => {
      element.scrollTop = 300;
      return element.scrollTop;
    });
    assert.ok(scroll > 150);
    await mapButton.click();
    await map.waitFor();
    await photoButton.click();
    await results.waitFor();
    assert.equal(await scroller.evaluate((element) => element.scrollTop), scroll);

    await mapButton.click();
    const marker = page.locator(".gps-map__marker").first();
    await marker.press("Enter");
    await results.waitFor();
    assert.equal(await photoButton.getAttribute("aria-pressed"), "true");
    assert.ok(
      await results.evaluate((element) => document.activeElement === element),
      "A marker did not transfer focus to its photos",
    );
    assert.equal(await scroller.evaluate((element) => element.scrollTop), 0);
    await openPhotoActions(page);
    await page
      .getByRole("button", { name: "Fotoorte auf Karte zeigen", exact: true })
      .press("Enter");
    await map.waitFor();
    await mapButton.and(page.locator(":focus")).waitFor();
    await photoButton.click();
    await page.setViewportSize({ width: 768, height: 600 });
    await panes.waitFor();
    assert.equal(await photoButton.getAttribute("aria-pressed"), "true");
    assert.ok(await results.isVisible());
    await mapButton.click();
    await page.locator(".gps-map__marker").first().tap();
    await results.waitFor();
    await page.route(
      (url) => /^\/api\/images\/\d+\/thumbnail$/.test(url.pathname),
      (route) => route.fulfill({ status: 503 }),
    );
    await page.reload();
    await photoButton.click();
    const unavailablePreview = results
      .locator(".gps-page__photo")
      .filter({ hasText: "Vorschau nicht verfügbar" })
      .first();
    await unavailablePreview.waitFor();
    assert.ok(
      await unavailablePreview.isEnabled(),
      "An unavailable preview blocked the photo action",
    );
    console.log(
      "PASS compact map: two-finger zoom, date filters, unavailable previews, photo scroll and marker shortcut",
    );
  } finally {
    await page.close();
  }
}

async function verifyGestureFrames(map) {
  const result = await map.evaluate(async (svg) => {
    const flush = () => new Promise((resolve) => setTimeout(resolve, 15));
    const frame = svg.getBoundingClientRect();
    const frames = new Map();
    const request = window.requestAnimationFrame;
    const cancel = window.cancelAnimationFrame;
    const capture = svg.setPointerCapture;
    const readView = () => svg.getAttribute("viewBox").split(" ").map(Number);

    let frameId = 0;
    window.requestAnimationFrame = (callback) => {
      frames.set(++frameId, callback);
      return frameId;
    };
    window.cancelAnimationFrame = (id) => frames.delete(id);
    svg.setPointerCapture = () => {}; // Synthetic pointers have no native capture.
    const pointer = (type, x, id = 1, pointerType = "mouse") =>
      svg.dispatchEvent(
        new PointerEvent(type, {
          bubbles: true,
          clientX: frame.x + x * frame.width,
          clientY: frame.y + frame.height / 2,
          pointerId: id,
          pointerType,
          button: 0,
        }),
      );
    try {
      const initial = readView();
      pointer("pointerdown", 0.5);
      pointer("pointermove", 0.54);
      await flush();
      pointer("pointermove", 0.57);
      await flush();
      const beforeFrame = readView();
      const frameCount = frames.size;
      for (const [id, callback] of [...frames]) {
        frames.delete(id);
        callback(performance.now());
      }
      await flush();
      const preview = readView();

      pointer("pointermove", 0.58);
      pointer("pointerup", 0.62);
      await flush();
      const pan = readView();
      const afterPanFrames = frames.size;

      pointer("pointerdown", 0.5);
      pointer("pointermove", 0.54);
      pointer("pointercancel", 0.54);
      await flush();
      const afterCancelFrames = frames.size;
      const afterCancel = readView();

      pointer("pointerdown", 0.35, 2, "touch");
      pointer("pointerdown", 0.65, 3, "touch");
      pointer("pointermove", 0.74, 3, "touch");
      await flush();
      const beforePinch = readView();
      const pinchFrames = frames.size;
      pointer("pointerup", 0.8, 3, "touch");
      await flush();
      return {
        initial,
        beforeFrame,
        frameCount,
        preview,
        pan,
        afterPanFrames,
        afterCancelFrames,
        afterCancel,
        beforePinch,
        pinchFrames,
        pinch: readView(),
        afterPinchFrames: frames.size,
      };
    } finally {
      window.requestAnimationFrame = request;
      window.cancelAnimationFrame = cancel;
      svg.setPointerCapture = capture;
      frames.forEach((callback) => request(callback));
    }
  });
  assert.equal(result.frameCount, 1, "Pan bursts should schedule a single preview frame");
  assert.deepEqual(result.beforeFrame, result.initial);
  assert.ok(
    Math.abs((result.initial[0] - result.preview[0]) / result.initial[2] - 0.07) < 0.005,
    "The preview must use the newest point in the frame",
  );
  assert.ok(
    Math.abs((result.initial[0] - result.pan[0]) / result.initial[2] - 0.12) < 0.005,
    "Releasing the pointer must commit its position before a pending frame",
  );
  assert.equal(result.afterPanFrames, 0);
  assert.equal(result.afterCancelFrames, 0);
  assert.deepEqual(result.afterCancel, result.pan);
  assert.equal(result.pinchFrames, 1);
  assert.deepEqual(result.beforePinch, result.pan);
  assert.ok(
    Math.abs(result.pinch[2] / result.pan[2] - 2 / 3) < 0.005,
    "Pinch release must commit the last contact positions",
  );
  assert.equal(result.afterPinchFrames, 0);
}

async function verifyPinch(page, map, touch) {
  await map.scrollIntoViewIfNeeded();
  const frame = await map.boundingBox();
  const width = Number((await map.getAttribute("viewBox")).split(" ")[2]);
  const contacts = (halfWidth) =>
    [1, 2].map((id) => ({
      id,
      x: frame.x + frame.width * 0.58 + (id === 1 ? -halfWidth : halfWidth),
      y: frame.y + frame.height / 2,
    }));
  await touch.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: contacts(28) });
  await touch.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: contacts(59) });
  await page.waitForFunction(
    (originalWidth) =>
      Number(document.querySelector(".gps-map__svg").getAttribute("viewBox").split(" ")[2]) <
      originalWidth * 0.6,
    width,
  );
  await touch.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await page.waitForFunction(
    (originalWidth) =>
      Number(document.querySelector(".gps-map__svg").getAttribute("viewBox").split(" ")[2]) <
      originalWidth * 0.6,
    width,
  );
}

async function checkMapRefresh(page) {
  const observedPlaces = (url) => url.pathname === "/api/map/observed-places";
  const secondPlacePage = (url) => observedPlaces(url) && url.searchParams.get("offset") === "300";
  let refreshing = false;
  let releaseInitialPlaces;
  const initialPlacesGate = new Promise((resolve) => {
    releaseInitialPlaces = resolve;
  });
  let releasePlaces;
  const placesGate = new Promise((resolve) => {
    releasePlaces = resolve;
  });
  const servePlaces = async (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.has("from_date"))
      return route.fulfill({ json: { places: [], next_offset: null } });
    if (secondPlacePage(url)) await (refreshing ? placesGate : initialPlacesGate);
    const count = secondPlacePage(url) ? 2 : refreshing ? 5 : 3;
    return route.fulfill({
      json: {
        places: [
          { latitude: 52.52, longitude: 13.405, photo_count: count, year_counts: { 2025: count } },
        ],
        next_offset: secondPlacePage(url) ? null : 300,
      },
    });
  };
  await page.route(observedPlaces, servePlaces);
  const places = page.getByRole("searchbox", { name: "Fotoorte suchen", exact: true });
  await places.click();
  const placeSearch = page.getByRole("searchbox", { name: "Fotoorte suchen" });
  await placeSearch.fill("Berlin");
  const partialBerlin = page.getByRole("button", { name: /Berlin .*Fotoanzahl wird ermittelt/ });
  await partialBerlin.waitFor();
  assert.equal(
    await partialBerlin.isEnabled(),
    false,
    "An incomplete place could apply incomplete photo bounds",
  );
  await partialBerlin.focus();
  releaseInitialPlaces();
  const berlin = page.getByRole("button", { name: /Berlin .*Fotos/ });
  await berlin.getByText(/5 Fotos/).waitFor();
  assert.ok(
    await berlin.evaluate((element) => document.activeElement === element),
    "Finishing place search lost keyboard focus",
  );
  const tiles = page.locator(".gps-page__photo");
  const results = page.locator("#gps-map-results");
  // Photos load in pages of 72 and the next page follows by itself when the end of the list scrolls into view.
  const loadedCount = results.locator(".gps-page__loaded-count");
  await loadedCount.waitFor();
  assert.match(
    await loadedCount.textContent(),
    /^72 von \d+ Fotos geladen$/,
    "The first page holds 72 photos",
  );
  await results.evaluate((element) => {
    element.scrollTop = element.scrollHeight;
  });
  await loadedCount.filter({ hasText: /^(\d+) von \1 Fotos geladen$/ }).waitFor();
  const loadedPhotos = await tiles.count();
  assert.ok(loadedPhotos > 72, "The fixture needs more than one page of located photos");
  assert.equal(await loadedCount.getAttribute("role"), "status");
  const initialScroll = await results.evaluate((element) => {
    element.scrollTop = 250;
    return element.scrollTop;
  });
  assert.ok(initialScroll > 100);

  const matches = (url) => url.pathname === "/api/map/images" && !url.searchParams.has("before_id");
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  await page.route(
    matches,
    async (route) => {
      await gate;
      await route.continue();
    },
    { times: 1 },
  );
  try {
    const request = page.waitForRequest((pending) => matches(new URL(pending.url())));
    const refreshingPlaces = page.waitForRequest((pending) =>
      secondPlacePage(new URL(pending.url())),
    );
    await berlin.focus();
    refreshing = true;
    await page.evaluate(() =>
      window.mapTestEvents.dispatchEvent(
        new MessageEvent("clusters", {
          data: '{"reason":"albums_changed"}',
        }),
      ),
    );
    await Promise.all([request, refreshingPlaces]);
    assert.equal(
      await tiles.count(),
      loadedPhotos,
      "A background refresh cleared the previous map photos",
    );
    assert.ok(await page.locator(".gps-map__marker").first().isVisible());
    assert.ok(await placeSearch.isVisible(), "A background refresh closed the photo place search");
    assert.equal(await placeSearch.inputValue(), "Berlin");
    assert.ok(
      await berlin.getByText(/5 Fotos/).isVisible(),
      "A background refresh cleared the completed place search",
    );
    assert.ok(
      await berlin.evaluate((element) => document.activeElement === element),
      "A place refresh lost keyboard focus",
    );
    assert.equal(await results.evaluate((element) => element.scrollTop), initialScroll);
    releasePlaces();
    release();
    await berlin.getByText(/7 Fotos/).waitFor();
    await loadedCount.filter({ hasText: /^(\d+) von \1 Fotos geladen$/ }).waitFor();
    assert.equal(
      await tiles.count(),
      loadedPhotos,
      "A background refresh discarded loaded map pages",
    );
    assert.equal(await results.evaluate((element) => element.scrollTop), initialScroll);
    const period = page.getByLabel("Zeitraum", { exact: true });
    await setMapFilters(page);
    await period.selectOption("this-year");
    await places.click();
    await berlin.waitFor({ state: "hidden" });
    await page
      .getByRole("region", { name: "Kartensuche" })
      .getByRole("status")
      .filter({ hasText: "Keine Fotoorte gefunden." })
      .waitFor();
    await setMapFilters(page);
    await period.selectOption("all");
  } finally {
    release();
    releasePlaces();
    await page.unroute(observedPlaces, servePlaces);
    await setMapFilters(page, false);
  }
}
