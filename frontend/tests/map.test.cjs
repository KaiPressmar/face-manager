const test = require("node:test");
const assert = require("node:assert/strict");
const {
  boundsForDrag,
  boundsForView,
  countryLabels,
  gridForSize,
  groupJourneyStops,
  journeyConnectionSegments,
  layoutMapLabels,
  mapScale,
  markerPixelPosition,
  normalizedView,
  streetDetailLevel,
} = require("./load-typescript.cjs")("src/components/map/WorldMap.tsx");

test("street detail switches by meters per visible pixel", () => {
  assert.deepEqual([70, 32, 12, 8, 2].map(streetDetailLevel), [
    "city",
    "district",
    "district",
    "street",
    "street",
  ]);
});

function assertValidBounds(bounds) {
  assert.ok(Number.isFinite(bounds.west) && Number.isFinite(bounds.east));
  assert.ok(Number.isFinite(bounds.south) && Number.isFinite(bounds.north));
  assert.ok(bounds.west >= -180 && bounds.east <= 180 && bounds.west < bounds.east);
  assert.ok(bounds.south >= -90 && bounds.north <= 90 && bounds.south < bounds.north);
}

test("world view covers the exact geographic extent", () => {
  assert.deepEqual(boundsForView({ longitude: 0, latitude: 0, zoom: 1 }), {
    west: -180,
    east: 180,
    south: -90,
    north: 90,
  });
});

test("views clamp at poles and the date line without wrapping", () => {
  for (const view of [
    { longitude: 179, latitude: 89, zoom: 8 },
    { longitude: -179, latitude: -89, zoom: 8 },
    { longitude: 500, latitude: 200, zoom: 64 },
    { longitude: -500, latitude: -200, zoom: 64 },
  ]) {
    const normalized = normalizedView(view);
    const bounds = boundsForView(normalized);
    assertValidBounds(bounds);
    assert.ok(bounds.east - bounds.west <= 360 / normalized.zoom + 1e-8);
    assert.ok(bounds.north - bounds.south <= 180 / normalized.zoom + 1e-8);
  }
});

test("zoom transitions preserve a valid, shrinking viewport", () => {
  const center = { longitude: 13.4, latitude: 52.5 };
  let previousWidth = Infinity;
  for (const zoom of [0.1, 1, 2, 4, 8, 16, 32, 64, 128, 200]) {
    const normalized = normalizedView({ ...center, zoom });
    const bounds = boundsForView(normalized);
    assertValidBounds(bounds);
    assert.ok(bounds.west <= normalized.longitude && normalized.longitude <= bounds.east);
    assert.ok(bounds.south <= normalized.latitude && normalized.latitude <= bounds.north);
    assert.ok(bounds.east - bounds.west <= previousWidth + 1e-8);
    previousWidth = bounds.east - bounds.west;
  }
});

test("street zoom has a sub-kilometer viewport and a meaningful scale bar", () => {
  const berlin = normalizedView({ longitude: 13.4, latitude: 52.5, zoom: 131072 });
  const bounds = boundsForView(berlin);
  assertValidBounds(bounds);
  const scale = mapScale(bounds, 800);
  assert.equal(scale.meters, 10);
  assert.ok(scale.pixels > 40 && scale.pixels < 82);
  assert.ok(mapScale(boundsForView({ ...berlin, latitude: 0 }), 800).meters > scale.meters);
});

test("drag bounds use the map viewport and work in either direction", () => {
  const viewport = { west: 10, east: 30, south: 40, north: 60 };
  const start = { x: 0.75, y: 0.25 };
  const end = { x: 0.25, y: 0.75 };
  const expected = { west: 15, east: 25, south: 45, north: 55 };
  assert.deepEqual(boundsForDrag(viewport, start, end), expected);
  assert.deepEqual(boundsForDrag(viewport, end, start), expected);
});

test("dragging past the map clips selection to the visible area", () => {
  const viewport = { west: 10, east: 30, south: 40, north: 60 };
  assert.deepEqual(boundsForDrag(viewport, { x: 0.5, y: 0.5 }, { x: 1.25, y: -0.5 }), {
    west: 20,
    east: 30,
    south: 50,
    north: 60,
  });
});

test("marker grids fit touch targets and stay within the backend limit", () => {
  assert.deepEqual(gridForSize({ width: 320, height: 160 }), { columns: 6, rows: 3 });
  assert.deepEqual(gridForSize({ width: 40, height: 30 }), { columns: 1, rows: 1 });
  assert.deepEqual(gridForSize({ width: 2000, height: 1800 }), { columns: 32, rows: 32 });
});

