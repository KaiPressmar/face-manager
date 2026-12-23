const assert = require("node:assert/strict");

module.exports = async function compactReviewFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 320, 568, errors);
  const review = "/#/gesichter-pruefen";
  const list = page.getByRole("complementary", { name: "Gesichtsgruppen und Suche" });
  const detail = page.locator(".cluster-detail-topbar");
  const pane = page.locator('[data-workspace-page="review"] > .page-content');
  const back = page.getByRole("button", { name: "Zur Gruppenliste" });
  const clusters = Array.from({ length: 35 }, (_, index) => ({
    cluster_id: index + 1,
    cluster_label: `Testgruppe ${index + 1}${index === 29 || index === 31 ? " Abend" : ""}`,
    person_name: null,
    face_count: index === 29 ? 48 : 1,
  }));
  clusters.push({
    cluster_id: 100,
    cluster_label: "Bestätigte Testgruppe",
    person_name: "Andrea Beispiel",
    face_count: 1,
  });
  const makeFace = (id, clusterId, status = "active") => ({
    id,
    image_id: 1,
    cluster_id: clusterId,
    review_status: status,
    person_name: null,
    bbox_x: 5,
    bbox_y: 5,
    bbox_w: 25,
    bbox_h: 25,
  });
  const archiveFaces = [
    makeFace(6100, 200, "unknown_person"),
    makeFace(6101, null, "unknown_person"),
  ];
  const archive = {
    group_key: "unknown_person",
    label: "Unbekannte Personen",
    face_count: 2,
    cluster_count: 2,
  };
  const notFace = {
    group_key: "not_face",
    label: "Keine Gesichter",
    face_count: 1,
    cluster_count: 1,
  };
  const libraryId = "compact-review-fixture";
  const ensureReflow = async () => {
    const { widths, offenders } = await pane.evaluate((element) => {
      const widths = [
        document.documentElement.scrollWidth - window.innerWidth,
        element.scrollWidth - element.clientWidth,
      ];
      if (widths.every((width) => width <= 1)) return { widths };

      const left = element.getBoundingClientRect().left + element.clientLeft;
      const right = left + element.clientWidth;
      const offenders = Array.from(element.querySelectorAll("*"))
        .filter(
          (child) =>
            child.getClientRects().length > 0 &&
            !child.closest(".review-page[data-compact-detail] .review-page__header"),
        )
        .map((child) => {
          const bounds = child.getBoundingClientRect();
          const contentOverflow =
            getComputedStyle(child).overflowX === "visible"
              ? child.scrollWidth - child.clientWidth
              : 0;
          return {
            element: child.localName,
            class: child.getAttribute("class") || undefined,
            width: Math.round(bounds.width),
            excess: Math.ceil(Math.max(left - bounds.left, bounds.right - right, contentOverflow)),
          };
        })
        .filter(({ excess }) => excess > 1)
        .sort((a, b) => b.excess - a.excess)
        .slice(0, 5);
      return { widths, offenders };
    });
    if (offenders)
      assert.fail(
        `Review overflowed horizontally: ${widths}. Widest elements: ${JSON.stringify(offenders)}`,
      );
  };
  const waitForScroll = (top) =>
    page.waitForFunction((saved) => {
      const element = document.querySelector('[data-workspace-page="review"] > .page-content');
      // Transient feedback is not restored with the workspace, so a saved
      // bottom-of-list offset is clamped by the new scrollable height.
      return (
        Math.abs(element.scrollTop - Math.min(saved, element.scrollHeight - element.clientHeight)) <
        3
      );
    }, top);
  const writes = [];
  let rejectNextWrite = false;

  try {
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters,
          review_groups: [archive, notFace],
          first_cluster: null,
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: clusters }));
    await page.route(/\/api\/clusters\/\d+\/faces$/, (route) => {
      const id = Number(new URL(route.request().url()).pathname.split("/")[3]);
      const cluster = clusters.find(({ cluster_id }) => cluster_id === id);
      if (!cluster)
        return route.fulfill({ status: 404, json: { detail: "Gruppe nicht gefunden" } });
      return route.fulfill({
        json: {
          ...cluster,
          assignment_library_id: libraryId,
          faces: Array.from({ length: cluster.face_count }, (_, index) =>
            makeFace(id * 100 + index + 1, id),
          ),
        },
      });
    });
    await page.route("**/api/face-review-groups", (route) =>
      route.fulfill({ json: [archive, notFace] }),
    );
    await page.route(/\/api\/face-review-groups\/unknown_person\/faces(\?.*)?$/, (route) =>
      route.fulfill({
        json: { ...archive, faces: archiveFaces, assignment_library_id: libraryId },
      }),
    );
    await page.route(/\/api\/face-review-groups\/not_face\/faces(\?.*)?$/, (route) =>
      route.fulfill({
        json: {
          ...notFace,
          faces: [makeFace(6201, 201, "not_face")],
          assignment_library_id: libraryId,
        },
      }),
    );
    const names = [
      { id: 1, name: "Andrea Beispiel" },
      ...Array.from({ length: 10 }, (_, index) => ({
        id: index + 10,
        name: `Beispiel ${index + 1}`,
      })),
      { id: 30, name: "Zora Beispiel" },
    ];
    await page.route("**/api/persons", (route) => route.fulfill({ json: names }));
    await page.route("**/api/faces/batch", (route) => {
      writes.push(route.request().postDataJSON());
      if (rejectNextWrite) {
        rejectNextWrite = false;
        return route.fulfill({ status: 409, json: { detail: "Gesicht hat sich geändert." } });
      }
      return route.fulfill({ json: { status: "ok", cluster_id: 100 } });
    });
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>',
      }),
    );
    await page.route("**/api/images/1/detail?resolve_geometry=true", (route) =>
      route.fulfill({
        json: {
          id: 1,
          image_path: "/Beispiele/Gruppe.jpg",
          filename: "Gruppe.jpg",
          created_at: null,
          content_hash: "compact-review-original",
          image_width: 100,
          image_height: 100,
          location_count: 0,
          locations: [],
          faces: [makeFace(3002, 30)],
        },
      }),
    );
    await page.route(/\/api\/images\/1\/(file|thumbnail)(\?.*)?$/, (route) =>
      route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>',
      }),
    );

    await page.goto(`${webBase}${review}/ohne-namen`);
    await list.waitFor();
    await page.getByRole("button", { name: "Änderungsverlauf", exact: true }).waitFor();
    const firstGroupButton = list.getByRole("button", { name: /^Testgruppe 1 / });
    const firstGroupElement = await firstGroupButton.elementHandle();
    await page.waitForFunction((button) => {
      const { x, y, width, height } = button.getBoundingClientRect();
      return button.contains(document.elementFromPoint(x + width / 2, y + height / 2));
    }, firstGroupElement);
    const firstGroupBounds = await firstGroupButton.boundingBox();
    assert.ok(
      firstGroupBounds &&
        firstGroupBounds.y + firstGroupBounds.height <= page.viewportSize().height,
      "The first group should fit in the compact viewport without scrolling",
    );
    const enlargedText = await page.addStyleTag({ content: "html { font-size: 200% }" });
    await ensureReflow();
    await enlargedText.evaluate((element) => element.remove());
    const opener = list.getByRole("button", { name: /^Testgruppe 30 / });
    await opener.scrollIntoViewIfNeeded();
    const listScroll = await pane.evaluate((element) => element.scrollTop);
    assert.ok(listScroll > 0);
    assert.equal(await detail.count(), 0);
    await ensureReflow();
    await opener.press("Enter");
    await page.waitForURL("**/#/gesichter-pruefen/gruppe/30");
    await back.and(page.locator(":focus")).waitFor();
    assert.equal(await list.isVisible(), false);
    await page.locator(".cluster-group-card").first().waitFor();
    assert.equal(await page.locator(".cluster-group-card").count(), 1);
    const firstCrop = page.getByRole("button", { name: "Originalfoto zu Gesicht 3001 öffnen" });
    await firstCrop.waitFor();
    assert.equal(await page.locator(".face-grid-tile input").count(), 0);
    assert.equal(await page.getByRole("combobox").count(), 0);
    const archiveGroup = page.getByRole("button", {
      name: "Aussortieren…",
      exact: true,
    });
    await archiveGroup.click();
    await page.getByText("Ganze Gruppe · 48 Gesichter", { exact: true }).waitFor();
    await page.keyboard.press("j");
    assert.match(page.url(), /\/gruppe\/30$/, "The shortcut changed the group behind an open menu");
    await page.getByRole("button", { name: "Als Fehlerkennung aussortieren", exact: true }).click();
    const groupConfirmation = page.getByRole("dialog", { name: "Ganze Gruppe aussortieren?" });
    await groupConfirmation.getByText(/^48 Gesichter aus 1 Gruppe/).waitFor();
    await groupConfirmation.getByText(/als Fehlerkennungen aussortiert/).waitFor();
    assert.equal(writes.length, 0, "Opening the confirmation must not change faces");
    await groupConfirmation.getByRole("button", { name: "Abbrechen" }).click();
    await groupConfirmation.waitFor({ state: "hidden" });
    assert.equal(writes.length, 0);
    const selectFaces = page.getByRole("button", { name: "Gesichter auswählen", exact: true });
    await selectFaces.click();
    const face = page.getByRole("checkbox", { name: "Gesicht 3001 auswählen" });
    await face.check();
    await archiveGroup.click();
    await page.getByText("Auswahl · 1 Gesicht", { exact: true }).waitFor();
    const oneArchived = page.waitForResponse("**/api/faces/batch");
    await page
      .getByRole("button", { name: "Als unbekannte Person aussortieren", exact: true })
      .click();
    await oneArchived;
    assert.equal(writes.at(-1)?.action, "mark_unknown_person");
    assert.deepEqual(writes.at(-1)?.face_ids, [3001], "Faces on the same photo stay untouched");
    assert.equal(writes.at(-1)?.expected_library_id, libraryId);
    assert.deepEqual(
      writes.at(-1)?.expected_faces.map(({ id }) => id),
      [3001],
    );
    await page
      .getByRole("status")
      .filter({ hasText: "1 Gesicht als unbekannte Person aussortiert." })
      .waitFor();
    const originalOpener = page.getByRole("button", {
      name: "Originalfoto zu Gesicht 3002 öffnen",
    });
    await originalOpener.click();
    const original = page.getByRole("dialog", { name: "Bildansicht" });
    const archiveFromOriginal = original.locator(
      'summary[aria-label="Dieses Gesicht aussortieren"]:not([aria-disabled])',
    );
    rejectNextWrite = true;
    await archiveFromOriginal.click();
    await original.getByRole("button", { name: "Als Fehlerkennung aussortieren" }).click();
    await original.getByText(/Schließe das Original und prüfe das Gesicht erneut/).waitFor();
    assert.equal(writes.at(-1)?.action, "mark_not_face");
    assert.deepEqual(writes.at(-1)?.face_ids, [3002]);
    assert.ok(await original.isVisible(), "A conflict must not close the original");
    await page.keyboard.press("Escape");
    await original.waitFor({ state: "hidden" });
    await originalOpener.and(page.locator(":focus")).waitFor();
    await ensureReflow();
    const enlargedDetailText = await page.addStyleTag({ content: "html { font-size: 200% }" });
    const moreActions = page.getByRole("button", { name: "Weitere Gruppenaktionen", exact: true });
    await moreActions.click();
    const archiveUnselected = page.getByRole("button", {
      name: "Aus Gesichtsgruppe lösen",
      exact: true,
    });
    await archiveUnselected.waitFor();
    assert.ok(await archiveUnselected.isDisabled());
    await ensureReflow();
    await page.keyboard.press("Escape");
    await moreActions.and(page.locator(":focus")).waitFor();
    await archiveUnselected.waitFor({ state: "hidden" });
    await ensureReflow();
    await enlargedDetailText.evaluate((element) => element.remove());
    await ensureReflow();

    await selectFaces.click();
    await pane.evaluate((element) => {
      element.scrollTop = element.scrollHeight;
    });
    const lastFace = page.getByRole("checkbox", { name: "Gesicht 3048 auswählen" });
    await lastFace.press("Space");
    await page.getByRole("button", { name: "Aussortieren…", exact: true }).click();
    await page
      .getByRole("button", { name: "Als unbekannte Person aussortieren", exact: true })
      .waitFor();
    await page.getByText("Auswahl · 1 Gesicht", { exact: true }).waitFor();
    assert.equal(await page.getByText("Ganze Gruppe · 48 Gesichter", { exact: true }).count(), 0);
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Person zuweisen", exact: true }).click();
    const selectedAssignment = page.getByRole("combobox", {
      name: "Person suchen oder neuen Namen eingeben",
    });
    await selectedAssignment.and(page.locator(":focus")).waitFor();
    const options = page.getByRole("listbox", { name: "Passende Personen" });
    await options.waitFor();
    assert.equal(await options.getByRole("option").count(), names.length);
    assert.ok(await options.evaluate((element) => element.scrollHeight > element.clientHeight));
    await selectedAssignment.press("ArrowUp");
    const lastName = options.getByRole("option", { name: "Zora Beispiel", exact: true });
    assert.equal(
      await selectedAssignment.getAttribute("aria-activedescendant"),
      await lastName.getAttribute("id"),
    );
    await selectedAssignment.press("Enter");
    assert.equal(await selectedAssignment.inputValue(), "Zora Beispiel");
    await selectedAssignment.fill("Beispiel 9");
    assert.equal(await options.getByRole("option").count(), 1);
    await selectedAssignment.fill("");
    assert.equal(await options.getByRole("option").count(), names.length);
    await lastName.click();
    assert.equal(await selectedAssignment.inputValue(), "Zora Beispiel");
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Auswahl beenden", exact: true }).click();
    // Without marks the field names the whole group; the name chosen for one face does not carry over (#315).
    await detail.getByRole("button", { name: "Person zuweisen", exact: true }).click();
    const wholeGroupAssignment = page.getByRole("combobox", {
      name: "Person suchen oder neuen Namen eingeben",
    });
    assert.equal(await wholeGroupAssignment.inputValue(), "");
    await page.getByText("Ganze Gruppe · 48 Gesichter", { exact: true }).waitFor();
    const wholeGroupPicker = page.getByRole("dialog", { name: "Person zuweisen" });
    await wholeGroupPicker.getByRole("button", { name: "Abbrechen" }).click();
    await wholeGroupPicker.waitFor({ state: "hidden" });
    await pane.evaluate((element) => {
      element.scrollTop = element.scrollHeight;
    });
    const lastCrop = page.getByRole("button", { name: "Originalfoto zu Gesicht 3048 öffnen" });
    await lastCrop.waitFor();
    const detailScroll = await pane.evaluate((element) => element.scrollTop);
    assert.ok(detailScroll > 1000);
    await back.click();
    await page.waitForURL("**/#/gesichter-pruefen/ohne-namen");
    await opener.and(page.locator(":focus")).waitFor();
    await waitForScroll(listScroll);
    await page.goBack();
    await page.waitForURL("**/#/gesichter-pruefen/gruppe/30");
    await lastCrop.waitFor();
    await waitForScroll(detailScroll);
    await page.goForward();
    await opener.and(page.locator(":focus")).waitFor();
    await waitForScroll(listScroll);

    for (const viewport of [
      { width: 390, height: 740 },
      { width: 768, height: 600 },
      { width: 1024, height: 640 },
    ]) {
      await page.setViewportSize(viewport);
      await page.goto(`${webBase}${review}/gruppe/30`);
      const firstFace = page.getByRole("button", { name: "Originalfoto zu Gesicht 3001 öffnen" });
      await firstFace.waitFor();
      const bounds = await firstFace.boundingBox();
      assert.ok(
        bounds && bounds.y >= 0 && bounds.y + bounds.height <= viewport.height,
        `First face requires scrolling in ${viewport.width}×${viewport.height}`,
      );
      if (viewport.width === 390) {
        const crop = await firstFace
          .locator("xpath=ancestor::div[contains(@class,'face-grid-tile')]")
          .boundingBox();
        assert.ok(crop && crop.y <= 450, `First crop should appear by y=450, got ${crop?.y}`);
      }
      await ensureReflow();
    }

    await page.setViewportSize({ width: 1250, height: 520 });
    await back.click();
    await page.getByRole("searchbox", { name: "Gesichtsgruppe suchen" }).fill("Testgruppe 30");
    await page.evaluate(() => (location.hash = "#/gesichter-pruefen/personen"));
    assert.equal(await page.getByRole("searchbox", { name: "Person suchen" }).inputValue(), "");
    const person = list.getByRole("button", { name: /^Andrea Beispiel/ });
    await person.waitFor();
    if ((await person.getAttribute("aria-expanded")) === "false") await person.press("Enter");
    await list.getByRole("button", { name: /^Bestätigte Testgruppe/ }).click();
    await back.waitFor();
    await page.getByRole("button", { name: "Person bearbeiten" }).waitFor();
    assert.equal(await list.isVisible(), false);

    await back.click();
    const switcher = page
      .getByRole("navigation", { name: "Prüfbereiche" })
      .locator("[data-section-switch]");
    if (await switcher.isVisible()) await switcher.click();
    await page.getByRole("button", { name: /^Aussortiert/ }).click();
    await list.getByRole("button", { name: /^Einzelne Gesichter/ }).click();
    const ungrouped = page.locator('[data-section-key="ungrouped"]');
    await ungrouped.waitFor();
    assert.equal(await page.locator('[data-section-key="cluster-200"]').count(), 0);
    const assignment = page.getByRole("combobox", {
      name: "Person suchen oder neuen Namen eingeben",
    });
    assert.equal(
      await assignment.count(),
      0,
      "Ungrouped archive faces must be explicitly selected",
    );
    await selectFaces.click();
    await ungrouped.getByRole("button", { name: "Alle auswählen", exact: true }).click();
    await detail.getByRole("button", { name: "Person zuweisen", exact: true }).click();
    await assignment.fill("Andrea Beispiel");
    const archiveWrite = page.waitForResponse("**/api/faces/batch");
    await page
      .getByRole("dialog", { name: "Person zuweisen" })
      .getByRole("button", { name: "Person zuweisen", exact: true })
      .click();
    await archiveWrite;
    assert.deepEqual(writes.at(-1)?.face_ids, [6101]);
    assert.equal(writes.at(-1)?.expected_library_id, libraryId);
    await back.click();
    await list.getByRole("button", { name: /^Gruppe 200/ }).click();
    await selectFaces.click();
    await page
      .getByRole("button", { name: "Ganze Gruppe auswählen (1 Gesicht)", exact: true })
      .click();
    await detail.getByRole("button", { name: "Person zuweisen", exact: true }).click();
    await page.getByText("Ganze Gruppe · 1 Gesicht", { exact: true }).waitFor();

    await page.setViewportSize({ width: 1280, height: 800 });
    await list.waitFor();
    await detail.waitFor();
    assert.equal(await back.count(), 0);
    await page.goto(`${webBase}${review}/gruppe/30`);
    const activeGroup = (id) => page.locator(`[data-section-key="cluster-${id}"]`);
    const openSearch = list.getByRole("searchbox");
    const nextGroup = detail.getByRole("button", { name: "Nächste Gruppe", exact: true });
    const previousGroup = detail.getByRole("button", { name: "Vorherige Gruppe", exact: true });
    const position = (index, total) =>
      detail.getByRole("status", { name: `Gruppe ${index} von ${total}`, exact: true });
    const writesBeforeNavigation = writes.length;
    await openSearch.fill("Abend");
    await position(1, 2).waitFor();
    assert.ok(await previousGroup.isDisabled());
    await nextGroup.click();
    await activeGroup(32).waitFor();
    await position(2, 2).waitFor();
    assert.ok(await nextGroup.isDisabled());
    assert.equal(
      await page.locator(".cluster-group-card").count(),
      1,
      "Other groups must not appear below the active evidence",
    );
    await previousGroup.press("k");
    await activeGroup(30).waitFor();
    assert.equal(await openSearch.inputValue(), "Abend");
    assert.equal(writes.length, writesBeforeNavigation, "Navigating the queue never saves");
    await selectFaces.click();
    assert.equal(await nextGroup.count(), 0, "Group navigation is hidden while selecting faces");
    await page.keyboard.press("j");
    await activeGroup(30).waitFor();
    await page.getByRole("button", { name: "Auswahl beenden", exact: true }).click();
    await openSearch.fill("Keine passende Testgruppe");
    await page.getByRole("button", { name: "Suche zurücksetzen" }).waitFor();
    assert.equal(await page.locator(".cluster-group-card").count(), 0);
    await openSearch.clear();

    await page.goto(`${webBase}${review}/ohne-namen`);
    await list.getByRole("button", { name: "Gruppen auswählen", exact: true }).click();
    const groupRow = list.locator('.cluster-open-row[data-cluster-id="1"]');
    await groupRow.getByText("Testgruppe 1", { exact: true }).click();
    assert.ok(await groupRow.getByRole("checkbox").isChecked());
    assert.equal(await detail.count(), 0, "Clicking the label in group selection opens no group");
    await list.getByRole("button", { name: "Auswahl beenden", exact: true }).click();

    await page.goto(`${webBase}${review}/kategorie/not_face`);
    await page.getByRole("button", { name: "Originalfoto zu Gesicht 6201 öffnen" }).waitFor();
    assert.equal(
      await page.getByRole("button", { name: "Originalfoto zu Gesicht 6100 öffnen" }).count(),
      0,
    );

    // Keep portraits at production size and measure the resulting work areas.
    clusters[34].face_count = 132;
    if (process.env.UI_SMOKE_GROUP_CROP)
      await page.route(/\/api\/faces\/35\d\d\/crop\?/, (route) =>
        route.fulfill({ path: process.env.UI_SMOKE_GROUP_CROP }),
      );
    for (const { width, height, minimumRows, minimumFaces } of [
      { width: 1366, height: 768, minimumRows: 3, minimumFaces: 6 },
      { width: 1920, height: 1080, minimumRows: 5, minimumFaces: 8 },
    ]) {
      await page.setViewportSize({ width, height });
      await page.goto(`${webBase}${review}/gruppe/35`);
      await page.reload();
      await list.getByRole("button", { name: /^Filter$/ }).click();
      await list.getByRole("combobox", { name: "Reihenfolge" }).waitFor();
      await page.keyboard.press("Escape");
      const activeGroup = page.locator(
        '.cluster-group-card--active[data-section-key="cluster-35"]',
      );
      await activeGroup
        .getByRole("button", { name: "Originalfoto zu Gesicht 3501 öffnen" })
        .waitFor();
      const activeGroupHandle = await activeGroup.elementHandle();
      const rows = await page.waitForFunction(
        ({ group, minimumRows, minimumFaces }) => {
          const { top, bottom } = group
            .closest(".cluster-detail-layout__content")
            .getBoundingClientRect();
          const rows = new Map();
          for (const tile of group.querySelectorAll(".face-grid-tile")) {
            const crop = tile.querySelector("img");
            const rect = tile.getBoundingClientRect();
            if (rect.top >= top && rect.bottom <= Math.min(bottom, window.innerHeight)) {
              const row = rows.get(Math.round(rect.top)) ?? { count: 0, loaded: 0 };
              row.count++;
              if (crop?.complete && crop.naturalWidth > 0) row.loaded++;
              rows.set(Math.round(rect.top), row);
            }
          }
          return (
            [...rows.values()].filter((row) => row.loaded >= minimumFaces).length >= minimumRows &&
            [...rows].map(([y, row]) => ({ y, ...row }))
          );
        },
        { group: activeGroupHandle, minimumRows, minimumFaces },
      );
      const firstCrop = await activeGroup.locator(".face-grid-tile").first().boundingBox();
      assert.ok(firstCrop?.height >= 120 && firstCrop.width >= 120, "Crops must not shrink");
      assert.ok(firstCrop.y <= 320, `First crop should appear by y=320, got ${firstCrop.y}`);
      const firstQueuedGroupY = await list.evaluate((queue) => {
        const scroller = queue.querySelector(".cluster-nav-section__body--scroll");
        const { top, bottom } = scroller.getBoundingClientRect();
        return [...scroller.querySelectorAll(".cluster-open-row")]
          .map((row) => row.getBoundingClientRect())
          .find((row) => row.top >= top && row.bottom <= bottom)?.top;
      });
      if (width === 1366)
        assert.ok(
          firstQueuedGroupY <= 300,
          `First visible group should appear by y=300, got ${firstQueuedGroupY}`,
        );
      assert.equal(await page.getByRole("dialog", { name: "Person zuweisen" }).count(), 0);
      console.log(
        `PASS ${width}×${height} group: 120px crops; visible rows ${JSON.stringify(await rows.jsonValue())}`,
      );
      if (process.env.UI_SMOKE_GROUP_SCREENSHOT)
        await page.screenshot({ path: `${process.env.UI_SMOKE_GROUP_SCREENSHOT}-${width}.png` });
    }

    const suggestionIds = Array.from(
      { length: clusters[29].face_count },
      (_, index) => 3001 + index,
    );
    const suggestion = (id, faceIds) => ({
      cluster_id: id,
      person_id: 1,
      person_name: "Andrea Beispiel",
      face_count: faceIds.length,
      face_ids: faceIds,
      preview_face_ids: faceIds.slice(0, 3),
      proposal_token: `queue-${id}`,
    });
    const proposals = [suggestion(30, suggestionIds), suggestion(32, [9999])];
    let accepted;
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({ json: accepted ? proposals.slice(1) : proposals }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/person-suggestions/accept", (route) => {
      accepted = route.request().postDataJSON().assignments[0];
      clusters.splice(
        clusters.findIndex((group) => group.cluster_id === 30),
        1,
      );
      return route.fulfill({ json: { status: "ok", accepted_count: 1 } });
    });
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.goto(`${webBase}${review}/gruppe/30`);
    // Hash navigation keeps the previous proposal list. Reload after installing the fixture.
    await page.reload();
    await openSearch.fill("Abend");
    await position(1, 2).waitFor();
    const quickSuggestion = detail.getByRole("button", { name: /^Das ist Andrea/ });
    await quickSuggestion.click();
    assert.deepEqual(accepted, {
      cluster_id: 30,
      person_id: 1,
      face_ids: suggestionIds,
      proposal_token: "queue-30",
      scope: "detail",
    });
    await position(1, 1).waitFor();
    await activeGroup(32).waitFor();
    await detail.getByRole("button", { name: "Person zuweisen", exact: true }).waitFor();
    assert.equal(
      await quickSuggestion.count(),
      0,
      "A suggestion for different faces cannot be used",
    );
    assert.equal(await openSearch.inputValue(), "Abend");
    console.log(
      "PASS compact review: 320px, short window, group scope, scroll, focus, history and desktop split",
    );
  } finally {
    await page.close();
  }
  await suggestionPaginationFlow(browser, errors, newPage, webBase);
  await proposalRefreshRecoveryFlow(browser, errors, newPage, webBase);
  await proposalImportAvailabilityFlow(browser, errors, newPage, webBase);
  await sequentialPersonApprovalFlow(browser, errors, newPage, webBase);
  await batchPreviewRecoveryFlow(browser, errors, newPage, webBase);
  await groupedPersonSuggestionsFlow(browser, errors, newPage, webBase);
  await appAndMapZoomFlow(browser, errors, newPage, webBase);
};

