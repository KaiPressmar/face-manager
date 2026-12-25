#!/usr/bin/env node
/* Capture README screenshots. Run through scripts/readme-screenshots.sh, which seeds the example library
 * (scripts/readme-screenshot-fixture.py), starts the API and Vite, and converts the PNGs to WebP. */
const { setMapStyle, openMapDisplay } = require("../frontend/tests/map-controls.cjs");
const fs = require("node:fs");
const path = require("node:path");
const { chromium, devices } = require("playwright");

const web = process.env.README_WEB_BASE;
const api = process.env.README_API_BASE;
const pngDir = process.env.README_PNG_DIR;
if (!web || !api || !pngDir) {
  console.error("Run through scripts/readme-screenshots.sh.");
  process.exit(1);
}
const fixture = JSON.parse(fs.readFileSync(process.env.README_FIXTURE_MANIFEST, "utf8"));
const only = new Set(
  (process.env.README_SCREENSHOTS_ONLY || "")
    .split(",")
    .map((name) => name.trim())
    .filter(Boolean),
);
const DESKTOP = { width: 1440, height: 900 };
const RESTORE_INPUT = 'input[type="file"][accept=".sqlite,.db,application/octet-stream"]';
const COMPACT = { width: 390, height: 844 };
const EILEEN = fixture.persons.eileen;
// README_SCREENSHOT_DEBUG_DIR receives a screenshot of the page a scene failed on.
const debugDir = process.env.README_SCREENSHOT_DEBUG_DIR;
let lastPage;

async function apiJson(route, init) {
  const response = await fetch(`${api}${route}`, init);
  if (!response.ok) throw new Error(`${route}: HTTP ${response.status}`);
  return response.json();
}

async function waitFor(check, label, timeout = 120000) {
  const started = Date.now();
  for (;;) {
    if (await check()) return;
    if (Date.now() - started > timeout) throw new Error(`Timed out waiting for ${label}`);
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

/** Wait until the background work the screenshots depend on has been published. */
async function waitForLibrary() {
  await waitFor(async () => {
    const response = await fetch(`${api}/person-batch-suggestions?limit=10`);
    return (
      response.headers.get("x-person-batch-suggestions-reviewable") === "1" &&
      (await response.json()).items.length > 0
    );
  }, "Pro Person suggestions");
  await waitFor(
    async () => (await apiJson("/assignment-review/status")).complete,
    "assignment review",
  );
}

/** Wait for background work (face crop warmup, regrouping), so no page reports it finishing mid-scene. */
/** Read the background activities (photo metadata, folder checks) from the event stream's first snapshot. */
async function backgroundActivities() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 1500);
  let text = "";
  try {
    const response = await fetch(`${api}/events`, { signal: controller.signal });
    const decoder = new TextDecoder();
    for await (const chunk of response.body) {
      text += decoder.decode(chunk, { stream: true });
      const match = /event: background-activities\r?\ndata: (.*)\r?\n/.exec(text);
      if (match) return JSON.parse(match[1]).activities;
    }
  } catch {
    // No snapshot yet: treat as idle.
  } finally {
    clearTimeout(timer);
    controller.abort();
  }
  return [];
}

async function waitForIdle() {
  await waitFor(
    async () => {
      const states = await Promise.all(
        ["/thumbnail-warmup", "/autocluster-tasks"].map((route) => apiJson(route)),
      );
      states.push(await backgroundActivities());
      return !/"status":"(running|queued|pending)"/.test(JSON.stringify(states));
    },
    "background tasks",
    90000,
  ).catch(() => console.warn("  background tasks still running"));
}

async function newPage(browser, viewport, { dpr = 1 } = {}) {
  const context = await browser.newContext({
    viewport,
    deviceScaleFactor: dpr,
    colorScheme: "dark",
    locale: "de-DE",
    timezoneId: "Europe/Berlin",
  });
  const page = await context.newPage();
  page.setDefaultTimeout(20000);
  page.on("pageerror", (error) => console.warn(`  page error: ${error.message}`));
  // Track API requests (not the event stream) so captures wait for data and face crops.
  const inFlight = new Set();
  const done = (request) => inFlight.delete(request);
  page.on("request", (request) => {
    if (request.url().includes("/api/") && request.resourceType() !== "eventsource")
      inFlight.add(request);
  });
  page.on("requestfinished", done);
  page.on("requestfailed", done);
  page.inFlight = inFlight;
  lastPage = page;
  return page;
}

async function open(page, hash) {
  await page.goto(`${web}/${hash}`);
  await page.locator(".topbar-theme__trigger").waitFor();
}

/** No API request in flight, visible images decoded and no loading indicator, all stable for a moment. */
async function settle(page, { quiet = 800, timeout = 30000 } = {}) {
  const started = Date.now();
  let stableSince = 0;
  let previous = "";
  while (Date.now() - started < timeout) {
    const state = await page.evaluate(() => {
      const images = Array.from(document.images).filter((image) => {
        const box = image.getBoundingClientRect();
        return box.width > 0 && box.bottom > 0 && box.top < window.innerHeight;
      });
      const loading = document.querySelector('[aria-busy="true"], .spinner, .loading-spinner');
      return {
        ready: !loading && images.every((image) => image.complete && image.naturalWidth > 0),
        count: images.length,
      };
    });
    const key = `${state.ready}:${state.count}:${page.inFlight.size}`;
    if (state.ready && page.inFlight.size === 0 && key === previous) {
      if (!stableSince) stableSince = Date.now();
      if (Date.now() - stableSince >= quiet) return;
    } else {
      stableSince = 0;
    }
    previous = key;
    await page.waitForTimeout(150);
  }
  console.warn("  the page did not settle");
}

/** The face grids load crops for the settled viewport; a tiny scroll keeps that current. */
async function nudgeScroll(page) {
  await page.evaluate(() => {
    for (const scroller of [document.querySelector(".page-content"), document.scrollingElement]) {
      if (!scroller) continue;
      scroller.scrollBy(0, 1);
      scroller.scrollBy(0, -1);
    }
  });
}

/**
 * Save a PNG of the viewport, of an element (`element`) or of a region (`clip`). `from` crops a region of
 * `size` whose top left corner sits `pad` pixels above and left of that element.
 */
async function capture(page, name, { element, clip, from, size, pad = 16, live = false } = {}) {
  await nudgeScroll(page);
  await settle(page);
  // Let short background tasks finish so the top bar reads „Bereit“ (not for scenes that show running work).
  if (!live)
    await page
      .getByText("Im Hintergrund")
      .first()
      .waitFor({ state: "hidden", timeout: 30000 })
      .catch(() => {});
  // A task that finished meanwhile leaves „1 abgeschlossen“; opening and closing the activities resets it.
  const activities = page.locator('[aria-controls="activity-center-popover"]');
  if (
    !live &&
    (await activities.count()) &&
    /\d+ abgeschlossen/.test(await activities.first().innerText()) &&
    !(await page.locator("#activity-center-popover").isVisible())
  ) {
    for (const last of [false, true]) {
      await activities.first().evaluate((button, blur) => {
        button.click();
        if (blur) button.blur();
      }, last);
      await page.waitForTimeout(400);
    }
  }
  const file = path.join(pngDir, `${name}.png`);
  if (from) {
    const box = await from.boundingBox();
    const viewport = page.viewportSize();
    const x = Math.max(0, Math.round(box.x - pad));
    const y = Math.max(0, Math.round(box.y - pad));
    clip = {
      x,
      y,
      width: Math.min(size.width, viewport.width - x),
      height: Math.min(size.height, viewport.height - y),
    };
  }
  if (element) await element.screenshot({ path: file });
  else await page.screenshot({ path: file, ...(clip ? { clip } : {}) });
  if (process.env.README_SCREENSHOT_LIGHT_OUT) {
    // Recheck the same state and viewport in light mode, including any open panel.
    await page.emulateMedia({ colorScheme: "light" });
    await page.locator('html[data-color-scheme="light"]').waitFor({ state: "attached" });
    await page.waitForTimeout(300);
    const lightFile = path.join(process.env.README_SCREENSHOT_LIGHT_OUT, `${name}.png`);
    if (element) await element.screenshot({ path: lightFile });
    else await page.screenshot({ path: lightFile, ...(clip ? { clip } : {}) });
    await page.emulateMedia({ colorScheme: "dark" });
  }
  console.log(`captured ${name}`);
}

async function openThemeMenu(page) {
  await page.locator(".topbar-theme__trigger").click();
  await page.getByRole("menuitemradio", { name: "Dunkel" }).waitFor();
}

async function openProPerson(page) {
  await open(page, "#/gesichter-pruefen/vorschlaege");
  await page.getByRole("button", { name: "Sammelprüfung nach Person" }).click();
  await page.locator(".person-batch-card__header").first().waitFor();
}

async function assignmentCase(query, kind, match = () => true) {
  const result = await apiJson(`/assignment-review?${query}`);
  const item = result.items.find((entry) => entry.kind === kind && match(entry));
  if (!item) throw new Error(`No ${kind} case`);
  return item;
}

