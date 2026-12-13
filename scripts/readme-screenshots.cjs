#!/usr/bin/env node
/* Capture README screenshots. Run through scripts/readme-screenshots.sh, which seeds the example library
 * (scripts/readme-screenshot-fixture.py), starts the API and Vite, and converts the PNGs to WebP. */
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const web = process.env.README_WEB_BASE;
const api = process.env.README_API_BASE;
const pngDir = process.env.README_PNG_DIR;
if (!web || !api || !pngDir) {
  console.error('Run through scripts/readme-screenshots.sh.');
  process.exit(1);
}
const fixture = JSON.parse(fs.readFileSync(process.env.README_FIXTURE_MANIFEST, 'utf8'));
const only = new Set((process.env.README_SCREENSHOTS_ONLY || '').split(',').map((name) => name.trim()).filter(Boolean));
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
    return response.headers.get('x-person-batch-suggestions-reviewable') === '1' && (await response.json()).items.length > 0;
  }, 'Pro Person suggestions');
  await waitFor(async () => (await apiJson('/assignment-review/status')).complete, 'assignment review');
}

/** Wait for background work (face crop warmup, regrouping), so no page reports it finishing mid-scene. */
/** Read the background activities (photo metadata, folder checks) from the event stream's first snapshot. */
async function backgroundActivities() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 1500);
  let text = '';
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
  await waitFor(async () => {
    const states = await Promise.all(['/thumbnail-warmup', '/autocluster-tasks'].map((route) => apiJson(route)));
    states.push(await backgroundActivities());
    return !/"status":"(running|queued|pending)"/.test(JSON.stringify(states));
  }, 'background tasks', 90000).catch(() => console.warn('  background tasks still running'));
}

async function newPage(browser, viewport) {
  const context = await browser.newContext({
    viewport, deviceScaleFactor: 1, colorScheme: 'dark', locale: 'de-DE', timezoneId: 'Europe/Berlin',
  });
  const page = await context.newPage();
  page.setDefaultTimeout(20000);
  page.on('pageerror', (error) => console.warn(`  page error: ${error.message}`));
  // Track API requests (not the event stream) so captures wait for data and face crops.
  const inFlight = new Set();
  const done = (request) => inFlight.delete(request);
  page.on('request', (request) => {
    if (request.url().includes('/api/') && request.resourceType() !== 'eventsource') inFlight.add(request);
  });
  page.on('requestfinished', done);
  page.on('requestfailed', done);
  page.inFlight = inFlight;
  lastPage = page;
  return page;
}

async function open(page, hash) {
  await page.goto(`${web}/${hash}`);
  await page.locator('.topbar-theme__trigger').waitFor();
}