async function suggestionPaginationFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 740, errors);
  const faceIds = Array.from({ length: 26 }, (_, index) => 16001 + index);
  const proposal = {
    cluster_id: 3,
    person_id: 1,
    person_name: "Andrea Beispiel",
    confidence: 0.9,
    best_distance: 0.15,
    runner_up_margin: 0.35,
    support_count: faceIds.length,
    face_count: faceIds.length,
    support_ratio: 1,
    recommended: true,
    proposal_token: "paged-candidates",
    face_ids: faceIds,
    preview_face_ids: faceIds.slice(0, 2),
    reference_face_ids: [16101],
  };
  let saved = false;
  let writes;
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({ json: saved ? [] : [proposal] }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/16\d{3}\/crop\?/, (route) => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/16002/crop") && !url.searchParams.has("retry")) {
        return route.fulfill({ status: 503, body: "" });
      }
      return route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>',
      });
    });
    await page.route("**/api/person-suggestions/accept", (route) => {
      writes = route.request().postDataJSON();
      saved = true;
      return route.fulfill({ json: { status: "ok", accepted_count: 1 } });
    });
    await page.goto(`${webBase}/#/gesichter-pruefen/vorschlaege/person/3`);
    const detail = page.getByRole("region", { name: "Gruppe prüfen" });
    const face = (index) =>
      detail.getByRole("checkbox", { name: `Gesicht ${index} auswählen`, exact: true });
    const unavailable = detail.getByRole("button", { name: "Fehlende Vorschauen erneut laden" });
    await unavailable.waitFor();
    assert.ok(await face(2).isDisabled());
    await face(1).and(detail.locator("input:checked")).waitFor();
    await face(1).press("Space");
    await detail.getByRole("button", { name: "Weitere Gesichter anzeigen" }).click();
    await detail
      .getByRole("button", { name: "Original zu Gesicht 25 öffnen" })
      .and(page.locator(":focus"))
      .waitFor();
    assert.equal(await face(25).isChecked(), false, "Pagination preselected an unseen candidate");
    await unavailable.click();
    await face(2).and(detail.locator("input:enabled")).waitFor();
    assert.equal(
      await face(1).isChecked(),
      false,
      "A previously excluded candidate was selected again",
    );
    assert.equal(await face(2).isChecked(), false, "A recovered candidate was preselected");
    await detail.getByRole("button", { name: "Auswahl aufheben" }).click();
    await assertDisabledReason(
      detail.getByRole("button", { name: "Gesichter zuordnen", exact: true }),
      "Prüfe und markiere mindestens ein Gesicht.",
    );
    await face(26).press("Space");
    await detail
      .getByRole("button", { name: "1 ausgewähltes Gesicht zuordnen", exact: true })
      .click();
    await detail.waitFor({ state: "hidden" });
    assert.deepEqual(writes?.assignments[0].face_ids, [faceIds[25]]);
    console.log(
      "PASS proposal pagination: new and recovered candidates require an explicit selection",
    );
  } finally {
    await page.close();
  }
}

