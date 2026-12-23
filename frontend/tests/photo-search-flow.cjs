const assert = require("node:assert/strict");

module.exports = async function photoSearchFlow(browser, errors, newPage, webBase) {
  await stablePhotoLayout(browser, errors, newPage, webBase);
  const page = await newPage(browser, 1240, 780, errors);
  let releaseSlowResponse;
  const slowResponse = new Promise((resolve) => {
    releaseSlowResponse = resolve;
  });
  let releaseInitialPagination;
  const initialPagination = new Promise((resolve) => {
    releaseInitialPagination = resolve;
  });
  try {
    const sample = await page.request.get(
      `${webBase}/api/images?all_photos=true&limit=1&offset=60`,
    );
    const {
      items: [target],
    } = await sample.json();
    assert.ok(target, "Fixture must include a photo beyond the first page");

    // Keep auto-prefetch and scroll-driven loading from putting the target in
    // the grid before this test exercises searching the full library.
    await page.route(
      (url) =>
        url.pathname === "/api/images" &&
        !url.searchParams.has("search") &&
        Number(url.searchParams.get("offset")) > 0,
      async (route) => {
        await initialPagination;
        await route.continue();
      },
    );
    await page.goto(`${webBase}/#/bilder`);
    const photo = page.getByRole("button", {
      name: `${target.filename} in Galerie öffnen`,
      exact: true,
    });
    const search = page.getByRole("searchbox", { name: "Fotos suchen" });
    await page.locator(".image-gallery-card__open:enabled").first().waitFor();
    assert.equal(await photo.count(), 0, "Late photo was already loaded before searching");
    const gap = await page
      .locator(".image-window__card")
      .evaluateAll(
        ([first, second]) =>
          second.getBoundingClientRect().left - first.getBoundingClientRect().right,
      );
    assert.ok(
      gap > 0 && gap <= 8,
      `Desktop photos should stay close without overlapping (${gap}px)`,
    );

    const favorites = page.getByRole("button", { name: "Favoriten", exact: true });
    const albumFilter = page.getByRole("button", { name: "Albumfilter", exact: true });
    const view = page.getByRole("button", { name: "Ansicht", exact: true });
    assert.ok((await albumFilter.boundingBox()).x < (await favorites.boundingBox()).x);
    assert.ok((await favorites.boundingBox()).x < (await view.boundingBox()).x);
    await view.click();
    const sorting = page.getByRole("group", { name: "Sortierung", exact: true });
    const latest = sorting.getByRole("button", { name: "Neueste zuerst" });
    assert.equal(await latest.getAttribute("aria-pressed"), "true");
    assert.equal(await sorting.getByRole("button").count(), 4);
    await latest.press("Escape");
    await search.fill(target.filename.toUpperCase());
    await page
      .getByRole("search", { name: "Fotobibliothek" })
      .getByRole("button", { name: "Suchen", exact: true })
      .click();
    await photo.and(page.locator(":enabled")).waitFor();
    assert.equal(await page.locator(".image-gallery-card__open").count(), 1);
    releaseInitialPagination();

    await page
      .getByRole("navigation", { name: "Hauptnavigation" })
      .getByRole("link", { name: "Personen", exact: true })
      .click();
    await page.getByRole("heading", { name: "Personen", exact: true }).waitFor();
    await page
      .getByRole("navigation", { name: "Ansichtsverlauf" })
      .getByRole("button", { name: "Zurück", exact: true })
      .click();
    await photo.and(page.locator(":enabled")).waitFor();
    assert.equal(await search.inputValue(), target.filename.toUpperCase());

    const stale = "verzögerter Suchbegriff, kein Treffer";
    await page.route(
      (url) => url.pathname === "/api/images" && url.searchParams.get("search") === stale,
      async (route) => {
        await slowResponse;
        await route.fulfill({
          json: {
            items: [],
            total: 0,
            offset: 0,
            limit: 40,
            has_more: false,
            available_persons: [],
          },
        });
      },
    );
    const stalledRequest = page.waitForRequest(
      (request) => new URL(request.url()).searchParams.get("search") === stale,
    );
    await search.fill(stale);
    await stalledRequest;
    // While the new search runs, the previous photos stay visible, dimmed and inert; no skeleton replaces them.
    const grid = page.locator(".image-grid-viewport");
    await grid.and(page.locator('[aria-busy="true"]')).waitFor();
    await photo.and(page.locator(":disabled")).waitFor();
    assert.equal(
      await page.locator(".image-grid-placeholder").count(),
      0,
      "A new search replaced the photos with skeletons",
    );
    await page.getByText("Bilder werden aktualisiert …", { exact: true }).waitFor();
    await page.waitForFunction(
      () => Number(getComputedStyle(document.querySelector(".image-grid-viewport")).opacity) < 0.6,
    );
    await search.fill(target.filename.toUpperCase());
    await photo.and(page.locator(":enabled")).waitFor();
    releaseSlowResponse();

    // Person filter chips: visible border, one tab stop, arrow-key roving.
    const toggle = page.getByRole("button", { name: "Filter", exact: true });
    const chips = page.locator(
      '[data-workspace-page="people"] .person-filter__chip:not(.person-filter__chip--more):not(.filter-bar__categories *)',
    );
    await toggle.press("Enter");
    await page.keyboard.press("Tab");
    const panel = page.getByRole("group", { name: "Filteroptionen" });
    await panel
      .getByRole("button", { name: "Schließen", exact: true })
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("Escape");
    await toggle.and(page.locator(":focus")).waitFor();
    await toggle.click();
    await chips.first().waitFor();
    await panel.getByRole("button", { name: "Als unbekannt aussortiert", exact: true }).waitFor();
    await panel.getByLabel("Aufgenommen ab").waitFor();
    assert.ok((await chips.count()) >= 2, "Fixture offers at least two person filter chips");
    const stops = await chips.evaluateAll(
      (nodes) => nodes.filter((node) => node.tabIndex === 0).length,
    );
    assert.equal(stops, 1, "The chip group is one tab stop");
    const unselected = chips
      .locator('xpath=self::*[not(contains(@class,"person-filter__chip--active"))]')
      .first();
    assert.notEqual(
      await unselected.evaluate((node) => getComputedStyle(node, "::before").borderTopColor),
      "rgba(0, 0, 0, 0)",
      "Unselected people have a visible check box",
    );
    const firstChip = chips.nth(0);
    await firstChip.evaluate((node) => node.focus());
    await page.keyboard.press("ArrowRight");
    assert.equal(await chips.nth(1).evaluate((node) => document.activeElement === node), true);
    await page.keyboard.press("Home");
    assert.equal(await firstChip.evaluate((node) => document.activeElement === node), true);
    await page.keyboard.press("End");
    assert.equal(await chips.last().evaluate((node) => document.activeElement === node), true);

    await page.setViewportSize({ width: 320, height: 680 });
    await search.fill("Kein Treffer für %_");
    await page.getByRole("heading", { name: "Keine Bilder in dieser Auswahl" }).waitFor();
    assert.equal(await photo.count(), 0);
    assert.equal(await page.getByRole("button", { name: /Filter zurücksetzen$/ }).count(), 1);
    const pane = page.locator('[data-workspace-page="people"] > .page-content');
    const fits = () => pane.evaluate((element) => element.scrollWidth === element.clientWidth);
    assert.equal(await fits(), true, "Photo search must fit a 320px workspace");

    await page.getByRole("button", { name: "Suche leeren", exact: true }).click();
    await page.locator(".image-gallery-card__open:enabled").first().waitFor();
    assert.equal(await search.inputValue(), "");
    assert.equal(await search.evaluate((element) => document.activeElement === element), true);
    await page.evaluate(() => {
      document.documentElement.style.fontSize = "200%";
    });
    assert.equal(
      await fits(),
      true,
      "Photo search and selection controls must fit at 200% text size",
    );
    await page.evaluate(() => (document.documentElement.style.fontSize = ""));
    await page.setViewportSize({ width: 390, height: 844 });
    const result = page.locator(".filter-bar__result").getByText(/^\d+ Bilder$/);
    await result.waitFor();
    const searchBox = await search.boundingBox();
    const filterBox = await toggle.boundingBox();
    const resultBox = await result.boundingBox();
    const browseBox = await page.locator(".filter-bar__browse-actions").boundingBox();
    assert.ok(Math.abs(searchBox.y - filterBox.y) < 12, "Filter stays on the search row");
    assert.ok(
      browseBox.y <= resultBox.y &&
        resultBox.y + resultBox.height <= browseBox.y + browseBox.height,
      "The unfiltered result count fits on the same row as the browse actions",
    );
    const modes = page.getByRole("button", { name: "Sucharten", exact: true });
    await modes.click();
    await page.getByRole("link", { name: /Auf Karte suchen/ }).waitFor();
    await page.getByRole("button", { name: "Dateiname oder Pfad", exact: true }).click();
    await search.and(page.locator(":focus")).waitFor();
    await toggle.click();
    for (const [mode, field, value, from, to] of [
      ["Tag", "Aufgenommen am", "2024-02-29", "2024-02-29", "2024-02-29"],
      ["Monat", "Aufnahmemonat", "2024-02", "2024-02-01", "2024-02-29"],
    ]) {
      await panel.getByRole("button", { name: mode, exact: true }).click();
      await panel.getByLabel(field, { exact: true }).fill(value);
      const request = page.waitForRequest((request) => {
        const url = new URL(request.url());
        return (
          url.pathname === "/api/images" &&
          url.searchParams.get("from_date") === from &&
          url.searchParams.get("to_date") === to
        );
      });
      await panel.getByRole("button", { name: mode + " anzeigen", exact: true }).click();
      await request;
      await panel
        .getByRole("button", { name: mode + " anzeigen", exact: true })
        .and(page.locator(":focus"))
        .waitFor();
    }
    await page.keyboard.press("Escape");
    await toggle.and(page.locator(":focus")).waitFor();
    console.log(
      "PASS photo search: full library, history, latest input, literal symbols, empty results and compact keyboard focus",
    );
  } finally {
    releaseInitialPagination();
    releaseSlowResponse();
    await page.close();
  }
};

