#!/usr/bin/env node
/* Run through scripts/check-ui-scale.sh: real backend with a synthetic large library, NO API mocks.
 * Why: the mocked 12-face browser suite missed scale bugs (all ~30k group cards rendered, five-digit
 * counts broken in narrow tabs, stale UI after undo, slow overview, dialogs too low). */
"use strict";
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { execFileSync, spawn } = require("node:child_process");
const guards = require("./browser-guards.cjs");
let chromium;
try {
  ({ chromium } = require("playwright"));
} catch {
  console.error("Playwright is unavailable. Set NODE_PATH to a directory containing playwright.");
  process.exit(1);
}

// Known open-issue violations. `check` is the violation id, `view` optionally limits it to a view name.
// A listed violation is reported KNOWN and does not fail the run; a listed entry that no longer
// occurs prints FIXED (remove it). Everything else is NEW and fails the run.
const KNOWN = [];

const SIZE = process.env.UI_SCALE_SIZE || "large";
const apiBase = process.env.UI_SCALE_API_BASE;
const webBase = process.env.UI_SCALE_WEB_BASE;
if (!apiBase || !webBase) {
  console.error(
    "Run this test through scripts/check-ui-scale.sh (or set UI_SCALE_API_BASE and UI_SCALE_WEB_BASE).",
  );
  process.exit(1);
}
const shotDir =
  process.env.UI_SCALE_SHOT_DIR || path.join(require("node:os").tmpdir(), "scale-shots");
fs.mkdirSync(shotDir, { recursive: true });
let manifest = {};
try {
  manifest = JSON.parse(
    fs.readFileSync(path.join(process.env.UI_SCALE_DATA_DIR || "", "scale-library.json"), "utf8"),
  );
} catch {
  /* optional */
}
const profilePersonId = manifest.special?.outlier_person_id ?? 1;

const LIMITS = { longTaskMs: 1000, domNodes: 25000, cards: 100, ttfcMs: 5000, requestP95Ms: 3000 };
// #317 request budgets: images before a group opens, crops while fast-scrolling a big group (and the time
// until the last of them arrived), bytes reloaded after one change, repeated crop downloads, and duplicate
// reads in a production build (no StrictMode double effects).
const BUDGETS = {
  listImages: 150,
  scrollCrops: 100,
  scrollDrainMs: 1000,
  reloadBytes: 1000000,
  repeatCrops: 0,
  productionReads: 1,
};
const OPEN_ROW_CHECK = ".cluster-open-row__check input[type=checkbox]";
const CARD_SELECTORS = [
  ".cluster-group-card",
  ".cluster-person-browser__cluster-card",
  ".review-queue-row__control",
  ".person-batch-group__toggle",
];
const TAB_SELECTOR =
  ".person-review-navigation button, .person-review-navigation summary, .person-batch-queue button";
const ACTIVE = ".page-pane--active ";