const pageHeading = (page) => page.locator("h1").first();

/** The main area without the sidebar and the top bar, `height` pixels tall. */
async function contentClip(page, height) {
  const box = await page.locator(".page-content").first().boundingBox();
  return { x: Math.round(box.x), y: Math.round(box.y), width: Math.round(box.width), height };
}

/** Scroll the page so that `locator` sits `offset` pixels below the top of the scroll area. */
async function scrollToTop(locator, offset = 12) {
  await locator.evaluate((element, gap) => {
    element.scrollIntoView({ block: "start" });
    const scroller = element.closest(".page-content") || document.scrollingElement;
    scroller.scrollBy(0, -gap);
  }, offset);
}

async function setPreferences(values) {
  await apiJson("/ui-preferences", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ values }),
  });
}

/** Open the map history and pick the first trip under „Reisen entdecken“. */
async function openTrips(page) {
  await open(page, "#/weltkarte");
  await page.getByRole("button", { name: "Verlauf", exact: true }).first().click();
  const stopsPane = page
    .getByRole("group", { name: "Kartenansicht" })
    .getByRole("button", { name: "Stopps", exact: true });
  if (await stopsPane.isVisible()) await stopsPane.click();
  const trips = page.locator("summary", { hasText: "Reisen entdecken" }).first();
  await trips.waitFor();
  return trips;
}

/** Click a photo tile; the grid renders tiles as they scroll into view. */
async function clickTile(page, name) {
  const tile = page.getByRole("button", { name });
  for (let attempt = 0; attempt < 20 && !(await tile.count()); attempt += 1) {
    await page.mouse.wheel(0, 500);
    await page.waitForTimeout(300);
  }
  await tile.click();
}

async function openPortraitAlbum(page) {
  await open(page, "#/bilder");
  await page.getByRole("button", { name: "Albumfilter", exact: true }).click();
  await page.getByRole("button", { name: "Album Porträts und Gruppen anzeigen" }).click();
  await page.getByRole("button", { name: "Fotos auswählen" }).click();
}

async function openPhoto(page, search, filename) {
  await open(page, "#/bilder");
  await page.getByRole("searchbox", { name: "Fotos suchen", exact: true }).fill(search);
  const tile = page.getByRole("button", { name: `${filename} in Galerie öffnen` });
  await tile.click();
}

/** Wait until the photo book preview shows a rendered page. */
async function photobookPreview(page) {
  await page.locator('.gps-album-dialog__preview[aria-busy="false"] img').first().waitFor();
  await page.waitForFunction(() => {
    const image = document.querySelector(".gps-album-dialog__preview img");
    return image && image.complete && image.naturalWidth > 0;
  });
  await page.waitForTimeout(400);
}

/** Open the photo book dialog of the example trip (map history, „Reisen entdecken“, „Fotobuchbild gestalten“). */
async function openPhotobook(page) {
  const trips = await openTrips(page);
  await trips.click();
  await page.getByRole("group", { name: "Reisevorschläge" }).getByRole("button").first().click();
  const design = page.getByRole("button", { name: "Fotobuchbild gestalten" }).first();
  // Narrow windows keep it under „Auswahl“.
  await design
    .waitFor({ timeout: 3000 })
    .catch(() => page.getByRole("button", { name: "Aktionen", exact: true }).first().click());
  await design.click();
  const dialog = page.getByRole("dialog", { name: "Fotobuchbild erstellen" });
  await dialog.waitFor();
  await photobookPreview(page);
  return dialog;
}

/** Choose an option of a select in the photo book dialog and wait for the new preview. */
async function photobookChoose(page, dialog, label, option) {
  await dialog.getByLabel(label, { exact: true }).selectOption({ label: option });
  await page.waitForTimeout(300);
  await photobookPreview(page);
}

/** Open a closed `<details>` of the dialog by its summary text. */
async function photobookOpen(dialog, summary) {
  const details = dialog
    .locator("details", { has: dialog.page().locator("summary", { hasText: summary }) })
    .first();
  if (!(await details.evaluate((element) => element.open)))
    await details.locator("summary").first().click();
  return details;
}

/** Scroll the dialog's design column so `locator` is at its top. */
async function photobookScrollTo(locator) {
  await locator.evaluate((element) => {
    const scroller =
      element.closest(".gps-album-dialog__editor") || element.closest(".gps-album-dialog");
    const offset = element.getBoundingClientRect().top - scroller.getBoundingClientRect().top;
    scroller.scrollTop += offset - 8;
  });
}

