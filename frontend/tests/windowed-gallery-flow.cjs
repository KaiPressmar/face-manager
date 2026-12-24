const assert = require("node:assert/strict");

const paneSelector = '[data-workspace-page="people"] > .page-content';
const bandHeight = 128;

module.exports = async function windowedGalleryFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1024, 650, errors);
  const thumbnail =
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="blue"/></svg>';
  const originals = new Map([
    [1001, [3200, 1000]],
    [1002, [1000, 3200]],
  ]);
  const photos = Array.from({ length: 320 }, (_, index) => ({
    id: index + 1001,
    filename: `Foto ${index + 1}`,
    directory: "/fixture",
    image_path: `/fixture/${index + 1}.jpg`,
    content_hash: null,
    created_at: null,
    image_width: 100,
    image_height: 100,
    location_count: 1,
    locations: [],
    faces: [],
  }));
  photos[1].locations = [
    { path: "/fixture/2.jpg", filename: "2.jpg", directory: "/fixture" },
    { path: "D:\\Backup\\2.jpg", filename: "2.jpg", directory: "D:\\Backup" },
  ];
  photos[1].location_count = 2;
  photos[2].image_path = "D:\\Backup-old\\3.jpg";
  photos[3].image_path = "/series/4.jpg";
  const unavailableThumbnails = new Set([1002, 1003, 1004]);
  const thumbnailRequests = new Map();
  const outOfWindow = new Set();
  const deleted = new Set();
  try {
    await page.addInitScript(() => {
      window.EventSource = class extends EventTarget {
        static CONNECTING = 0;
        constructor() {
          super();
          window.galleryEvents = this;
        }
        close() {}
      };
    });
    await page.route("**/api/images?**", (route) => {
      const params = new URL(route.request().url()).searchParams;
      const offset = Number(params.get("offset"));
      const limit = Number(params.get("limit"));
      const visible = photos.filter((photo) => !outOfWindow.has(photo.id));
      const items = visible.slice(offset, offset + limit);
      return route.fulfill({
        json: {
          items,
          offset,
          limit,
          total: visible.length,
          has_more: offset + items.length < visible.length,
          available_persons: [],
        },
      });
    });
    const checked = [];
    await page.route("**/api/images/search?**", (route) => {
      const ids = route.request().postDataJSON().selection.image_ids;
      checked.push(ids);
      const items = photos.filter((photo) => ids.includes(photo.id) && !deleted.has(photo.id));
      return route.fulfill({
        json: {
          items,
          offset: 0,
          limit: ids.length,
          total: items.length,
          has_more: false,
          available_persons: [],
        },
      });
    });
    await page.route(/\/api\/images\/\d+\/(thumbnail|file)(\?.*)?$/, (route) => {
      const url = new URL(route.request().url());
      const [, id, endpoint] = /\/images\/(\d+)\/(thumbnail|file)$/.exec(url.pathname);
      if (endpoint === "thumbnail") {
        const imageId = Number(id);
        const requests = thumbnailRequests.get(imageId) ?? [];
        requests.push(url.searchParams.get("retry"));
        thumbnailRequests.set(imageId, requests);
        if (unavailableThumbnails.has(imageId)) {
          return route.fulfill({
            status: 503,
            headers: { "cache-control": "no-store" },
            body: "Source offline",
          });
        }
      }
      const size = endpoint === "file" ? originals.get(Number(id)) : undefined;
      if (size) {
        const [width, height] = size;
        return route.fulfill({
          contentType: "image/svg+xml",
          body: `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="100%" height="100%" fill="blue"/></svg>`,
        });
      }
      return route.fulfill({ contentType: "image/svg+xml", body: thumbnail });
    });
    await page.route(/\/api\/images\/\d+\/favorite$/, (route) =>
      route.fulfill({
        json: {
          image_id: Number(/images\/(\d+)\//.exec(route.request().url())[1]),
          favorite: route.request().method() === "PUT",
        },
      }),
    );
    let locationLookups = 0;
    await page.route("**/api/map/images/selection?limit=1", (route) => {
      locationLookups++;
      const [id] = route.request().postDataJSON().selection.image_ids;
      const item = {
        id,
        captured_at: "2019-12-02",
        latitude: id === 1002 ? 0 : null,
        longitude: id === 1002 ? 0 : null,
      };
      return route.fulfill({
        json: { items: [item], total: 1, limit: 1, offset: 0, next_cursor: null },
      });
    });
    await page.goto(`${webBase}/#/bilder`);

    const first = page.getByRole("button", { name: "Foto 1 in Galerie öffnen", exact: true });
    const locationResponse = page.waitForResponse("**/api/map/images/selection?limit=1");
    await first.click();
    const gallery = page.getByRole("dialog", { name: "Bildansicht" });
    await gallery.getByText(/^Foto 1 von [\d.]+$/).waitFor();
    await (await locationResponse).finished();
    await assertPhotoFits(gallery, 3200, 1000);
    await page.setViewportSize({ width: 1680, height: 900 });
    for (let step = 0; step < 5; step++) await page.keyboard.press("Control+Equal");
    await page.waitForFunction(() => document.documentElement.style.zoom === "2");
    await assertPhotoFits(gallery, 3200, 1000);
    const showOnMap = gallery.getByRole("button", { name: "Auf Karte zeigen", exact: true });
    assert.equal(await showOnMap.count(), 0);
    await page.keyboard.press("ArrowRight");
    await showOnMap.waitFor();
    await assertPhotoFits(gallery, 1000, 3200);
    await page.setViewportSize({ width: 440, height: 640 });
    await assertPhotoFits(gallery, 1000, 3200);
    await page.keyboard.press("Control+0");
    await page.setViewportSize({ width: 1024, height: 650 });
    await page.keyboard.press("ArrowLeft");
    await showOnMap.waitFor({ state: "hidden" });
    await assertPhotoFits(gallery, 3200, 1000);
    const details = gallery.getByRole("button", { name: "Bilddetails", exact: true });
    const detailsPanel = gallery.getByRole("region", { name: "Bilddetails", exact: true });
    assert.equal(await gallery.getByRole("button", { name: /^Speicherort öffnen/ }).count(), 0);
    const footer = gallery.locator(".gallery-footer");
    await footer.getByText("Esc Galerie schließen").waitFor();
    await details.click();
    assert.equal(await details.getAttribute("aria-keyshortcuts"), "Escape");
    await footer.getByText("Esc Details schließen").waitFor();
    assert.equal(
      await gallery.getByText("Ort", { exact: true }).count(),
      0,
      "A photo without GPS shows no location row",
    );
    const openLocation = gallery.getByRole("button", {
      name: "Speicherort öffnen: /fixture/1.jpg",
      exact: true,
    });
    for (const [width, height] of [
      [440, 640],
      [320, 315],
      [1200, 420],
      [800, 650],
      [1680, 900],
    ]) {
      await page.setViewportSize({ width, height });
      assert.equal(await details.getAttribute("aria-expanded"), "true");
      await detailsPanel.waitFor();
      await assertPhotoFits(gallery, 3200, 1000, {
        unobscured: true,
        minWidth: 110,
        minHeight: 35,
      });
      if (width === 800) await assertRenderedLabel(gallery, "Ähnliche Fotos");
    }
    await page.keyboard.press("ArrowRight");
    await detailsPanel.getByText(/^0° N, 0° O/).waitFor();
    assert.equal(
      await detailsPanel.getByRole("button", { name: "Auf Karte zeigen", exact: true }).count(),
      1,
    );
    assert.equal(
      await showOnMap.count(),
      1,
      'Only one "Auf Karte zeigen" is shown while the details are open',
    );
    for (const [width, height] of [
      [440, 640],
      [320, 315],
      [1200, 420],
      [800, 650],
      [1680, 900],
    ]) {
      await page.setViewportSize({ width, height });
      await detailsPanel.waitFor();
      await assertPhotoFits(gallery, 1000, 3200, {
        unobscured: true,
        minWidth: width === 320 ? 22 : 40,
        minHeight: width === 320 ? 70 : 128,
      });
      if (width === 800) await assertRenderedLabel(gallery, "Auf Karte zeigen");
    }
    await page.setViewportSize({ width: 1024, height: 650 });
    await page.keyboard.press("ArrowLeft");
    await page.route("**/api/images/1001/open-location", (route) => {
      assert.deepEqual(route.request().postDataJSON(), { image_path: "/fixture/1.jpg" });
      return route.fulfill({ status: 204 });
    });
    await openLocation.click();
    await gallery.getByRole("status").filter({ hasText: "Dateispeicherort geöffnet" }).waitFor();
    await page.keyboard.press("Escape");
    await details.and(page.locator(":focus")).waitFor();
    await openLocation.waitFor({ state: "hidden" });
    await footer.getByText("Esc Galerie schließen").waitFor();
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });
    await first.and(page.locator(":focus")).waitFor();

    // Holding an arrow key must not send one location lookup per photo (#317).
    await first.press("Enter");
    await gallery.waitFor();
    assert.ok(
      await gallery
        .getByRole("button", { name: "Galerie schließen", exact: true })
        .evaluate((element) => document.activeElement === element),
      "Opening the gallery focuses the close button",
    );
    await page.waitForTimeout(500);
    const lookupsBefore = locationLookups;
    for (let press = 0; press < 20; press++) await page.keyboard.press("ArrowRight");
    await gallery.getByText(/^Foto 21 von/).waitFor();
    await page.waitForTimeout(800);
    assert.ok(
      locationLookups - lookupsBefore <= 2,
      `20 arrow presses sent ${locationLookups - lookupsBefore} location lookups`,
    );
    // F announces the change politely.
    await page.keyboard.press("f");
    await gallery
      .getByRole("status")
      .filter({ hasText: /Favoriten/ })
      .waitFor();
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });
    await page.locator(paneSelector).evaluate((element) => {
      element.scrollTop = 0;
    });

    const second = page.getByRole("button", { name: "Foto 2 in Galerie öffnen", exact: true });
    await second.click();
    await details.click();
    assert.equal(await gallery.getByRole("button", { name: /^Speicherort öffnen:/ }).count(), 2);
    assert.equal(await gallery.getByRole("button", { name: /^Pfad kopieren:/ }).count(), 2);
    await page.route("**/api/images/1002/open-location", (route) => {
      assert.deepEqual(route.request().postDataJSON(), { image_path: "D:\\Backup\\2.jpg" });
      return route.fulfill({ status: 204 });
    });
    await gallery
      .getByRole("button", { name: "Speicherort öffnen: D:\\Backup\\2.jpg", exact: true })
      .click();
    await gallery.getByRole("status").filter({ hasText: "Dateispeicherort geöffnet" }).waitFor();
    assert.equal(await page.evaluate(() => window.faceManagerBack()), true);
    await details.and(page.locator(":focus")).waitFor();
    assert.equal(
      await details.getAttribute("aria-expanded"),
      "false",
      "Native Back closed the gallery before its details",
    );
    assert.equal(await page.evaluate(() => window.faceManagerBack()), true);
    await gallery.waitFor({ state: "hidden" });
    await second.and(page.locator(":focus")).waitFor();

    // Reach the last page through the regular scroll-driven load-more path.
    await page.waitForFunction(
      ({ paneSelector, last }) => {
        const pane = document.querySelector(paneSelector);
        if (!pane) return false;
        if (pane.querySelector(`.image-window__card [data-image-id="${last}"]`)) return true;
        if (pane.querySelector("[data-image-id]")) pane.scrollTop = pane.scrollHeight;
        return false;
      },
      { paneSelector, last: photos[photos.length - 1].id },
      { polling: 150 },
    );
    const pane = page.locator(paneSelector);
    const scroll = (top) =>
      pane.evaluate(async (element, value) => {
        element.scrollTop = value;
        await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        return Array.from(
          element.querySelectorAll("[data-image-id]"),
          (card) => card.dataset.imageId,
        );
      }, top);
    await scroll(0);

    const failedCard = page.locator('[data-image-id="1002"]');
    const siblingCard = page.locator('[data-image-id="1003"]');
    await failedCard.getByText("Vorschau nicht verfügbar").waitFor();
    await siblingCard.getByText("Vorschau nicht verfügbar").waitFor();
    const publishAvailability = (unavailable) =>
      page.evaluate(
        (payload) => {
          window.galleryEvents.dispatchEvent(
            new MessageEvent("photo-sources", { data: JSON.stringify(payload) }),
          );
        },
        { unavailable },
      );
    await publishAvailability([{ path: "/mnt/d/Backup", folders: ["/mnt/d/Backup"] }]);
    await failedCard.getByRole("button", { name: "Vorschau von Foto 2 erneut laden" }).click();
    await failedCard.getByText("Vorschau nicht verfügbar").waitFor();
    const manualRetry = thumbnailRequests.get(1002).at(-1);
    assert.ok(manualRetry, "Manual retry must bypass the original failed URL");
    const siblingAttempts = thumbnailRequests.get(1003).length;
    await page.evaluate(() => document.activeElement?.blur());
    await scroll(await pane.evaluate((element) => Math.floor(element.scrollHeight * 0.7)));
    await failedCard.waitFor({ state: "detached" });
    const retainedScroll = await pane.evaluate((element) => element.scrollTop);
    unavailableThumbnails.delete(1002);
    await publishAvailability([]);
    assert.equal(await pane.evaluate((element) => element.scrollTop), retainedScroll);
    await scroll(0);
    await failedCard.locator("img").waitFor();
    await page.waitForFunction(
      () => document.querySelector('[data-image-id="1002"] img')?.naturalWidth > 0,
    );
    assert.notEqual(thumbnailRequests.get(1002).at(-1), manualRetry);
    await siblingCard.getByText("Vorschau nicht verfügbar").waitFor();
    assert.equal(thumbnailRequests.get(1003).length, siblingAttempts);

    const transientCard = page.locator('[data-image-id="1004"]');
    await transientCard.getByText("Vorschau nicht verfügbar").waitFor();
    unavailableThumbnails.delete(1003);
    unavailableThumbnails.delete(1004);
    const library = await (await page.request.get(webBase + "/api/library-identity")).json();
    await page.evaluate((library_id) => {
      window.galleryEvents.dispatchEvent(
        new MessageEvent("photo-source-recovered", {
          data: JSON.stringify({
            library_id,
            roots: { "/mnt/d/Backup-old": "return-1", "/series": "return-2" },
          }),
        }),
      );
    }, library.library_id);
    for (const id of [1003, 1004]) {
      await page.waitForFunction(
        (imageId) => document.querySelector(`[data-image-id="${imageId}"] img`)?.naturalWidth > 0,
        id,
      );
      assert.ok(
        thumbnailRequests.get(id).at(-1),
        "Transient recovery snapshot reuses no failed URL",
      );
    }

    // Cross an exact overscan boundary that sits inside a single render band.
    // Pixel-based updates would unmount that card, even though both viewports fit in the band.
    const insideBand = await pane.evaluate((element, band) => {
      const grid = element.querySelector(".image-window");
      const gridTop = grid.getBoundingClientRect().top;
      const rawTop = element.getBoundingClientRect().top - gridTop;
      const overscan = Math.max(650, element.clientHeight);
      for (const card of grid.querySelectorAll("[data-image-id]")) {
        const edge = card.getBoundingClientRect().bottom - gridTop + overscan;
        if (Math.floor((edge - 8) / band) === Math.floor((edge + 8) / band)) {
          return Math.round(element.scrollTop + edge - rawTop);
        }
      }
      return null;
    }, bandHeight);
    assert.notEqual(insideBand, null, "Fixture needs a card boundary inside the scroll band");
    const before = await scroll(insideBand - 6);
    assert.deepEqual(
      await scroll(insideBand + 6),
      before,
      "A nearby scroll rebuilt the mounted image window",
    );

    const firstVisible = await pane.evaluate((element) => {
      const bounds = element.getBoundingClientRect();
      return Array.from(element.querySelectorAll("[data-image-id]")).find((card) => {
        const rect = card.getBoundingClientRect();
        return rect.top >= bounds.top && rect.bottom <= bounds.bottom;
      })?.dataset.imageId;
    });
    assert.ok(firstVisible, "The window needs a fully visible card to focus");
    const opener = page.locator(`[data-image-id="${firstVisible}"] .image-gallery-card__open`);
    await opener.focus();
    const deepScroll = await pane.evaluate((element) => Math.floor(element.scrollHeight * 0.7));
    const deepCards = await scroll(deepScroll);
    assert.ok(deepCards.length > 1 && deepCards.length < photos.length / 2);
    await opener.and(page.locator(":focus")).waitFor();

    const hasVisibleCard = () =>
      page.waitForFunction((selector) => {
        const element = document.querySelector(selector);
        const bounds = element.getBoundingClientRect();
        return Array.from(element.querySelectorAll("[data-image-id]")).some((card) => {
          const rect = card.getBoundingClientRect();
          return rect.width > 0 && rect.bottom > bounds.top && rect.top < bounds.bottom;
        });
      }, paneSelector);
    await hasVisibleCard();
    await page.keyboard.press("Enter");
    await gallery.waitFor();
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });
    await opener.and(page.locator(":focus")).waitFor();
    const headingAction = page.getByRole("button", { name: "Ordner verwalten", exact: true });
    await headingAction.evaluate((button) => button.focus({ preventScroll: true }));
    await opener.waitFor({ state: "detached" });

    // Some platforms activate a button by pointer without making it the focus target.
    await scroll(insideBand);
    await opener.evaluate((button) => button.click());
    await gallery.waitFor();
    await scroll(deepScroll);
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });
    await headingAction.and(page.locator(":focus")).waitFor();
    await opener.waitFor({ state: "detached" });

    await page.setViewportSize({ width: 1600, height: 950 });
    for (let step = 0; step < 3; step++) await page.keyboard.press("Control+Equal");
    await page.waitForFunction(() => Number(document.documentElement.style.zoom) === 1.5);
    await scroll(await pane.evaluate((element) => Math.floor(element.scrollHeight * 0.5)));
    await hasVisibleCard();
    await page.keyboard.press("Control+0");
    await page.waitForFunction(() => Number(document.documentElement.style.zoom) === 1);

    await page.setViewportSize({ width: 320, height: 568 });
    await hasVisibleCard();
    await scroll(0);
    const firstCompactCard = page.locator('.image-window__card [data-image-id="1001"]');
    const visiblePhotoHeight = () =>
      firstCompactCard.evaluate((card) => {
        const photo = card.querySelector("img");
        if (!photo?.complete || !photo.naturalWidth) return 0;
        const rect = photo.getBoundingClientRect();
        const pane = card.closest(".page-content").getBoundingClientRect();
        return Math.max(
          0,
          Math.min(rect.bottom, pane.bottom, innerHeight) - Math.max(rect.top, pane.top),
        );
      });
    await firstCompactCard.locator("img").evaluate((photo) => photo.decode());
    assert.ok(
      (await visiblePhotoHeight()) >= 44,
      "The first compact photo must show at least 44 px before scrolling",
    );
    const initialCompactPhoto = await firstCompactCard.boundingBox();
    const filters = page.getByRole("button", { name: "Filter", exact: true });
    await filters.press("Enter");
    const filterPanel = page.getByRole("group", { name: "Filteroptionen" });
    await filterPanel.waitFor();
    const compactPhoto = await firstCompactCard.boundingBox();
    const filterBounds = await filterPanel.boundingBox();
    assert.ok(
      filterBounds.y >= 0 &&
        filterBounds.y + filterBounds.height + 44 <=
          Math.min(568, compactPhoto.y + compactPhoto.height),
      "Opening the filter must leave at least 44 px of the first image visible at 320 × 568",
    );
    assert.deepEqual(
      compactPhoto,
      initialCompactPhoto,
      "Opening filters must preserve the grid position",
    );
    await filterPanel.getByRole("button", { name: "Schließen", exact: true }).press("Escape");
    await filterPanel.waitFor({ state: "hidden" });
    await filters.and(page.locator(":focus")).waitFor();
    await filters.press("Enter");
    await filterPanel.getByRole("heading", { name: "Zeitraum", exact: true }).waitFor();
    await page.getByLabel("Aufgenommen ab").fill("2025-12-25");
    await page.getByLabel("Aufgenommen bis").fill("2025-12-01");
    await page.getByRole("button", { name: "Zeitraum anwenden" }).click();
    await page
      .getByRole("alert")
      .filter({ hasText: "Das Enddatum muss am oder nach dem Startdatum liegen." })
      .waitFor();
    await page.getByLabel("Aufgenommen bis").fill("");
    const applied = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return (
        url.pathname === "/api/images" &&
        url.searchParams.get("from_date") === "2025-12-25" &&
        !url.searchParams.has("to_date")
      );
    });
    await page.getByRole("button", { name: "Zeitraum anwenden" }).click();
    await applied;
    await first.click();
    await details.click();
    await page.evaluate(() => window.history.back());
    await details.and(page.locator(":focus")).waitFor();
    assert.equal(
      await details.getAttribute("aria-expanded"),
      "false",
      "Browser Back closed the gallery before its details",
    );
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });
    await filters.click();
    const activeFilters = page.getByRole("group", { name: "Aktive Filter", exact: true });
    const dateChip = activeFilters.getByRole("button", {
      name: "Aufnahmezeitraum entfernen",
      exact: true,
    });
    await dateChip.waitFor();
    await dateChip.press("Enter");
    await dateChip.waitFor({ state: "hidden" });
    await filters.and(page.locator(":focus")).waitFor();

    const refreshedId = 1005;
    const refreshedPhoto = photos.find((photo) => photo.id === refreshedId);
    const refreshedDetail = `**/api/images/${refreshedId}/detail`;
    await page.route(refreshedDetail, (route) =>
      deleted.has(refreshedId)
        ? route.fulfill({ status: 404, json: { detail: "Foto nicht gefunden." } })
        : route.fulfill({ json: { ...refreshedPhoto, filename: "Foto 5 aktualisiert" } }),
    );
    const publishRefresh = () =>
      page.evaluate(() =>
        window.galleryEvents.dispatchEvent(
          new MessageEvent("clusters", { data: JSON.stringify({ reason: "image_deleted" }) }),
        ),
      );
    // Only the photos near the viewport are in the page; Foto 5 is a few screens below at 320 px.
    await scroll(1500);
    await page.getByRole("button", { name: "Foto 5 in Galerie öffnen", exact: true }).click();
    const refreshedOriginal = gallery.locator(
      `.gallery-image:not(.gallery-image--preview)[src*="/images/${refreshedId}/file"]`,
    );
    await refreshedOriginal.waitFor();
    outOfWindow.add(refreshedId);
    const retainedDetail = page.waitForResponse(refreshedDetail);
    await publishRefresh();
    assert.equal((await retainedDetail).status(), 200);
    await page.locator(`[data-image-id="${refreshedId}"]`).waitFor({ state: "detached" });
    await gallery.getByText("Foto 5 aktualisiert", { exact: true }).waitFor();
    await refreshedOriginal.waitFor();
    deleted.add(refreshedId);
    const removedDetail = page.waitForResponse(refreshedDetail);
    await publishRefresh();
    assert.equal((await removedDetail).status(), 404);
    await gallery.waitFor({ state: "hidden" });

    await page.getByRole("button", { name: "Fotos auswählen", exact: true }).click();
    await page.getByRole("button", { name: "Foto 1 auswählen", exact: true }).click();
    await page.getByRole("button", { name: "Foto 2 auswählen", exact: true }).click();
    await page.getByText("2 ausgewählt", { exact: true }).waitFor();
    outOfWindow.add(1001);
    outOfWindow.add(1002);
    deleted.add(1001);
    await page.evaluate(() =>
      window.galleryEvents.dispatchEvent(
        new MessageEvent("clusters", { data: JSON.stringify({ reason: "image_deleted" }) }),
      ),
    );
    await page.locator('[data-image-id="1001"]').waitFor({ state: "detached" });
    await page.getByText("1 ausgewählt", { exact: true }).waitFor();
    assert.deepEqual(
      checked,
      [[1001, 1002]],
      "Lookup should confirm missing IDs outside the currently loaded window",
    );
    await page.goto(`${webBase}/#/weltkarte/foto/1001`);
    await page
      .getByRole("alert")
      .filter({ hasText: "Für dieses Foto ist kein Standort mehr verfügbar." })
      .waitFor();
    console.log(
      "PASS windowed gallery: unobscured originals with details open, action labels, workspace zoom, live refresh, details Back, pagination, filter focus and authoritative deletion",
    );
  } finally {
    await page.close();
  }
  await photoNavigationFlow(browser, errors, newPage, webBase);
};