async function stablePhotoLayout(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 640, 360, errors);
  let release;
  let gate = new Promise((resolve) => {
    release = resolve;
  });
  try {
    await page.route(
      (url) => url.pathname === "/api/images" && Number(url.searchParams.get("offset")) === 0,
      async (route) => {
        await gate;
        await route.continue();
      },
    );
    await page.goto(`${webBase}/#/bilder`);
    const placeholder = page.locator(".image-grid-placeholder .loading-placeholder").first();
    await placeholder.waitFor();
    const initial = await placeholder.boundingBox();
    release();
    const card = page.locator(".image-window__card").first();
    await page.locator(".image-gallery-card__open:enabled").first().waitFor();
    const ready = await card.boundingBox();
    assert.ok(Math.abs(ready.y - initial.y) < 1, "First row moved after initial load");
    assert.ok(Math.abs(ready.width - initial.width) < 1, "Placeholder columns do not match photos");
    await page.goto(`${webBase}/#/einstellungen`);
    await page.getByRole("heading", { name: "Einstellungen", exact: true }).first().waitFor();
    gate = new Promise((resolve) => {
      release = resolve;
    });
    await page.goto(`${webBase}/#/bilder`);
    await page.locator('.image-grid-viewport[aria-busy="true"]').waitFor();
    assert.equal(await placeholder.count(), 0);
    const updating = await card.boundingBox();
    assert.ok(updating.y < 230, "Photo grid must remain visible during refresh");
    assert.ok(Math.abs(ready.y - updating.y) < 1, "First row moved during refresh");
    release();
    await page.locator('.image-grid-viewport[aria-busy="false"]').waitFor();
    assert.ok(
      Math.abs(ready.y - (await card.boundingBox()).y) < 1,
      "First row moved after refresh",
    );
  } finally {
    release();
    await page.close();
  }
}