const recoveryCrop =
  '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';

async function assertDisabledReason(control, expected) {
  await control.page().getByText(expected, { exact: true }).waitFor();
  assert.ok(await control.isDisabled());
  const reason = await control.evaluate(
    (element) => document.getElementById(element.getAttribute("aria-describedby"))?.textContent,
  );
  assert.equal(reason, expected);
}

function recoveryProposal(clusterId, personId, personName, faceIds) {
  return {
    cluster_id: clusterId,
    person_id: personId,
    person_name: personName,
    confidence: 0.9,
    best_distance: 0.15,
    runner_up_margin: 0.35,
    support_count: faceIds.length,
    face_count: faceIds.length,
    support_ratio: 1,
    recommended: true,
    proposal_token: "recovery-" + clusterId,
    face_ids: faceIds,
    preview_face_ids: faceIds.slice(0, 2),
    reference_face_ids: [],
  };
}

async function proposalRefreshRecoveryFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 740, errors);
  const proposal = recoveryProposal(3, 1, "Andrea Beispiel", [16501, 16502]);
  let failing = false;
  let saved = false;
  const writes = [];
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      failing
        ? route.fulfill({ status: 503, json: {} })
        : route.fulfill({ json: saved ? [] : [proposal] }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/1650[12]\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: recoveryCrop }),
    );
    await page.route("**/api/person-suggestions/accept", (route) => {
      writes.push(route.request().postDataJSON());
      saved = true;
      return route.fulfill({ json: { status: "ok", accepted_count: 1 } });
    });
    const proposalUrl = webBase + "/#/gesichter-pruefen/vorschlaege/person/3";
    await page.goto(proposalUrl);
    const detail = page.getByRole("region", { name: "Gruppe prüfen" });
    await detail
      .getByRole("button", { name: "2 ausgewählte Gesichter zuordnen", exact: true })
      .waitFor();
    const excluded = detail.getByRole("checkbox", { name: "Gesicht 2 auswählen", exact: true });
    await excluded.press("Space");
    const assign = detail.getByRole("button", {
      name: "1 ausgewähltes Gesicht zuordnen",
      exact: true,
    });
    failing = true;
    const failedRefresh = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/person-suggestions" && response.status() === 503,
    );
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await failedRefresh;
    const error = detail
      .getByRole("alert")
      .filter({ hasText: "Die Vorschläge konnten nicht geladen werden." });
    await error.waitFor();
    await assertDisabledReason(assign, "Lade die Vorschläge erneut, um die Prüfung fortzusetzen.");

    failing = false;
    await detail.getByRole("button", { name: "Erneut laden", exact: true }).press("Enter");
    await error.waitFor({ state: "hidden" });
    await assign.and(detail.locator("button:enabled")).waitFor();
    assert.equal(page.url(), proposalUrl);
    assert.equal(
      await excluded.isChecked(),
      false,
      "Retry changed the selection of an unchanged proposal",
    );
    assert.deepEqual(writes, [], "Retry sent a write");
    await assign.click();
    await detail.waitFor({ state: "hidden" });
    assert.deepEqual(writes, [
      {
        assignments: [
          {
            cluster_id: 3,
            person_id: 1,
            proposal_token: proposal.proposal_token,
            face_ids: [16501],
            scope: "detail",
          },
        ],
        record_history: true,
      },
    ]);
    console.log(
      "PASS proposal refresh recovery: inline retry keeps the route and the unchanged selection",
    );
  } finally {
    await page.close();
  }
}