// Scenes run in this order; the ones that change the library come last.
const scenes = {
  async appearance(browser) {
    const page = await newPage(browser, { width: 1440, height: 1000 });
    await open(page, "#/einstellungen");
    await openThemeMenu(page);
    await capture(page, "appearance");
  },
  async "appearance-compact"(browser) {
    const page = await newPage(browser, COMPACT);
    await open(page, "#/einstellungen");
    await openThemeMenu(page);
    await capture(page, "appearance-compact");
  },
  async "people-directory"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/gesichter-pruefen/verzeichnis");
    await page.locator(".person-directory__tile").filter({ hasText: "Grace" }).first().waitFor();
    await capture(page, "people-directory");
  },
  async "people-tools"(browser) {
    for (const [name, viewport] of [
      ["people-order", DESKTOP],
      ["people-sections-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/gesichter-pruefen/verzeichnis");
      await page.locator(".person-directory__tile").first().waitFor();
      if (viewport === COMPACT) {
        await page.locator("[data-section-switch]").click();
        await page.getByRole("button", { name: /^Ohne Namen/ }).waitFor();
      } else {
        await page.getByRole("button", { name: "Sortierung", exact: true }).click();
        await page.getByRole("button", { name: "Anzahl Gesichter", exact: true }).waitFor();
      }
      await capture(page, name);
    }
  },
  async "people-profile"(browser) {
    for (const [name, viewport] of [
      ["people-profile", DESKTOP],
      ["people-profile-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, `#/gesichter-pruefen/person/${EILEEN}`);
      await page
        .locator(".person-directory__grid--photos .person-directory__tile")
        .first()
        .waitFor();
      await capture(page, name);
    }
  },
  async "people-management"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, `#/gesichter-pruefen/person/${EILEEN}`);
    await page.getByRole("button", { name: "Person verwalten" }).first().click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Spitzname").fill("Ellie");
    await dialog.getByText("Angezeigt als").first().waitFor();
    await capture(page, "people-management", { element: dialog });
  },
  async "people-review"(browser) {
    for (const [name, viewport] of [
      ["people-review", DESKTOP],
      ["people-suggestions-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/gesichter-pruefen/vorschlaege");
      // Z–A lists Grace before Eileen, so both persons are in view.
      await page.getByRole("button", { name: "Sortierung", exact: true }).click();
      await page.getByRole("button", { name: "Personen Z–A", exact: true }).click();
      await page.getByText("Grace", { exact: true }).first().waitFor();
      await capture(page, name);
    }
  },
  async "people-suggestion-batch"(browser) {
    const page = await newPage(browser, DESKTOP);
    await openProPerson(page);
    await capture(page, "people-suggestion-batch");
  },
  async "people-suggestion-batch-confirm"(browser) {
    // The full batch is explicit; canceling leaves the library as it was.
    const page = await newPage(browser, DESKTOP);
    await openProPerson(page);
    await page.getByRole("button", { name: "Weitere Vorschlagsaktionen" }).click();
    await page.getByRole("button", { name: /^Alle .* der Auswahl zuordnen/ }).click();
    const confirmation = page.getByRole("dialog", { name: "Ganze Auswahl zuordnen?" });
    const unseen = confirmation.getByRole("button", { name: /^Alle .* zuordnen$/ });
    await unseen.waitFor();
    await capture(page, "people-suggestion-batch-confirm");
    await confirmation.getByRole("button", { name: "Abbrechen", exact: true }).click();
  },
  async "people-suggestion-batch-compact"(browser) {
    const page = await newPage(browser, COMPACT);
    await openProPerson(page);
    await page
      .locator(".person-batch-card h2, .person-batch-card h3")
      .first()
      .evaluate((heading) => heading.scrollIntoView());
    await capture(page, "people-suggestion-batch-compact");
  },
  async "people-suggestion-detail"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, `#/gesichter-pruefen/vorschlaege/person/${fixture.clusters["eileen-open-3"]}`);
    const back = page.getByRole("button", { name: /Zu den Vorschlägen/ }).first();
    await back.waitFor();
    await capture(page, "people-suggestion-detail", {
      from: back,
      size: { width: 560, height: 580 },
      pad: 18,
    });
  },
  async "people-unnamed-list-compact"(browser) {
    const page = await newPage(browser, COMPACT);
    await open(page, "#/gesichter-pruefen/ohne-namen");
    const queue = page.getByRole("complementary", { name: "Gesichtsgruppen und Suche" });
    const filter = queue.getByRole("button", { name: /^Filter(?: \(\d+\))?$/ });
    await filter.click();
    await page.getByLabel("Reihenfolge").selectOption("largest");
    await page.getByLabel("Größe").selectOption("4-10");
    if ((await filter.getAttribute("aria-expanded")) === "true") await filter.click();
    await queue.getByRole("button", { name: "Gruppen auswählen", exact: true }).click();
    const boxes = page.getByRole("checkbox", { name: /für eine gemeinsame Aktion auswählen/ });
    await boxes.nth(0).check();
    await boxes.nth(1).check();
    await scrollToTop(filter);
    await capture(page, "people-unnamed-list-compact");
  },
  async "people-review-compact"(browser) {
    const page = await newPage(browser, COMPACT);
    await open(page, `#/gesichter-pruefen/gruppe/${fixture.clusters["eileen-open-2"]}`);
    await page
      .locator(".cluster-detail-topbar")
      .getByRole("button", { name: /^Aussortieren|Ganze Gruppe als unbekannt aussortieren/ })
      .first()
      .waitFor();
    await capture(page, "people-review-compact");
  },
  async "people-outliers"(browser) {
    for (const [name, viewport] of [
      ["people-outliers", DESKTOP],
      ["people-outliers-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, `#/gesichter-pruefen/person/${EILEEN}/zuordnungen/auffaelligste`);
      await page.getByRole("heading", { name: "Auffällige Gruppen", exact: true }).waitFor();
      await capture(page, name);
    }
  },
  async "people-findings"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/gesichter-pruefen/zuordnungen");
    await page
      .locator(".assignment-review")
      .getByRole("button", { name: "Prüfoptionen" })
      .waitFor();
    await capture(page, "people-findings");
  },
  async "people-assignment-review"(browser) {
    const item = await assignmentCase(
      `person_id=${EILEEN}`,
      "outlier",
      (entry) => entry.faces.length === 3,
    );
    const page = await newPage(browser, { width: 1204, height: 906 });
    await open(page, `#/gesichter-pruefen/person/${EILEEN}/zuordnungen/hinweis/${item.id}`);
    const faces = page.locator("label", { hasText: /^Porträt-/ });
    await faces.first().waitFor();
    await faces.first().click();
    await capture(page, "people-assignment-review", { clip: await contentClip(page, 850) });
  },
  async "people-profile-comparison"(browser) {
    const item = await assignmentCase(
      "include_profile_comparisons=true",
      "profile_comparison",
      (entry) => entry.cohort_face_count === 4,
    );
    for (const [name, viewport, height] of [
      ["people-profile-comparison", { width: 1140, height: 900 }, 640],
      ["people-profile-comparison-compact", { width: 390, height: 1000 }, 700],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, `#/gesichter-pruefen/zuordnungen/profilvergleiche/${item.id}`);
      await page.getByText("Teilgruppe 2").first().waitFor();
      await capture(page, name, { clip: await contentClip(page, height) });
    }
  },
  async "people-weak-pair-review"(browser) {
    const page = await newPage(browser, { width: 460, height: 1000 });
    await open(page, "#/gesichter-pruefen/zuordnungen/schwache-paare");
    await page.getByText("Zweiergruppe mit wenig Vergleichsmaterial").first().click();
    const faces = page.locator("label", { hasText: /^Porträt-/ });
    await faces.nth(1).waitFor();
    await faces.nth(0).click();
    await faces.nth(1).click();
    await capture(page, "people-weak-pair-review", { clip: await contentClip(page, 760) });
  },
  async "people-archive"(browser) {
    const compact = await newPage(browser, { width: 460, height: 900 });
    await open(compact, "#/gesichter-pruefen/archiv");
    await compact
      .getByRole("button", { name: /^Fehlerkennungen/ })
      .first()
      .waitFor();
    await capture(compact, "people-archive", { clip: await contentClip(compact, 540) });
    for (const [key, name] of [
      ["unknown_person", "people-archive-unknown"],
      ["not_face", "people-archive-not-face"],
    ]) {
      const page = await newPage(browser, { width: 1234, height: 800 });
      await open(page, `#/gesichter-pruefen/kategorie/${key}`);
      await page
        .getByText(/^Gruppe \d+$/)
        .first()
        .waitFor();
      await capture(page, name, { clip: await contentClip(page, 600) });
    }
  },
  async "people-corrections"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, `#/gesichter-pruefen/person/${EILEEN}/korrigieren`);
    await capture(page, "people-corrections");
    await open(page, "#/gesichter-pruefen/personen");
    await capture(page, "people-correction-overview");
  },
  async "photo-map"(browser) {
    const page = await newPage(browser, { width: 1440, height: 940 });
    await open(page, `#/weltkarte/album/${fixture.album_id}`);
    await page.getByRole("button", { name: "Galerie öffnen", exact: true }).first().waitFor();
    await page
      .locator(".gps-map__terrain image[href^='data:']")
      .first()
      .waitFor({ state: "attached" });
    await page.locator(".gps-map__place-label--nearby").first().waitFor();
    await capture(page, "photo-map");
    await page.getByRole("button", { name: "Besuche", exact: true }).click();
    await page.locator(".map-visits__list button").first().waitFor();
    await capture(page, "photo-map-visits");
  },
  async "photo-map-from-gallery"(browser) {
    const page = await newPage(browser, { width: 1440, height: 920 });
    await openPhoto(page, "Turret", "Turret-Arch.jpg");
    await page.getByRole("button", { name: "Auf Karte zeigen" }).first().click();
    await page.getByRole("button", { name: "Zurück zum Foto" }).waitFor();
    await page.getByRole("button", { name: "Galerie öffnen", exact: true }).first().waitFor();
    await capture(page, "photo-map-from-gallery");
  },
  async "photo-map-place-years"(browser) {
    const page = await newPage(browser, { width: 1192, height: 947 });
    await open(page, "#/weltkarte");
    await page.getByRole("searchbox", { name: "Fotoorte suchen", exact: true }).click();
    await page.getByRole("searchbox", { name: "Fotoorte suchen" }).fill("Moab");
    const year = page.getByRole("button", { name: /im Jahr 2025 anzeigen/ }).first();
    await year.waitFor();
    await capture(page, "photo-map-place-years");
    await year.click();
    await page.getByRole("button", { name: "Galerie öffnen", exact: true }).first().waitFor();
    await capture(page, "photo-map-place-selection");
  },
  async "photo-map-repeat-stops"(browser) {
    const page = await newPage(browser, { width: 1192, height: 947 });
    await open(page, "#/weltkarte");
    await page.getByRole("button", { name: "Verlauf", exact: true }).click();
    const repeated = page.locator(".gps-map__journey-stop", { hasText: "×3" });
    await repeated.first().waitFor();
    // Moab is the north-easternmost of the repeated stops.
    let moab = repeated.first();
    let east = -Infinity;
    for (const marker of await repeated.all()) {
      const box = await marker.boundingBox();
      if (box.x > east) [moab, east] = [marker, box.x];
    }
    await moab.click();
    await page.getByRole("button", { name: "Alle Stopps zeigen" }).waitFor();
    await capture(page, "photo-map-repeat-stops");
    await page
      .getByRole("list", { name: "Chronologische Stopps" })
      .getByRole("button")
      .last()
      .click();
    await page.getByRole("button", { name: "Zur Stoppliste" }).waitFor();
    await capture(page, "photo-map-stop-photos");
  },
  async "photo-map-compact"(browser) {
    for (const [name, viewport, tab] of [
      ["photo-map-compact", COMPACT, "Karte"],
      ["photo-map-compact-photos", { width: 454, height: 860 }, "Fotos"],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/weltkarte");
      await page.getByRole("button", { name: tab, exact: true }).first().click();
      if (tab === "Fotos") await page.getByText("Fotos im Kartenausschnitt").first().waitFor();
      await capture(page, name);
    }
  },
  async "photo-map-selected-journey"(browser) {
    for (const [name, viewport] of [
      ["photo-map-selected-journey", { width: 1440, height: 920 }],
      ["photo-map-selected-journey-laptop", { width: 1024, height: 768 }],
    ]) {
      const page = await newPage(browser, viewport);
      const trips = await openTrips(page);
      await trips.click();
      await page
        .getByRole("group", { name: "Reisevorschläge" })
        .getByRole("button")
        .first()
        .click();
      await page.getByRole("button", { name: "Zurück zu den Reisen" }).waitFor();
      await capture(page, name);
    }
  },
  async "photo-map-selected-journey-compact"(browser) {
    const page = await newPage(browser, { width: 420, height: 940 });
    const trips = await openTrips(page);
    await trips.click();
    await page.getByRole("group", { name: "Reisevorschläge" }).getByRole("button").first().click();
    await page.getByRole("button", { name: "Stopps", exact: true }).first().click();
    await page.getByText("Reiseoptionen").first().waitFor();
    await capture(page, "photo-map-selected-journey-compact");
  },
  async "travel-album"(browser) {
    const page = await newPage(browser, { width: 1440, height: 1000 });
    await open(page, `#/weltkarte/album/${fixture.album_id}`);
    await page.getByRole("button", { name: "Zurück zum Album" }).click();
    await page.getByRole("button", { name: "Auf Karte zeigen" }).first().waitFor();
    await capture(page, "travel-album");
  },
  async "photo-favorites"(browser) {
    for (const [name, viewport] of [
      ["photo-favorites", DESKTOP],
      ["photo-favorites-compact", { width: 390, height: 740 }],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/bilder");
      await page
        .getByRole("button", { name: /^Favoriten/ })
        .first()
        .click();
      await page.getByRole("button", { name: "Favoritenfilter entfernen", exact: true }).waitFor();
      await page.locator(".image-gallery-card").first().waitFor();
      await capture(page, name);
    }
  },
  async albums(browser) {
    for (const [name, viewport] of [
      ["albums", DESKTOP],
      ["albums-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/alben");
      await page.getByRole("list", { name: "Deine Alben" }).waitFor();
      await capture(page, name);
    }
  },
  async "album-suggestions"(browser) {
    const desktop = await newPage(browser, DESKTOP);
    await open(desktop, "#/alben/vorschlaege");
    await desktop.getByRole("combobox", { name: "Aufnahmejahr" }).selectOption("2025");
    await desktop.getByRole("list", { name: "Albumvorschläge" }).waitFor();
    await capture(desktop, "album-suggestions");

    const compact = await newPage(browser, COMPACT);
    await open(compact, "#/alben/vorschlaege");
    await compact.getByRole("combobox", { name: "Aufnahmejahr" }).selectOption("2025");
    await compact
      .getByRole("button", { name: /^Vorschlag .+ prüfen$/ })
      .first()
      .click();
    await compact.getByRole("button", { name: "Auswahl in Bilder öffnen" }).waitFor();
    await capture(compact, "album-suggestion-compact");
  },
  async "photo-library"(browser) {
    for (const [name, viewport] of [
      ["photo-library", DESKTOP],
      ["photo-library-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/bilder");
      await page.getByRole("searchbox", { name: "Fotos suchen", exact: true }).fill("Porträt");
      await page.keyboard.press("Enter");
      await page.getByRole("button", { name: "Ansicht", exact: true }).click();
      const year = page.getByRole("button", { name: "Jahr", exact: true });
      await year.click();
      await year.press("Escape");
      await page.locator(".image-window__heading").first().waitFor();
      await capture(page, name);
      await setPreferences({ photo_date_grouping: "none" });
    }
  },
  async "model-setup"(browser) {
    // Simulate an empty library in this browser context without clearing the seeded collection.
    for (const [name, viewport] of [
      ["model-setup", DESKTOP],
      ["model-setup-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await page.route("**/api/images?**", (route) =>
        route.fulfill({
          json: {
            items: [],
            total: 0,
            offset: 0,
            limit: 40,
            has_more: false,
            available_persons: [],
          },
        }),
      );
      await page.route("**/api/ui-preferences", async (route) => {
        const response = await route.fetch();
        await route.fulfill({
          response,
          json: { ...(await response.json()), model_setup_v2_dismissed: false },
        });
      });
      await page.route("**/api/setup/face-model", (route) =>
        route.fulfill({ json: { installed: false, operation: null } }),
      );
      await open(page, "#/bilder");
      const dialog = page.getByRole("dialog", { name: "Modelle einrichten" });
      await dialog.getByRole("button", { name: "Später einrichten" }).waitFor();
      await capture(page, name);
    }
  },
  async "photo-filters"(browser) {
    for (const [name, viewport] of [
      ["photo-search-modes", DESKTOP],
      ["photo-filters", DESKTOP],
      ["photo-filters-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/bilder");
      await page.locator(".image-gallery-card").first().waitFor();
      if (name === "photo-search-modes") {
        await page.getByRole("button", { name: "Sucharten", exact: true }).click();
      } else {
        await page.getByRole("button", { name: "Filter", exact: true }).click();
        await page.getByRole("button", { name: "Tag", exact: true }).click();
        await page.getByLabel("Aufgenommen am", { exact: true }).fill("2025-09-10");
      }
      await capture(page, name);
    }
  },
  async "photo-view"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/bilder");
    await page.getByRole("button", { name: "Ansicht", exact: true }).click();
    await page.getByRole("slider", { name: "Bildgröße im Raster" }).waitFor();
    await capture(page, "photo-view");
  },
  async "settings-models"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/einstellungen/modelle");
    await page.getByRole("button", { name: "Suchmodelle laden und aktivieren" }).waitFor();
    await capture(page, "settings-models");
  },
  async "settings-tasks"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/einstellungen/daten");
    await page.getByText("Bibliothek verwalten", { exact: true }).first().waitFor();
    await capture(page, "settings-tasks");
    await page.getByRole("searchbox", { name: "Einstellungen finden" }).fill("Modell");
    await capture(page, "settings-find");
  },
  async settings(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/einstellungen/daten");
    await page.getByText("Vorschau-Cache").first().waitFor();
    await scrollToTop(page.locator("#settings-speicherorte"), 8);
    await capture(page, "settings");
  },
  async "settings-compact"(browser) {
    // A finished export fills in „Letzter Sicherungsexport“.
    await (await fetch(`${api}/database/export`)).arrayBuffer();
    const page = await newPage(browser, { width: 420, height: 800 });
    await open(page, "#/einstellungen/daten");
    await page.locator("time").first().waitFor();
    await capture(page, "settings-compact");
  },
  async "settings-filenames"(browser) {
    for (const [name, viewport] of [
      ["settings-filenames", DESKTOP],
      ["settings-filenames-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/einstellungen/dateinamen");
      await page.getByText("Vorname", { exact: true }).first().click();
      await page.getByText("Sommerurlaub Anna, Tom.jpg").first().waitFor();
      await capture(page, name);
    }
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/einstellungen/dateinamen");
    await page.getByText("Vollständiger Name", { exact: true }).first().click();
    await page.waitForTimeout(800);
  },
  async "help-resume"(browser) {
    await setPreferences({ help_introduction_v2: "step_3" });
    try {
      const page = await newPage(browser, { width: 1440, height: 920 });
      await open(page, "#/bilder");
      await page.getByRole("button", { name: "Hilfe", exact: true }).click();
      await page.getByRole("button", { name: "Einführung fortsetzen" }).waitFor();
      await capture(page, "help-resume");
    } finally {
      await setPreferences({ help_introduction_v2: "completed" });
    }
  },
  async help(browser) {
    for (const [name, viewport] of [
      ["help", { width: 1360, height: 900 }],
      ["help-compact", { width: 420, height: 940 }],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/weltkarte");
      await page.getByRole("button", { name: "Hilfe", exact: true }).click();
      await page.getByLabel("Hilfethema").selectOption({ label: "Eine Reise als Album sammeln" });
      await page.getByRole("button", { name: "Tipps anzeigen" }).click();
      await page.getByRole("button", { name: "Verlauf öffnen und weiter" }).click();
      await page.getByRole("button", { name: "Reise auswählen" }).click();
      await page.getByRole("button", { name: "Zurück zur Tour" }).waitFor();
      if (name === "help-compact") {
        await capture(page, name);
        continue;
      }
      await page
        .getByRole("group", { name: "Reisevorschläge" })
        .getByRole("button")
        .first()
        .click();
      await page.getByText("Die Reise als Album speichern").waitFor();
      await capture(page, name);
    }
  },
  async "manual-face-marking"(browser) {
    const page = await newPage(browser, { width: 1440, height: 920 });
    await openPhoto(page, "NASA", "Eileen-Collins-NASA.jpg");
    await page.getByRole("button", { name: "Gesicht markieren" }).first().click();
    const photo = page.locator(".manual-face-canvas img");
    await photo.waitFor();
    await settle(page);
    // Drag a frame around the face (x 166–276, y 48–184 of the 512 × 512 original).
    const box = await photo.boundingBox();
    const at = (x, y) => [box.x + (x / 512) * box.width, box.y + (y / 512) * box.height];
    await page.mouse.move(...at(166, 48));
    await page.mouse.down();
    await page.mouse.move(...at(220, 120), { steps: 5 });
    await page.mouse.move(...at(276, 184), { steps: 5 });
    await page.mouse.up();
    await capture(page, "manual-face-marking");
  },
  async "navigation-compact"(browser) {
    const page = await newPage(browser, COMPACT);
    await open(page, "#/einstellungen/erkennung");
    await page.getByRole("button", { name: /Mehr/ }).first().click();
    await page
      .getByText(/^Face Manager \d/)
      .first()
      .waitFor();
    await capture(page, "navigation-compact");
  },
  async "import-sources"(browser) {
    const page = await newPage(browser, { width: 1440, height: 920 });
    await open(page, "#/bilder");
    await page
      .getByRole("button", { name: /Bilder hinzufügen/ })
      .first()
      .click();
    const field = page.getByLabel("Pfad zum Bilderordner");
    for (const folder of ["Nationalparks", "Porträts"]) {
      await field.fill(path.join(fixture.photos_root, folder));
      await page.getByRole("button", { name: "Zur Liste hinzufügen" }).click();
    }
    await page.getByText("2 ausgewählte Ordner").waitFor();
    await capture(page, "import-sources");
  },
  async "album-erstellen"(browser) {
    for (const [name, viewport] of [
      ["album-erstellen", { width: 1120, height: 620 }],
      ["album-erstellen-kompakt", { width: 390, height: 650 }],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/alben");
      await page.getByRole("button", { name: "Neues Album" }).click();
      await page.getByLabel("Albumname").fill("Meine Favoriten");
      await capture(page, name);
    }
  },
  async "album-remove-confirmation"(browser) {
    const page = await newPage(browser, { width: 1280, height: 900 });
    await openPortraitAlbum(page);
    await page
      .getByRole("button", { name: `${fixture.group_photos["grace-1"][0]} auswählen` })
      .click();
    await page.getByRole("button", { name: "Aus Album entfernen" }).click();
    await page.getByText("Fotos aus dem Album entfernen?").waitFor();
    await capture(page, "album-remove-confirmation");
  },
  async "photo-comparison"(browser) {
    for (const [name, viewport] of [
      ["photo-comparison", { width: 1280, height: 820 }],
      ["photo-comparison-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await openPortraitAlbum(page);
      for (const file of fixture.group_photos["grace-1"].slice(0, 2))
        await clickTile(page, `${file} auswählen`);
      await page
        .getByRole("group", { name: "Fotoauswahl" })
        .getByRole("button", { name: "Mehr", exact: true })
        .click();
      await page.getByRole("button", { name: "Fotos vergleichen" }).click();
      await page.getByRole("heading", { name: "Fotos vergleichen" }).waitFor();
      await capture(page, name);
    }
  },
  async "photo-gallery"(browser) {
    const page = await newPage(browser, { width: 1680, height: 1040 });
    await openPhoto(page, "Turret", "Turret-Arch.jpg");
    await page
      .getByRole("button", { name: /Bilddetails/ })
      .first()
      .click();
    await page.getByRole("region", { name: "Bilddetails" }).getByText("Aufnahmedatum").waitFor();
    await capture(page, "photo-gallery");
  },
  async satellite(browser) {
    const page = await newPage(browser, { width: 1460, height: 1040 });
    await open(page, "#/weltkarte");
    await setMapStyle(page, "satellite");
    const countryNames = page.getByLabel("Ländernamen anzeigen");
    try {
      await countryNames.check();
      await page.keyboard.press("Escape");
      await page.getByText("NASA Earth Observatory").first().waitFor();
      await page.evaluate(() => document.activeElement?.blur());
      await page.mouse.move(100, 1000);
      await page.waitForTimeout(1500);
      await capture(page, "satellite");
    } finally {
      await openMapDisplay(page);
      await countryNames.uncheck();
      await setMapStyle(page, "standard");
      await page.waitForTimeout(500);
    }
  },
  async filenames(browser) {
    const putNameForm = (value) =>
      apiJson("/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename_person_name_form: value }),
      });
    await putNameForm("first");
    try {
      const page = await newPage(browser, DESKTOP);
      await open(page, "#/dateinamen");
      await page.getByText("Namensform:").first().waitFor();
      const rows = page.getByRole("checkbox", { name: /^Porträt-\d+\.jpg auswählen$/ });
      await rows.nth(1).waitFor();
      await rows.nth(0).check();
      await rows.nth(1).check();
      await capture(page, "filenames");
    } finally {
      await putNameForm("full");
    }
  },
  async restore(browser) {
    const backup = path.join(process.env.README_WORK_DIR, "Bibliothek-Sicherung.sqlite");
    fs.writeFileSync(
      backup,
      Buffer.from(await (await fetch(`${api}/database/export`)).arrayBuffer()),
    );
    fs.utimesSync(backup, new Date("2026-11-30T12:53:00Z"), new Date("2026-11-30T12:53:00Z"));
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/einstellungen/daten");
    await page.locator(RESTORE_INPUT).setInputFiles(backup);
    const dialog = page.getByRole("dialog", { name: "Bibliothek aus Sicherung wiederherstellen?" });
    await dialog.waitFor();
    await capture(page, "restore", { element: dialog });
  },
  async "cleanup-preview"(browser) {
    // Take one portrait offline: the check finds it missing, and the preview lists what a cleanup would remove.
    const file = path.join(fixture.photos_root, "Porträts", fixture.group_photos["eileen-a1"][0]);
    fs.renameSync(file, `${file}.offline`);
    const page = await newPage(browser, { width: 1440, height: 920 });
    await open(page, "#/einstellungen/daten");
    const check = page.getByRole("button", { name: "Speicherorte prüfen" });
    try {
      await check.click();
      await page.getByRole("button", { name: "Bereinigung prüfen" }).click();
      await page.getByText("Auswirkungen der Bereinigung").waitFor();
      await capture(page, "cleanup-preview");
      await page.getByRole("button", { name: "Abbrechen" }).click();
    } finally {
      fs.renameSync(`${file}.offline`, file);
    }
    await check.click();
    await page
      .getByText(/0 nicht erreichbar/)
      .first()
      .waitFor();
  },
  async hardware(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/einstellungen/erkennung");
    await page.locator('[aria-controls="activity-center-popover"]').click();
    await page.getByText("Rechenleistung").first().click();
    await page.getByRole("button", { name: "Hardware prüfen" }).waitFor();
    await capture(page, "hardware");
  },
  async "photo-sources"(browser) {
    // Manage the national park folder; one photo in it is not in the library yet.
    const { library_id: libraryId } = await apiJson("/import-sources");
    const json = (body) => ({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const source = await apiJson(
      "/import-sources",
      json({ library_id: libraryId, folder_path: path.join(fixture.photos_root, "Nationalparks") }),
    );
    await apiJson(`/import-sources/${source.id}/scan`, json({ library_id: libraryId }));
    await waitFor(
      async () => {
        const { sources } = await apiJson("/import-sources");
        const entry = sources.find((item) => item.id === source.id);
        return entry && !["queued", "running"].includes(entry.status) && entry.last_success_at;
      },
      "folder check",
      60000,
    );
    for (const [name, viewport] of [
      ["photo-sources", DESKTOP],
      ["photo-sources-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/bilder");
      await page.getByRole("button", { name: "Ordner verwalten" }).click();
      const workspace = page.getByRole("region", { name: "Bilderordner verwalten" });
      await workspace
        .getByText(/neues Foto/)
        .first()
        .waitFor();
      await capture(page, name);
    }
  },
  async updates(browser) {
    // The release check asks GitHub, so the page gets a fixed answer for a next version.
    const { current_version: current } = await apiJson("/updates/check");
    const [major, minor] = current.split(".").map(Number);
    const next = `${major}.${minor + 1}.0`;
    const putChecks = (value) =>
      apiJson("/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ automatic_update_checks: value }),
      });
    const page = await newPage(browser, { width: 1440, height: 920 });
    await page.route("**/api/updates/check**", (route) =>
      route.fulfill({
        json: {
          enabled: true,
          current_version: current,
          latest_version: next,
          update_available: true,
          download_available: true,
          release_url: `https://github.com/KaiPressmar/face-manager/releases/tag/v${next}`,
          published_at: "2026-12-01T09:00:00Z",
          sections: [
            {
              title: "Verbessert",
              items: [
                "Die Personenliste lässt sich nach Name oder nach Anzahl der Gesichter sortieren.",
                "Die Suche nach Inhalt und nach ähnlichen Fotos zeigt bis zu 200 Treffer.",
              ],
            },
          ],
          build_variant: "linux",
          installer_name: `face-manager_${next}_amd64.deb`,
          skipped: false,
          can_install: true,
          check_interval_seconds: 3600,
        },
      }),
    );
    await putChecks(true);
    try {
      await open(page, "#/einstellungen/updates");
      const dialog = page.getByRole("dialog").filter({ hasText: "Neue Version verfügbar" });
      await dialog.getByRole("button", { name: "Update herunterladen" }).waitFor();
      await capture(page, "updates");
    } finally {
      await putChecks(false);
    }
  },
  async "winter-village"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/einstellungen/darstellung");
    const panel = page.locator(".holiday-settings");
    await panel.getByRole("button", { name: "Weihnachtslook aktivieren" }).click();
    for (let i = 0; i < 3; i++) await panel.locator(".winter-scene").click();
    await page
      .locator(".winter-finale")
      .evaluate((el) => Promise.all(el.getAnimations({ subtree: true }).map((a) => a.finished)));
    await capture(page, "winter-village");
    await page.setViewportSize({ width: 320, height: 680 });
    await capture(page, "winter-village-compact", { element: panel });
    await panel.getByRole("button", { name: "Weihnachtslook ausschalten" }).click();
  },
  async "appearance-accent"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, "#/einstellungen/darstellung");
    await page.getByText("Eigene Farbe", { exact: true }).click();
    await page.getByLabel("Hex-Wert").fill("#d1a42b");
    await page.getByRole("button", { name: "Farbe übernehmen" }).click();
    await page.waitForTimeout(800);
    await capture(page, "appearance-accent");
    await page.getByRole("button", { name: "Akzent zurücksetzen" }).click();
    await page.waitForTimeout(800);
  },
  async photobook(browser) {
    const page = await newPage(browser, { width: 1440, height: 1000 });
    await openPhotobook(page);
    await capture(page, "photobook");
  },
  async "photobook-transport"(browser) {
    const page = await newPage(browser, { width: 1440, height: 1000 });
    const dialog = await openPhotobook(page);
    const details = await photobookOpen(dialog, "Route gestalten");
    const legs = dialog
      .getByRole("group", { name: "Verkehrsmittel pro Etappe" })
      .getByRole("combobox");
    await legs.first().selectOption("walk");
    await legs.nth(1).selectOption("motorcycle");
    await legs.nth(4).selectOption("motorcycle");
    await legs.nth(7).selectOption("car");
    await photobookPreview(page);
    await photobookScrollTo(details);
    await capture(page, "photobook-transport");
  },
  async "photobook-spread"(browser) {
    const page = await newPage(browser, { width: 1140, height: 1014 });
    const dialog = await openPhotobook(page);
    await photobookChoose(page, dialog, "Format", "Doppelseite (56 × 21 cm)");
    await dialog.getByText("Falzzone anzeigen").waitFor();
    await capture(page, "photobook-spread", { element: dialog });
  },
  async "photobook-compact"(browser) {
    const page = await newPage(browser, COMPACT, { dpr: 2 });
    await openPhotobook(page);
    await capture(page, "photobook-compact");
  },
  async "photobook-crop"(browser) {
    const page = await newPage(browser, { width: 1280, height: 900 });
    const dialog = await openPhotobook(page);
    await photobookChoose(page, dialog, "Layout", "Randlose Karte");
    await photobookChoose(page, dialog, "Format", "A4 quer (29,7 × 21 cm)");
    const details = await photobookOpen(dialog, "Ausschnitt anpassen");
    const zoom = dialog.getByLabel("Zoom", { exact: true });
    await zoom.focus();
    for (let step = 0; step < 10; step += 1) await page.keyboard.press("ArrowRight");
    await zoom.blur();
    await photobookPreview(page);
    await photobookScrollTo(details);
    await capture(page, "photobook-crop");
  },
  async "photobook-zip"(browser) {
    const page = await newPage(browser, { width: 1280, height: 900 });
    const dialog = await openPhotobook(page);
    await photobookChoose(page, dialog, "Layout", "Karte mit Stoppliste");
    await photobookChoose(page, dialog, "Format", "A4 quer (29,7 × 21 cm)");
    await page.getByRole("button", { name: "Nächste Seite" }).click();
    await photobookPreview(page);
    const download = page.waitForEvent("download");
    await dialog.getByRole("button", { name: "Alle Seiten als ZIP speichern" }).click();
    await download;
    await dialog.getByText(/ZIP-Download wurde gestartet\./).waitFor({ timeout: 120000 });
    await capture(page, "photobook-zip");
  },
  async "photobook-stop-overrides"(browser) {
    const page = await newPage(browser, { width: 1420, height: 1000 });
    const dialog = await openPhotobook(page);
    await photobookChoose(page, dialog, "Layout", "Karte mit Stoppliste");
    const details = await photobookOpen(dialog, "Stopps beschriften");
    const stops = dialog.getByLabel("Stopp", { exact: true });
    const options = await stops
      .locator("option")
      .evaluateAll((items) => items.map((item) => item.value));
    await stops.selectOption(options[2]);
    await dialog.getByLabel("Eigener Ortsname").fill("Kaffeepause am Rim");
    await stops.selectOption(options[4]);
    await dialog.getByLabel("Stopp im Fotobuch ausblenden").check();
    await photobookPreview(page);
    await photobookScrollTo(details);
    await capture(page, "photobook-stop-overrides");
  },
  async "photobook-satellite-settings"(browser) {
    const page = await newPage(browser, { width: 1440, height: 1000 });
    const dialog = await openPhotobook(page);
    const details = await photobookOpen(dialog, "Darstellung");
    await dialog.getByLabel("Kartenstil").selectOption("satellite");
    await photobookPreview(page);
    await dialog.getByLabel("Hochauflösende Satellitendetails einbetten").waitFor();
    await photobookScrollTo(details);
    await capture(page, "photobook-satellite-settings");
  },
  async "photobook-print-relief"(browser) {
    const page = await newPage(browser, { width: 1124, height: 900 });
    const dialog = await openPhotobook(page);
    const details = await photobookOpen(dialog, "Darstellung");
    await dialog.getByLabel("Kartenstil").selectOption("landscape");
    const relief = dialog.getByLabel("Feinere Reliefdetails verwenden");
    await relief.check();
    await photobookPreview(page);
    await photobookScrollTo(details);
    await capture(page, "photobook-print-relief", { element: dialog });
  },
  async "people-unnamed"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, `#/gesichter-pruefen/gruppe/${fixture.clusters["eileen-open-0"]}`);
    await page
      .locator(".cluster-detail-topbar")
      .getByRole("button", { name: /^(Person zuweisen|Andere Person zuweisen)$/ })
      .waitFor();
    await page.locator(".face-grid-tile__image[src]").first().waitFor();
    await capture(page, "people-unnamed");
  },
  async "people-original-assignment"(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, `#/gesichter-pruefen/gruppe/${fixture.clusters["eileen-open-0"]}`);
    await page
      .getByRole("button", { name: /^Originalfoto zu Gesicht/ })
      .first()
      .click();
    const viewer = page.getByRole("dialog", { name: "Bildansicht" });
    await viewer.locator(".hologram-overlay--highlighted .hologram-box").waitFor();
    await viewer.getByRole("button", { name: "Person zuweisen", exact: true }).click();
    await page
      .getByRole("dialog", { name: "Person zuweisen" })
      .getByRole("combobox")
      .fill("Eileen");
    await capture(page, "people-original-assignment");
  },
  async "people-history"(browser) {
    // Three undoable changes: a Pro Person batch, a move to Grace and a face back to „Ohne Namen“.
    const page = await newPage(browser, DESKTOP);
    await openProPerson(page);
    await page.getByRole("button", { name: "Weitere Vorschlagsaktionen" }).click();
    await page.getByRole("button", { name: /^Alle .* der Auswahl zuordnen/ }).click();
    // Face Manager asks before it also assigns faces that are not loaded yet.
    await page
      .getByRole("dialog", { name: "Ganze Auswahl zuordnen?" })
      .getByRole("button", { name: /^Alle .* zuordnen$/ })
      .click();
    await page.getByRole("button", { name: "Zuordnung rückgängig" }).first().waitFor();
    await open(page, `#/gesichter-pruefen/person/${EILEEN}/zuordnungen/auffaelligste`);
    await page
      .locator(".person-outliers__group[data-has-suggestion]")
      .first()
      .getByRole("button", { name: "Gesichter ansehen" })
      .click();
    await page
      .getByRole("button", { name: /Zu „Grace“ verschieben/ })
      .first()
      .click();
    await page
      .getByText(/zu „Grace“ verschoben/)
      .first()
      .waitFor();
    await page.locator(".person-outliers__card").first().getByRole("checkbox").check();
    await page.getByRole("button", { name: "Weitere Aktionen für die Auswahl" }).click();
    await page.getByRole("button", { name: "Aus Person entfernen" }).first().click();
    await page
      .getByText(/„Ohne Namen“/)
      .first()
      .waitFor();
    for (const [name, viewport] of [
      ["people-history", DESKTOP],
      ["people-history-compact", COMPACT],
    ]) {
      const view = await newPage(browser, viewport);
      await open(view, "#/gesichter-pruefen/ohne-namen");
      await view.getByRole("button", { name: "Änderungsverlauf" }).first().click();
      const panel = view.getByRole("dialog", { name: "Änderungsverlauf" });
      await panel
        .getByText(/Ohne Namen/)
        .first()
        .waitFor();
      await capture(view, name, { element: panel });
    }
  },
};

// Scenes that need a library in another state; readme-screenshots.sh restarts the API on a prepared copy.
const importReviewScenes = {
  async "people-import-review"(browser) {
    for (const [name, viewport] of [
      ["people-import-review", DESKTOP],
      ["people-import-review-narrow", { width: 1100, height: 850 }],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/gesichter-pruefen/ohne-namen");
      const filter = page
        .getByRole("complementary", { name: "Gesichtsgruppen und Suche" })
        .getByRole("button", { name: /^Filter(?: \(\d+\))?$/ });
      await filter.click();
      const option = page.locator("option", { hasText: /^Import:/ }).first();
      await option.waitFor({ state: "attached" });
      await page
        .locator("select", { has: option })
        .selectOption(await option.getAttribute("value"));
      if ((await filter.getAttribute("aria-expanded")) === "true") await filter.click();
      await page
        .getByText(/aus diesem Import/)
        .first()
        .waitFor();
      await settle(page);
      const selectFaces = page.getByRole("button", { name: "Gesichter auswählen", exact: true });
      // Narrower windows list the groups first.
      if (!(await selectFaces.isVisible()))
        await page
          .getByRole("complementary", { name: "Gesichtsgruppen und Suche" })
          .getByRole("button", { name: /^Gruppe mit \d+ Gesichtern/ })
          .first()
          .click();
      await selectFaces.click();
      const added = page.getByRole("checkbox", { name: /^Neues Gesicht/ });
      await added.nth(1).waitFor();
      await added.nth(0).check();
      await added.nth(1).check();
      await capture(page, name);
    }
  },
  async activities(browser) {
    const page = await newPage(browser, { width: 1440, height: 920 });
    await open(page, "#/bilder");
    const panel = await openActivities(page);
    await panel.getByText("Abgeschlossen mit Hinweisen").waitFor();
    await settle(page);
    await capture(page, "activities");
  },
};

// Opens the activity center; it is a popover on wide windows and fills narrow ones.
async function openActivities(page) {
  await page.locator('[aria-controls="activity-center-popover"]').click();
  return page.locator("#activity-center-popover");
}

const sourceOfflineScenes = {
  async "photo-source-unavailable"(browser) {
    for (const [name, viewport] of [
      ["photo-source-unavailable", { width: 1440, height: 920 }],
      ["photo-source-unavailable-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, "#/bilder");
      const panel = await openActivities(page);
      await panel.getByText("Bilderordner nicht erreichbar").first().waitFor({ timeout: 60000 });
      await panel.getByText("Ordner nicht erreichbar", { exact: true }).waitFor();
      await capture(page, name, { element: panel });
    }
  },
};

/** Start the shared state for the portrait folder in the sync folder the fixture created. */
async function startSharedLibrary() {
  if ((await apiJson("/shared-library")).status === "online") return;
  const json = (body) => ({
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  await apiJson(
    "/shared-library",
    json({
      source_path: path.join(fixture.photos_root, "Porträts"),
      sync_path: path.join(process.env.README_WORK_DIR, "Abgleich"),
      paused: false,
      share_embeddings: false,
      write_enabled: true,
      initialize_share: true,
    }),
  );
  await waitFor(
    async () => (await apiJson("/shared-library")).status === "online",
    "shared folder",
    60000,
  );
}

const sharedLibraryScenes = {
  async "shared-library"(browser) {
    await startSharedLibrary();
    const page = await newPage(browser, DESKTOP);
    // The device name is the host name of the capturing machine; show a neutral one instead.
    await page.route("**/api/shared-library", async (route) => {
      const response = await route.fetch();
      const state = await response.json();
      for (const entry of [state, ...(state.folders || [])]) entry.device_name = "Reise-Laptop";
      await route.fulfill({ response, json: state });
    });
    await open(page, "#/einstellungen/daten");
    const section = page.locator("section.shared-library");
    await section.getByText("Freigabe verbunden").waitFor();
    await scrollToTop(section);
    await capture(page, "shared-library");
  },
  async "people-shared-review"(browser) {
    // Example case, shaped like the server's answer: a second computer ('Notebook') sorted a face out that this one
    // assigned to Eileen. The conflict and its face crops are mocked (a real one needs a second device writing into
    // the sync folder); the face crops come from the example library.
    await startSharedLibrary();
    const folderPath = path.join(fixture.photos_root, "Porträts");
    const [first] = (await apiJson(`/clusters/${fixture.clusters["eileen-a1"]}/faces`)).faces ?? [];
    const face = first && {
      id: first.id,
      image_id: first.image_id,
      filename: fixture.group_photos["eileen-a1"][0],
    };
    if (!face) throw new Error("No face for the example case");
    const dataUrl = async (route) => {
      const response = await fetch(`${api}${route}`);
      if (!response.ok) throw new Error(`${route}: HTTP ${response.status}`);
      return `data:image/jpeg;base64,${Buffer.from(await response.arrayBuffer()).toString("base64")}`;
    };
    const crop = await dataUrl(`/faces/${face.id}/crop`);
    const photo = await dataUrl(`/faces/${face.id}/image`);
    const conflict = {
      id: "readme-case-1",
      revision: "r1",
      photo_id: face.image_id ?? null,
      local_face_id: face.id,
      shared_face_id: face.id,
      evidence_available: true,
      relative_path: face.filename,
      source_path: folderPath,
      can_resolve: true,
      can_keep_local: true,
      can_use_shared: true,
      reason: "different_decision",
      local: { device: "Arbeitsrechner", kind: "person", person_name: "Eileen Collins" },
      shared: { device: "Notebook", kind: "unknown_person" },
    };
    const page = await newPage(browser, { width: 1202, height: 800 });
    await page.route("**/api/shared-library", async (route) => {
      const response = await route.fetch();
      const state = await response.json();
      const patch = (entry) =>
        Object.assign(entry, {
          device_name: "Arbeitsrechner",
          conflict_count: 1,
          conflicts: [conflict],
        });
      patch(state);
      for (const entry of state.folders || []) {
        patch(entry);
        entry.conflicts = [{ ...conflict, folder_id: entry.folder_id }];
      }
      if (state.folders) state.conflicts = state.folders.flatMap((entry) => entry.conflicts);
      await route.fulfill({ response, json: state });
    });
    await page.route("**/api/shared-library/conflicts/readme-case-1/evidence**", (route) =>
      route.fulfill({
        json: { local: crop, shared: crop, photo },
      }),
    );
    await open(page, "#/gesichter-pruefen/abgleich");
    await page.getByRole("button", { name: /^Fall prüfen/ }).click();
    await page.locator('img[alt^="Gesichtsausschnitt"]').nth(1).waitFor();
    await page.evaluate(() =>
      document.querySelectorAll(".page-content").forEach((element) => {
        element.scrollTop = 0;
      }),
    );
    await capture(page, "people-shared-review", { clip: await contentClip(page, 650) });
  },
};

const recoveryScenes = {
  async "settings-recovery"(browser) {
    const backup = path.join(process.env.README_WORK_DIR, "Externe-Rettungskopie.sqlite");
    for (const [name, viewport] of [
      ["settings-recovery", { width: 1240, height: 770 }],
      ["settings-recovery-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      await page.goto(`${web}/#/einstellungen/daten`);
      await page.locator(RESTORE_INPUT).setInputFiles(backup);
      await page.getByText(/Rückrollkopie nicht verfügbar/).waitFor();
      await capture(page, name);
    }
  },
};

// ---- Search models: the `search` and `indexing` phases run on copies with both models installed (fixture variants).
const jsonRequest = (method, body) => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/** Switch a search index on and wait until every photo of the library is prepared. */
async function prepareSearchIndexes() {
  for (const kind of ["visual", "semantic"])
    await apiJson(`/${kind}-search/status`, jsonRequest("PATCH", { enabled: true }));
  await waitFor(
    async () => {
      const states = await Promise.all(
        ["visual", "semantic"].map((kind) => apiJson(`/${kind}-search/status`)),
      );
      return states.every(
        (state) => state.state === "ready" && state.total > 0 && state.indexed === state.total,
      );
    },
    "prepared search indexes",
    300000,
  );
}

/** The photo library page with the search dialog of `mode` („visual“ or „semantic“) open. */
async function openSearchDialog(page, mode) {
  await open(page, "#/bilder");
  await page.getByRole("button", { name: "Sucharten" }).click();
  await page
    .getByRole("button", {
      name: mode === "semantic" ? "Fotos nach Inhalt suchen" : "Mit Bild suchen",
    })
    .click();
  const dialog = page.getByRole("dialog");
  await dialog.waitFor();
  return dialog;
}

const searchScenes = {
  async "semantic-photo-search"(browser) {
    await prepareSearchIndexes();
    for (const [name, viewport] of [
      ["semantic-photo-search", { width: 1280, height: 900 }],
      ["semantic-photo-search-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      const dialog = await openSearchDialog(page, "semantic");
      await dialog.getByLabel("Fotoinhalt beschreiben").fill("Felsbögen in der Wüste");
      await dialog.getByRole("button", { name: "Nach Inhalt suchen" }).click();
      const more = dialog.getByRole("button", { name: "Weitere Treffer anzeigen" });
      await more.waitFor();
      await dialog.locator(".visual-search-dialog__match img").first().waitFor();
      if (viewport === COMPACT)
        await dialog
          .getByRole("button", { name: /in Bilder öffnen$/ })
          .evaluate((button) => button.scrollIntoView({ block: "end" }));
      await capture(page, name);
    }
  },
  async "visual-photo-search"(browser) {
    await prepareSearchIndexes();
    for (const [name, viewport] of [
      ["visual-photo-search", { width: 1260, height: 840 }],
      ["visual-photo-search-compact", { width: 420, height: 860 }],
    ]) {
      const page = await newPage(browser, viewport);
      const dialog = await openSearchDialog(page, "visual");
      await dialog.getByText("Die Vorbereitung ist abgeschlossen.").waitFor();
      // As a buffer, so the umlaut in the file name never depends on the file system's encoding.
      await dialog.locator('input[aria-label="Beispielbild"]').setInputFiles({
        name: path.basename(fixture.example_file),
        mimeType: "image/jpeg",
        buffer: fs.readFileSync(fixture.example_file),
      });
      await dialog.getByRole("heading", { name: "Bildvergleich" }).waitFor();
      await dialog.locator(".visual-search-dialog__match img").first().waitFor();
      await capture(page, name);
    }
  },
};

// A stable view of local background work, independent of CPU speed and model installation.
const indexingScenes = {
  async "photo-index-activities"(browser) {
    for (const [name, viewport] of [
      ["photo-index-activities", { width: 1440, height: 920 }],
      ["photo-index-activities-compact", COMPACT],
    ]) {
      const page = await newPage(browser, viewport);
      for (const [kind, indexed] of [
        ["visual", 89],
        ["semantic", 76],
      ]) {
        const status = await apiJson(`/${kind}-search/status`);
        await page.route(`**/api/${kind}-search/status`, (route) =>
          route.fulfill({
            json: {
              ...status,
              enabled: true,
              paused: false,
              state: "indexing",
              phase: "indexing",
              indexed,
              total: 155,
              unavailable: 0,
              blocked_reason: null,
              last_commit_at: Date.parse("2026-12-13T15:43:00Z") / 1000,
              model_operation: null,
            },
          }),
        );
      }
      await open(page, "#/bilder");
      const panel = await openActivities(page);
      await panel.getByText("Inhaltssuche", { exact: true }).waitFor();
      await panel.getByText("Bildähnlichkeit", { exact: true }).waitFor();
      await capture(page, name, { element: panel });
    }
  },
};

// The WLAN scenes pair real browsers with the desktop dialog (scripts/lan-ui-fixture.py serves API and phone page).
const lanBase = api.replace(/\/api$/, "");
const BOOTSTRAP = "https://kaipressmar.github.io/face-manager/";

async function lanControl(command, method = "POST") {
  const response = await fetch(`${lanBase}/_test/lan/${command}`, { method });
  if (!response.ok) throw new Error(`${command}: HTTP ${response.status}`);
  return response.json();
}

/** A desktop window that has the app's WLAN bridge (`window.pywebview.api.lan_access`), backed by the real controls. */
async function newDesktopPage(browser, viewport) {
  const page = await newPage(browser, viewport);
  await page.exposeFunction("readmeLanControl", async (command, payload = {}) => {
    const target = payload.target ? `?target=${encodeURIComponent(payload.target)}` : "";
    const status = await {
      status: () => lanControl("status", "GET"),
      start: () => lanControl(`start${target}`),
      invite: () => lanControl(`invite${target}`),
      stop: () => lanControl("stop"),
      approve: () => lanControl(`approve/${payload.id}`),
      reject: () => lanControl(`reject/${payload.id}`),
      revoke: () => lanControl(`revoke/${payload.id}`),
      rename: () => lanControl(`rename/${payload.id}?name=${encodeURIComponent(payload.name)}`),
    }[command]();
    // The invitation of the example points at the published start page, as it does for users.
    if (status.invitation)
      status.invitation = {
        ...status.invitation,
        url: status.invitation.url.replace(/^[^#]*/, BOOTSTRAP),
      };
    return status;
  });
  await page.addInitScript(() => {
    window.pywebview = {
      api: { lan_access: (command, payload) => window.readmeLanControl(command, payload) },
    };
  });
  return page;
}

/** Open a phone-like browser at the invitation, let the desktop dialog allow it and wait for the connection. */
async function pairPhone(browser, desktop, device, name) {
  const invitation = (await lanControl("status", "GET")).invitation.url;
  const { defaultBrowserType, ...descriptor } = devices[device];
  const context = await browser.newContext({
    ...descriptor,
    deviceScaleFactor: 1,
    viewport: COMPACT,
    colorScheme: "dark",
    locale: "de-DE",
    timezoneId: "Europe/Berlin",
  });
  const phone = await context.newPage();
  lastPage = phone;
  phone.on("pageerror", (error) => console.warn(`  phone page error: ${error.message}`));
  await phone.goto(invitation);
  await desktop.getByRole("button", { name: "Zulassen" }).click({ timeout: 60000 });
  await phone.getByText("Über WLAN verbunden").waitFor({ timeout: 60000 });
  // Headless Chromium sends no recognisable browser name over the WLAN connection; a phone shows e.g. „Safari auf
  // iPhone“. Where the app could not tell, name the device through the dialog's own „Umbenennen“.
  const unnamed = desktop.getByRole("button", { name: /^Browser auf .* umbenennen$/ });
  await unnamed
    .first()
    .waitFor({ timeout: 15000 })
    .catch(() => {});
  if (await unnamed.count()) {
    await unnamed.first().click();
    await desktop.getByLabel("Gerätename").fill(name);
    await desktop.getByRole("button", { name: "Speichern" }).click();
    await desktop.getByText(name, { exact: true }).waitFor();
  }
  return { context, phone };
}

const wlanScenes = {
  async "wlan-access"(browser) {
    const desktop = await newDesktopPage(browser, { width: 1440, height: 960 });
    await open(desktop, "#/weltkarte");
    await desktop.locator(".lan-access-trigger").click();
    await desktop.getByRole("button", { name: "Freigabe starten" }).click();
    await desktop.getByRole("button", { name: /Link kopieren/ }).waitFor();
    const iphone = await pairPhone(browser, desktop, "iPhone 13", "Safari auf iPhone");
    await iphone.phone.getByRole("heading", { name: "Weltkarte" }).waitFor();
    await iphone.phone.getByRole("button", { name: /30/ }).first().click();
    await iphone.phone
      .getByRole("button", { name: /^Favorit:/ })
      .first()
      .waitFor();
    await iphone.phone.evaluate(() => document.activeElement?.blur());
    await iphone.phone.waitForFunction(() =>
      Array.from(document.images).every((image) => image.complete && image.naturalWidth > 0),
    );
    await iphone.phone.waitForTimeout(1500);
    await iphone.phone.screenshot({ path: path.join(pngDir, "wlan-mobile.png") });
    console.log("captured wlan-mobile");
    // A second invitation next to the connected device, as in the pairing dialog's usual state.
    await desktop.getByRole("button", { name: "Weiteres Gerät verbinden" }).click();
    await desktop.getByRole("button", { name: /Link kopieren/ }).waitFor();
    await desktop.getByText("Safari auf iPhone").waitFor();
    await capture(desktop, "wlan-access", { live: true });
    // Narrow desktop window with a second, meanwhile disconnected device.
    const ipad = await pairPhone(browser, desktop, "iPad Pro 11", "Safari auf iPad");
    await ipad.context.close();
    const compact = await newDesktopPage(browser, COMPACT);
    await open(compact, "#/weltkarte");
    await compact.locator(".lan-access-trigger").click();
    await compact.getByText(/Zuletzt aktiv um/).waitFor({ timeout: 60000 });
    await capture(compact, "wlan-access-compact", { live: true });
    await lanControl("stop");
  },
};

// Each later phase runs on a copy prepared by readme-screenshot-fixture.py --variant <phase>.
const { "album-suggestions": albumSuggestionsScene, ...mainScenes } = scenes;
const phases = {
  main: { ...mainScenes, ...indexingScenes },
  "album-suggestions": { "album-suggestions": albumSuggestionsScene },
  "import-review": importReviewScenes,
  "source-offline": sourceOfflineScenes,
  "shared-library": sharedLibraryScenes,
  recovery: recoveryScenes,
  search: searchScenes,
  wlan: wlanScenes,
};
const wanted = (sceneSet) => Object.keys(sceneSet).filter((name) => !only.size || only.has(name));
const phase = process.env.README_SCREENSHOT_PHASE || "main";
if (phase === "list") {
  // Tell readme-screenshots.sh which later phases have a requested scene.
  for (const [name, sceneSet] of Object.entries(phases))
    if (name !== "main" && wanted(sceneSet).length) console.log(name);
  process.exit(0);
}
const phaseScenes = phases[phase];

(async () => {
  // The WLAN scenes connect to the local WebTransport listener; a proxy in between would break that.
  const browser = await chromium.launch(phase === "wlan" ? { args: ["--no-proxy-server"] } : {});
  let failed = 0;
  try {
    const selected = wanted(phaseScenes);
    if (selected.length && phase !== "recovery") await waitForLibrary();
    for (const name of selected) {
      try {
        if (phase !== "recovery") await waitForIdle();
        await phaseScenes[name](browser);
        await Promise.all(browser.contexts().map((context) => context.close()));
      } catch (error) {
        failed += 1;
        console.error(`FAILED ${name}: ${error.message.split("\n")[0]}`);
        if (debugDir && lastPage && !lastPage.isClosed()) {
          await lastPage
            .screenshot({ path: path.join(debugDir, `failed-${name}.png`) })
            .catch(() => {});
        }
      }
    }
  } finally {
    await browser.close();
  }
  process.exit(failed ? 1 : 0);
})();