/** No API request in flight, visible images decoded and no loading indicator, all stable for a moment. */
async function settle(page, { quiet = 800, timeout = 30000 } = {}) {
  const started = Date.now();
  let stableSince = 0;
  let previous = '';
  while (Date.now() - started < timeout) {
    const state = await page.evaluate(() => {
      const images = Array.from(document.images).filter((image) => {
        const box = image.getBoundingClientRect();
        return box.width > 0 && box.bottom > 0 && box.top < window.innerHeight;
      });
      const loading = document.querySelector('[aria-busy="true"], .spinner, .loading-spinner');
      return { ready: !loading && images.every((image) => image.complete && image.naturalWidth > 0), count: images.length };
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
  console.warn('  the page did not settle');
}

/** The face grids load crops for the settled viewport; a tiny scroll keeps that current. */
async function nudgeScroll(page) {
  await page.evaluate(() => {
    for (const scroller of [document.querySelector('.page-content'), document.scrollingElement]) {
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
async function capture(page, name, { element, clip, from, size, pad = 16 } = {}) {
  await nudgeScroll(page);
  await settle(page);
  // Let short background tasks finish so the top bar reads „Bereit“.
  await page.getByText('Im Hintergrund').first().waitFor({ state: 'hidden', timeout: 30000 }).catch(() => {});
  // A task that finished meanwhile leaves „1 abgeschlossen“; opening and closing the activities resets it.
  const activities = page.locator('[aria-controls="activity-center-popover"]');
  if (await activities.count() && /\d+ abgeschlossen/.test(await activities.first().innerText())
      && !(await page.locator('#activity-center-popover').isVisible())) {
    for (const last of [false, true]) {
      await activities.first().evaluate((button, blur) => { button.click(); if (blur) button.blur(); }, last);
      await page.waitForTimeout(400);
    }
  }
  const file = path.join(pngDir, `${name}.png`);
  if (from) {
    const box = await from.boundingBox();
    const viewport = page.viewportSize();
    const x = Math.max(0, Math.round(box.x - pad));
    const y = Math.max(0, Math.round(box.y - pad));
    clip = { x, y, width: Math.min(size.width, viewport.width - x), height: Math.min(size.height, viewport.height - y) };
  }
  if (element) await element.screenshot({ path: file });
  else await page.screenshot({ path: file, ...(clip ? { clip } : {}) });
  console.log(`captured ${name}`);
}

async function openThemeMenu(page) {
  await page.locator('.topbar-theme__trigger').click();
  await page.getByRole('menuitemradio', { name: 'Dunkel' }).waitFor();
}

async function openProPerson(page) {
  await open(page, '#/gesichter-pruefen/vorschlaege');
  const proPerson = page.getByRole('button', { name: /^Pro Person/ });
  if (await proPerson.count()) await proPerson.first().click();
  await page.locator('.person-batch-card__skiplink').first().waitFor();
}

async function assignmentCase(query, kind, match = () => true) {
  const result = await apiJson(`/assignment-review?${query}`);
  const item = result.items.find((entry) => entry.kind === kind && match(entry));
  if (!item) throw new Error(`No ${kind} case`);
  return item;
}

const pageHeading = (page) => page.locator('h1').first();

/** The main area without the sidebar and the top bar, `height` pixels tall. */
async function contentClip(page, height) {
  const box = await page.locator('.page-content').first().boundingBox();
  return { x: Math.round(box.x), y: Math.round(box.y), width: Math.round(box.width), height };
}

/** Scroll the page so that `locator` sits `offset` pixels below the top of the scroll area. */
async function scrollToTop(locator, offset = 12) {
  await locator.evaluate((element, gap) => {
    element.scrollIntoView({ block: 'start' });
    const scroller = element.closest('.page-content') || document.scrollingElement;
    scroller.scrollBy(0, -gap);
  }, offset);
}

async function setPreferences(values) {
  await apiJson('/ui-preferences', {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ values }),
  });
}

/** Open the map history and pick the first trip under „Reisen entdecken“. */
async function openTrips(page) {
  await open(page, '#/weltkarte');
  await page.getByRole('button', { name: 'Verlauf', exact: true }).first().click();
  const trips = page.locator('summary', { hasText: 'Reisen entdecken' }).first();
  await trips.waitFor();
  return trips;
}

/** Click a photo tile; the grid renders tiles as they scroll into view. */
async function clickTile(page, name) {
  const tile = page.getByRole('button', { name });
  for (let attempt = 0; attempt < 20 && !(await tile.count()); attempt += 1) {
    await page.mouse.wheel(0, 500);
    await page.waitForTimeout(300);
  }
  await tile.click();
}

async function openPortraitAlbum(page) {
  await open(page, '#/bilder');
  await page.getByRole('button', { name: 'Alben', exact: true }).click();
  await page.getByRole('button', { name: 'Album Porträts und Gruppen anzeigen' }).click();
  await page.getByRole('button', { name: 'Fotos auswählen' }).click();
}

async function openPhoto(page, search, filename) {
  await open(page, '#/bilder');
  await page.getByPlaceholder('Dateiname oder Ordner').fill(search);
  const tile = page.getByRole('button', { name: `${filename} in Galerie öffnen` });
  await tile.click();
}

// Scenes run in this order; the ones that change the library come last.
const scenes = {
  async appearance(browser) {
    const page = await newPage(browser, { width: 1440, height: 1000 });
    await open(page, '#/einstellungen/darstellung');
    await openThemeMenu(page);
    await capture(page, 'appearance');
  },
  async 'appearance-compact'(browser) {
    const page = await newPage(browser, COMPACT);
    await open(page, '#/einstellungen/darstellung');
    await openThemeMenu(page);
    await capture(page, 'appearance-compact');
  },
  async 'people-directory'(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, '#/gesichter-pruefen/verzeichnis');
    await page.getByText('Grace Brewster Hopper').first().waitFor();
    await capture(page, 'people-directory');
  },
  async 'people-profile'(browser) {
    for (const [name, viewport] of [['people-profile', DESKTOP], ['people-profile-compact', COMPACT]]) {
      const page = await newPage(browser, viewport);
      await open(page, `#/gesichter-pruefen/person/${EILEEN}`);
      await page.getByText('Passt das Gesicht?').first().waitFor();
      await capture(page, name);
    }
  },
  async 'people-management'(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, `#/gesichter-pruefen/person/${EILEEN}`);
    await page.getByRole('button', { name: 'Person verwalten' }).first().click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Spitzname').fill('Ellie');
    await dialog.getByText('Angezeigt als').first().waitFor();
    await capture(page, 'people-management', { element: dialog });
  },
  async 'people-review'(browser) {
    for (const [name, viewport] of [['people-review', DESKTOP], ['people-suggestions-compact', COMPACT]]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/gesichter-pruefen/vorschlaege');
      await page.getByRole('button', { name: /^Einzelne Gruppen/ }).first().click();
      // Z–A lists Grace before Eileen, so both persons are in view.
      await page.locator('select', { has: page.locator('option[value="desc"]') }).first().selectOption('desc');
      await page.getByText('Grace', { exact: true }).first().waitFor();
      await capture(page, name);
    }
  },
  async 'people-suggestion-batch'(browser) {
    const page = await newPage(browser, DESKTOP);
    await openProPerson(page);
    await capture(page, 'people-suggestion-batch');
  },
  async 'people-suggestion-batch-compact'(browser) {
    const page = await newPage(browser, COMPACT);
    await openProPerson(page);
    await page.locator('.person-batch-card h2, .person-batch-card h3').first().evaluate((heading) => heading.scrollIntoView());
    await capture(page, 'people-suggestion-batch-compact');
  },
  async 'people-suggestion-detail'(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, `#/gesichter-pruefen/vorschlaege/person/${fixture.clusters['eileen-open-3']}`);
    const back = page.getByRole('button', { name: /Zu den Vorschlägen/ }).first();
    await back.waitFor();
    await capture(page, 'people-suggestion-detail', { from: back, size: { width: 560, height: 580 }, pad: 18 });
  },
  async 'people-unnamed-list-compact'(browser) {
    const page = await newPage(browser, COMPACT);
    await open(page, '#/gesichter-pruefen/ohne-namen');
    await page.getByLabel('Reihenfolge').selectOption('largest');
    await page.getByLabel('Größe').selectOption('4-10');
    const boxes = page.getByRole('checkbox', { name: /für eine gemeinsame Aktion auswählen/ });
    await boxes.nth(0).check();
    await boxes.nth(1).check();
    await scrollToTop(page.getByText('Reihenfolge', { exact: true }).first());
    await capture(page, 'people-unnamed-list-compact');
  },
  async 'people-review-compact'(browser) {
    const page = await newPage(browser, COMPACT);
    await open(page, `#/gesichter-pruefen/gruppe/${fixture.clusters['eileen-open-2']}`);
    // With every face of the group marked, the field offers the proposed person („Das ist Eileen“).
    await page.getByRole('button', { name: 'Alle auswählen' }).first().click();
    await page.getByRole('button', { name: /Das ist Eileen/ }).first().waitFor();
    await capture(page, 'people-review-compact');
  },
  async 'people-outliers'(browser) {
    for (const [name, viewport] of [['people-outliers', DESKTOP], ['people-outliers-compact', COMPACT]]) {
      const page = await newPage(browser, viewport);
      await open(page, `#/gesichter-pruefen/person/${EILEEN}/zuordnungen/auffaelligste`);
      await page.getByText(/nicht zu .*passen/).first().waitFor();
      await capture(page, name);
    }
  },
  async 'people-assignment-review'(browser) {
    const item = await assignmentCase(`person_id=${EILEEN}`, 'outlier', (entry) => entry.faces.length === 3);
    const page = await newPage(browser, { width: 1204, height: 906 });
    await open(page, `#/gesichter-pruefen/person/${EILEEN}/zuordnungen/hinweis/${item.id}`);
    const faces = page.locator('label', { hasText: /^Porträt-/ });
    await faces.first().waitFor();
    await faces.first().click();
    await capture(page, 'people-assignment-review', { clip: await contentClip(page, 850) });
  },
  async 'people-profile-comparison'(browser) {
    const item = await assignmentCase('include_profile_comparisons=true', 'profile_comparison',
      (entry) => entry.cohort_face_count === 4);
    for (const [name, viewport, height] of [
      ['people-profile-comparison', { width: 1140, height: 900 }, 640],
      ['people-profile-comparison-compact', { width: 390, height: 1000 }, 700],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, `#/gesichter-pruefen/zuordnungen/profilvergleiche/${item.id}`);
      await page.getByText('Teilgruppe 2').first().waitFor();
      await capture(page, name, { clip: await contentClip(page, height) });
    }
  },
  async 'people-weak-pair-review'(browser) {
    const page = await newPage(browser, { width: 460, height: 1000 });
    await open(page, '#/gesichter-pruefen/zuordnungen/schwache-paare');
    await page.getByText('Zweiergruppe mit wenig Vergleichsmaterial').first().click();
    const faces = page.locator('label', { hasText: /^Porträt-/ });
    await faces.nth(1).waitFor();
    await faces.nth(0).click();
    await faces.nth(1).click();
    await capture(page, 'people-weak-pair-review', { clip: await contentClip(page, 760) });
  },
  async 'people-archive'(browser) {
    const compact = await newPage(browser, { width: 460, height: 900 });
    await open(compact, '#/gesichter-pruefen/archiv');
    await compact.getByText('Keine Gesichter').first().waitFor();
    await capture(compact, 'people-archive', { clip: await contentClip(compact, 540) });
    for (const [key, name] of [['unknown_person', 'people-archive-unknown'], ['not_face', 'people-archive-not-face']]) {
      const page = await newPage(browser, { width: 1234, height: 800 });
      await open(page, `#/gesichter-pruefen/kategorie/${key}`);
      await page.getByText(/^Gruppe \d+$/).first().waitFor();
      await capture(page, name, { clip: await contentClip(page, 600) });
    }
  },
  async 'people-corrections'(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, `#/gesichter-pruefen/person/${EILEEN}/korrigieren`);
    await capture(page, 'people-corrections');
    await open(page, '#/gesichter-pruefen/personen');
    await capture(page, 'people-correction-overview');
  },
  async 'photo-map'(browser) {
    const page = await newPage(browser, { width: 1440, height: 940 });
    await open(page, `#/weltkarte/album/${fixture.album_id}`);
    await page.getByRole('button', { name: 'Fotos ansehen' }).first().waitFor();
    await capture(page, 'photo-map');
  },
  async 'photo-map-from-gallery'(browser) {
    const page = await newPage(browser, { width: 1440, height: 920 });
    await openPhoto(page, 'Turret', 'Turret-Arch.jpg');
    await page.getByRole('button', { name: 'Auf Karte zeigen' }).first().click();
    await page.getByRole('button', { name: 'Zurück zum Foto' }).waitFor();
    await page.getByRole('button', { name: 'Fotos ansehen' }).first().waitFor();
    await capture(page, 'photo-map-from-gallery');
  },
  async 'photo-map-place-years'(browser) {
    const page = await newPage(browser, { width: 1192, height: 947 });
    await open(page, '#/weltkarte');
    await page.getByLabel('Ort suchen').click();
    await page.getByPlaceholder('Ortsname eingeben').fill('Moab');
    const year = page.getByRole('button', { name: /im Jahr 2025 anzeigen/ }).first();
    await year.waitFor();
    await capture(page, 'photo-map-place-years');
    await year.click();
    await page.getByRole('button', { name: 'Fotos ansehen' }).first().waitFor();
    await capture(page, 'photo-map-place-selection');
  },
  async 'photo-map-repeat-stops'(browser) {
    const page = await newPage(browser, { width: 1192, height: 947 });
    await open(page, '#/weltkarte');
    await page.getByRole('button', { name: 'Verlauf', exact: true }).click();
    const repeated = page.locator('.gps-map__journey-stop', { hasText: '×3' });
    await repeated.first().waitFor();
    // Moab is the north-easternmost of the repeated stops.
    let moab = repeated.first();
    let east = -Infinity;
    for (const marker of await repeated.all()) {
      const box = await marker.boundingBox();
      if (box.x > east) [moab, east] = [marker, box.x];
    }
    await moab.click();
    await page.getByRole('button', { name: 'Alle Stopps zeigen' }).waitFor();
    await capture(page, 'photo-map-repeat-stops');
    await page.getByRole('list', { name: 'Chronologische Stopps' }).getByRole('button').last().click();
    await page.getByRole('button', { name: 'Zur Stoppliste' }).waitFor();
    await capture(page, 'photo-map-stop-photos');
  },
  async 'photo-map-compact'(browser) {
    for (const [name, viewport, tab] of [
      ['photo-map-compact', COMPACT, 'Karte'], ['photo-map-compact-photos', { width: 454, height: 860 }, 'Fotos'],
    ]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/weltkarte');
      await page.getByRole('button', { name: tab, exact: true }).first().click();
      if (tab === 'Fotos') await page.getByText('Fotos im Kartenausschnitt').first().waitFor();
      await capture(page, name);
    }
  },
  async 'photo-map-selected-journey'(browser) {
    for (const [name, viewport] of [
      ['photo-map-selected-journey', { width: 1440, height: 920 }],
      ['photo-map-selected-journey-laptop', { width: 1024, height: 768 }],
    ]) {
      const page = await newPage(browser, viewport);
      const trips = await openTrips(page);
      await trips.click();
      await page.getByRole('group', { name: 'Reisevorschläge' }).getByRole('button').first().click();
      await page.getByRole('button', { name: 'Zurück zu den Reisen' }).waitFor();
      await capture(page, name);
    }
  },
  async 'photo-map-selected-journey-compact'(browser) {
    const page = await newPage(browser, { width: 420, height: 940 });
    const trips = await openTrips(page);
    await trips.click();
    await page.getByRole('group', { name: 'Reisevorschläge' }).getByRole('button').first().click();
    await page.getByRole('button', { name: 'Stopps', exact: true }).first().click();
    await page.getByText('Reiseoptionen').first().waitFor();
    await capture(page, 'photo-map-selected-journey-compact');
  },
  async 'travel-album'(browser) {
    const page = await newPage(browser, { width: 1440, height: 1000 });
    await open(page, `#/weltkarte/album/${fixture.album_id}`);
    await page.getByRole('button', { name: 'Zurück zum Album' }).click();
    await page.getByRole('button', { name: 'Auf Karte zeigen' }).first().waitFor();
    await capture(page, 'travel-album');
  },
  async 'photo-favorites'(browser) {
    for (const [name, viewport] of [['photo-favorites', DESKTOP], ['photo-favorites-compact', { width: 390, height: 740 }]]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/bilder');
      await page.getByRole('button', { name: /^Favoriten/ }).first().click();
      await page.getByText(/von \d+ Bilder/).first().waitFor();
      await capture(page, name);
    }
  },
  async 'photo-library'(browser) {
    for (const [name, viewport] of [['photo-library', DESKTOP], ['photo-library-compact', COMPACT]]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/bilder');
      await page.getByPlaceholder('Dateiname oder Ordner').fill('Porträt');
      await page.keyboard.press('Enter');
      await capture(page, name);
    }
  },
  async settings(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, '#/einstellungen/daten');
    await page.getByText('Vorschau-Cache').first().waitFor();
    await scrollToTop(page.locator('#settings-storage'), 8);
    await capture(page, 'settings');
  },
  async 'settings-compact'(browser) {
    // A finished export fills in „Letzter Sicherungsexport“.
    await (await fetch(`${api}/database/export`)).arrayBuffer();
    const page = await newPage(browser, { width: 420, height: 800 });
    await open(page, '#/einstellungen/daten');
    await page.locator('time').first().waitFor();
    await capture(page, 'settings-compact');
  },
  async 'settings-filenames'(browser) {
    for (const [name, viewport] of [['settings-filenames', DESKTOP], ['settings-filenames-compact', COMPACT]]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/einstellungen/dateinamen');
      await page.getByText('Vorname', { exact: true }).first().click();
      await page.getByText('Sommerurlaub Anna, Tom.jpg').first().waitFor();
      await capture(page, name);
    }
    const page = await newPage(browser, DESKTOP);
    await open(page, '#/einstellungen/dateinamen');
    await page.getByText('Vollständiger Name', { exact: true }).first().click();
    await page.waitForTimeout(800);
  },
  async 'help-resume'(browser) {
    await setPreferences({ help_introduction_v2: 'step_3' });
    try {
      const page = await newPage(browser, { width: 1440, height: 920 });
      await open(page, '#/bilder');
      await page.getByRole('button', { name: 'Hilfe', exact: true }).click();
      await page.getByRole('button', { name: 'Einführung fortsetzen' }).waitFor();
      await capture(page, 'help-resume');
    } finally {
      await setPreferences({ help_introduction_v2: 'completed' });
    }
  },
  async help(browser) {
    for (const [name, viewport] of [['help', { width: 1360, height: 900 }], ['help-compact', { width: 420, height: 940 }]]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/weltkarte');
      await page.getByRole('button', { name: 'Hilfe', exact: true }).click();
      await page.getByLabel('Hilfethema').selectOption({ label: 'Eine Reise als Album sammeln' });
      await page.getByRole('button', { name: 'Tipps anzeigen' }).click();
      await page.getByRole('button', { name: 'Verlauf öffnen und weiter' }).click();
      await page.getByRole('button', { name: 'Reise auswählen' }).click();
      await page.getByRole('button', { name: 'Zurück zur Tour' }).waitFor();
      if (name === 'help-compact') {
        await capture(page, name);
        continue;
      }
      await page.getByRole('group', { name: 'Reisevorschläge' }).getByRole('button').first().click();
      await page.getByText('Die Reise als Album speichern').waitFor();
      await capture(page, name);
    }
  },
  async 'manual-face-marking'(browser) {
    const page = await newPage(browser, { width: 1440, height: 920 });
    await openPhoto(page, 'NASA', 'Eileen-Collins-NASA.jpg');
    await page.getByRole('button', { name: 'Gesicht markieren' }).first().click();
    const photo = page.locator('.manual-face-canvas img');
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
    await capture(page, 'manual-face-marking');
  },
  async 'navigation-compact'(browser) {
    const page = await newPage(browser, COMPACT);
    await open(page, '#/einstellungen/erkennung');
    await page.getByRole('button', { name: /Mehr/ }).first().click();
    await page.getByText(/^Face Manager \d/).first().waitFor();
    await capture(page, 'navigation-compact');
  },
  async 'import-sources'(browser) {
    const page = await newPage(browser, { width: 1440, height: 920 });
    await open(page, '#/bilder');
    await page.getByRole('button', { name: /Bilder hinzufügen/ }).first().click();
    const field = page.getByLabel('Pfad zum Bilderordner');
    for (const folder of ['Nationalparks', 'Porträts']) {
      await field.fill(path.join(fixture.photos_root, folder));
      await page.getByRole('button', { name: 'Zur Liste hinzufügen' }).click();
    }
    await page.getByText('2 ausgewählte Ordner').waitFor();
    await capture(page, 'import-sources');
  },
  async 'album-erstellen'(browser) {
    for (const [name, viewport] of [['album-erstellen', { width: 1120, height: 620 }], ['album-erstellen-kompakt', { width: 390, height: 650 }]]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/bilder');
      await page.getByRole('button', { name: 'Alben', exact: true }).click();
      await page.getByRole('button', { name: 'Neues Album' }).click();
      await page.getByLabel('Albumname').fill('Meine Favoriten');
      await capture(page, name);
    }
  },
  async 'album-remove-confirmation'(browser) {
    const page = await newPage(browser, { width: 1280, height: 900 });
    await openPortraitAlbum(page);
    await page.getByRole('button', { name: `${fixture.group_photos['grace-1'][0]} auswählen` }).click();
    await page.getByRole('button', { name: 'Aus Album entfernen' }).click();
    await page.getByText('Fotos aus dem Album entfernen?').waitFor();
    await capture(page, 'album-remove-confirmation');
  },
  async 'photo-comparison'(browser) {
    for (const [name, viewport] of [['photo-comparison', { width: 1280, height: 820 }], ['photo-comparison-compact', COMPACT]]) {
      const page = await newPage(browser, viewport);
      await openPortraitAlbum(page);
      for (const file of fixture.group_photos['grace-1'].slice(0, 2)) await clickTile(page, `${file} auswählen`);
      await page.getByRole('group', { name: 'Fotoauswahl' }).getByRole('button', { name: 'Mehr', exact: true }).click();
      await page.getByRole('button', { name: 'Fotos vergleichen' }).click();
      await page.getByRole('heading', { name: 'Fotos vergleichen' }).waitFor();
      await capture(page, name);
    }
  },
  async 'photo-gallery'(browser) {
    const page = await newPage(browser, { width: 1680, height: 1040 });
    await openPhoto(page, 'Turret', 'Turret-Arch.jpg');
    await page.getByRole('button', { name: /Bilddetails/ }).first().click();
    await page.getByRole('region', { name: 'Bilddetails' }).getByText('Aufnahmedatum').waitFor();
    await capture(page, 'photo-gallery');
  },
  async satellite(browser) {
    const page = await newPage(browser, { width: 1460, height: 1040 });
    await open(page, '#/weltkarte');
    await page.locator('summary', { hasText: 'Kartendarstellung' }).click();
    await page.getByLabel('Kartenstil').selectOption('satellite');
    const countryNames = page.getByLabel('Ländernamen anzeigen');
    try {
      await countryNames.check();
      await page.getByText('NASA Earth Observatory').first().waitFor();
      await page.evaluate(() => document.activeElement?.blur());
      await page.mouse.move(100, 1000);
      await page.waitForTimeout(1500);
      await capture(page, 'satellite');
    } finally {
      await countryNames.uncheck();
      await page.getByLabel('Kartenstil').selectOption('standard');
      await page.waitForTimeout(500);
    }
  },
  async filenames(browser) {
    const putNameForm = (value) => apiJson('/settings', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename_person_name_form: value }),
    });
    await putNameForm('first');
    try {
      const page = await newPage(browser, DESKTOP);
      await open(page, '#/dateinamen');
      await page.getByText('Namensform:').first().waitFor();
      const rows = page.getByRole('checkbox', { name: /^Porträt-\d+\.jpg auswählen$/ });
      await rows.nth(1).waitFor();
      await rows.nth(0).check();
      await rows.nth(1).check();
      await capture(page, 'filenames');
    } finally {
      await putNameForm('full');
    }
  },
  async restore(browser) {
    const backup = path.join(process.env.README_WORK_DIR, 'Bibliothek-Sicherung.sqlite');
    fs.writeFileSync(backup, Buffer.from(await (await fetch(`${api}/database/export`)).arrayBuffer()));
    fs.utimesSync(backup, new Date('2026-11-30T12:53:00Z'), new Date('2026-11-30T12:53:00Z'));
    const page = await newPage(browser, DESKTOP);
    await open(page, '#/einstellungen/daten');
    await page.locator(RESTORE_INPUT).setInputFiles(backup);
    const dialog = page.getByRole('dialog', { name: 'Bibliothek aus Sicherung wiederherstellen?' });
    await dialog.waitFor();
    await capture(page, 'restore', { element: dialog });
  },
  async 'cleanup-preview'(browser) {
    // Take one portrait offline: the check finds it missing, and the preview lists what a cleanup would remove.
    const file = path.join(fixture.photos_root, 'Porträts', fixture.group_photos['eileen-a1'][0]);
    fs.renameSync(file, `${file}.offline`);
    const page = await newPage(browser, { width: 1440, height: 920 });
    await open(page, '#/einstellungen/daten');
    const check = page.getByRole('button', { name: 'Speicherorte prüfen' });
    try {
      await check.click();
      await page.getByRole('button', { name: 'Bereinigung prüfen' }).click();
      await page.getByText('Auswirkungen der Bereinigung').waitFor();
      await capture(page, 'cleanup-preview');
      await page.getByRole('button', { name: 'Abbrechen' }).click();
    } finally {
      fs.renameSync(`${file}.offline`, file);
    }
    await check.click();
    await page.getByText(/0 nicht erreichbar/).first().waitFor();
  },
  async hardware(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, '#/einstellungen/erkennung');
    await page.locator('[aria-controls="activity-center-popover"]').click();
    await page.getByText('Rechenleistung').first().click();
    await page.getByRole('button', { name: 'Hardware prüfen' }).waitFor();
    await capture(page, 'hardware');
  },
  async 'photo-sources'(browser) {
    // Manage the national park folder; one photo in it is not in the library yet.
    const { library_id: libraryId } = await apiJson('/import-sources');
    const json = (body) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const source = await apiJson('/import-sources', json({ library_id: libraryId, folder_path: path.join(fixture.photos_root, 'Nationalparks') }));
    await apiJson(`/import-sources/${source.id}/scan`, json({ library_id: libraryId }));
    await waitFor(async () => {
      const { sources } = await apiJson('/import-sources');
      const entry = sources.find((item) => item.id === source.id);
      return entry && !['queued', 'running'].includes(entry.status) && entry.last_success_at;
    }, 'folder check', 60000);
    for (const [name, viewport] of [['photo-sources', DESKTOP], ['photo-sources-compact', COMPACT]]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/bilder');
      await page.getByRole('button', { name: 'Ordner verwalten' }).click();
      const dialog = page.getByRole('dialog', { name: /Bilderordner verwalten/ });
      await dialog.getByText(/neues Foto/).first().waitFor();
      await capture(page, name, { element: dialog });
    }
  },
  async updates(browser) {
    // The release check asks GitHub, so the page gets a fixed answer for a next version.
    const { current_version: current } = await apiJson('/updates/check');
    const [major, minor] = current.split('.').map(Number);
    const next = `${major}.${minor + 1}.0`;
    const putChecks = (value) => apiJson('/settings', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ automatic_update_checks: value }),
    });
    const page = await newPage(browser, { width: 1440, height: 920 });
    await page.route('**/api/updates/check**', (route) => route.fulfill({ json: {
      enabled: true, current_version: current, latest_version: next, update_available: true, download_available: true,
      release_url: `https://github.com/KaiPressmar/face-manager/releases/tag/v${next}`, published_at: '2026-12-01T09:00:00Z',
      sections: [{ title: 'Verbessert', items: [
        'Die Personenliste lässt sich nach Name oder nach Anzahl der Gesichter sortieren.',
        'Die Suche nach Inhalt und nach ähnlichen Fotos zeigt bis zu 200 Treffer.',
      ] }],
      build_variant: 'linux', installer_name: `face-manager_${next}_amd64.deb`, skipped: false, can_install: true,
      check_interval_seconds: 3600,
    } }));
    await putChecks(true);
    try {
      await open(page, '#/einstellungen/updates');
      const dialog = page.getByRole('dialog').filter({ hasText: 'Neue Version verfügbar' });
      await dialog.getByRole('button', { name: 'Update herunterladen' }).waitFor();
      await capture(page, 'updates');
    } finally {
      await putChecks(false);
    }
  },
  async 'appearance-accent'(browser) {
    const page = await newPage(browser, DESKTOP);
    await open(page, '#/einstellungen/darstellung');
    await page.getByText('Eigene Farbe', { exact: true }).click();
    await page.getByLabel('Hex-Wert').fill('#d1a42b');
    await page.getByRole('button', { name: 'Farbe übernehmen' }).click();
    await page.waitForTimeout(800);
    await capture(page, 'appearance-accent');
    await page.getByRole('button', { name: 'Akzent zurücksetzen' }).click();
    await page.waitForTimeout(800);
  },
  async 'people-unnamed'(browser) {
    // Assign the first group, then tick two more: the success message offers „Zuordnung rückgängig“.
    const page = await newPage(browser, DESKTOP);
    await open(page, '#/gesichter-pruefen/ohne-namen');
    await page.getByRole('button', { name: /Das ist Eileen/ }).first().click();
    await page.getByRole('button', { name: 'Zuordnung rückgängig' }).waitFor();
    const boxes = page.getByRole('checkbox', { name: /für eine gemeinsame Aktion auswählen/ });
    await boxes.nth(1).check();
    await boxes.nth(2).check();
    await capture(page, 'people-unnamed');
  },
  async 'people-history'(browser) {
    // Three undoable changes: a Pro Person batch, a move to Grace and a face back to „Ohne Namen“.
    const page = await newPage(browser, DESKTOP);
    await openProPerson(page);
    await page.getByRole('button', { name: /^Alle \d+ Gesichter „Eileen“ zuordnen/ }).first().click();
    // Face Manager asks before it also assigns faces that are not loaded yet.
    await page.getByRole('button', { name: /^Alle \d+ zuordnen$/ }).click();
    await page.getByRole('button', { name: 'Zuordnung rückgängig' }).first().waitFor();
    await open(page, `#/gesichter-pruefen/person/${EILEEN}/zuordnungen/auffaelligste`);
    await page.getByRole('button', { name: /Zu „Grace“ verschieben/ }).first().click();
    await page.getByText(/zu „Grace“ verschoben/).first().waitFor();
    await page.getByRole('button', { name: 'Aus Person entfernen' }).first().click();
    await page.getByText(/„Ohne Namen“/).first().waitFor();
    for (const [name, viewport] of [['people-history', DESKTOP], ['people-history-compact', COMPACT]]) {
      const view = await newPage(browser, viewport);
      await open(view, '#/gesichter-pruefen/ohne-namen');
      await view.getByRole('button', { name: 'Änderungsverlauf' }).first().click();
      const panel = view.getByRole('dialog', { name: 'Änderungsverlauf' });
      await panel.getByText(/Ohne Namen/).first().waitFor();
      await capture(view, name, { element: panel });
    }
  },
};

