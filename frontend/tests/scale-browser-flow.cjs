#!/usr/bin/env node
/* Run through scripts/check-ui-scale.sh: real backend with a synthetic large library, NO API mocks.
 * Why: the mocked 12-face browser suite missed scale bugs (all ~30k group cards rendered, five-digit
 * counts broken in narrow tabs, stale UI after undo, slow overview, dialogs too low). */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const guards = require('./browser-guards.cjs');
let chromium;
try {
  ({ chromium } = require('playwright'));
} catch {
  console.error('Playwright is unavailable. Set NODE_PATH to a directory containing playwright.');
  process.exit(1);
}

// Known open-issue violations. `check` is the violation id, `view` optionally limits it to a view name.
// A listed violation is reported KNOWN and does not fail the run; a listed entry that no longer
// occurs prints FIXED (remove it). Everything else is NEW and fails the run.
const KNOWN = [];

const SIZE = process.env.UI_SCALE_SIZE || 'large';
const apiBase = process.env.UI_SCALE_API_BASE;
const webBase = process.env.UI_SCALE_WEB_BASE;
if (!apiBase || !webBase) {
  console.error('Run this test through scripts/check-ui-scale.sh (or set UI_SCALE_API_BASE and UI_SCALE_WEB_BASE).');
  process.exit(1);
}
const shotDir = process.env.UI_SCALE_SHOT_DIR || path.join(require('node:os').tmpdir(), 'scale-shots');
fs.mkdirSync(shotDir, { recursive: true });
let manifest = {};
try { manifest = JSON.parse(fs.readFileSync(path.join(process.env.UI_SCALE_DATA_DIR || '', 'scale-library.json'), 'utf8')); } catch { /* optional */ }
const profilePersonId = manifest.special?.outlier_person_id ?? 1;

const LIMITS = { longTaskMs: 1000, domNodes: 25000, cards: 100, ttfcMs: 5000, requestP95Ms: 3000 };
const OPEN_ROW_CHECK = '.cluster-open-row__check input[type=checkbox]';
const CARD_SELECTORS = ['.cluster-group-card', OPEN_ROW_CHECK, '.cluster-person-browser__cluster-card',
  '.review-queue-row__control', '.person-batch-group__toggle'];
const TAB_SELECTOR = '.person-review-navigation button, .person-review-navigation summary, .person-batch-queue button';
const ACTIVE = '.page-pane--active ';

const violations = [];
const rows = [];
const consoleErrors = [];
const percentile = (values, q) => {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.ceil(q * sorted.length) - 1)];
};

