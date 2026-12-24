const assert = require("node:assert/strict");

module.exports = async function faceCorrection(browser, errors, newPage, webBase, apiBase) {
  const page = await newPage(browser, 1160, 880, errors);
  try {
    // Use real geometry, image validation and persistence on the isolated fixture.
    const read = async () => {
      const result = await page.request.get(`${apiBase}/images/12/detail?resolve_geometry=true`);
      assert.ok(result.ok());
      return (await result.json()).faces;
    };
    const [before] = await read();
    const search = page.getByRole("searchbox", { name: "Fotos suchen" });
    const open = async () => {
      await search.fill("Sydney-011");
      await search.press("Enter");
      await page
        .locator('[data-image-id="12"] .image-gallery-card__open')
        .click({ position: { x: 8, y: 8 } });
    };
    await page.goto(`${webBase}/#/bilder`);
    await open();
    const gallery = page.getByRole("dialog", { name: "Bildansicht" });
    const marker = gallery.locator(`[data-face-id="${before.id}"]`);
    const edit = page.getByRole("dialog", { name: "Dieses Gesicht bearbeiten" });
    const frame = page.getByRole("dialog", { name: "Gesichtsrahmen bearbeiten" });
    const start = async () => {
      await marker.locator(".hologram-label").click();
      await edit.getByRole("button", { name: "Rahmen bearbeiten" }).click();
      await frame.locator(".manual-face-rectangle").waitFor();
      await frame.locator(".manual-face-rectangle").hover();
    };
    const scope = gallery.getByRole("button", { name: "Angezeigte Gesichter" });
    await scope.click();
    await gallery.getByRole("button", { name: "Nur zugeordnete Gesichter" }).click();
    await start();
    await frame.getByRole("button", { name: "Angezeigte Gesichter" }).click();
    await frame.getByRole("button", { name: "Nur zugeordnete Gesichter", pressed: true }).waitFor();
    await page.keyboard.press("Escape");
    const surface = frame.getByLabel("Foto zum Markieren");
    const save = frame.getByRole("button", { name: "Rahmen speichern" });
    assert.ok(await save.isDisabled());
    await surface.press("ArrowRight");
    await frame.getByRole("button", { name: "Zurücksetzen" }).click();
    assert.ok(await save.isDisabled());
    await surface.press("Shift+ArrowUp");
    await frame.getByRole("button", { name: "Abbrechen" }).click();
    await edit
      .getByRole("button", { name: "Rahmen bearbeiten" })
      .and(page.locator(":focus"))
      .waitFor();
    await edit.getByRole("button", { name: "Schließen" }).click();
    assert.deepEqual((await read())[0], before);

    await start();
    const box = frame.locator(".manual-face-rectangle");
    const drag = async (target, dx, dy) => {
      const bounds = await target.boundingBox();
      const x = bounds.x + bounds.width / 2;
      const y = bounds.y + bounds.height / 2;
      await page.mouse.move(x, y);
      await page.mouse.down();
      await page.mouse.move(x + dx, y + dy, { steps: 6 });
      await page.mouse.up();
    };
    await drag(box, 24, 10);
    await drag(box.locator('[data-corner="se"]'), 16, 10);
    const write = page.waitForResponse(
      (response) =>
        response.request().method() === "PATCH" &&
        response.url().endsWith(`/images/12/faces/${before.id}`),
    );
    await save.click();
    const response = await write;
    assert.equal(response.status(), 200, await response.text());
    await frame.waitFor({ state: "hidden" });
    const after = await read();
    assert.equal(after.length, 1);
    const [changed] = after;
    for (const key of ["id", "cluster_id", "person_name", "review_status"])
      assert.equal(changed[key], before[key]);
    for (const key of ["bbox_x", "bbox_y", "bbox_w", "bbox_h"])
      assert.ok(changed[key] > before[key], key);
    const expectUpdated = async () => {
      await marker.locator(".hologram-box").waitFor();
      await page.waitForFunction(
        ({ id, x }) => {
          const box = document.querySelector(
            `.fullscreen-gallery [data-face-id="${id}"] .hologram-box`,
          );
          return box && Math.abs(parseFloat(box.style.left) - x) < 0.001;
        },
        { id: before.id, x: (changed.bbox_x / 640) * 100 },
      );
    };
    await expectUpdated();
    await page.reload();
    await open();
    await expectUpdated();
    console.log(
      "PASS face correction: cancel, reset, keyboard, drag, corner resize, single-face persistence and reload",
    );
  } finally {
    await page.close();
  }
};