// Scenes that need a library in another state; readme-screenshots.sh restarts the API on a prepared copy.
const importReviewScenes = {
  async 'people-import-review'(browser) {
    for (const [name, viewport] of [['people-import-review', DESKTOP], ['people-import-review-narrow', { width: 1100, height: 850 }]]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/gesichter-pruefen/ohne-namen');
      const option = page.locator('option', { hasText: /^Import:/ }).first();
      await option.waitFor({ state: 'attached' });
      await page.locator('select', { has: option }).selectOption(await option.getAttribute('value'));
      await page.getByText(/aus diesem Import/).first().waitFor();
      await settle(page);
      const added = page.getByRole('checkbox', { name: /^Neues Gesicht/ });
      // Narrower windows list the groups first.
      if (!(await added.count())) await page.getByText(/^Gruppe mit \d+ Gesichtern$/).first().click();
      await added.nth(1).waitFor();
      await added.nth(0).check();
      await added.nth(1).check();
      await capture(page, name);
    }
  },
  async activities(browser) {
    const page = await newPage(browser, { width: 1440, height: 920 });
    await open(page, '#/bilder');
    const panel = await openActivities(page);
    await panel.getByText('Abgeschlossen mit Hinweisen').waitFor();
    await settle(page);
    await capture(page, 'activities');
  },
};