const violations = [];
const rows = [];
const metrics = [];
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
  page.on("pageerror", (error) =>
    consoleErrors.push(`pageerror at ${page.url()}: ${error.message}`),
  );
  guards.attachConsoleGuard(page, consoleErrors);
  await page.addInitScript(() => {
    window.__longTasks = [];
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries())
          window.__longTasks.push({ start: entry.startTime, duration: entry.duration });
      }).observe({ type: "longtask", buffered: true });
    } catch {
      /* unsupported */
    }
  });
  const requestStart = new Map();
  const requestLog = [];
  const finish = (request) => {
    const started = requestStart.get(request);
    if (started === undefined || !new URL(request.url()).pathname.startsWith("/api/")) return;
    requestStart.delete(request);
    requestLog.push({
      at: Date.now(),
      ms: Date.now() - started,
      url: new URL(request.url()).pathname.slice(4),
    });
  };
  page.on("request", (request) => requestStart.set(request, Date.now()));
  page.on("requestfinished", finish);
  page.on("requestfailed", finish);

  // Network accounting through CDP: which requests reached the server (not memory/disk cache) and their bytes.
  const network = new Map();
  const netLog = [];
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  cdp.on("Network.requestWillBeSent", ({ requestId, request }) => {
    if (network.has(requestId)) return; // redirect of a known request
    let pathname = "";
    try {
      pathname = new URL(request.url).pathname;
    } catch {
      /* data: URLs */
    }
    const entry = {
      url: request.url,
      path: pathname,
      cached: false,
      failed: false,
      bytes: 0,
      at: Date.now(),
      doneAt: 0,
    };
    network.set(requestId, entry);
    netLog.push(entry);
  });
  const entryOf = (requestId) => network.get(requestId) || {};
  cdp.on("Network.requestServedFromCache", ({ requestId }) => {
    entryOf(requestId).cached = true;
  });
  cdp.on("Network.responseReceived", ({ requestId, response }) => {
    if (response.fromDiskCache || response.fromServiceWorker || response.fromPrefetchCache)
      entryOf(requestId).cached = true;
  });
  cdp.on("Network.loadingFinished", ({ requestId, encodedDataLength }) => {
    Object.assign(entryOf(requestId), { bytes: encodedDataLength, doneAt: Date.now() });
  });
  cdp.on("Network.loadingFailed", ({ requestId }) => {
    Object.assign(entryOf(requestId), { failed: true, doneAt: Date.now() });
  });
  const isCrop = (entry) => /^\/api\/faces\/\d+\/crop$/.test(entry.path);
  const fromServer = (entry) => !entry.cached && !entry.failed;
  const streaming = (entry) => entry.path === "/api/events";
  // Waits until no request is open and none finished for `quietMs` (event stream excluded).
  const settleNetwork = async (quietMs = 1000, maxMs = 20000) => {
    const end = Date.now() + maxMs;
    for (;;) {
      const open = netLog.some((entry) => !entry.doneAt && !streaming(entry));
      const last = Math.max(
        0,
        ...netLog.filter((entry) => !streaming(entry)).map((entry) => entry.doneAt || entry.at),
      );
      if ((!open && Date.now() - last >= quietMs) || Date.now() > end) return;
      await page.waitForTimeout(100);
    }
  };
  const record = async (name, view, value, limit, unit = "") => {
    metrics.push({ name, view: `${view}@${tag}`, value, limit, unit });
    if (value > limit) await violate(name, view, `${value}${unit} (limit ${limit}${unit})`);
  };
  const reloadBytes = async (view, from) => {
    await settleNetwork();
    const fetched = netLog.slice(from).filter((entry) => fromServer(entry) && !streaming(entry));
    const bytes = fetched.reduce((sum, entry) => sum + entry.bytes, 0);
    await record("reload-bytes", view, bytes, BUDGETS.reloadBytes, " B");
    console.log(`[${tag}] ${view}: ${fetched.length} requests, ${bytes} B from the server`);
  };

  let shotCount = 0;
  const violate = async (check, view, detail) => {
    const known = KNOWN.find(
      (entry) => entry.check === check && (!entry.view || entry.view.test(view)),
    );
    violations.push({ check, view: `${view}@${tag}`, detail, known });
    const file = path.join(
      shotDir,
      `${tag}-${view.replace(/[^\w-]+/g, "_")}-${check}-${++shotCount}.png`,
    );
    await page.screenshot({ path: file }).catch(() => {});
    violations[violations.length - 1].shot = file;
  };

  // Runs `action` as one measured step: time to first content, long tasks, DOM size, cards, request p95, guards.
  const step = async (view, action, { guard = true, exemptBoot = false } = {}) => {
    await page.evaluate(() => {
      window.__longTasks = [];
    });
    const requestsFrom = requestLog.length;
    const started = Date.now();
    let failure = null;
    try {
      await action();
    } catch (error) {
      failure = error;
    }
    const ttfc = Date.now() - started;
    await page.waitForTimeout(400); // let trailing renders and long tasks land
    const longTasks = await page.evaluate(() => window.__longTasks);
    const metrics = await page.evaluate(
      ([cardSelectors, active]) => ({
        dom: document.querySelectorAll("*").length,
        cards: Math.max(
          ...cardSelectors.map(
            (selector) => document.querySelectorAll(`${active}${selector}`).length,
          ),
        ),
      }),
      [CARD_SELECTORS, ACTIVE],
    );
    const durations = requestLog.slice(requestsFrom).map((entry) => entry.ms);
    const slowest = requestLog.slice(requestsFrom).sort((a, b) => b.ms - a.ms)[0];
    const row = {
      view,
      vp: tag,
      ttfc,
      longMax: Math.round(Math.max(0, ...longTasks.map((task) => task.duration))),
      dom: metrics.dom,
      cards: metrics.cards,
      reqs: durations.length,
      p95: percentile(durations, 0.95),
    };
    rows.push(row);
    if (failure)
      await violate("step-failed", view, String(failure.message).split("\n")[0].slice(0, 200));
    const isAction = /^(aktion|undo)-/.test(view);
    if (ttfc > LIMITS.ttfcMs)
      await violate(
        isAction ? "action-latency" : "ttfc",
        view,
        `${isAction ? "action finished" : "first content"} after ${ttfc} ms`,
      );
    if (!exemptBoot && row.longMax > LIMITS.longTaskMs)
      await violate("longtask", view, `long task of ${row.longMax} ms`);
    if (metrics.dom > LIMITS.domNodes) await violate("dom-nodes", view, `${metrics.dom} DOM nodes`);
    if (metrics.cards > LIMITS.cards)
      await violate("cards", view, `${metrics.cards} cards/rows rendered`);
    if (row.p95 > LIMITS.requestP95Ms)
      await violate(
        "request-p95",
        view,
        `request p95 ${row.p95} ms (slowest ${slowest?.url} ${slowest?.ms} ms)`,
      );
    if (guard && !failure) {
      const attempt = async (check, fn) => {
        try {
          await fn();
        } catch (error) {
          await violate(check, view, String(error.message).split("\n")[0].slice(0, 240));
        }
      };
      await attempt("hidden-pane-bleed", () => guards.assertNoHiddenPaneBleed(page, view));
      await attempt("overflow", () => guards.assertNoHorizontalOverflow(page, { context: view }));
      if (width <= 480)
        await attempt("broken-words", () =>
          guards.assertNoBrokenWords(page, TAB_SELECTOR, `${view} tabs`),
        );
    }
    return failure === null;
  };

  const active = (selector) => page.locator(`${ACTIVE}${selector}`);
  const selectArea = async (name) => {
    const navigation = active(".person-review-navigation");
    await navigation.waitFor();
    const compact = navigation.locator("[data-section-switch]");
    if (await compact.isVisible()) {
      if (await compact.filter({ hasText: name }).isVisible()) return;
      await compact.click();
    }
    await navigation.getByRole("button", { name }).click();
  };
  const waitPresent = (locator) => locator.first().waitFor({ state: "visible" });
  const expectNoUnavailable = async (view, label) => {
    const text = await page.evaluate(
      (active) => document.querySelector(`${active}`)?.innerText || "",
      ACTIVE.trim(),
    );
    if (/nicht mehr verfügbar|nicht mehr offen/i.test(text))
      await violate(
        "stale-after-undo",
        view,
        `${label}: "nicht mehr verfügbar" error shown without reload`,
      );
  };
  const undo = async () => {
    // The notice offers the undo of the change it reports (also in the compact view); the change history's
    // own „Rückgängig“ is the fallback.
    const notice = active(".review-status-line")
      .getByRole("button", { name: /rückgängig$/i })
      .first();
    const hasNotice = await notice.waitFor({ state: "visible", timeout: 5000 }).then(
      () => true,
      () => false,
    );
    const button = hasNotice
      ? notice
      : page.getByRole("button", { name: "Rückgängig", exact: true });
    await button.click();
    await page
      .getByText(/^Rückgängig gemacht/)
      .first()
      .waitFor({ state: "visible" });
  };
  const checkDialog = async (view, open, close) => {
    await open();
    const dialog = page.getByRole("dialog").first();
    await dialog.waitFor({ state: "visible", timeout: 10000 }).catch(() => {});
    if (await dialog.count()) {
      const rect = await dialog.boundingBox();
      const viewport = page.viewportSize();
      if (
        rect &&
        (rect.y < 0 ||
          rect.y + rect.height > viewport.height + 1 ||
          rect.y > Math.max(120, viewport.height * 0.25))
      ) {
        await violate(
          "dialog-position",
          view,
          `dialog at y=${Math.round(rect.y)} h=${Math.round(rect.height)} in a ${viewport.height}px viewport`,
        );
      }
    } else {
      await violate("step-failed", view, "dialog did not open");
    }
    await close();
  };

  // The previous viewport's undo leaves background recomputation running; start from a settled backend.
  const settleStart = Date.now();
  for (let attempt = 0; attempt < 90; attempt += 1) {
    const state = await context.request
      .get(`${apiBase}/person-batch-suggestions?limit=1`)
      .then((r) => r.json())
      .catch(() => null);
    if (state && state.pending === false) break;
    await page.waitForTimeout(2000);
  }
  console.log(`[${tag}] backend settled after ${Date.now() - settleStart} ms`);

  // Boot on the directory (exempt from the long-task limit: initial bundle compile and first paint).
  await step(
    "boot-verzeichnis",
    async () => {
      await page.goto(`${webBase}/#/gesichter-pruefen/verzeichnis`);
      await waitPresent(active(".person-directory__tile"));
    },
    { exemptBoot: true },
  );

  // ---- views ----
  await step("ohne-namen", async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen/ohne-namen`);
    await waitPresent(active(".cluster-open-row button"));
    if (width > 480) await waitPresent(active(".cluster-detail-topbar"));
    // Hidden views keep no image rows: outside the open group only the list's portraits may load (#317).
    const images = await page.evaluate(
      () =>
        [...document.querySelectorAll("img")].filter(
          (image) => !image.closest(".page-pane--active .cluster-workspace__main"),
        ).length,
    );
    if (images > 150)
      await violate(
        "hidden-images",
        "ohne-namen",
        `${images} images outside the open group (limit 150)`,
      );
    // Before a group is opened (phone layout) every image counts; on wide screens the first group opens itself.
    const total = await page.evaluate(() => document.querySelectorAll("img").length);
    console.log(
      `[${tag}] ohne-namen: ${total} <img> in the document, ${images} outside the open group`,
    );
    if (width <= 480) await record("list-images", "ohne-namen", total, BUDGETS.listImages);
  });
  // A second visit shows the same crops from the browser cache: no request for a crop already loaded (#317).
  await settleNetwork();
  const seenCrops = new Set(
    netLog
      .filter((entry) => isCrop(entry) && entry.doneAt && !entry.failed)
      .map((entry) => entry.url),
  );
  await page.goto(`${webBase}/#/gesichter-pruefen/verzeichnis`);
  await waitPresent(active(".person-directory__tile"));
  const revisitFrom = netLog.length;
  await step("ohne-namen-erneut", async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen/ohne-namen`);
    await waitPresent(active(".cluster-open-row button"));
  });
  await settleNetwork();
  const revisit = netLog.slice(revisitFrom).filter((entry) => isCrop(entry) && fromServer(entry));
  console.log(
    `[${tag}] ohne-namen-erneut: ${seenCrops.size} crops loaded before, ${revisit.length} crop requests reached the server`,
  );
  await record(
    "repeat-crops",
    "ohne-namen-erneut",
    revisit.filter((entry) => seenCrops.has(entry.url)).length,
    BUDGETS.repeatCrops,
  );
  if (width > 480) {
    // Fast scrolling through a big group: 20 wheel steps in 2 s may start at most ~100 crop requests (#317).
    const tile = active(".face-grid-tile").first();
    await tile.waitFor({ state: "visible" });
    const box = await tile.boundingBox();
    const point = [box.x + box.width / 2, box.y + box.height / 2];
    const tileAt = () =>
      page.evaluate(
        ([x, y]) =>
          document
            .elementFromPoint(x, y)
            ?.closest(".face-grid-tile")
            ?.querySelector(".face-grid-tile__open")
            ?.getAttribute("aria-label"),
        point,
      );
    await page.mouse.move(...point);
    await settleNetwork();
    const before = await tileAt();
    const scrollFrom = netLog.length;
    const scrollStart = Date.now();
    for (let wheel = 0; wheel < 20; wheel += 1) {
      await page.mouse.wheel(0, 360);
      // Keep the cadence of 20 steps in 2 s even when dispatching a step is slow.
      await page.waitForTimeout(Math.max(0, scrollStart + (wheel + 1) * 100 - Date.now()));
    }
    const stopped = Date.now();
    // Crops are only requested once scrolling has settled (CROP_SETTLE_MS); then wait for the last one.
    await page.waitForTimeout(500);
    await settleNetwork(500);
    const crops = netLog.slice(scrollFrom).filter((entry) => isCrop(entry) && fromServer(entry));
    const drain = Math.max(0, ...crops.map((entry) => entry.doneAt - stopped));
    const after = await tileAt();
    console.log(
      `[${tag}] fast scroll (${stopped - scrollStart} ms): ${crops.length} crop requests, last arrived ${drain} ms after` +
        ` the wheel stopped (${before} -> ${after}); ${crops.filter((entry) => entry.at < stopped).length} started while scrolling`,
    );
    if (!after || after === before)
      await violate("step-failed", "schnell-scrollen", "the face grid did not scroll");
    await record("scroll-crops", "schnell-scrollen", crops.length, BUDGETS.scrollCrops);
    await record("scroll-drain", "schnell-scrollen", drain, BUDGETS.scrollDrainMs, " ms");
  }
  await step("vorschlaege-pro-person", async () => {
    await selectArea(/^Vorschläge/);
    await page.getByRole("button", { name: "Sammelprüfung nach Person", exact: true }).click();
    await waitPresent(active(".person-batch-face__toggle"));
  });
  await step("vorschlaege-einzelne-gruppen", async () => {
    await page.getByRole("button", { name: "Zur Vorschlagsliste", exact: true }).click();
    await waitPresent(active(".review-queue-row__control"));
  });
  await step("personenverzeichnis", async () => {
    await selectArea(/^Alle Personen/);
    await waitPresent(active(".person-directory__tile"));
  });
  await step("person-profil", async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen/person/${profilePersonId}`);
    await waitPresent(active("button.person-directory__tile"));
  });
  await checkDialog(
    "person-profil-dialog",
    async () => {
      await active("button.person-directory__manage").click();
    },
    async () => {
      await page.keyboard.press("Escape");
      await page
        .getByRole("dialog")
        .first()
        .waitFor({ state: "detached" })
        .catch(() => {});
    },
  );
  await step("person-auffaelligste-zuerst", async () => {
    const nav = page.getByRole("navigation", { name: "Bereiche der Person" });
    await nav.getByRole("link", { name: "Zuordnungen prüfen" }).click();
    await nav.getByRole("button", { name: "Weitere Prüfungen" }).click();
    await nav.getByRole("button", { name: "Auffällige Gesichter" }).click();
    await waitPresent(active(".person-outliers__photo"));
  });
  await step("person-gesichter-korrigieren", async () => {
    await page.getByRole("link", { name: "Zuordnungen prüfen" }).click();
    await waitPresent(active(".face-grid-tile__open"));
  });
  await step("aussortiert", async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen`);
    await selectArea(/^Aussortiert/);
    await active("")
      .getByText(/Unbekannte Personen|Fehlerkennungen/)
      .first()
      .waitFor({ state: "visible" });
  });
  await checkDialog(
    "aenderungsverlauf-dialog",
    async () => {
      await page.getByRole("button", { name: "Änderungsverlauf" }).first().click();
    },
    async () => {
      await page.keyboard.press("Escape");
      await page
        .getByRole("dialog")
        .first()
        .waitFor({ state: "detached" })
        .catch(() => {});
    },
  );

  // ---- actions on "Ohne Namen" ----
  const rowByIndex = (index) => active(OPEN_ROW_CHECK).nth(index);
  // Unnamed groups of the same size share their label: follow a row by its group id.
  const rowGroupId = (index) =>
    rowByIndex(index).evaluate((input) => input.closest("[data-cluster-id]").dataset.clusterId);
  const rowOf = (groupId) =>
    page.locator(`${ACTIVE}.cluster-open-row[data-cluster-id="${groupId}"]`);
  const selectedGroups = () => active("").getByRole("region", { name: "Ausgewählte Gruppen" });
  const gotoOpen = async () => {
    await page.goto(`${webBase}/#/gesichter-pruefen/ohne-namen`);
    await page.getByRole("button", { name: "Gruppen auswählen", exact: true }).click();
    await waitPresent(active(OPEN_ROW_CHECK));
  };
  const groupDialog = page.getByRole("dialog", { name: "Person zuweisen" });
  const assignPerson = async (query, optionName) => {
    await selectedGroups().getByRole("button", { name: "Person zuweisen", exact: true }).click();
    const combo = groupDialog.getByRole("combobox", {
      name: "Person für die ausgewählten Gruppen suchen oder neuen Namen eingeben",
    });
    await combo.fill(query);
    await page.getByRole("option", { name: optionName }).first().click();
  };
  await gotoOpen();
  await settleNetwork();
  let groupLabel;
  let bytesFrom = netLog.length;
  await step("aktion-gruppe-zuordnen", async () => {
    groupLabel = await rowGroupId(3);
    await rowByIndex(3).check();
    await assignPerson("Max", /^Max, Max Muster/);
    await groupDialog.getByRole("button", { name: "Person zuweisen", exact: true }).click();
    await page
      .getByText(/zugeordnet/)
      .first()
      .waitFor({ state: "visible" });
    await rowOf(groupLabel).waitFor({ state: "detached" });
  });
  await reloadBytes("aktion-gruppe-zuordnen", bytesFrom);
  bytesFrom = netLog.length;
  await step("undo-gruppe-zuordnen", async () => {
    await undo();
    try {
      await rowOf(groupLabel).waitFor({ state: "visible", timeout: 15000 });
    } catch {
      await violate(
        "stale-after-undo",
        "undo-gruppe-zuordnen",
        `group "${groupLabel}" did not reappear in the list after undo`,
      );
    }
    await expectNoUnavailable("undo-gruppe-zuordnen", "after undo of group assignment");
  });
  await reloadBytes("undo-gruppe-zuordnen", bytesFrom);
  await step("aktion-mehrere-aussortieren", async () => {
    await rowByIndex(4).check();
    await rowByIndex(5).check();
    await rowByIndex(6).check();
    groupLabel = await rowGroupId(4);
    await selectedGroups().getByRole("button", { name: "Aussortieren…", exact: true }).click();
    await selectedGroups()
      .getByRole("button", { name: "Als unbekannte Person aussortieren", exact: true })
      .click();
    await page
      .getByRole("dialog", { name: "Gewählte Gruppen aussortieren?" })
      .getByRole("button", { name: "Als unbekannte Person aussortieren", exact: true })
      .click();
    await page
      .getByText(/aussortiert|als unbekannt|Unbekannt/i)
      .first()
      .waitFor({ state: "visible" });
    await rowOf(groupLabel).waitFor({ state: "detached" });
  });
  await step("undo-mehrere-aussortieren", async () => {
    await undo();
    try {
      await rowOf(groupLabel).waitFor({ state: "visible", timeout: 15000 });
    } catch {
      await violate(
        "stale-after-undo",
        "undo-mehrere-aussortieren",
        `group "${groupLabel}" did not reappear after undo of sort-out`,
      );
    }
    await expectNoUnavailable("undo-mehrere-aussortieren", "after undo of sort-out");
  });

  // ---- per-person batch suggestion ----
  let chipName;
  await step("batch-pro-person-bereit", async () => {
    await selectArea(/^Vorschläge/);
    await page.getByRole("button", { name: "Sammelprüfung nach Person", exact: true }).click();
    // Pro Person is recomputed in the background after every change; "wird berechnet" can last minutes.
    await page
      .locator(`${ACTIVE}.person-batch-queue button:not(.person-batch-queue__more)`)
      .first()
      .waitFor({ state: "visible", timeout: 300000 });
    await page
      .locator(`${ACTIVE}.person-batch-face__toggle`)
      .first()
      .waitFor({ state: "visible", timeout: 60000 });
  });
  await step("aktion-batch-annehmen", async () => {
    const chips = active(".person-batch-queue button:not(.person-batch-queue__more)");
    await chips.first().waitFor({ state: "visible" });
    const count = await chips.count();
    if (!count) throw new Error("no person chips in Pro Person");
    const chip = chips.nth(Math.min(count, 10) - 1);
    chipName = ((await chip.textContent()) || "").trim().replace(/\s+[\d.,]+$/, "");
    await chip.click();
    await active(".person-batch-face__toggle").first().scrollIntoViewIfNeeded();
    await active(".person-batch-card__actions")
      .getByRole("button", {
        name: /^\d[\d.]* Gesichte?r? zuordnen$/,
      })
      .click();
    // The notice of this accept, not an older „Rückgängig gemacht: … zugeordnet.“ still on screen.
    const done = active(".review-status-line")
      .filter({ hasText: /^[\d.]+ Gesichte?r? „.*“ zugeordnet\./ })
      .first();
    await done.waitFor({ state: "visible" });
  });
  await step("undo-batch-annehmen", async () => {
    await undo();
    if (!chipName) return;
    const chip = active(".person-batch-queue button").filter({ hasText: chipName });
    try {
      await chip.first().waitFor({ state: "visible", timeout: 30000 });
    } catch {
      await violate(
        "stale-after-undo",
        "undo-batch-annehmen",
        `person "${chipName}" did not reappear in Pro Person after undo`,
      );
    }
    await expectNoUnavailable("undo-batch-annehmen", "after undo of batch suggestion");
  });

  await context.close();
}