// Jumping through a long list, selecting all hits, reading-order grid, face labels.
async function photoNavigationFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1024, 650, errors);
  const thumbnail =
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="blue"/></svg>';
  const face = (id, index, name = null) => ({
    id,
    bbox_x: 5 + index * 17,
    bbox_y: 45,
    bbox_w: 12,
    bbox_h: 12,
    cluster_id: 7,
    person_name: name,
    review_status: "active",
  });
  const photos = Array.from({ length: 400 }, (_, index) => ({
    id: index + 2001,
    filename: `Bild ${index + 1}`,
    directory: "/fixture",
    image_path: `/fixture/b${index + 1}.jpg`,
    content_hash: null,
    created_at: null,
    image_width: 100,
    image_height: 100,
    location_count: 1,
    locations: [],
    faces: [],
  }));
  photos.forEach((photo, index) => {
    photo.created_at = index < 150 ? "2026-03-15" : index < 300 ? "2026-02-14" : "2026-01-13";
  });
  photos[0].faces = [0, 1, 2, 3, 4].map((index) => face(9000 + index, index));
  photos[1].faces = [face(9100, 0), face(9101, 1), face(9102, 2, "Anna")];
  // Jan 100, Feb 150, Mar 150 (newest first): offsets 0, 150, 300 in list order.
  const timeline = {
    sort_by: "date",
    sort_direction: "desc",
    total: 400,
    generation: "1:a",
    buckets: [
      { month: "2026-03", count: 150, offset: 0 },
      { month: "2026-02", count: 150, offset: 150 },
      { month: "2026-01", count: 100, offset: 300 },
    ],
  };
  const listRequests = [];
  let holdSelection = null;
  const pauseSelectionPage = () => {
    let release, markRequested;
    const response = new Promise((resolve) => {
      release = resolve;
    });
    const requested = new Promise((resolve) => {
      markRequested = resolve;
    });
    const hold = { response, markRequested };
    holdSelection = hold;
    return {
      requested,
      release: () => {
        if (holdSelection === hold) holdSelection = null;
        release();
      },
    };
  };
  try {
    await page.addInitScript(() => {
      window.EventSource = class extends EventTarget {
        static CONNECTING = 0;
        constructor() {
          super();
          window.galleryEvents = this;
        }
        close() {}
      };
    });
    await page.route("**/api/images?**", async (route) => {
      const params = new URL(route.request().url()).searchParams;
      const offset = Number(params.get("offset"));
      const limit = Number(params.get("limit"));
      const source = params.getAll("persons").includes("Wenige") ? photos.slice(0, 30) : photos;
      listRequests.push({
        offset,
        limit,
        search: params.get("search"),
        sort: params.get("sort_direction"),
      });
      if (holdSelection && limit === 200 && offset === 200) {
        holdSelection.markRequested();
        await holdSelection.response;
      }
      const items = source.slice(offset, offset + limit);
      return route.fulfill({
        json: {
          items,
          offset,
          limit,
          total: source.length,
          has_more: offset + items.length < source.length,
          available_persons: [],
        },
      });
    });
    let timelineReads = 0;
    await page.route("**/api/images/timeline?**", (route) => {
      timelineReads += 1;
      return route.fulfill({ json: timeline });
    });
    await page.route(/\/api\/images\/\d+\/thumbnail(\?.*)?$/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: thumbnail }),
    );
    await page.goto(`${webBase}/#/bilder`);
    const cardIds = () =>
      page.evaluate(() =>
        [...document.querySelectorAll(".image-window__card [data-image-id]")].map((card) =>
          Number(card.dataset.imageId),
        ),
      );
    await page.locator('[data-image-id="2001"]').waitFor();
    assert.equal(listRequests[0].limit, 120, "The first page shows 120 photos");

    // Reading-order DOM: cards follow the list, not the columns, for few and many photos.
    const ordered = (ids) => ids.every((id, index) => index === 0 || id > ids[index - 1]);
    assert.ok(ordered(await cardIds()) && (await cardIds()).length >= 8);
    assert.equal(await page.locator(".masonry-column").count(), 0);
    assert.ok(
      (await page
        .locator('[data-image-id="2003"] button:not(:disabled):not([tabindex="-1"])')
        .count()) <= 2,
      "A photo card keeps at most two tab stops",
    );
    await page.locator('[data-image-id="2003"] .image-gallery-card__open').focus();
    const focusedIds = [];
    for (let step = 0; step < 6; step += 1) {
      await page.keyboard.press("Tab");
      focusedIds.push(
        await page.evaluate(() =>
          Number(document.activeElement?.closest("[data-image-id]")?.dataset.imageId),
        ),
      );
    }
    assert.ok(
      focusedIds.every((id, index) => index === 0 || id >= focusedIds[index - 1]) &&
        focusedIds.at(-1) <= 2007,
      `Tab left the reading order: ${focusedIds}`,
    );

    // Face labels: one chip instead of five identical badges; named faces keep their badge; targets are 24px high.
    const crowded = page.locator('[data-image-id="2001"]');
    await crowded.locator(".hologram-count-chip").waitFor();
    assert.equal((await crowded.locator(".hologram-count-chip").innerText()).trim(), "5 Gesichter");
    assert.equal(await crowded.locator(".hologram-label").count(), 0);
    const named = page.locator('[data-image-id="2002"]');
    await named.locator(".hologram-label").first().waitFor();
    assert.equal(await named.locator(".hologram-label").count(), 3);
    const heights = await named
      .locator(".hologram-label--interactive")
      .evaluateAll((labels) => labels.map((label) => label.getBoundingClientRect().height));
    assert.ok(
      heights.length > 0 && heights.every((height) => height >= 23.5),
      `Interactive labels are ${heights} px high`,
    );
    await crowded.locator(".hologram-count-chip").click();
    const gallery = page.getByRole("dialog", { name: "Bildansicht" });
    await gallery.waitFor();
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });

    // The face marker choice is remembered across reloads.
    const filtersToggle = page.getByRole("button", { name: "Filter", exact: true });
    await page.getByRole("button", { name: "Ansicht", exact: true }).click();
    const groups = page.getByRole("group", { name: "Gruppierung nach Dateidatum" });
    const continuous = groups.getByRole("button", { name: "Keine Gruppierung" });
    assert.equal(await continuous.getAttribute("aria-pressed"), "true");
    const march = page.getByRole("heading", { name: "März 2026" });
    await groups.getByRole("button", { name: "Monat" }).click();
    await march.waitFor();
    const overlayMode = page.getByRole("group", { name: "Gesichtsmarkierungen" });
    const none = overlayMode.getByRole("button", { name: "Keine Markierungen" });
    await none.click();
    await page.waitForFunction(
      () => document.querySelectorAll(".hologram-label, .hologram-count-chip").length === 0,
    );
    await page.reload();
    await page.locator('[data-image-id="2001"]').waitFor();
    assert.equal(await page.locator(".hologram-label, .hologram-count-chip").count(), 0);
    await page.getByRole("button", { name: "Ansicht", exact: true }).click();
    assert.equal(await none.getAttribute("aria-pressed"), "true");
    await march.waitFor();
    await continuous.click();
    await march.waitFor({ state: "hidden" });
    const all = overlayMode.getByRole("button", { name: "Alle Gesichter" });
    await all.click();
    await all.press("Escape");

    // Timeline: jump to February of the file date; the list continues from there and can return to the start.
    await filtersToggle.click();
    const timelineTrigger = page.getByRole("button", { name: "Zeitleiste", exact: true });
    await timelineTrigger.click();
    const hint = page.getByText("Dateidatum", { exact: false }).first();
    await hint.waitFor();
    const february = page.getByRole("button", {
      name: "Februar 2026, 150 Fotos, ab hier anzeigen",
      exact: true,
    });
    await february.click();
    const chip = page.getByRole("button", { name: /^Ab Februar 2026 · Zum Anfang$/ });
    await chip.waitFor();
    await page.locator('[data-image-id="2151"]').waitFor();
    assert.equal((await cardIds())[0], 2151, "The list starts at the first photo of February");
    const jumped = listRequests.filter((request) => request.offset === 150);
    assert.equal(jumped.length >= 1 && jumped[0].limit === 120, true);
    assert.ok(timelineReads >= 2, "The offset is read again right before the jump");
    // Scroll-driven loading continues behind the loaded photos.
    const pane = page.locator(paneSelector);
    await page.waitForFunction(
      ({ paneSelector, last }) => {
        const element = document.querySelector(paneSelector);
        if (element.querySelector(`[data-image-id="${last}"]`)) return true;
        element.scrollTop = element.scrollHeight;
        return false;
      },
      { paneSelector, last: 2001 + 150 + 119 + 1 },
      { polling: 150 },
    );
    assert.ok(
      listRequests.some((request) => request.offset === 270),
      "Load more continues at base offset + loaded photos",
    );
    // A refresh while jumped never restarts at the first photo of the list.
    const before = listRequests.length;
    await page.evaluate(() =>
      window.galleryEvents.dispatchEvent(
        new MessageEvent("clusters", { data: JSON.stringify({ reason: "image_deleted" }) }),
      ),
    );
    await page.waitForFunction(() => true);
    await page.waitForTimeout(1800);
    assert.deepEqual(
      listRequests.slice(before).filter((request) => request.limit > 1 && request.offset < 150),
      [],
      "A background refresh read the list from its start while it was jumped",
    );
    const repeatMonth = async (button, offset) => {
      if ((await filtersToggle.getAttribute("aria-expanded")) !== "true")
        await filtersToggle.evaluate((element) => element.click());
      await timelineTrigger.evaluate((element) => element.click());
      await button.and(page.locator(":enabled")).waitFor();
      const scrollTop = await pane.evaluate((element) => {
        element.scrollTop = 650;
        return element.scrollTop;
      });
      assert.ok(
        scrollTop > 500,
        "The viewport is below the first photo before selecting the month again",
      );
      const readsBeforeJump = listRequests.length;
      // Avoid Playwright scrolling the button into view before the click.
      await button.evaluate((element) => element.click());
      await page.getByRole("dialog", { name: "Zeitleiste" }).waitFor({ state: "detached" });
      await page.waitForFunction(
        (selector) => document.querySelector(selector).scrollTop < 2,
        paneSelector,
      );
      assert.ok(
        !listRequests
          .slice(readsBeforeJump)
          .some((request) => request.offset === offset && request.limit === 120),
        "Repeating a month resets the scroll without reloading the same first page",
      );
    };
    await repeatMonth(february, 150);
    await chip.click();
    await page.locator('[data-image-id="2001"]').waitFor();
    await chip.waitFor({ state: "hidden" });
    assert.equal((await cardIds())[0], 2001);
    await repeatMonth(
      page.getByRole("button", { name: "März 2026, 150 Fotos, ab hier anzeigen", exact: true }),
      0,
    );

    // Select the photos shown so far, then start a bulk selection.
    const selecting = page.getByRole("button", { name: "Fotos auswählen", exact: true });
    await selecting.click();
    const more = page.getByRole("button", { name: "Mehr", exact: true });
    const menu = page.getByRole("group", { name: "Weitere Auswahlaktionen" });
    await more.click();
    await menu.getByRole("button", { name: "Geladene Fotos wählen (120)", exact: true }).click();
    await page.getByRole("status").filter({ hasText: "120 ausgewählt" }).waitFor();
    const progress = page.getByRole("status").filter({ hasText: "200 von 400 werden gewählt …" });
    const noSelection = page.getByRole("status").filter({ hasText: "0 ausgewählt" });
    const startBulkSelection = async () => {
      await more.click();
      await menu.getByRole("button", { name: "Alle 400 Treffer wählen", exact: true }).click();
    };
    const first = pauseSelectionPage();
    listRequests.length = 0;
    await startBulkSelection();
    await first.requested;
    await progress.waitFor();
    const toolbar = page.getByRole("group", { name: "Fotoauswahl", exact: true });
    assert.ok(
      await toolbar.getByRole("button", { name: "Zum Album hinzufügen", exact: true }).isDisabled(),
    );
    assert.ok(
      await toolbar.getByRole("button", { name: "Zu Favoriten", exact: true }).isDisabled(),
    );
    await crowded.locator(".image-gallery-card__open").click({ button: "right" });
    const contextMenu = page.getByRole("menu", { name: "Fotoaktionen" });
    assert.ok(
      await contextMenu
        .getByRole("menuitem", { name: /Auswahl zu Favoriten hinzufügen/ })
        .isDisabled(),
    );
    assert.ok(
      await contextMenu
        .getByRole("menuitem", { name: /120 Fotos zum Album hinzufügen/ })
        .isDisabled(),
    );
    await page.keyboard.press("Escape");
    await more.click();
    await menu.getByRole("button", { name: "Auswahl aufheben", exact: true }).click();
    await noSelection.waitFor();

    // A previous response may still arrive while the next selection is running.
    const second = pauseSelectionPage();
    await startBulkSelection();
    await second.requested;
    first.release();
    await progress.waitFor();
    await page.getByRole("button", { name: "Abbrechen", exact: true }).click();
    second.release();
    await noSelection.waitFor();

    const third = pauseSelectionPage();
    await startBulkSelection();
    await third.requested;
    await page.getByRole("button", { name: "Auswahl beenden", exact: true }).click();
    third.release();
    await toolbar.waitFor({ state: "hidden" });
    await selecting.click();
    await noSelection.waitFor();
    await startBulkSelection();
    await page.getByRole("status").filter({ hasText: "400 ausgewählt" }).waitFor();
    await page.getByRole("status").filter({ hasText: "400 Treffer gewählt." }).waitFor();
    const fetched = listRequests
      .filter((request) => request.limit === 200)
      .map((request) => request.offset);
    assert.deepEqual(
      [...new Set(fetched)],
      [0, 200],
      "All hits are read in two pages of 200 with the list filters",
    );
    // A deletion changes the offsets of an otherwise unchanged query.
    const changed = pauseSelectionPage();
    await startBulkSelection();
    await changed.requested;
    await page.evaluate(() =>
      window.galleryEvents.dispatchEvent(
        new MessageEvent("clusters", { data: JSON.stringify({ reason: "image_deleted" }) }),
      ),
    );
    await progress.waitFor({ state: "hidden" });
    changed.release();
    // The filter tools are replaced by selection actions. An incoming person link still cancels
    // a pending selection immediately and displays only that new scope.
    const last = pauseSelectionPage();
    await startBulkSelection();
    await last.requested;
    const search = page.getByRole("searchbox", { name: "Fotos suchen" });
    await search.waitFor({ state: "hidden" });
    await page.evaluate(() => {
      window.location.hash = "#/bilder/person/Wenige";
    });
    await page.waitForFunction(
      () =>
        document.querySelectorAll(".image-window__card").length > 0 &&
        document.querySelector(".filter-bar__result")?.textContent?.includes("30"),
    );
    last.release();
    await toolbar.waitFor({ state: "hidden" });
    assert.ok(ordered(await cardIds()));
    assert.equal(await page.locator(".masonry-column").count(), 0);
    console.log(
      "PASS photo navigation: reading-order grid, face label chip, timeline jump, select all hits and remembered face markers",
    );
  } finally {
    await page.close();
  }
}