module.exports.galleryHint = async function galleryHint(
  browser,
  errors,
  newPage,
  webBase,
  apiBase,
) {
  const page = await newPage(browser, 390, 800, errors, { hasTouch: true, colorScheme: "light" });
  const writes = [];
  try {
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      const response = await route.fetch();
      await route.fulfill({
        response,
        json: { ...(await response.json()), ui_theme: "light", ui_accent_color: "#008285" },
      });
    });
    const { library_id } = await (await page.request.get(`${apiBase}/library-identity`)).json();
    const {
      faces: [face],
    } = await (await page.request.get(`${apiBase}/images/2/detail`)).json();
    await page.route(`**/api/person-suggestions/${face.cluster_id}`, (route) =>
      route.fulfill({
        headers: { "X-Assignment-Library-Id": library_id, "X-Person-Suggestions-Reviewable": "1" },
        json: {
          cluster_id: face.cluster_id,
          person_id: 1,
          person_name: "Anna Beispiel",
          recommended: false,
          proposal_kind: "hint",
          proposal_token: "weak",
          face_ids: [2, 5],
          reference_face_ids: [3, 6],
        },
      }),
    );
    for (const endpoint of ["person-suggestions/accept", "faces/batch"]) {
      await page.route(`**/api/${endpoint}`, (route) => {
        writes.push(route.request().postDataJSON());
        return route.fulfill({ json: { accepted_count: 1, updated_count: 1 } });
      });
    }
    await page.goto(`${webBase}/#/bilder`);
    const search = page.getByRole("searchbox", { name: "Fotos suchen" });
    await search.fill("Paris-001");
    await search.press("Enter");
    const edit = page.getByRole("dialog", { name: "Dieses Gesicht bearbeiten" });
    const card = page.locator('[data-image-id="2"]');
    await page.waitForFunction(() => document.documentElement.dataset.colorScheme === "light");
    const scheme = (loc) => loc.evaluate((el) => getComputedStyle(el).colorScheme);
    await card.locator(".hologram-label").click();
    assert.equal(await scheme(edit), "light");
    await edit.getByRole("button", { name: "Schließen" }).click();
    await card.locator(".image-gallery-card__open").click({ position: { x: 8, y: 8 } });
    const gallery = page.getByRole("dialog", { name: "Bildansicht" });
    assert.equal(await scheme(gallery), "dark");
    for (const control of [
      gallery.getByRole("button", { name: "Angezeigte Gesichter" }),
      gallery.getByRole("button", { name: "Gesichtsmarkierungen", exact: true }),
    ]) {
      await control.waitFor();
      const [w, h] = await control.evaluate((el) => [el.offsetWidth, el.offsetHeight]);
      assert.ok(w >= 44 && h >= 44, `Touch target ${w} × ${h}`);
    }
    for (const accept of [true, false]) {
      await page.locator('.fullscreen-gallery [data-face-id="2"] .hologram-label').click();
      await edit.getByText("Unsicherer Vorschlag").waitFor();
      assert.equal(await scheme(edit), "dark");
      assert.ok(await edit.evaluate((el) => el.scrollWidth <= el.clientWidth));
      // Direct entry via Bilder must load the same assignment styles as Personen.
      const assign = edit.getByRole("button", { name: "Person zuweisen", exact: true });
      assert.ok(await assign.isDisabled());
      assert.ok(
        await assign.evaluate((el) => {
          const style = getComputedStyle(el);
          return (
            style.opacity === "1" &&
            style.transform === "none" &&
            style.backgroundColor ===
              getComputedStyle(el.closest("[role=dialog]").querySelector("input")).backgroundColor
          );
        }),
      );
      const button = edit.getByRole("button", { name: "Vorschlag übernehmen" });
      await button.tap({ trial: true });
      assert.ok((await button.boundingBox()).height >= 44);
      if (accept) {
        await button.tap();
      } else {
        await edit.getByRole("combobox").fill("Ben Beispiel");
        await edit.getByRole("button", { name: "Person zuweisen" }).click();
      }
      assert.equal(writes.length, accept ? 0 : 1);
      await edit.getByRole("button", { name: "Änderung speichern" }).click();
      await edit.waitFor({ state: "hidden" });
    }
    assert.deepEqual(writes[0], {
      record_history: true,
      assignments: [
        {
          cluster_id: face.cluster_id,
          person_id: 1,
          proposal_token: "weak",
          face_ids: [2],
          scope: "detail",
        },
      ],
    });
    assert.deepEqual(writes[1].face_ids, [2]);
    assert.equal(writes[1].expected_target_person_id, 2);
    console.log("PASS gallery hint: accept or change one face on a narrow screen");
  } finally {
    await page.close();
  }
};