// Opens the activity center; it is a popover on wide windows and fills narrow ones.
async function openActivities(page) {
  await page.locator('[aria-controls="activity-center-popover"]').click();
  return page.locator('#activity-center-popover');
}

const sourceOfflineScenes = {
  async 'photo-source-unavailable'(browser) {
    for (const [name, viewport] of [['photo-source-unavailable', { width: 1440, height: 920 }], ['photo-source-unavailable-compact', COMPACT]]) {
      const page = await newPage(browser, viewport);
      await open(page, '#/bilder');
      const panel = await openActivities(page);
      await panel.getByText('Bilderordner nicht erreichbar').first().waitFor({ timeout: 60000 });
      await panel.getByText('Ordner nicht erreichbar', { exact: true }).waitFor();
      await capture(page, name, { element: panel });
    }
  },
};

const sharedLibraryScenes = {
  async 'shared-library'(browser) {
    // This library starts the shared state for its portrait folder in the sync folder the fixture created.
    const json = (body) => ({ method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    await apiJson('/shared-library', json({
      source_path: path.join(fixture.photos_root, 'Porträts'), sync_path: path.join(process.env.README_WORK_DIR, 'Abgleich'),
      paused: false, share_embeddings: false, write_enabled: true, initialize_share: true,
    }));
    await waitFor(async () => (await apiJson('/shared-library')).status === 'online', 'shared folder', 60000);
    const page = await newPage(browser, DESKTOP);
    // The device name is the host name of the capturing machine; show a neutral one instead.
    await page.route('**/api/shared-library', async (route) => {
      const response = await route.fetch();
      const state = await response.json();
      for (const entry of [state, ...(state.folders || [])]) entry.device_name = 'Reise-Laptop';
      await route.fulfill({ response, json: state });
    });
    await open(page, '#/einstellungen/daten');
    const section = page.locator('section.shared-library');
    await section.getByText('Freigabe verbunden').waitFor();
    await scrollToTop(section);
    await capture(page, 'shared-library');
  },
};

const recoveryScenes = {
  async 'settings-recovery'(browser) {
    const backup = path.join(process.env.README_WORK_DIR, 'Externe-Rettungskopie.sqlite');
    for (const [name, viewport] of [['settings-recovery', { width: 1240, height: 770 }], ['settings-recovery-compact', COMPACT]]) {
      const page = await newPage(browser, viewport);
      await page.goto(`${web}/#/einstellungen/daten`);
      await page.locator(RESTORE_INPUT).setInputFiles(backup);
      await page.getByText(/Rückrollkopie nicht verfügbar/).waitFor();
      await capture(page, name);
    }
  },
};

// Each later phase runs on a copy prepared by readme-screenshot-fixture.py --variant <phase>.
const phases = {
  main: scenes,
  'import-review': importReviewScenes,
  'source-offline': sourceOfflineScenes,
  'shared-library': sharedLibraryScenes,
  recovery: recoveryScenes,
};
const wanted = (sceneSet) => Object.keys(sceneSet).filter((name) => !only.size || only.has(name));
const phase = process.env.README_SCREENSHOT_PHASE || 'main';
if (phase === 'list') {
  // Tell readme-screenshots.sh which later phases have a requested scene.
  for (const [name, sceneSet] of Object.entries(phases)) if (name !== 'main' && wanted(sceneSet).length) console.log(name);
  process.exit(0);
}
const phaseScenes = phases[phase];

(async () => {
  const browser = await chromium.launch();
  let failed = 0;
  try {
    const selected = wanted(phaseScenes);
    if (selected.length && phase !== 'recovery') await waitForLibrary();
    for (const name of selected) {
      try {
        if (phase !== 'recovery') await waitForIdle();
        await phaseScenes[name](browser);
        await Promise.all(browser.contexts().map((context) => context.close()));
      } catch (error) {
        failed += 1;
        console.error(`FAILED ${name}: ${error.message.split('\n')[0]}`);
        if (debugDir && lastPage && !lastPage.isClosed()) {
          await lastPage.screenshot({ path: path.join(debugDir, `failed-${name}.png`) }).catch(() => {});
        }
      }
    }
  } finally {
    await browser.close();
  }
  process.exit(failed ? 1 : 0);
})();
