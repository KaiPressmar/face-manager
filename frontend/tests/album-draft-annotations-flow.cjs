const assert = require("node:assert/strict");

module.exports = async function albumDraftAnnotationsFlow(
  browser,
  errors,
  newPage,
  webBase,
  apiBase,
) {
  const page = await newPage(browser, 1080, 860, errors);
  let albumId;
  try {
    const photos = await page.request.get(
      `${apiBase}/map/images?west=-180&east=180&south=-90&north=90&limit=6`,
    );
    assert.ok(photos.ok());
    const { items } = await photos.json();
    assert.equal(items.length, 6);
    const [olderFrom, originalFrom, secondFrom, olderTo, originalTo, secondTo] = items.map(
      ({ id }) => id,
    );
    const creation = await page.request.post(`${apiBase}/albums`, {
      data: {
        name: "Fotobuch mit älteren Aufnahmen",
        image_ids: items.map(({ id }) => id),
        journey: { from_date: "2025-01-01", to_date: "2025-12-31", detail: "trip" },
      },
    });
    assert.equal(creation.status(), 201, await creation.text());
    ({ id: albumId } = await creation.json());

    let revision = 0;
    const stop = (id, imageIds, index) => ({
      id: String(id),
      number: index,
      section: 1,
      image_ids: imageIds,
      inferred_image_ids: [],
      uncertain: false,
      latitude: 41 + index,
      longitude: -110 + index,
      start: "2025-01-10T12:00:00",
      end: "2025-01-10T13:00:00",
    });
    await page.route("**/api/map/journey?**", (route) => {
      const stops =
        revision === 0
          ? [
              stop(originalFrom, [originalFrom, secondFrom], 1),
              stop(originalTo, [originalTo, secondTo], 2),
            ]
          : revision === 1
            ? [
                stop(olderFrom, [olderFrom, originalFrom, secondFrom], 1),
                stop(olderTo, [olderTo, originalTo, secondTo], 2),
              ]
            : [
                stop(olderFrom, [olderFrom, originalFrom], 1),
                stop(secondFrom, [secondFrom], 2),
                stop(olderTo, [olderTo, originalTo, secondTo], 3),
              ];
      return route.fulfill({
        json: {
          stops,
          connections: stops.slice(1).map((to, index) => ({
            from: stops[index],
            to,
            from_stop_id: stops[index].id,
            to_stop_id: to.id,
          })),
          photo_count: revision ? 6 : 4,
          missing_location_count: 0,
          missing_time_count: 0,
          uncertain_count: 0,
          indexing: false,
        },
      });
    });
    const book = page.getByRole("dialog", { name: "Fotobuchbild erstellen" });
    const close = () => book.getByRole("button", { name: "Schließen", exact: true }).click();
    const preview = book.locator('.gps-album-dialog__preview[aria-busy="false"] img');
    const open = async ({ ready = true } = {}) => {
      await page.goto(`${webBase}/#/weltkarte/album/${albumId}`);
      await page
        .getByRole("button", { name: /^(Fotobuchbild gestalten|Fotobuchentwurf öffnen)$/ })
        .click();
      if (ready) await preview.waitFor();
    };
    const sections = async () => {
      await book.getByText("Stopps beschriften", { exact: true }).click();
      await book.getByText("Route gestalten", { exact: true }).click();
    };
    const name = book.getByLabel("Eigener Ortsname", { exact: true });
    const stopSelect = book.getByRole("combobox", { name: "Stopp", exact: true });
    const stopSearch = book.getByRole("searchbox", { name: "Stopps suchen" });
    const latitude = book.getByRole("textbox", { name: "Breitengrad", exact: true });
    const longitude = book.getByRole("textbox", { name: "Längengrad", exact: true });
    const hidden = book.getByRole("checkbox", { name: "Stopp im Fotobuch ausblenden" });
    const applyPosition = book.getByRole("button", { name: "Position übernehmen" });
    const originalPosition = book.getByRole("button", { name: "Ermittelte Position verwenden" });
    const mode = () =>
      book.getByRole("group", { name: "Verkehrsmittel pro Etappe" }).getByRole("combobox").first();
    const format = book.getByRole("combobox", { name: "Format", exact: true });
    const foldGuide = book.getByRole("checkbox", { name: "Falzzone anzeigen" });
    const foldWidth = book.getByRole("slider", { name: "Breite der Falzzone (mm)" });
    const waitForDraft = async () => {
      await book.getByText("Entwurf im Album gespeichert.", { exact: true }).waitFor();
      return (await (await page.request.get(`${apiBase}/albums/${albumId}`)).json()).layout_draft;
    };
    const save = () =>
      book.getByRole("button", { name: "Entwurf im Album speichern", exact: true }).click();
    const checkPreview = (text) =>
      page.waitForFunction(async (value) => {
        const svg = document.querySelector('.gps-album-dialog__preview[aria-busy="false"] img');
        if (!svg) return false;
        try {
          return (await (await fetch(svg.src)).text()).includes(value);
        } catch {
          return false;
        }
      }, text);
    const checkRoutePreview = (expected) =>
      page.waitForFunction(async ({ hiddenStop, westbound }) => {
        const svg = document.querySelector('.gps-album-dialog__preview[aria-busy="false"] img');
        if (!svg) return false;
        try {
          const artwork = new DOMParser().parseFromString(
            await (await fetch(svg.src)).text(),
            "image/svg+xml",
          );
          const segment = artwork.querySelector("[data-album-connection]");
          if (hiddenStop) {
            return (
              artwork.querySelectorAll("[data-album-stop]").length === 1 &&
              !artwork.querySelector(`[data-album-stop="${hiddenStop}"]`) &&
              !segment
            );
          }
          return (
            segment &&
            Number(segment.getAttribute("x1")) > Number(segment.getAttribute("x2")) === westbound
          );
        } catch {
          return false;
        }
      }, expected);
    const photoLocation = async () => {
      const photo = await page.request.get(
        `${apiBase}/map/images?west=-180&east=180&south=-90&north=90&limit=6`,
      );
      assert.ok(photo.ok());
      const current = (await photo.json()).items.find(({ id }) => id === originalFrom);
      assert.ok(current, "Moving a book stop removed its source photo from the map");
      return [current.latitude, current.longitude];
    };

    await open();
    await sections();
    await name.fill("  Alter Hafen  ");
    await mode().selectOption("train");
    await book.getByText("Eigene Farben", { exact: true }).click();
    await book.getByRole("textbox", { name: "Papierfarbe als Hexcode" }).fill(" #AbC ");
    await format.selectOption("custom");
    const width = book.getByLabel("Breite (px)", { exact: true });
    await width.fill("3200");
    await checkPreview('width="3200"');
    await width.fill("999999");
    await format.selectOption("book-spread");
    await checkPreview('width="6614" height="2480"');
    assert.ok(await foldGuide.isChecked());
    assert.equal(await foldWidth.inputValue(), "12");
    await foldWidth.press("End");
    await foldGuide.uncheck();
    await checkPreview("#aabbcc");
    await checkPreview("Alter Hafen");
    const sourceLocation = await photoLocation();
    await stopSearch.fill("alter hafen");
    await book.getByText("1 passender Stopp", { exact: true }).waitFor();
    assert.equal(await stopSelect.inputValue(), String(originalFrom));
    await stopSearch.fill("");
    await checkRoutePreview({ westbound: false });
    await latitude.fill("91");
    await applyPosition.click();
    await book
      .getByRole("alert")
      .getByText(/Gib einen Breitengrad/)
      .waitFor();
    await latitude.fill("45,25");
    await longitude.fill("-105,5");
    await applyPosition.click();
    await originalPosition.waitFor();
    assert.equal(await latitude.inputValue(), "45.25");
    assert.equal(await longitude.inputValue(), "-105.5");
    await book.getByText("Ermittelte Position: 42.00000, -109.00000", { exact: true }).waitFor();
    await checkRoutePreview({ westbound: true });
    await stopSelect.selectOption(String(originalTo));
    await hidden.check();
    await checkRoutePreview({ hiddenStop: String(originalTo) });
    await stopSelect.selectOption(String(originalFrom));
    assert.ok(await hidden.isDisabled(), "The last visible stop could be hidden");
    await save();
    const saved = await waitForDraft();
    assert.equal(saved.format, "book-spread");
    assert.equal(saved.foldGuide, false);
    assert.equal(saved.foldWidth, 30);
    assert.equal(saved.colors.paper, "#aabbcc");
    assert.deepEqual(saved.dimensions, { width: 3200, height: 3000 });
    assert.equal(saved.placeNames[originalFrom], "Alter Hafen");
    assert.equal(saved.transports[`${originalFrom}:${originalTo}`], "train");
    assert.ok(saved.stopAnchors[originalFrom].includes(String(secondFrom)));
    assert.ok(saved.stopAnchors[originalTo].includes(String(secondTo)));
    assert.deepEqual(saved.stopOverrides, {
      [originalFrom]: { latitude: 45.25, longitude: -105.5 },
      [originalTo]: { hidden: true },
    });
    assert.deepEqual(await photoLocation(), sourceLocation);
    await close();

    revision = 1;
    await open();
    await sections();
    assert.equal(await name.inputValue(), "Alter Hafen");
    assert.equal(await mode().inputValue(), "train");
    assert.equal(await format.inputValue(), "book-spread");
    assert.equal(await foldGuide.isChecked(), false);
    await foldGuide.check();
    assert.equal(await foldWidth.inputValue(), "30");
    await foldGuide.uncheck();
    assert.equal(await latitude.inputValue(), "45.25");
    await checkRoutePreview({ hiddenStop: String(olderTo) });
    await page.setViewportSize({ width: 320, height: 680 });
    await book.getByRole("button", { name: "Gestaltung", exact: true }).click();
    await originalPosition.click();
    await latitude.and(book.locator('input[value="42"]')).waitFor();
    await longitude.and(book.locator('input[value="-109"]')).waitFor();
    const overflow = await book.evaluate((dialog) => dialog.scrollWidth - dialog.clientWidth);
    assert.ok(overflow <= 1, `The photobook dialog overflowed by ${overflow}px`);
    await close();
    await page
      .getByRole("dialog", { name: "Ungespeicherte Änderungen am Fotobuch" })
      .getByRole("button", { name: "Entwurf verwerfen", exact: true })
      .click();
    await book.waitFor({ state: "hidden" });
    await page.setViewportSize({ width: 1080, height: 860 });

    revision = 2;
    await open();
    await sections();
    assert.equal(await name.inputValue(), "");
    assert.equal(await mode().inputValue(), "");
    await book.getByLabel("Titel", { exact: true }).fill("Ambiguer Entwurf");
    await save();
    const pending = await waitForDraft();
    assert.deepEqual(pending.placeNames, saved.placeNames);
    assert.deepEqual(pending.transports, saved.transports);
    assert.deepEqual(pending.stopAnchors, saved.stopAnchors);
    assert.deepEqual(pending.stopOverrides, saved.stopOverrides);
    await book.getByText("Nicht zugeordnete Angaben und Stoppkorrekturen", { exact: true }).click();
    await book
      .getByRole("combobox", { name: "Ortsname „Alter Hafen“ zuordnen" })
      .selectOption(String(secondFrom));
    await book
      .getByRole("combobox", { name: "Verkehrsmittel „Zug“ zuordnen" })
      .selectOption(`${secondFrom}:${olderTo}`);
    await book
      .getByRole("combobox", { name: "Stoppkorrektur zuordnen" })
      .selectOption(String(secondFrom));
    await save();
    const recovered = await waitForDraft();
    assert.deepEqual(recovered.placeNames, { [secondFrom]: "Alter Hafen" });
    assert.deepEqual(recovered.transports, { [`${secondFrom}:${olderTo}`]: "train" });
    assert.deepEqual(recovered.stopOverrides, {
      [secondFrom]: { latitude: 45.25, longitude: -105.5 },
      [originalTo]: { hidden: true },
    });
    await close();
    await book.waitFor({ state: "hidden" });
    const orphanId = "900001";
    const patched = await page.request.patch(`${apiBase}/albums/${albumId}`, {
      data: {
        layout_draft: {
          ...recovered,
          stopOverrides: { ...recovered.stopOverrides, [orphanId]: { hidden: true } },
          stopAnchors: { ...recovered.stopAnchors, [orphanId]: [orphanId] },
        },
      },
    });
    assert.ok(patched.ok(), await patched.text());
    let tileRequests = 0;
    await page.route("**/api/map/detail-tiles/street/**", (route) => {
      tileRequests += 1;
      return route.fulfill({ status: 503 });
    });
    await open({ ready: false });
    await book
      .getByRole("alert")
      .getByText(/Erst dann ist der Export möglich/)
      .waitFor();
    await book.getByText("Darstellung", { exact: true }).click();
    assert.ok(
      await book.getByRole("checkbox", { name: "Straßen und Gebäude einbetten" }).isDisabled(),
    );
    assert.ok(await book.getByRole("button", { name: "PNG speichern", exact: true }).isDisabled());
    assert.equal(
      await preview.count(),
      0,
      "A hidden stop with uncertain membership appeared in the preview",
    );
    assert.equal(
      tileRequests,
      0,
      "The map requested online tiles before the hidden stop could be resolved",
    );
    console.log(
      "PASS photobook draft normalization, print position and visibility, responsive editing, and ambiguity recovery",
    );
  } finally {
    if (albumId) await page.request.delete(`${apiBase}/albums/${albumId}`);
    await page.close();
  }
};