test("adjacent cells keep hit targets apart when both markers are near the boundary", () => {
  const bounds = boundsForView({ longitude: 0, latitude: 0, zoom: 1 });
  const size = { width: 184, height: 92 };
  const grid = gridForSize(size);
  const west = markerPixelPosition(
    { x: 0, y: 1, longitude: -90.001, latitude: 45 },
    bounds,
    size,
    grid,
  );
  const east = markerPixelPosition(
    { x: 1, y: 1, longitude: -90, latitude: 45 },
    bounds,
    size,
    grid,
  );
  assert.equal(east.x - west.x, 46);
  assert.equal(west.y, 23);
  assert.equal(east.y, 23);
});

test("marker positions use north at the top and stay inside the canvas at world edges", () => {
  const bounds = boundsForView({ longitude: 0, latitude: 0, zoom: 1 });
  const size = { width: 200, height: 100 };
  const grid = gridForSize(size);
  assert.deepEqual(
    markerPixelPosition({ x: 0, y: 1, longitude: -180, latitude: 90 }, bounds, size, grid),
    { x: 23, y: 23 },
  );
  assert.deepEqual(
    markerPixelPosition({ x: 3, y: 0, longitude: 180, latitude: -90 }, bounds, size, grid),
    { x: 177, y: 77 },
  );
});

test("German place labels defer to zoom, higher-priority labels, and photo markers", () => {
  const bounds = { west: 0, east: 20, south: 40, north: 50 };
  const size = { width: 400, height: 200 };
  const labels = [
    {
      id: "de",
      name: "Deutschland",
      longitude: 10,
      latitude: 45,
      kind: "country",
      minZoom: 3,
      priority: 10,
    },
    {
      id: "c1",
      name: "Köln",
      longitude: 11,
      latitude: 45,
      kind: "city",
      minZoom: 3,
      priority: 100,
    },
    { id: "c2", name: "Bonn", longitude: 15, latitude: 42, kind: "city", minZoom: 3, priority: 25 },
    { id: "c3", name: "Ulm", longitude: 5, latitude: 42, kind: "city", minZoom: 8, priority: 25 },
  ];
  assert.deepEqual(layoutMapLabels(labels, 2, bounds, size, []), []);
  assert.deepEqual(
    layoutMapLabels(labels, 4, bounds, size, [{ x: 300, y: 160 }]).map(({ id }) => id),
    ["de"],
  );
  assert.deepEqual(
    layoutMapLabels(labels, 4, bounds, size, []).map(({ id }) => id),
    ["de", "c2"],
  );
});

test("country lookup keeps German names, aliases, and a valid offline focus", () => {
  const germany = countryLabels.find(({ code }) => code === "DEU");
  assert.equal(germany.name, "Deutschland");
  assert.ok(germany.aliases.includes("Germany"));
  assert.ok(germany.minZoom <= 5);
  const bounds = boundsForView(normalizedView(germany.focus));
  assert.ok(germany.longitude > bounds.west && germany.longitude < bounds.east);
  assert.ok(germany.latitude > bounds.south && germany.latitude < bounds.north);
  assert.equal(new Set(countryLabels.map(({ code }) => code)).size, countryLabels.length);
});

test("journey segments maintain travel direction across the date line", () => {
  const east = { longitude: 170, latitude: 4 };
  const west = { longitude: -170, latitude: 8 };
  assert.deepEqual(journeyConnectionSegments({ from: east, to: west }), [
    { from: east, to: { longitude: 180, latitude: 6 } },
    { from: { longitude: -180, latitude: 6 }, to: west },
  ]);
  assert.deepEqual(journeyConnectionSegments({ from: west, to: east }), [
    { from: west, to: { longitude: -180, latitude: 6 } },
    { from: { longitude: 180, latitude: 6 }, to: east },
  ]);
  const from = { longitude: 17, latitude: 2 };
  const to = { longitude: -5, latitude: 10 };
  assert.deepEqual(journeyConnectionSegments({ from, to }), [{ from, to }]);
});

test("journey markers group return visits without losing their stop IDs", () => {
  const stops = [
    { id: "1", number: 1, longitude: 7.35, latitude: 45 },
    { id: "2", number: 2, longitude: 16, latitude: 43 },
    { id: "3", number: 3, longitude: 7.45, latitude: 45 },
    { id: "4", number: 4, longitude: 7.35, latitude: 45 },
    { id: "5", number: 5, longitude: 25, latitude: 45 },
  ];
  const wide = { west: 0, east: 20, south: 40, north: 50 };
  const close = { west: 7.3, east: 7.6, south: 44.9, north: 45.1 };
  const size = { width: 400, height: 200 };
  const ids = ({ stops }) => stops.map(({ id }) => id);
  assert.deepEqual(groupJourneyStops(stops, wide, size).map(ids), [["1", "3", "4"], ["2"]]);
  assert.deepEqual(groupJourneyStops(stops, close, size).map(ids), [["1", "4"], ["3"]]);
});