async function batchPreviewRecoveryFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 320, 740, errors);
  const first = recoveryProposal(3, 1, "Andrea Beispiel", [16601, 16602]);
  const second = recoveryProposal(4, 2, "Zoe Beispiel", [16603, 16604, 16605]);
  let saved = false;
  const retries = [];
  const writes = [];
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({ json: saved ? [] : [first, second] }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/1660[1-5]\/crop\?/, (route) => {
      const url = new URL(route.request().url());
      const attempt = Number(url.searchParams.get("retry") ?? "0");
      if (attempt) retries.push([url.pathname, attempt]);
      if (url.pathname.endsWith("/16604/crop") && attempt < 2) {
        return route.fulfill({ status: 503, body: "" });
      }
      return route.fulfill({ contentType: "image/svg+xml", body: recoveryCrop });
    });
    await page.route("**/api/person-suggestions/accept", (route) => {
      writes.push(route.request().postDataJSON());
      saved = true;
      return route.fulfill({ json: { status: "ok", accepted_count: 2 } });
    });
    await page.goto(webBase + "/#/gesichter-pruefen/vorschlaege");
    await page.getByRole("button", { name: "Mehrere auswählen", exact: true }).click();
    const valid = page.getByRole("checkbox", {
      name: "Andrea Beispiel für die Sammelbestätigung markieren",
      exact: true,
    });
    await valid.check();
    const row = page.getByRole("article", {
      name: "Personenvorschlag für Zoe Beispiel",
      exact: true,
    });
    const unavailable = row.getByRole("status").filter({ hasText: "1 Vorschau nicht verfügbar" });
    const retry = row.getByRole("button", {
      name: "Fehlende Vorschauen erneut laden",
      exact: true,
    });
    const recovered = row.getByRole("checkbox", {
      name: "Zoe Beispiel für die Sammelbestätigung markieren",
      exact: true,
    });
    await unavailable.waitFor();
    assert.ok(await recovered.isDisabled());
    await retry.press("Enter");
    await unavailable.waitFor();
    assert.ok(await recovered.isDisabled());
    await retry.press("Enter");
    await recovered.and(row.locator("input:enabled")).waitFor();
    assert.ok(await valid.isChecked(), "Retry changed the mark in another proposal");
    assert.equal(await recovered.isChecked(), false, "Retry silently marked a recovered proposal");
    assert.deepEqual(retries, [
      ["/api/faces/16604/crop", 1],
      ["/api/faces/16604/crop", 2],
    ]);
    assert.deepEqual(writes, [], "Retry sent a write");
    await recovered.check();
    await page.getByRole("button", { name: "4 Gesichter zuordnen", exact: true }).click();
    await page.getByRole("heading", { name: "Keine Vorschläge offen" }).waitFor();
    assert.deepEqual(writes, [
      {
        assignments: [first, second].map((item) => ({
          cluster_id: item.cluster_id,
          person_id: item.person_id,
          proposal_token: item.proposal_token,
          face_ids: item.preview_face_ids,
          scope: "preview",
        })),
        record_history: true,
      },
    ]);
    console.log(
      "PASS batch preview recovery: repeated failures keep actions guarded and preserve explicit marks",
    );
  } finally {
    await page.close();
  }
}

