const assert = require("node:assert/strict");
const { setMapFilters } = require("./map-controls.cjs");

/**
 * Photo favorites: heart on tiles, filter and chip, gallery shortcut, multi
 * selection, context menu, saved filter, map filter and compact window. All
 * favorites set here are removed again so later flows see the pristine fixture.
 */
module.exports = async function favoritesFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1240, 780, errors);
  const compact = await newPage(browser, 390, 740, errors);
  const cards = page.locator("[data-image-id]");
  const gallery = page.getByRole("dialog", { name: "Bildansicht" });
  const filterButton = page.getByRole("button", { name: "Favoriten", exact: true });
  const chip = page.getByRole("button", { name: "Favoritenfilter entfernen", exact: true });
  const photoFilters = page.getByRole("button", { name: "Filter", exact: true });
  const searchbox = page.getByRole("searchbox", { name: "Fotos suchen" });
  // Single hearts use PUT/DELETE /api/images/<id>/favorite, bulk changes POST /api/favorites.
  const isFavoritesWrite = (response) => {
    const { pathname } = new URL(response.url());
    const method = response.request().method();
    return (
      (pathname === "/api/favorites" && method === "POST") ||
      (/^\/api\/images\/\d+\/favorite$/.test(pathname) && (method === "PUT" || method === "DELETE"))
    );
  };
  const favoritesWrite = () => page.waitForResponse(isFavoritesWrite);
  const heart = (id) =>
    page.locator(`[data-image-id="${id}"]`).getByRole("button", { name: /^Favorit: / });
  const openFilters = async () => {
    if ((await photoFilters.getAttribute("aria-expanded")) === "false") await photoFilters.click();
  };
  const setFilter = async (on) => {
    await openFilters();
    if (((await filterButton.getAttribute("aria-pressed")) === "true") !== on)
      await filterButton.click();
    await filterButton.and(page.locator(`[aria-pressed="${on}"]`)).waitFor();
  };
  const clearFavorites = async () => {
    const response = await page.request.get(
      `${webBase}/api/images?limit=200&all_photos=true&favorites_only=true`,
    );
    if (!response.ok()) return;
    const ids = (await response.json()).items.map((item) => item.id);
    if (ids.length)
      await page.request.post(`${webBase}/api/favorites`, {
        data: { favorite: false, image_ids: ids },
      });
  };
  // Photo list pages only; detail requests (/api/images/<id>) do not count.
  let listRequests = 0;
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname === "/api/images" && request.method() === "GET") listRequests += 1;
  });

  try {
    await clearFavorites();
    const listed = await page.request.get(
      `${webBase}/api/images?limit=8&all_photos=true&sort_by=date&sort_direction=desc`,
    );
    assert.ok(listed.ok());
    const ids = (await listed.json()).items.map((item) => item.id);
    assert.ok(ids.length >= 5, "Fixture needs at least five photos");
    const [a, b, c, d, e] = ids;
    await page.goto(`${webBase}/#/bilder`);
    await page.locator(`[data-image-id="${e}"]`).waitFor();
    assert.equal(await heart(a).getAttribute("aria-pressed"), "false");

    // Heart on a tile persists across a reload.
    let written = favoritesWrite();
    await heart(a).click();
    assert.ok((await written).ok());
    await heart(a).and(page.locator('[aria-pressed="true"]')).waitFor();
    await page.reload();
    await page.locator(`[data-image-id="${e}"]`).waitFor();
    await heart(a).and(page.locator('[aria-pressed="true"]')).waitFor();

    // Without an active filter a heart does not reload the photo pages.
    await page.waitForTimeout(300);
    const before = listRequests;
    written = favoritesWrite();
    await heart(b).click();
    assert.ok((await written).ok());
    await heart(b).and(page.locator('[aria-pressed="true"]')).waitFor();
    await page.waitForTimeout(800);
    assert.equal(listRequests, before, "Heart without filter re-requested /api/images");

    // F typed into the search box does not toggle anything.
    let stray = 0;
    const countStray = (response) => {
      if (isFavoritesWrite(response)) stray += 1;
    };
    page.on("response", countStray);
    await openFilters();
    await searchbox.click();
    await page.keyboard.press("f");
    assert.equal(await searchbox.inputValue(), "f");
    await searchbox.fill("");
    await page.waitForTimeout(300);
    assert.equal(stray, 0, "F in the search field toggled a favorite");
    page.off("response", countStray);

    // Filter and chip.
    await setFilter(true);
    await chip.waitFor();
    await page.waitForFunction(() => document.querySelectorAll("[data-image-id]").length === 2);
    assert.deepEqual(
      (await cards.evaluateAll((nodes) => nodes.map((node) => Number(node.dataset.imageId)))).sort(
        (x, y) => x - y,
      ),
      [a, b].sort((x, y) => x - y),
    );
    await chip.click();
    await chip.waitFor({ state: "detached" });
    await filterButton.and(page.locator('[aria-pressed="false"]')).waitFor();
    await page.locator(`[data-image-id="${e}"]`).waitFor();

    // Gallery: F toggles, Ctrl+F does not.
    await page
      .locator(`[data-image-id="${a}"]`)
      .getByRole("button", { name: /in Galerie öffnen$/ })
      .click();
    await gallery.waitFor();
    const galleryHeart = gallery.getByRole("button", { name: "Favorit", exact: true });
    await galleryHeart.and(page.locator('[aria-pressed="true"]')).waitFor();
    // The toolbar heart is focused first; F must still reach the dialog.
    written = favoritesWrite();
    await page.keyboard.press("f");
    assert.ok((await written).ok());
    await galleryHeart.and(page.locator('[aria-pressed="false"]')).waitFor();
    written = favoritesWrite();
    await page.keyboard.press("F");
    assert.ok((await written).ok());
    await galleryHeart.and(page.locator('[aria-pressed="true"]')).waitFor();
    stray = 0;
    page.on("response", countStray);
    await page.keyboard.press("Control+f");
    await page.waitForTimeout(500);
    page.off("response", countStray);
    assert.equal(stray, 0, "Ctrl+F toggled a favorite");
    assert.equal(await galleryHeart.getAttribute("aria-pressed"), "true");
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });

    // Multi selection.
    await page.getByRole("button", { name: "Fotos auswählen", exact: true }).click();
    for (const id of [c, d]) {
      await page
        .locator(`[data-image-id="${id}"]`)
        .getByRole("button", { name: / auswählen$/ })
        .click();
    }
    await page.getByRole("status").filter({ hasText: "2 ausgewählt" }).waitFor();
    written = favoritesWrite();
    await page.getByRole("button", { name: "Zu Favoriten", exact: true }).click();
    assert.ok((await written).ok());
    const endSelection = page.getByRole("button", { name: "Auswahl beenden", exact: true });
    // The toolbar may close the selection itself once the change is confirmed.
    await endSelection.click({ timeout: 1500 }).catch(() => {});
    await page.getByRole("button", { name: "Fotos auswählen", exact: true }).waitFor();
    for (const id of [c, d]) await heart(id).and(page.locator('[aria-pressed="true"]')).waitFor();

    // Context menu.
    assert.equal(await heart(e).getAttribute("aria-pressed"), "false");
    await page
      .locator(`[data-image-id="${e}"]`)
      .getByRole("button", { name: /in Galerie öffnen$/ })
      .click({ button: "right" });
    written = favoritesWrite();
    await page
      .getByRole("menu", { name: "Fotoaktionen" })
      .getByRole("menuitem", { name: "Als Favorit markieren", exact: true })
      .click();
    assert.ok((await written).ok());
    await heart(e).and(page.locator('[aria-pressed="true"]')).waitFor();

    // Saved filter with favorites.
    await setFilter(true);
    await chip.waitFor();
    await openFilters();
    const trigger = page.getByRole("button", { name: "Gespeicherte Filter", exact: true });
    const dialog = page.getByRole("dialog", { name: "Gespeicherte Filter", exact: true });
    const savingFilter = (response) =>
      response.url().includes("/api/ui-preferences/saved-filters/") &&
      response.request().method() === "PATCH";
    await trigger.click();
    await dialog
      .getByLabel("Name für den aktuellen Filter", { exact: true })
      .fill("Favoriten-Testfilter");
    let saved = page.waitForResponse(savingFilter);
    await dialog.getByRole("button", { name: "Aktuellen Filter speichern", exact: true }).click();
    assert.ok((await saved).ok());
    await dialog.getByRole("button", { name: "Favoriten-Testfilter", exact: true }).waitFor();
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await setFilter(false);
    await openFilters();
    await trigger.click();
    await dialog.getByRole("button", { name: "Favoriten-Testfilter", exact: true }).click();
    await chip.waitFor();
    await page.waitForFunction(() => document.querySelectorAll("[data-image-id]").length === 5);
    await openFilters();
    await trigger.click();
    saved = page.waitForResponse(savingFilter);
    await dialog
      .getByRole("button", { name: "„Favoriten-Testfilter“ löschen", exact: true })
      .click();
    await page.getByRole("button", { name: "Filter löschen", exact: true }).click();
    assert.ok((await saved).ok());
    // The dialog ignores Escape while the deletion is still being applied.
    await dialog.getByText("Filter gelöscht.", { exact: true }).waitFor();
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await setFilter(false);

    // Map filter.
    const mapRequests = [];
    page.on("request", (request) => {
      if (request.url().includes("/api/map/")) mapRequests.push(request.url());
    });
    await page.goto(`${webBase}/#/weltkarte`);
    await setMapFilters(page);
    const mapToggle = page.getByRole("button", { name: "Favoriten", exact: true });
    await mapToggle.waitFor();
    await page.waitForTimeout(500);
    assert.ok(mapRequests.length > 0, "Map made no requests");
    assert.ok(
      mapRequests.every((url) => !url.includes("favorites_only")),
      "Map sent favorites_only without the filter",
    );
    mapRequests.length = 0;
    const filtered = page.waitForRequest(
      (request) =>
        request.url().includes("/api/map/") && request.url().includes("favorites_only=true"),
    );
    await mapToggle.click();
    await mapToggle.and(page.locator('[aria-pressed="true"]')).waitFor();
    await filtered;
    assert.ok(
      mapRequests.some((url) => url.includes("favorites_only=true")),
      "No map request carried favorites_only=true",
    );
    await mapToggle.click();
    await mapToggle.and(page.locator('[aria-pressed="false"]')).waitFor();

    // Compact window.
    await compact.goto(`${webBase}/#/bilder`);
    const compactCard = compact.locator(`[data-image-id="${a}"]`);
    await compactCard.waitFor();
    const compactHeart = compactCard.getByRole("button", { name: /^Favorit: / });
    await compactHeart.waitFor({ state: "visible" });
    const box = await compactHeart.boundingBox();
    assert.ok(
      box && box.x >= 0 && box.x + box.width <= 390 && box.width >= 20 && box.height >= 20,
      "Compact heart not usable",
    );
    await compactCard.getByRole("button", { name: /in Galerie öffnen$/ }).click();
    const compactGallery = compact.getByRole("dialog", { name: "Bildansicht" });
    await compactGallery.waitFor();
    const compactToolbarHeart = compactGallery.getByRole("button", {
      name: "Favorit",
      exact: true,
    });
    await compactToolbarHeart.waitFor({ state: "visible" });
    const toolbarBox = await compactToolbarHeart.boundingBox();
    assert.ok(
      toolbarBox && toolbarBox.x >= 0 && toolbarBox.x + toolbarBox.width <= 390,
      "Compact gallery heart is clipped",
    );

    // The response can confirm fewer photos than were selected (e.g. a photo was removed concurrently).
    await page.goto(`${webBase}/#/bilder`);
    await heart(a).and(page.locator('[aria-pressed="true"]')).waitFor();
    await page.getByRole("button", { name: "Fotos auswählen", exact: true }).click();
    for (const id of [a, b]) {
      await page
        .locator(`[data-image-id="${id}"]`)
        .getByRole("button", { name: / auswählen$/ })
        .click();
    }
    await page.route(
      "**/api/favorites",
      async (route) => {
        const payload = route.request().postDataJSON();
        assert.deepEqual(new Set(payload.image_ids), new Set([a, b]));
        assert.equal(payload.favorite, false);
        const response = await route.fetch({ postData: { ...payload, image_ids: [a] } });
        await route.fulfill({ response });
      },
      { times: 1 },
    );
    await page
      .locator(".photo-selection-more")
      .getByRole("button", { name: "Mehr", exact: true })
      .click();
    await page.getByRole("button", { name: "Aus Favoriten", exact: true }).click();
    await page
      .getByRole("alert")
      .filter({ hasText: "1 Foto bestätigt. 1 Foto nicht bestätigt." })
      .waitFor();
    await endSelection.click();
    await heart(a).and(page.locator('[aria-pressed="false"]')).waitFor();
    await heart(b).and(page.locator('[aria-pressed="true"]')).waitFor();

    console.log(
      "PASS favorites: tile heart, filter chip, gallery F key, multi selection, context menu, saved filter, map filter, compact window",
    );
  } finally {
    await clearFavorites().catch(() => {});
    await compact.close();
    await page.close();
  }
};
