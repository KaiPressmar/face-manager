const test = require("node:test");
const assert = require("node:assert/strict");
const loadTypescript = require("./load-typescript.cjs");
const { planPrintRasterTiles, planPrintReliefTiles, rasterSources } = loadTypescript(
  "src/components/map/rasterTiles.ts",
);
const { loadPrintRaster } = loadTypescript("src/components/map/MapPrintRaster.ts");

const city = { west: 13.023, east: 13.064, south: 47.78, north: 47.81 };
const multiTileCity = { ...city, east: 13.364 };
const dateline = { west: 179.85, east: 180.45, south: 47.78, north: 48.21 };
const highDensity = { width: 3600, height: 2400 };

test("print tile detail follows output pixels and geographic extent within provider and request limits", () => {
  const overview = { west: -180, east: 180, north: 90, south: -90 };
  const zoomedOut = planPrintRasterTiles("satellite", overview, highDensity);
  const cityRect = { west: 12.5, east: 15.5, south: 46.5, north: 48.5 };
  const citySmall = planPrintRasterTiles("satellite", cityRect, { width: 300, height: 200 });
  const cityLarge = planPrintRasterTiles("satellite", cityRect, highDensity);
  assert.ok(cityLarge.level > citySmall.level);
  assert.ok(cityLarge.level > zoomedOut.level);
  assert.equal(
    cityLarge.desiredLevel,
    cityLarge.level,
    "large print blocks provide full book-page density",
  );
  for (const plan of [zoomedOut, citySmall, cityLarge])
    assert.ok(plan.tiles.length > 0 && plan.tiles.length <= 24);
  const zoomedIn = planPrintRasterTiles("satellite", city, highDensity);
  assert.equal(zoomedIn.level, rasterSources.satellite.maxLevel);
  assert.ok(zoomedIn.desiredLevel > zoomedIn.level, "native imagery limits extreme print zoom");
});

test("date-line print tiles share one level with a continuous atlas and wrapped provider columns", () => {
  const plan = planPrintRasterTiles("satellite", dateline, highDensity);
  const gridLevel = plan.level - 2;
  const lastColumn = 2 ** (gridLevel + 1) - 1;
  assert.ok(plan.tiles.length > 0 && plan.tiles.length <= 24);
  const west = plan.tiles.find((tile) => tile.url.includes(`/${gridLevel}/${lastColumn}/`));
  const east = plan.tiles.find((tile) => tile.url.includes(`/${gridLevel}/0/`));
  assert.equal(west.x + west.side, 1000);
  assert.equal(east.x, 1000);
  assert.equal(west.y, east.y);
  assert.equal(west.side, east.side);
  assert.ok(
    plan.tiles.every(
      ({ url }) => url.split("/").at(-3) === String(gridLevel) && url.endsWith("?pixels=1024"),
    ),
  );
});

test("print embeds successful JPEG tiles locally and reports incomplete coverage", async (t) => {
  const original = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = original;
  });
  let active = 0;
  let peak = 0;
  let calls = 0;
  const jpeg = Uint8Array.of(255, 216, 255, 217);
  globalThis.fetch = async (url, options) => {
    assert.match(url, /^\/local\/map\/detail-tiles\/satellite\/\d+\/\d+\/\d+\?pixels=1024$/);
    assert.deepEqual(
      [options.credentials, options.referrerPolicy, options.redirect],
      ["same-origin", "no-referrer", "error"],
    );
    const first = calls++ === 0;
    peak = Math.max(peak, ++active);
    await new Promise((resolve) => setImmediate(resolve));
    active--;
    return first
      ? new Response(null, { status: 503 })
      : new Response(jpeg, { headers: { "Content-Type": "image/jpeg" } });
  };
  const result = await loadPrintRaster(
    "satellite",
    multiTileCity,
    highDensity,
    new AbortController().signal,
    "/local",
  );
  assert.equal(peak, 4);
  assert.equal(result.status, "partial");
  assert.equal(result.tiles.length, calls - 1);
  assert.ok(result.limited);
  assert.equal(result.tiles[0].dataUrl, "data:image/jpeg;base64,/9j/2Q==");
  assert.deepEqual(Object.keys(result.tiles[0]).sort(), ["dataUrl", "side", "x", "y"]);

  assert.equal(
    (await loadPrintRaster("landscape", city, highDensity, new AbortController().signal, "/local"))
      .status,
    "unavailable",
  );
  assert.equal(calls, result.tiles.length + 1, "terrain never contacts the shared relay for print");
});