async function proposalImportAvailabilityFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 740, errors);
  const proposal = recoveryProposal(3, 1, "Andrea Beispiel", [16801]);
  const refreshed = { ...proposal, proposal_token: proposal.proposal_token + "-refresh" };
  const libraryId = "import-review-availability";
  const writes = [];
  let published = proposal;
  let pending = false;
  let reviewable = true;
  let finishPreview;
  const previewReady = new Promise((resolve) => {
    finishPreview = resolve;
  });
  let finishWrite;
  const writeReady = new Promise((resolve) => {
    finishWrite = resolve;
  });
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({
        headers: {
          "X-Person-Suggestions-Pending": pending ? "1" : "0",
          "X-Person-Suggestions-Reviewable": reviewable ? "1" : "0",
          "X-Assignment-Library-Id": libraryId,
        },
        json: published && reviewable ? [published] : [],
      }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/16801\/crop\?/, async (route) => {
      await previewReady;
      return route.fulfill({ contentType: "image/svg+xml", body: recoveryCrop });
    });
    await page.route("**/api/person-suggestions/accept", async (route) => {
      writes.push(route.request().postDataJSON().assignments);
      await writeReady;
      published = null;
      return route.fulfill({ json: { status: "ok", accepted_count: 1 } });
    });
    const refresh = async (result) => {
      const read = page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === "/api/person-suggestions" &&
          response.headers()["x-person-suggestions-reviewable"] === result,
      );
      await page.evaluate(() => window.dispatchEvent(new Event("focus")));
      await (await read).finished();
    };
    await page.goto(webBase + "/#/gesichter-pruefen/vorschlaege/person/3", {
      waitUntil: "domcontentloaded",
    });
    const detail = page.getByRole("region", { name: "Gruppe prüfen" });
    const assign = detail.getByRole("button", {
      name: "1 ausgewähltes Gesicht zuordnen",
      exact: true,
    });
    await assertDisabledReason(
      detail.getByRole("button", { name: "Gesichter zuordnen", exact: true }),
      "Vorschauen werden geladen …",
    );
    finishPreview();
    await assign.and(page.locator("button:enabled")).waitFor();

    pending = true;
    await refresh("1");
    await assign.and(page.locator("button:enabled")).waitFor();
    reviewable = false;
    await refresh("0");
    await detail.getByText("Die Prüfdaten haben sich geändert.", { exact: false }).waitFor();
    await assertDisabledReason(
      assign,
      "Die Prüfdaten haben sich geändert. Sobald die Vorschläge aktualisiert sind, kannst du sie erneut prüfen.",
    );
    assert.deepEqual(writes, []);

    published = refreshed;
    pending = false;
    reviewable = true;
    await refresh("1");
    await assertDisabledReason(assign, "Lade den aktuellen Vorschlag, um die Zuordnung zu prüfen.");
    await detail.getByRole("button", { name: "Aktuellen Vorschlag laden", exact: true }).click();
    await assign.and(page.locator("button:enabled")).waitFor();
    await assign.click();
    await assertDisabledReason(
      assign,
      "Die Änderung wird gespeichert. Danach kannst du weiter prüfen.",
    );
    finishWrite();
    await detail.waitFor({ state: "hidden" });
    assert.deepEqual(writes, [
      [
        {
          cluster_id: refreshed.cluster_id,
          person_id: refreshed.person_id,
          proposal_token: refreshed.proposal_token,
          face_ids: refreshed.face_ids,
          scope: "detail",
        },
      ],
    ]);
    console.log(
      "PASS proposal availability: pending import, strict refresh, reasons on disabled controls and reviewed recovery",
    );
  } finally {
    finishPreview();
    finishWrite();
    await page.close();
  }
}