async function runViewport(browser, width, height) {
  const tag = `${width}`;
  const context = await browser.newContext({ viewport: { width, height } });
  const page = await context.newPage();
  page.setDefaultTimeout(60000);
  page.on('pageerror', (error) => consoleErrors.push(`pageerror at ${page.url()}: ${error.message}`));
  guards.attachConsoleGuard(page, consoleErrors);
  await page.addInitScript(() => {
    window.__longTasks = [];
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) window.__longTasks.push({ start: entry.startTime, duration: entry.duration });
      }).observe({ type: 'longtask', buffered: true });
    } catch { /* unsupported */ }
  });
  const requestStart = new Map();
  const requestLog = [];
  const finish = (request) => {
    const started = requestStart.get(request);
    if (started === undefined || !new URL(request.url()).pathname.startsWith('/api/')) return;
    requestStart.delete(request);
    requestLog.push({ at: Date.now(), ms: Date.now() - started, url: new URL(request.url()).pathname.slice(4) });
  };
  page.on('request', (request) => requestStart.set(request, Date.now()));
  page.on('requestfinished', finish);
  page.on('requestfailed', finish);

  let shotCount = 0;
  const violate = async (check, view, detail) => {
    const known = KNOWN.find((entry) => entry.check === check && (!entry.view || entry.view.test(view)));
    violations.push({ check, view: `${view}@${tag}`, detail, known });
    const file = path.join(shotDir, `${tag}-${view.replace(/[^\w-]+/g, '_')}-${check}-${++shotCount}.png`);
    await page.screenshot({ path: file }).catch(() => {});
    violations[violations.length - 1].shot = file;
  };

  // Runs `action` as one measured step: time to first content, long tasks, DOM size, cards, request p95, guards.
  const step = async (view, action, { guard = true, exemptBoot = false } = {}) => {
    await page.evaluate(() => { window.__longTasks = []; });
    const requestsFrom = requestLog.length;
    const started = Date.now();
    let failure = null;
    let ttfc = 0;
    try {
      await action();
      ttfc = Date.now() - started;
    } catch (error) {
      ttfc = Date.now() - started;
      failure = error;
    }
    await page.waitForTimeout(400); // let trailing renders and long tasks land
    const longTasks = await page.evaluate(() => window.__longTasks);
    const metrics = await page.evaluate(([cardSelectors, active]) => ({
      dom: document.querySelectorAll('*').length,
      cards: Math.max(...cardSelectors.map((selector) => document.querySelectorAll(`${active}${selector}`).length)),
    }), [CARD_SELECTORS, ACTIVE]);
    const durations = requestLog.slice(requestsFrom).map((entry) => entry.ms);
    const slowest = requestLog.slice(requestsFrom).sort((a, b) => b.ms - a.ms)[0];
    const row = {
      view, vp: tag, ttfc, longMax: Math.round(Math.max(0, ...longTasks.map((task) => task.duration))),
      dom: metrics.dom, cards: metrics.cards, reqs: durations.length, p95: percentile(durations, 0.95),
    };
    rows.push(row);
    if (failure) await violate('step-failed', view, String(failure.message).split('\n')[0].slice(0, 200));
    const isAction = /^(aktion|undo)-/.test(view);
    if (ttfc > LIMITS.ttfcMs) await violate(isAction ? 'action-latency' : 'ttfc', view, `${isAction ? 'action finished' : 'first content'} after ${ttfc} ms`);
    if (!exemptBoot && row.longMax > LIMITS.longTaskMs) await violate('longtask', view, `long task of ${row.longMax} ms`);
    if (metrics.dom > LIMITS.domNodes) await violate('dom-nodes', view, `${metrics.dom} DOM nodes`);
    if (metrics.cards > LIMITS.cards) await violate('cards', view, `${metrics.cards} cards/rows rendered`);
    if (row.p95 > LIMITS.requestP95Ms) await violate('request-p95', view, `request p95 ${row.p95} ms (slowest ${slowest?.url} ${slowest?.ms} ms)`);
    if (guard && !failure) {
      const attempt = async (check, fn) => { try { await fn(); } catch (error) { await violate(check, view, String(error.message).split('\n')[0].slice(0, 240)); } };
      await attempt('hidden-pane-bleed', () => guards.assertNoHiddenPaneBleed(page, view));
      await attempt('overflow', () => guards.assertNoHorizontalOverflow(page, { context: view }));
      if (width <= 480) await attempt('broken-words', () => guards.assertNoBrokenWords(page, TAB_SELECTOR, `${view} tabs`));
    }
    return failure === null;
  };

  const active = (selector) => page.locator(`${ACTIVE}${selector}`);
  const tab = (name) => active('.person-review-navigation').getByRole('button', { name });
  const status = () => active('.review-workflow-feedback, [role=status], [role=alert]');
  const waitPresent = (locator) => locator.first().waitFor({ state: 'visible' });
  const expectNoUnavailable = async (view, label) => {
    const text = await page.evaluate((active) => document.querySelector(`${active}`)?.innerText || '', ACTIVE.trim());
    if (/nicht mehr verfügbar|nicht mehr offen/i.test(text)) await violate('stale-after-undo', view, `${label}: "nicht mehr verfügbar" error shown without reload`);
  };
  const undo = async () => {
    // The notice offers the undo of the change it reports (also in the compact view); the change history's
    // own „Rückgängig“ is the fallback.
    const notice = active('.review-status-line').getByRole('button', { name: /rückgängig$/i }).first();
    const hasNotice = await notice.waitFor({ state: 'visible', timeout: 5000 }).then(() => true, () => false);
    const button = hasNotice ? notice : page.getByRole('button', { name: 'Rückgängig', exact: true });
    await button.click();
    await page.getByText(/^Rückgängig gemacht/).first().waitFor({ state: 'visible' });
  };
  const checkDialog = async (view, open, close) => {
    await open();
    const dialog = page.getByRole('dialog').first();
    await dialog.waitFor({ state: 'visible', timeout: 10000 }).catch(() => {});
    if (await dialog.count()) {
      const rect = await dialog.boundingBox();
      const viewport = page.viewportSize();
      if (rect && (rect.y < 0 || rect.y + rect.height > viewport.height + 1 || rect.y > Math.max(120, viewport.height * 0.25))) {
        await violate('dialog-position', view, `dialog at y=${Math.round(rect.y)} h=${Math.round(rect.height)} in a ${viewport.height}px viewport`);
      }
    } else {
      await violate('step-failed', view, 'dialog did not open');
    }
    await close();
  };

  // The previous viewport's undo leaves background recomputation running; start from a settled backend.
  const settleStart = Date.now();
  for (let attempt = 0; attempt < 90; attempt += 1) {
    const state = await context.request.get(`${apiBase}/person-batch-suggestions?limit=1`).then((r) => r.json()).catch(() => null);
    if (state && state.pending === false) break;
    await page.waitForTimeout(2000);
  }
  console.log(`[${tag}] backend settled after ${Date.now() - settleStart} ms`);

  // Boot on the directory (exempt from the long-task limit: initial bundle compile and first paint).
  await step('boot-verzeichnis', async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen/verzeichnis`);
    await waitPresent(active('.person-directory__tile'));
  }, { exemptBoot: true });

  // ---- views ----
  await step('ohne-namen', async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen/ohne-namen`);
    await waitPresent(active(OPEN_ROW_CHECK));
    if (width > 480) await waitPresent(active('.cluster-detail-topbar'));
    // Hidden views keep no image rows: outside the open group only the list's portraits may load (#317).
    const images = await page.evaluate(() => [...document.querySelectorAll('img')]
      .filter((image) => !image.closest('.page-pane--active .cluster-workspace__main')).length);
    if (images > 150) await violate('hidden-images', 'ohne-namen', `${images} images outside the open group (limit 150)`);
  });
  await step('vorschlaege-pro-person', async () => {
    await tab(/^Vorschläge/).click();
    await page.getByRole('button', { name: /^Pro Person/ }).click();
    await waitPresent(active('.person-batch-face__toggle'));
  });
  await step('vorschlaege-einzelne-gruppen', async () => {
    await page.getByRole('button', { name: /^Einzelne Gruppen/ }).click();
    await waitPresent(active('.review-queue-row__control'));
  });
  await step('personenverzeichnis', async () => {
    await tab(/^Personenverzeichnis/).click();
    await waitPresent(active('.person-directory__tile'));
  });
  await step('person-profil', async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen/person/${profilePersonId}`);
    await waitPresent(active('button.person-directory__tile'));
  });
  await checkDialog('person-profil-dialog', async () => {
    await active('button.person-directory__manage').click();
  }, async () => {
    await page.keyboard.press('Escape');
    await page.getByRole('dialog').first().waitFor({ state: 'detached' }).catch(() => {});
  });
  await step('person-auffaelligste-zuerst', async () => {
    await page.getByRole('link', { name: 'Unsicherste zuerst' }).first().click();
    await waitPresent(active('.person-outliers__photo'));
  });
  await step('person-gesichter-korrigieren', async () => {
    await page.getByRole('link', { name: 'Gesichter korrigieren' }).first().click();
    await waitPresent(active('button').filter({ hasText: 'Alle auswählen' }));
  });
  await step('aussortiert', async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen`);
    await tab(/^Aussortiert/).click();
    await active('').getByText(/Unbekannte Personen|Keine Gesichter/).first().waitFor({ state: 'visible' });
  });
  await checkDialog('aenderungsverlauf-dialog', async () => {
    await page.getByRole('button', { name: 'Änderungsverlauf' }).first().click();
  }, async () => {
    await page.keyboard.press('Escape');
    await page.getByRole('dialog').first().waitFor({ state: 'detached' }).catch(() => {});
  });

  // ---- actions on "Ohne Namen" ----
  const rowByIndex = (index) => active(OPEN_ROW_CHECK).nth(index);
  // Unnamed groups of the same size share their label: follow a row by its group id.
  const rowGroupId = (index) => rowByIndex(index).evaluate((input) => input.closest('[data-cluster-id]').dataset.clusterId);
  const rowOf = (groupId) => page.locator(`${ACTIVE}.cluster-open-row[data-cluster-id="${groupId}"]`);
  const selectedGroups = () => active('').getByRole('region', { name: 'Ausgewählte Gruppen' });
  const gotoOpen = async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen/ohne-namen`);
    await waitPresent(active(OPEN_ROW_CHECK));
  };
  const assignPerson = async (query, optionName) => {
    const combo = selectedGroups().getByRole('combobox', { name: 'Person für die ausgewählten Gruppen suchen oder neuen Namen eingeben' });
    await combo.fill(query);
    await page.getByRole('option', { name: optionName }).first().click();
  };
  await gotoOpen();
  let groupLabel;
  await step('aktion-gruppe-zuordnen', async () => {
    groupLabel = await rowGroupId(3);
    await rowByIndex(3).check();
    await assignPerson('Max', /^Max, Max Muster/);
    await selectedGroups().locator('.cluster-action-button--primary').filter({ hasText: /zuordnen/ }).click();
    await page.getByText(/zugeordnet/).first().waitFor({ state: 'visible' });
    await rowOf(groupLabel).waitFor({ state: 'detached' });
  });
  await step('undo-gruppe-zuordnen', async () => {
    await undo();
    try {
      await rowOf(groupLabel).waitFor({ state: 'visible', timeout: 15000 });
    } catch {
      await violate('stale-after-undo', 'undo-gruppe-zuordnen', `group "${groupLabel}" did not reappear in the list after undo`);
    }
    await expectNoUnavailable('undo-gruppe-zuordnen', 'after undo of group assignment');
  });
  await step('aktion-mehrere-aussortieren', async () => {
    await rowByIndex(4).check();
    await rowByIndex(5).check();
    await rowByIndex(6).check();
    groupLabel = await rowGroupId(4);
    await selectedGroups().locator('.cluster-action-button').filter({ hasText: /^Unbekannt/ }).first().click();
    await page.getByText(/aussortiert|als unbekannt|Unbekannt/i).first().waitFor({ state: 'visible' });
    await rowOf(groupLabel).waitFor({ state: 'detached' });
  });
  await step('undo-mehrere-aussortieren', async () => {
    await undo();
    try {
      await rowOf(groupLabel).waitFor({ state: 'visible', timeout: 15000 });
    } catch {
      await violate('stale-after-undo', 'undo-mehrere-aussortieren', `group "${groupLabel}" did not reappear after undo of sort-out`);
    }
    await expectNoUnavailable('undo-mehrere-aussortieren', 'after undo of sort-out');
  });

  // ---- per-person batch suggestion ----
  let chipName;
  await step('batch-pro-person-bereit', async () => {
    await tab(/^Vorschläge/).click();
    await page.getByRole('button', { name: /^Pro Person/ }).click();
    // Pro Person is recomputed in the background after every change; "wird berechnet" can last minutes.
    await page.locator(`${ACTIVE}.person-batch-queue button:not(.person-batch-queue__more)`).first().waitFor({ state: 'visible', timeout: 300000 });
    await page.locator(`${ACTIVE}.person-batch-face__toggle`).first().waitFor({ state: 'visible', timeout: 60000 });
  });
  await step('aktion-batch-annehmen', async () => {
    const chips = active('.person-batch-queue button:not(.person-batch-queue__more)');
    await chips.first().waitFor({ state: 'visible' });
    const count = await chips.count();
    if (!count) throw new Error('no person chips in Pro Person');
    const chip = chips.nth(Math.min(count, 10) - 1);
    chipName = ((await chip.textContent()) || '').trim().replace(/\s+[\d.,]+$/, '');
    await chip.click();
    await active('.person-batch-face__toggle').first().waitFor({ state: 'visible' });
    await active('').getByRole('button', { name: new RegExp(`^Alle .* „${chipName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}“ zuordnen`) }).click();
    // With faces not yet loaded the page asks first („N von M Gesichtern hast du noch nicht gesehen“). The
    // documented answer is its preselected primary button: „Nur … geladene zuordnen“.
    // The notice of this accept, not an older „Rückgängig gemacht: … zugeordnet.“ still on screen.
    const done = active('.review-status-line').filter({ hasText: /^[\d.]+ Gesichte?r? „.*“ zugeordnet\./ }).first();
    const confirm = active('[data-batch-confirm]');
    await Promise.race([done.waitFor({ state: 'visible' }), confirm.waitFor({ state: 'visible' })]);
    if (await confirm.isVisible()) await confirm.locator('.primary-button').click();
    await done.waitFor({ state: 'visible' });
  });
  await step('undo-batch-annehmen', async () => {
    await undo();
    if (!chipName) return;
    const chip = active('.person-batch-queue button').filter({ hasText: chipName });
    try {
      await chip.first().waitFor({ state: 'visible', timeout: 30000 });
    } catch {
      await violate('stale-after-undo', 'undo-batch-annehmen', `person "${chipName}" did not reappear in Pro Person after undo`);
    }
    await expectNoUnavailable('undo-batch-annehmen', 'after undo of batch suggestion');
  });

  await context.close();
}

(async () => {
  const browser = await chromium.launch();
  try {
    const only = (process.env.UI_SCALE_VIEWPORTS || '').split(',').filter(Boolean).map(Number);
    for (const [width, height] of [[1440, 960], [390, 844]].filter(([w]) => !only.length || only.includes(w))) {
      try {
        await runViewport(browser, width, height);
      } catch (error) {
        violations.push({ check: 'flow-crashed', view: `viewport ${width}`, detail: String(error.message).split('\n')[0] });
      }
    }
  } finally {
    await browser.close();
  }
  for (const message of consoleErrors) violations.push({ check: 'console', view: 'all', detail: message.slice(0, 220) });
  report();
})();

function report() {
  const pad = (value, width) => String(value).padEnd(width);
  console.log(`\nScale browser flow (${SIZE}) - per-view metrics`);
  console.log(`${pad('view', 32)}${pad('vp', 6)}${pad('ttfc ms', 9)}${pad('longtask', 10)}${pad('DOM', 9)}${pad('cards', 7)}${pad('reqs', 6)}p95 ms`);
  for (const row of rows) {
    console.log(`${pad(row.view, 32)}${pad(row.vp, 6)}${pad(row.ttfc, 9)}${pad(row.longMax, 10)}${pad(row.dom, 9)}${pad(row.cards, 7)}${pad(row.reqs, 6)}${row.p95}`);
  }
  const known = violations.filter((entry) => entry.known);
  const fresh = violations.filter((entry) => !entry.known);
  console.log('\nKNOWN (allowlisted):');
  for (const entry of known) console.log(`  KNOWN #${entry.known.issue} ${entry.check} [${entry.view}] ${entry.detail}`);
  if (!known.length) console.log('  none');
  console.log('FIXED (allowlist entry no longer violated, remove it):');
  let fixed = 0;
  for (const entry of KNOWN) {
    if (!violations.some((violation) => violation.known === entry)) { fixed += 1; console.log(`  FIXED #${entry.issue} ${entry.check}${entry.view ? ` (${entry.view})` : ''}`); }
  }
  if (!fixed) console.log('  none');
  console.log('NEW violations:');
  for (const entry of fresh) console.log(`  NEW ${entry.check} [${entry.view}] ${entry.detail}${entry.shot ? ` -> ${entry.shot}` : ''}`);
  if (!fresh.length) console.log('  none');
  console.log(`\nSummary: ${fresh.length} NEW, ${known.length} KNOWN, ${fixed} FIXED. Screenshots: ${shotDir}`);
  process.exit(fresh.length ? 1 : 0);
}