test("print streets align across the date line and preserve stroke proportions at different densities", async () => {
  const { buildMapAlbumArtwork } = require("./load-typescript.cjs")(
    "src/components/map/MapAlbumArtwork.ts",
  );
  const bounds = { west: 179.8, east: 180.2, north: 52.65, south: 52.35 };
  const tiles = [
    {
      key: "west",
      rectangle: { x: 999.5, y: 103.5, width: 0.5, height: 1 },
      paths: { mainRoad: "M999.5 104 1000 104" },
      labels: [],
    },
    {
      key: "east",
      rectangle: { x: 0, y: 103.5, width: 0.5, height: 1 },
      paths: { mainRoad: "M0 104 .5 104" },
      labels: [],
    },
  ];
  const render = async (dpi) =>
    (
      await buildMapAlbumArtwork({
        format: "book-landscape",
        title: "Datumsgrenze",
        style: "satellite",
        bounds,
        dpi,
        loadDetails: async () => ({ tiles, partial: false }),
      })
    )[0];
  const [low, high] = await Promise.all([render(150), render(400)]);
  assert.equal(low.onlineDetail, "ready");
  assert.ok(high.width > low.width * 2);
  assert.match(high.svg, /openstreetmap.org\/copyright · OpenFreeMap · OpenMapTiles/);
  const road = /data-album-street-kind="mainRoad"[^>]+stroke-width="([0-9.]+)"[^>]*>/g;
  const strokes = (page) => [...page.svg.matchAll(road)].map(([, width]) => Number(width));
  assert.equal(strokes(low).length, 2);
  assert.equal(strokes(high).length, 2);
  assert.ok(
    strokes(high).every(
      (width, index) => width > 0 && width < 1 && Math.abs(width - strokes(low)[index]) < 1e-10,
    ),
  );
  assert.doesNotMatch(high.svg.match(road)[0], /non-scaling-stroke/);
  const transforms = [
    ...high.svg.matchAll(
      /translate\(([-0-9.]+) [-0-9.]+\) scale\(([-0-9.]+) [-0-9.]+\)">\s*<defs><clipPath id="album-street-/g,
    ),
  ];
  assert.equal(transforms.length, 2);
  const [[, westOrigin, westScale], [, eastOrigin, eastScale]] = transforms;
  assert.ok(Math.abs(Number(westOrigin) + 1000 * Number(westScale) - Number(eastOrigin)) < 0.001);
  assert.equal(westScale, eastScale);
});

test("inferred photo matches cannot move a hidden stop override", () => {
  const { albumStopAnchors, resolveAlbumAnnotations } = require("./load-typescript.cjs")(
    "src/components/map/MapAlbumArtwork.ts",
  );
  const stops = [
    { id: "17", image_ids: [17, 25], inferred_image_ids: [25] },
    { id: "42", image_ids: [42, 17], inferred_image_ids: [17, 42] },
  ];
  assert.deepEqual(albumStopAnchors(stops[1]), []);
  const resolved = resolveAlbumAnnotations(
    stops,
    new Set(),
    {},
    {},
    { 7: ["17"], 25: ["25"] },
    { 7: { hidden: true }, 25: { hidden: true } },
  );
  assert.deepEqual(resolved.overrides, { keys: { 17: "7" }, unresolved: ["25"] });
});

test("nearby names avoid photo groups, map edges and duplicate city labels", () => {
  const label = {
    id: "photo",
    kind: "nearby",
    name: "Moab",
    longitude: 0,
    latitude: 0,
    minZoom: 5,
    priority: 1,
  };
  const bounds = { west: -5, east: 5, north: 5, south: -5 };
  const size = { width: 400, height: 200 };
  const labels = layoutMapLabels(
    [label, { ...label, id: "city", kind: "city", longitude: 3 }],
    6,
    bounds,
    size,
    [
      { x: 200, y: 100 },
      { x: 200, y: 138 },
    ],
  );
  assert.deepEqual(
    labels.map(({ id, x, y }) => [id, x, y]),
    [["photo", 200, 66]],
  );
  assert.deepEqual(
    layoutMapLabels([label], 6, bounds, { width: 45, height: 45 }, [{ x: 22, y: 22 }]),
    [],
  );
});

test("Grand Canyon Village moves above the stop when the route runs southwest", () => {
  const label = {
    id: "canyon",
    kind: "nearby",
    name: "Grand Canyon Village",
    longitude: -112.1,
    latitude: 36.06,
    minZoom: 5,
    priority: 1,
  };
  const bounds = { west: -117.1, east: -107.1, south: 33.06, north: 39.06 };
  const size = { width: 600, height: 360 };
  const layout = (other) =>
    layoutMapLabels([label], 6, bounds, size, [{ x: 300, y: 180 }], [{ from: label, to: other }]);
  assert.equal(Math.round(layout({ longitude: -115.1, latitude: 34.06 })[0].y), 146);
  // A shallow leg passes above the text, despite intersecting bounding boxes.
  assert.equal(Math.round(layout({ longitude: -117.1, latitude: 35.36 })[0].y), 214);
  assert.equal(Math.round(layout({ longitude: -112.1, latitude: 34.06 })[0].y), 146);
});