async function sequentialPersonApprovalFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 740, errors);
  const proposals = [
    recoveryProposal(3, 1, "Anna Beispiel", [16901]),
    recoveryProposal(4, 2, "Ben Beispiel", [16902]),
  ];
  const acceptedTokens = [];
  let pendingReads = 0;
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) => {
      const updating = acceptedTokens.length > 0;
      if (updating) pendingReads++;
      return route.fulfill({
        headers: {
          "X-Person-Suggestions-Pending": updating ? "1" : "0",
          "X-Person-Suggestions-Reviewable": "1",
          "X-Assignment-Library-Id": "sequential-review-library",
        },
        json: proposals.slice(acceptedTokens.length),
      });
    });
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/1690[12]\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: recoveryCrop }),
    );
    await page.route("**/api/person-suggestions/accept", (route) => {
      const { assignments } = route.request().postDataJSON();
      assert.equal(assignments.length, 1);
      acceptedTokens.push(assignments[0].proposal_token);
      return route.fulfill({ json: { status: "ok", accepted_count: 1 } });
    });
    await page.goto(webBase + "/#/gesichter-pruefen/vorschlaege");
    const detail = page.getByRole("region", { name: "Gruppe prüfen" });
    for (const { person_name: name } of proposals) {
      await page.getByRole("button", { name: `Vorschlag für ${name} prüfen`, exact: true }).click();
      await detail
        .getByRole("button", { name: "1 ausgewähltes Gesicht zuordnen", exact: true })
        .click();
      await detail.waitFor({ state: "hidden" });
    }
    assert.ok(pendingReads > 0, "Never observed the background refresh being pending");
    assert.deepEqual(
      acceptedTokens,
      proposals.map(({ proposal_token }) => proposal_token),
    );
    console.log("PASS sequential proposals: both accepted before background publication");
  } finally {
    await page.close();
  }
}

async function groupedPersonSuggestionsFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 740, errors);
  const first = recoveryProposal(3, 1, "Andrea Beispiel", [16701, 16702]);
  const second = recoveryProposal(4, 1, "Andrea Beispiel", [16703, 16704]);
  const refreshed = { ...second, proposal_token: second.proposal_token + "-refresh" };
  const other = recoveryProposal(5, 2, "Andrea Beispiel", [16705]);
  const received = [];
  let items = [first, other, second];
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({ json: items }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/1670[1-5]\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: recoveryCrop }),
    );
    await page.route("**/api/person-suggestions/accept", (route) => {
      received.push(route.request().postDataJSON());
      if (received.length === 1) {
        return route.fulfill({
          status: 503,
          headers: { "Retry-After": "2" },
          json: {
            detail: "Die Bibliothek speichert gerade andere Änderungen. Versuche es gleich erneut.",
          },
        });
      }
      if (received.length === 2) {
        items = [first, other, refreshed];
        return route.fulfill({ status: 409, json: { detail: "Ein Vorschlag hat sich geändert." } });
      }
      items = [other];
      return route.fulfill({ json: { status: "ok", accepted_count: 2 } });
    });
    await page.goto(webBase + "/#/gesichter-pruefen/vorschlaege");
    const group = page.getByRole("region", { name: "Vorschläge für Andrea Beispiel", exact: true });
    await group.waitFor();
    assert.equal(await group.getByRole("article").count(), 2);
    const openBatch = group.getByRole("button", {
      name: "Vorschläge für Andrea Beispiel auswählen",
      exact: true,
    });
    await openBatch.click();
    const bulk = page.getByRole("region", { name: "Sammelbestätigung", exact: true });
    await bulk.and(page.locator(":focus")).waitFor();
    await bulk.getByRole("button", { name: "Auswahl beenden", exact: true }).click();
    await openBatch.and(page.locator(":focus")).waitFor();
    await openBatch.press("Enter");
    const firstMark = group.getByRole("checkbox", {
      name: "Vorschlag 1 für Andrea Beispiel markieren",
      exact: true,
    });
    const secondMark = group.getByRole("checkbox", {
      name: "Vorschlag 2 für Andrea Beispiel markieren",
      exact: true,
    });
    await firstMark.and(page.locator("input:enabled")).waitFor();
    await assertDisabledReason(
      bulk.getByRole("button", { name: "0 Gesichter zuordnen", exact: true }),
      "Markiere einen Vorschlag und wähle mindestens ein Gesicht aus.",
    );
    assert.equal(
      await page.getByRole("checkbox").count(),
      2,
      "A same-name proposal for another person entered the selection",
    );
    await firstMark.check();
    const excluded = group
      .getByRole("article", { name: "Personenvorschlag 1 für Andrea Beispiel", exact: true })
      .getByRole("checkbox", { name: "Gesicht 2 auswählen", exact: true });
    await excluded.uncheck();
    await secondMark.check();
    await bulk.getByRole("button", { name: "3 Gesichter zuordnen", exact: true }).click();
    // A briefly busy library is retried automatically; the retry then meets the changed proposal.
    await page
      .locator('.library-busy-notice[role="status"]')
      .getByText("Bibliothek ist kurz beschäftigt – wird wiederholt …")
      .waitFor();
    assert.equal(await firstMark.isChecked(), true);
    assert.equal(await secondMark.isChecked(), true);
    assert.equal(await excluded.isChecked(), false);
    await page.getByText("Ein Vorschlag hat sich geändert.", { exact: true }).waitFor();
    await secondMark.and(page.locator("input:not(:checked):enabled")).waitFor();
    assert.equal(await firstMark.isChecked(), true);
    assert.equal(await excluded.isChecked(), false);
    assert.equal(
      await bulk.getByRole("button", { name: "1 Gesicht zuordnen", exact: true }).count(),
      1,
    );
    await secondMark.check();
    await bulk.getByRole("button", { name: "3 Gesichter zuordnen", exact: true }).click();
    await page.getByText("3 Gesichter wurden zugeordnet.", { exact: true }).waitFor();
    const decision = (item, face_ids) => ({
      cluster_id: item.cluster_id,
      person_id: item.person_id,
      proposal_token: item.proposal_token,
      face_ids,
      scope: "preview",
    });
    assert.deepEqual(
      received,
      [second, second, refreshed].map((item) => ({
        assignments: [decision(first, [16701]), decision(item, [16703, 16704])],
        record_history: true,
      })),
    );
    await page
      .getByRole("button", { name: "Vorschlag für Andrea Beispiel prüfen", exact: true })
      .waitFor();
    console.log(
      "PASS grouped person proposals: exact target, selected face subsets, stale atomic batch and retained marks",
    );
  } finally {
    await page.close();
  }
}