test("aborting print generation stops active tile requests without admitting queued requests", async (t) => {
  const original = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = original;
  });
  let calls = 0;
  globalThis.fetch = (_, { signal }) => {
    calls++;
    return new Promise((_, reject) =>
      signal.addEventListener("abort", () => reject(signal.reason), { once: true }),
    );
  };
  const controller = new AbortController();
  const result = loadPrintRaster("satellite", multiTileCity, highDensity, controller.signal);
  controller.abort();
  assert.equal((await result).status, "unavailable");
  assert.equal(calls, 4);
});

test("print skips a decodable tile when the provider returns a smaller image", async (t) => {
  const { fetch, createImageBitmap } = globalThis;
  t.after(() => {
    Object.assign(globalThis, { fetch, createImageBitmap });
  });
  let closed = 0;
  globalThis.fetch = async () =>
    new Response(Uint8Array.of(255, 216, 255, 217), { headers: { "Content-Type": "image/jpeg" } });
  globalThis.createImageBitmap = async () => ({
    width: 256,
    height: 256,
    close() {
      closed++;
    },
  });
  const result = await loadPrintRaster(
    "satellite",
    city,
    highDensity,
    new AbortController().signal,
  );
  assert.equal(closed, 1);
  assert.equal(result.status, "unavailable");
  assert.deepEqual(result.tiles, []);
});

test("local relief tile planning caps detail at the actual provisioned pyramid level", () => {
  const plan = planPrintReliefTiles(dateline, highDensity, "/map/print-relief/", 3);
  assert.equal(plan.level, 5);
  assert.ok(plan.desiredLevel > plan.level);
  assert.ok(plan.tiles.length > 0 && plan.tiles.length <= 24);
  assert.ok(plan.tiles.some(({ x }) => x >= 1000));
  assert.ok(plan.tiles.some(({ x }) => x < 1000));
  assert.ok(plan.tiles.every(({ url }) => url.startsWith("/map/print-relief/3/")));
});

test("the shipped Natural Earth catalog reads only local required packs and embeds genuine WebP", async (t) => {
  const { readFile } = require("node:fs/promises");
  const { resolve } = require("node:path");
  const { loadPrintRelief } = loadTypescript("src/components/map/MapPrintRaster.ts");
  const base = resolve(__dirname, "../public/map/print-relief");
  const originalFetch = globalThis.fetch;
  globalThis.document = { baseURI: "https://face-manager.test/" };
  const requests = [];
  t.after(() => {
    globalThis.fetch = originalFetch;
    delete globalThis.document;
  });
  globalThis.fetch = async (url) => {
    assert.match(
      url,
      /^https:\/\/face-manager\.test\/map\/print-relief\/(?:manifest\.json|[0-3]-[0-3]-[0-1]\.bin)$/,
    );
    const file = url.split("/").at(-1);
    requests.push(file);
    return new Response(await readFile(resolve(base, file)), {
      headers: {
        "content-type": file === "manifest.json" ? "application/json" : "application/octet-stream",
      },
    });
  };
  const alps = { west: 1, east: 20, south: 39, north: 49 };
  const result = await loadPrintRelief(alps, highDensity, new AbortController().signal);
  assert.equal(result.status, "ready");
  assert.equal(result.level, 5);
  assert.ok(result.limited);
  assert.ok(result.tiles.length > 1);
  assert.ok(
    requests.length < result.tiles.length + 1,
    "pack reads must be shared between neighboring tiles",
  );
  assert.equal(new Set(requests).size, requests.length);
  for (const { dataUrl } of result.tiles) {
    assert.match(dataUrl, /^data:image\/webp;base64,/);
    const data = Buffer.from(dataUrl.split(",")[1], "base64");
    assert.equal(data.toString("ascii", 0, 4), "RIFF");
    assert.equal(data.toString("ascii", 8, 12), "WEBP");
    assert.equal(data.readUInt32LE(4) + 8, data.length);
  }
});