async function assertPhotoFits(
  gallery,
  width,
  height,
  { unobscured = false, minWidth = 0, minHeight = 0 } = {},
) {
  await gallery
    .page()
    .waitForFunction(
      ({ width, height, unobscured, minWidth, minHeight }) => {
        const photo = document.querySelector(".gallery-image:not(.gallery-image--preview)");
        if (photo?.naturalWidth !== width || photo.naturalHeight !== height || !photo.parentElement)
          return false;
        const photoBounds = photo.getBoundingClientRect();
        const galleryBounds = photo.closest(".fullscreen-gallery").getBoundingClientRect();
        const stage = photo.closest(".gallery-stage");
        const stageBounds = stage.getBoundingClientRect();
        const padding = getComputedStyle(stage);
        const scale = Number(document.documentElement.style.zoom || 1);
        const availableWidth =
          stageBounds.width -
          (parseFloat(padding.paddingLeft) + parseFloat(padding.paddingRight)) * scale;
        const availableHeight =
          stageBounds.height -
          (parseFloat(padding.paddingTop) + parseFloat(padding.paddingBottom)) * scale;
        const photoScale = Math.min(availableWidth / width, availableHeight / height);
        if (unobscured) {
          // Geometry alone passes if a drawer clips or covers an otherwise correctly sized image.
          const sample = [0.05, 0.5, 0.95];
          if (
            !sample.every((x) =>
              sample.every(
                (y) =>
                  document.elementFromPoint(
                    photoBounds.left + x * photoBounds.width,
                    photoBounds.top + y * photoBounds.height,
                  ) === photo,
              ),
            )
          )
            return false;
        }
        return (
          photoScale > 0 &&
          Math.round(photoBounds.width) >= minWidth &&
          Math.round(photoBounds.height) >= minHeight &&
          Math.abs(galleryBounds.width - innerWidth) <= 1 &&
          Math.abs(galleryBounds.height - innerHeight) <= 1 &&
          Math.abs(photoBounds.width - width * photoScale) <= 2 &&
          Math.abs(photoBounds.height - height * photoScale) <= 2 &&
          photoBounds.left >= 0 &&
          photoBounds.top >= 0 &&
          photoBounds.right <= innerWidth &&
          photoBounds.bottom <= innerHeight
        );
      },
      { width, height, unobscured, minWidth, minHeight },
    )
    .catch(async (error) => {
      const viewport = gallery.page().viewportSize();
      const context = unobscured ? "with details open and no photo overlap" : "in the gallery";
      const layout = await gallery.evaluate((element) => {
        const photo = element.querySelector(".gallery-image:not(.gallery-image--preview)");
        if (!photo) return null;
        const image = photo.getBoundingClientRect();
        const stage = photo.closest(".gallery-stage").getBoundingClientRect();
        const hits = [0.05, 0.5, 0.95].map((x) =>
          [0.05, 0.5, 0.95].map(
            (y) =>
              document.elementFromPoint(image.left + x * image.width, image.top + y * image.height)
                ?.className,
          ),
        );
        return { image, stage, hits };
      });
      throw new Error(
        `The ${width}×${height} original did not fit at ${viewport.width}×${viewport.height} ${context}: ${JSON.stringify(layout)}`,
        { cause: error },
      );
    });
}

async function assertRenderedLabel(gallery, name) {
  const button = gallery.getByRole("button", { name, exact: true });
  await button.waitFor();
  const textWidth = await button.evaluate((element, label) => {
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    let text;
    while ((text = walker.nextNode()) && text.textContent.trim() !== label) {
      // Ignore icons and layout whitespace.
    }
    if (!text || Number.parseFloat(getComputedStyle(text.parentElement).fontSize) === 0) return 0;
    const range = document.createRange();
    range.selectNodeContents(text);
    const bounds = range.getBoundingClientRect();
    return bounds.left >= 0 && bounds.right <= innerWidth ? bounds.width : 0;
  }, name);
  assert.ok(textWidth > 10, `The ${name} button must render its text at 800 px`);
}