async function appAndMapZoomFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 740, errors);
  const scaleIs = (scale) =>
    page.waitForFunction(
      (expected) => Number(document.documentElement.style.zoom) === expected,
      scale,
    );
  const wheel = async (delta) => {
    await page.keyboard.down("Control");
    try {
      await page.mouse.wheel(0, delta);
    } finally {
      await page.keyboard.up("Control");
    }
  };
  try {
    await page.goto(webBase + "/#/bilder");
    const shell = page.locator(".app-shell");
    await shell.waitFor();
    await page.mouse.move(170, 260);
    await wheel(-120);
    await scaleIs(1.1);
    const size = await shell.evaluate((element) => {
      const { width, height } = element.getBoundingClientRect();
      return [width, height];
    });
    assert.ok(
      Math.abs(size[0] - 390) < 1 && Math.abs(size[1] - 740) < 1,
      `Zoom overflowed the compact shell: ${size}`,
    );
    await page.reload();
    await scaleIs(1.1);
    await wheel(120);
    await scaleIs(1);
    await page.keyboard.press("Control+Minus");
    await scaleIs(0.9);
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(webBase + "/#/weltkarte");
    const map = page.locator("[data-map-zoom]");
    await map.waitFor();
    const view = await map.getAttribute("viewBox");
    await map.hover();
    await page.mouse.wheel(0, -120);
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    );
    assert.equal(await map.getAttribute("viewBox"), view, "Ordinary wheel input zoomed the map");
    await scaleIs(0.9);
    await map.hover();
    await wheel(-120);
    await page.waitForFunction(
      (before) => document.querySelector("[data-map-zoom]")?.getAttribute("viewBox") !== before,
      view,
    );
    await scaleIs(0.9);
    await page.keyboard.press("Control+0");
    await scaleIs(1);
    console.log(
      "PASS workspace zoom: compact dimensions, persistence, keyboard reset and independent map zoom",
    );
  } finally {
    await page.close();
  }
}