(async () => {
  const browser = await chromium.launch();
  try {
    const only = (process.env.UI_SCALE_VIEWPORTS || "").split(",").filter(Boolean).map(Number);
    for (const [width, height] of [
      [1440, 960],
      [390, 844],
    ].filter(([w]) => !only.length || only.includes(w))) {
      try {
        await runViewport(browser, width, height);
      } catch (error) {
        violations.push({
          check: "flow-crashed",
          view: `viewport ${width}`,
          detail: String(error.message).split("\n")[0],
        });
      }
    }
    if (process.env.UI_SCALE_PRODUCTION !== "0") {
      try {
        await productionReads(browser);
      } catch (error) {
        violations.push({
          check: "flow-crashed",
          view: "production",
          detail: String(error.message).split("\n")[0],
        });
      }
    }
  } finally {
    await browser.close();
  }
  for (const message of consoleErrors)
    violations.push({ check: "console", view: "all", detail: message.slice(0, 220) });
  report();
})();

/** Production build (no StrictMode double effects): each page load reads a shared resource once (#317). */
async function productionReads(browser) {
  const frontend = path.resolve(__dirname, "..");
  const vite = path.join(frontend, "node_modules", ".bin", "vite");
  const outDir = fs.mkdtempSync(path.join(os.tmpdir(), "face-manager-scale-dist-"));
  let preview;
  try {
    execFileSync(vite, ["build", "--outDir", outDir, "--emptyOutDir", "--logLevel", "error"], {
      cwd: frontend,
      stdio: "inherit",
    });
    const port = await new Promise((resolve, reject) => {
      const server = require("node:net").createServer();
      server.once("error", reject);
      server.listen(0, "127.0.0.1", () => {
        const { port: free } = server.address();
        server.close(() => resolve(free));
      });
    });
    // `vite preview` proxies /api like the dev server (preview.proxy defaults to server.proxy).
    preview = spawn(
      vite,
      [
        "preview",
        "--outDir",
        outDir,
        "--host",
        "127.0.0.1",
        "--port",
        String(port),
        "--strictPort",
      ],
      {
        cwd: frontend,
        stdio: "ignore",
        env: { ...process.env, FACE_MANAGER_VITE_API_TARGET: new URL(apiBase).origin },
      },
    );
    const base = `http://127.0.0.1:${port}`;
    for (let attempt = 0; ; attempt += 1) {
      const ready = await fetch(`${base}/`).then(
        (response) => response.ok,
        () => false,
      );
      if (ready) break;
      if (attempt > 100) throw new Error("vite preview did not start");
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
    try {
      for (const [view, hash, apiPath, ready] of [
        [
          "einstellungen",
          "einstellungen",
          "/api/maintenance/image-paths",
          (page) => page.getByRole("heading", { name: "Einstellungen", level: 1 }),
        ],
        [
          "bilder",
          "bilder",
          "/api/imports",
          (page) => page.getByRole("button", { name: /in Galerie öffnen$/ }).first(),
        ],
      ]) {
        const page = await context.newPage();
        page.setDefaultTimeout(60000);
        // Reads started before the first answer arrived are duplicates; later ones are status polling
        // (e.g. every second while a path check runs) and are only reported.
        const reads = [];
        let firstAnswer = Infinity;
        let firstStatus;
        page.on("request", (request) => {
          if (request.method() === "GET" && new URL(request.url()).pathname === apiPath)
            reads.push(Date.now());
        });
        page.on("response", (response) => {
          if (
            response.request().method() !== "GET" ||
            new URL(response.url()).pathname !== apiPath ||
            firstAnswer < Infinity
          )
            return;
          firstAnswer = Date.now();
          response.json().then(
            (body) => {
              firstStatus = body?.status;
            },
            () => {},
          );
        });
        await page.goto(`${base}/#/${hash}`);
        await ready(page).waitFor({ state: "visible" });
        await page.waitForTimeout(3000);
        const duplicates = reads.filter((at) => at <= firstAnswer).length;
        console.log(
          `[production] ${view}: ${reads.length} GET ${apiPath} in the first seconds, ${duplicates} before the first answer` +
            `${firstStatus ? ` (status ${firstStatus})` : ""}`,
        );
        metrics.push({
          name: "production-reads",
          view: `${view}@production ${apiPath}`,
          value: duplicates,
          limit: BUDGETS.productionReads,
          unit: "",
        });
        if (duplicates > BUDGETS.productionReads) {
          violations.push({
            check: "production-reads",
            view: `${view}@production`,
            detail: `${duplicates} concurrent GET ${apiPath} on one page load`,
          });
        }
        await page.close();
      }
    } finally {
      await context.close();
    }
  } finally {
    if (preview) preview.kill();
    fs.rmSync(outDir, { recursive: true, force: true });
  }
}

function report() {
  const pad = (value, width) => String(value).padEnd(width);
  console.log(`\nScale browser flow (${SIZE}) - per-view metrics`);
  console.log(
    `${pad("view", 32)}${pad("vp", 6)}${pad("ttfc ms", 9)}${pad("longtask", 10)}${pad("DOM", 9)}${pad("cards", 7)}${pad("reqs", 6)}p95 ms`,
  );
  for (const row of rows) {
    console.log(
      `${pad(row.view, 32)}${pad(row.vp, 6)}${pad(row.ttfc, 9)}${pad(row.longMax, 10)}${pad(row.dom, 9)}${pad(row.cards, 7)}${pad(row.reqs, 6)}${row.p95}`,
    );
  }
  console.log("\n#317 request budgets:");
  for (const entry of metrics) {
    console.log(
      `  ${entry.value <= entry.limit ? "ok  " : "OVER"} ${pad(entry.name, 18)}${pad(entry.view, 46)}${entry.value}${entry.unit} (limit ${entry.limit}${entry.unit})`,
    );
  }
  const known = violations.filter((entry) => entry.known);
  const fresh = violations.filter((entry) => !entry.known);
  console.log("\nKNOWN (allowlisted):");
  for (const entry of known)
    console.log(`  KNOWN #${entry.known.issue} ${entry.check} [${entry.view}] ${entry.detail}`);
  if (!known.length) console.log("  none");
  console.log("FIXED (allowlist entry no longer violated, remove it):");
  let fixed = 0;
  for (const entry of KNOWN) {
    if (!violations.some((violation) => violation.known === entry)) {
      fixed += 1;
      console.log(`  FIXED #${entry.issue} ${entry.check}${entry.view ? ` (${entry.view})` : ""}`);
    }
  }
  if (!fixed) console.log("  none");
  console.log("NEW violations:");
  for (const entry of fresh)
    console.log(
      `  NEW ${entry.check} [${entry.view}] ${entry.detail}${entry.shot ? ` -> ${entry.shot}` : ""}`,
    );
  if (!fresh.length) console.log("  none");
  console.log(
    `\nSummary: ${fresh.length} NEW, ${known.length} KNOWN, ${fixed} FIXED. Screenshots: ${shotDir}`,
  );
  process.exit(fresh.length ? 1 : 0);
}
