const assert = require("node:assert/strict");
const os = require("node:os");
const { execFileSync } = require("node:child_process");
const { performance } = require("node:perf_hooks");
const { chromium } = require("playwright");

const viewport = { width: 1280, height: 800 };
const samples = Number(process.env.DESKTOP_BENCHMARK_SAMPLES ?? 20);
const paneSelector = '[data-workspace-page="people"] > .page-content';
const photoSelector = "[data-image-id]";
const baselinePhoto = /Berlin-000\.jpg in Galerie öffnen/;

function summarize(values) {
  const ordered = [...values].sort((a, b) => a - b);
  const percentile = (fraction) =>
    Math.round(ordered[Math.ceil(ordered.length * fraction) - 1] * 10) / 10;
  return { samples: values.length, p50_ms: percentile(0.5), p95_ms: percentile(0.95) };
}

async function timed(action) {
  const start = performance.now();
  await action();
  return performance.now() - start;
}

async function painted(page) {
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  );
}

async function runWorkflow(page) {
  const results = {};
  const photos = page.locator(photoSelector);
  const pane = page.locator(paneSelector);
  await pane.scrollIntoViewIfNeeded();
  await pane.evaluate((element) => {
    element.scrollTop = 0;
  });
  await painted(page);
  const bounds = await pane.boundingBox();
  assert.ok(bounds);
  await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
  results.wheelToScrollPaint = await timed(async () => {
    await page.mouse.wheel(0, 575);
    await page.waitForFunction(
      (selector) => document.querySelector(selector)?.scrollTop > 300,
      paneSelector,
    );
    await painted(page);
  });
  await pane.evaluate((element) => {
    element.scrollTop = 0;
  });
  assert.ok((await photos.count()) > 1, "Search needs an unfiltered photo list");

  const search = page.getByRole("searchbox", { name: "Fotos suchen" });
  await search.fill("Berlin-000");
  results.submitToSearchResultPaint = await timed(async () => {
    await search.press("Enter");
    await page.waitForFunction((selector) => {
      const tiles = document.querySelectorAll(selector);
      return (
        tiles.length === 1 &&
        tiles[0].querySelector('button[aria-label*="Berlin-000.jpg in Galerie öffnen"]')
      );
    }, photoSelector);
    await painted(page);
  });

  const open = page.getByRole("button", { name: baselinePhoto });
  const image = page.getByRole("dialog", { name: "Bildansicht" }).locator("img.gallery-image");
  results.enterToDecodedOriginalPaint = await timed(async () => {
    await open.press("Enter");
    await image.evaluate((element) => element.decode());
    await painted(page);
  });
  await page.keyboard.press("Escape");
  await open.and(page.locator(":focus")).waitFor();
  await page.getByRole("button", { name: "Suche leeren" }).click();
  await page.waitForFunction(
    (selector) => document.querySelectorAll(selector).length > 1,
    photoSelector,
  );
  await painted(page);
  return results;
}

async function main() {
  const url = new URL(process.argv[2]);
  assert.ok(
    ["127.0.0.1", "localhost"].includes(url.hostname),
    "Use a local instance seeded by ui-fixture.py",
  );
  assert.ok(
    Number.isInteger(samples) && samples > 0,
    "DESKTOP_BENCHMARK_SAMPLES must be a positive integer",
  );
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport, reducedMotion: "reduce" });
    page.setDefaultTimeout(10_000);
    const firstPreview = await timed(async () => {
      await page.goto(new URL("/#/bilder", url).href);
      await page.waitForFunction(
        (selector) =>
          Array.from(document.querySelectorAll(selector)).some((image) => image.naturalWidth > 0),
        `${photoSelector} img[src*="/thumbnail"]`,
      );
      await painted(page);
    });
    const library = await page.request.get(
      new URL("/api/images?all_photos=true&limit=1", url).href,
    );
    assert.ok(library.ok(), "Could not read the benchmark library size");
    const { total: photoCount } = await library.json();
    await runWorkflow(page);
    const timings = {};
    for (let iteration = 0; iteration < samples; iteration++) {
      for (const [phase, elapsed] of Object.entries(await runWorkflow(page))) {
        (timings[phase] ??= []).push(elapsed);
      }
    }
    const report = {
      revision:
        process.env.DESKTOP_BENCHMARK_REVISION ??
        execFileSync("git", ["describe", "--always", "--dirty"], { encoding: "utf8" }).trim(),
      platform: os.platform(),
      architecture: os.arch(),
      cpu: os.cpus()[0]?.model,
      logicalCpus: os.availableParallelism(),
      chromium: browser.version(),
      viewport,
      fixture: "scripts/ui-fixture.py",
      photo_count: photoCount,
      first_preview_ms: Math.round(firstPreview * 10) / 10,
      warm: Object.fromEntries(
        Object.entries(timings).map(([phase, values]) => [phase, summarize(values)]),
      ),
    };
    console.log(JSON.stringify(report, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
