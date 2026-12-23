const assert = require("node:assert/strict");

const libraryId = "face-original-assignment-browser-fixture";
const clusterId = 801;
const photoId = 820;
const person = { id: 51, name: "Anna Beispiel" };
const face = (id, x) => ({
  id,
  image_id: photoId,
  cluster_id: clusterId,
  review_status: "active",
  person_name: null,
  bbox_x: x,
  bbox_y: 35,
  bbox_w: 80,
  bbox_h: 105,
});
const first = face(831, 30);
const next = face(832, 230);
const photo = `<svg xmlns="http://www.w3.org/2000/svg" width="360" height="270">
  <rect width="360" height="270" fill="#789"/>
  <rect x="30" y="35" width="80" height="105" fill="#324"/>
  <rect x="230" y="35" width="80" height="105" fill="#543"/>
</svg>`;
const crop =
  '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120"><rect width="120" height="120" fill="#789"/></svg>';

module.exports = async function faceOriginalAssignmentFlow(
  browser,
  errors,
  newPage,
  webBase,
  screenshot,
) {
  for (const [width, height] of [
    [1280, 800],
    [320, 568],
  ]) {
    const page = await newPage(browser, width, height, errors);
    const writes = [];
    const assigned = new Set();
    let releaseOriginal = () => {};
    const originalReady = new Promise((resolve) => {
      releaseOriginal = resolve;
    });
    let fail = true;
    const group = () => ({
      cluster_id: clusterId,
      cluster_label: "Testgruppe",
      person_name: null,
      face_count: 2 - assigned.size,
      representative_face_id: assigned.has(first.id) ? next.id : first.id,
    });
    try {
      await page.route("**/api/persons", (route) => route.fulfill({ json: [person] }));
      await page.route("**/api/clusters-overview", (route) =>
        route.fulfill({ json: { clusters: [group()], review_groups: [], first_cluster: null } }),
      );
      await page.route("**/api/clusters", (route) => route.fulfill({ json: [group()] }));
      await page.route(`**/api/clusters/${clusterId}/faces`, (route) =>
        route.fulfill({
          json: {
            ...group(),
            assignment_library_id: libraryId,
            faces: [first, next].filter(({ id }) => !assigned.has(id)),
          },
        }),
      );
      await page.route(/\/api\/face-review-groups(\?.*)?$/, (route) => route.fulfill({ json: [] }));
      await page.route(/\/api\/faces\/83[12]\/crop\?/, (route) =>
        route.fulfill({ contentType: "image/svg+xml", body: crop }),
      );
      await page.route(/\/api\/images\/820\/(file|thumbnail)(\?.*)?$/, async (route) => {
        await originalReady;
        await route.fulfill({ contentType: "image/svg+xml", body: photo });
      });
      await page.route("**/api/images/820/detail?resolve_geometry=true", (route) =>
        route.fulfill({
          json: {
            id: photoId,
            image_path: "/Beispiele/Zwei-Gesichter.svg",
            filename: "Zwei-Gesichter.svg",
            created_at: null,
            content_hash: "two-faces-example",
            image_width: 360,
            image_height: 270,
            location_count: 0,
            locations: [],
            faces: [first, next],
          },
        }),
      );
      await page.route("**/api/faces/batch", (route) => {
        const payload = route.request().postDataJSON();
        writes.push(payload);
        if (fail) {
          fail = false;
          return route.fulfill({ status: 409, json: { detail: "Gesicht hat sich geändert." } });
        }
        for (const id of payload.face_ids) assigned.add(id);
        return route.fulfill({ json: { status: "ok", updated_count: payload.face_ids.length } });
      });

      await page.goto(`${webBase}/#/gesichter-pruefen/gruppe/${clusterId}`);
      await page.getByRole("button", { name: "Originalfoto zu Gesicht 831 öffnen" }).click();
      const viewer = page.getByRole("dialog", { name: "Bildansicht", exact: true });
      const assign = viewer.getByRole("button", { name: "Person zuweisen", exact: true });
      const archive = viewer.locator('summary[aria-label="Dieses Gesicht aussortieren"]');
      const highlight = viewer.locator(".hologram-overlay--highlighted");
      await assign.waitFor();
      assert.equal(await assign.isEnabled(), false);
      assert.equal(await archive.getAttribute("aria-disabled"), "true");
      await archive.press("Enter");
      assert.equal(
        await viewer.getByRole("group", { name: "Dieses Gesicht aussortieren" }).count(),
        0,
      );
      assert.equal(writes.length, 0);
      releaseOriginal();
      await highlight.locator(".hologram-box").waitFor();
      assert.equal(await highlight.count(), 1);
      assert.equal(await highlight.getAttribute("data-face-id"), "831");
      const startingBox = await highlight.boundingBox();
      const assignBox = await assign.boundingBox();
      assert.ok(assignBox && assignBox.x >= 0 && assignBox.x + assignBox.width <= width + 1);
      const archiveMenu = viewer.getByRole("group", { name: "Dieses Gesicht aussortieren" });
      await archive.press("Enter");
      const menuBox = await archiveMenu.boundingBox();
      assert.ok(menuBox && menuBox.x >= 0 && menuBox.x + menuBox.width <= width + 1);
      assert.ok(menuBox.y >= 0 && menuBox.y + menuBox.height <= height + 1);
      await archiveMenu
        .getByRole("button", { name: "Als unbekannte Person aussortieren" })
        .and(page.locator(":focus"))
        .waitFor();
      assert.deepEqual(await highlight.boundingBox(), startingBox);
      await page.keyboard.press("Escape");
      await archiveMenu.waitFor({ state: "hidden" });
      await archive.and(page.locator(":focus")).waitFor();
      assert.equal(writes.length, 0, "Opening or closing the archive menu wrote changes");

      await assign.press("Enter");
      const picker = page.getByRole("dialog", { name: /zuweisen/i }).filter({
        has: page.getByRole("combobox"),
      });
      await picker.waitFor();
      await screenshot(page, `face-original-person-picker-${width}`);
      assert.ok(await page.locator(".fullscreen-gallery[inert]").count());
      const assignedFocus = await picker.evaluate((element) =>
        element.contains(document.activeElement),
      );
      assert.ok(assignedFocus, "The picker did not get focus over the original");
      await page.keyboard.press("Escape");
      await assign.and(page.locator(":focus")).waitFor();
      assert.deepEqual(await highlight.boundingBox(), startingBox);

      const assignToAnna = async () => {
        await picker.getByRole("combobox").fill(person.name);
        await picker.getByRole("button", { name: "Person zuweisen", exact: true }).click();
      };
      await assign.click();
      await assignToAnna();
      await picker.getByRole("alert").waitFor();
      assert.ok(
        await page.locator(".fullscreen-gallery").isVisible(),
        "A failed write closed the photo",
      );
      assert.deepEqual(writes.at(-1).face_ids, [first.id]);
      assert.deepEqual(
        writes.at(-1).expected_faces.map(({ id }) => id),
        [first.id],
      );
      assert.equal(writes.at(-1).expected_library_id, libraryId);
      assert.equal(writes.at(-1).expected_target_person_id, person.id);

      await picker.getByRole("button", { name: "Abbrechen", exact: true }).click();
      await assign.and(page.locator(":focus")).waitFor();
      await assign.click();
      await assignToAnna();
      await viewer
        .getByRole("status")
        .filter({ hasText: /zugeordnet|zugewiesen/i })
        .waitFor();
      assert.equal(await highlight.getAttribute("data-face-id"), "831");
      assert.equal(await assign.count(), 0, "The assigned face can be submitted again");
      assert.equal(await archive.count(), 0, "The stale archive action stayed available");
      assert.deepEqual([...assigned], [first.id]);

      await viewer.press("ArrowRight");
      await highlight
        .and(viewer.locator('[data-face-id="832"]'))
        .locator(".hologram-box")
        .waitFor();
      assert.equal(await highlight.getAttribute("data-face-id"), "832");
      await assign.click();
      await assignToAnna();
      await picker.waitFor({ state: "hidden" });
      assert.deepEqual([...assigned], [first.id, next.id]);
      assert.deepEqual(writes.at(-1).face_ids, [next.id]);
      await viewer.waitFor();
      // Reopen the example with both faces still available; verify the alternative
      // reasons are sent only for the current face, even through a shared original.
      assigned.clear();
      await page.reload();
      const openSecond = page.getByRole("button", { name: "Originalfoto zu Gesicht 832 öffnen" });
      await openSecond.click();
      await highlight
        .and(viewer.locator('[data-face-id="832"]'))
        .locator(".hologram-box")
        .waitFor();
      await archive.click();
      const reason = width === 320 ? "mark_not_face" : "mark_unknown_person";
      const mutation = page.waitForResponse("**/api/faces/batch");
      await archiveMenu
        .getByRole("button", {
          name:
            width === 320 ? "Als Fehlerkennung aussortieren" : "Als unbekannte Person aussortieren",
        })
        .click();
      await mutation;
      assert.equal(writes.at(-1).action, reason);
      assert.deepEqual(writes.at(-1).face_ids, [next.id]);
      assert.deepEqual(
        writes.at(-1).expected_faces.map(({ id }) => id),
        [next.id],
      );
      assert.equal(writes.at(-1).expected_library_id, libraryId);
      assert.deepEqual([...assigned], [next.id]);
      await viewer.waitFor({ state: "hidden" });
      console.log(
        `PASS original face review at ${width}px: exact face, conflict, archive rationale, focus and next face`,
      );
    } finally {
      releaseOriginal();
      await page.close();
    }
  }
};
