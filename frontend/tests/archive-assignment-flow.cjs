const assert = require("node:assert/strict");

module.exports = async function archiveAssignmentFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  const postBodies = [];
  const makeFace = (id, clusterId) => ({
    id,
    image_id: 1,
    cluster_id: clusterId,
    person_name: null,
    review_status: "unknown_person",
    bbox_x: 5,
    bbox_y: 5,
    bbox_w: 25,
    bbox_h: 25,
  });
  let faces = [
    makeFace(41101, 4101),
    makeFace(41102, 4101),
    makeFace(41103, 4102),
    makeFace(41104, null),
  ];
  const libraryId = "1f22bc7ef4e74c758ddb7ab393d3d1b46";
  const summary = () => ({
    group_key: "unknown_person",
    label: "Unbekannte Personen",
    face_count: faces.length,
    cluster_count: new Set(faces.map((face) => face.cluster_id ?? face.id)).size,
  });
  try {
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters: [],
          review_groups: [summary()],
          first_cluster: null,
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [summary()] }));
    await page.route(/\/api\/face-review-groups\/unknown_person\/faces(\?.*)?$/, (route) =>
      route.fulfill({
        json: { ...summary(), faces, assignment_library_id: libraryId },
      }),
    );
    await page.route("**/api/persons", (route) =>
      route.fulfill({
        json: [
          { id: 1, name: "Andrea" },
          { id: 2, name: "Zoe" },
        ],
      }),
    );
    await page.route("**/api/faces/batch", (route) => {
      const payload = route.request().postDataJSON();
      postBodies.push(payload);
      faces = faces.filter((face) => !payload.face_ids.includes(face.id));
      return route.fulfill({ json: { status: "ok", cluster_id: 999 } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen/kategorie/unknown_person`);
    const assignmentDialog = page.getByRole("dialog", { name: "Person zuweisen" });
    const assignment = assignmentDialog.getByRole("combobox", {
      name: "Person suchen oder neuen Namen eingeben",
    });
    const section = page.locator('[data-section-key="cluster-4102"]');
    await section.waitFor();
    assert.equal(
      await assignment.count(),
      0,
      "Archive initially allowed assigning a whole status queue",
    );
    const restore = page.getByRole("button", { name: /^Erneut prüfen/ });
    const assign = page.locator(".cluster-detail-topbar").getByRole("button", {
      name: "Person zuweisen",
      exact: true,
    });
    const selectFaces = page.getByRole("button", { name: "Gesichter auswählen", exact: true });
    assert.equal(await restore.count(), 0);

    await page.getByRole("button", { name: /^Gruppe 4102\b/ }).click();
    const selectGroup = page.getByRole("button", {
      name: "Ganze Gruppe auswählen (1 Gesicht)",
      exact: true,
    });
    assert.equal(await assignment.count(), 0, "Opening a group is not an action selection");
    await selectFaces.click();
    await page.getByRole("checkbox", { name: "Gesicht 41103 auswählen" }).press("Space");
    await assign.waitFor();
    await page.getByRole("checkbox", { name: "Gesicht 41103 auswählen" }).press("Space");
    await assign.waitFor({ state: "hidden" });
    assert.equal(await restore.count(), 0);
    await selectGroup.click();
    await assign.click();
    await page.getByText("Ganze Gruppe · 1 Gesicht", { exact: true }).waitFor();
    await assignment.fill("Andrea");
    const groupAssigned = page.waitForResponse("**/api/faces/batch");
    await assignmentDialog.getByRole("button", { name: "Person zuweisen", exact: true }).click();
    await groupAssigned;
    assert.deepEqual(postBodies[0], {
      action: "assign_person",
      face_ids: [41103],
      person_name: "Andrea",
      expected_target_person_id: 1,
      expected_faces: [
        { id: 41103, cluster_id: 4102, review_status: "unknown_person", person_name: null },
      ],
      expected_library_id: libraryId,
    });
    await section.waitFor({ state: "hidden" });
    await assignment.waitFor({ state: "hidden" });

    const ungrouped = page.locator('[data-section-key="ungrouped"]');
    await page.getByRole("button", { name: /^Einzelne Gesichter\b/ }).click();
    assert.equal(
      await assignment.count(),
      0,
      "Ungrouped archive faces cannot be an implicit group",
    );
    await selectFaces.click();
    await ungrouped.getByRole("button", { name: "Alle auswählen", exact: true }).click();
    await assign.click();
    await assignment.fill("Zoe");
    const selectionAssigned = page.waitForResponse("**/api/faces/batch");
    await assignmentDialog.getByRole("button", { name: "Person zuweisen", exact: true }).click();
    await selectionAssigned;
    assert.deepEqual(postBodies[1], {
      action: "assign_person",
      face_ids: [41104],
      person_name: "Zoe",
      expected_target_person_id: 2,
      expected_faces: [
        { id: 41104, cluster_id: null, review_status: "unknown_person", person_name: null },
      ],
      expected_library_id: libraryId,
    });
    assert.deepEqual(
      faces.map((face) => face.id),
      [41101, 41102],
    );
    await page.getByRole("button", { name: /^Gruppe 4101\b/ }).click();
    await selectFaces.click();
    await page
      .getByRole("button", { name: "Ganze Gruppe auswählen (2 Gesichter)", exact: true })
      .click();
    const groupRestored = page.waitForResponse("**/api/faces/batch");
    await page.getByRole("button", { name: "Erneut prüfen (2 Gesichter)", exact: true }).click();
    await groupRestored;
    assert.deepEqual(postBodies[2], {
      action: "restore_to_manual_review",
      face_ids: [41101, 41102],
      expected_library_id: libraryId,
      expected_faces: [41101, 41102].map((id) => ({
        id,
        cluster_id: 4101,
        review_status: "unknown_person",
        person_name: null,
      })),
    });
    await page.getByRole("button", { name: "Ohne Namen öffnen", exact: true }).click();
    await page.waitForURL("**/#/gesichter-pruefen/ohne-namen");
    console.log(
      "PASS archive assignment and restore: explicit group scope and exact guarded selections",
    );
  } finally {
    await page.close();
  }
  await mixedLibraryAssignment(browser, errors, newPage, webBase);
  await reviewRecoveryFlow(browser, errors, newPage, webBase);
  await pagedArchiveQueue(browser, errors, newPage, webBase);
};

/** „Aussortiert“ reads large queues in pages of 500 faces with the queue total (#317). */
async function pagedArchiveQueue(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  const total = 1200;
  const faces = Array.from({ length: total }, (_, index) => ({
    id: 50000 + index,
    image_id: 1 + index,
    cluster_id: 5001 + (index % 3),
    person_name: null,
    review_status: "unknown_person",
    bbox_x: 5,
    bbox_y: 5,
    bbox_w: 25,
    bbox_h: 25,
  }));
  const summary = {
    group_key: "unknown_person",
    label: "Unbekannte Personen",
    face_count: total,
    cluster_count: 3,
  };
  const pages = [];
  try {
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters: [],
          review_groups: [summary],
          first_cluster: null,
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [summary] }));
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>',
      }),
    );
    await page.route(/\/api\/face-review-groups\/unknown_person\/faces(\?.*)?$/, (route) => {
      const url = new URL(route.request().url());
      const limit = Number(url.searchParams.get("limit"));
      const offset = Number(url.searchParams.get("offset"));
      pages.push({ limit, offset });
      assert.ok(limit > 0 && limit <= 500, `Unpaged archive request: ${url.search}`);
      return route.fulfill({
        json: { ...summary, faces: faces.slice(offset, offset + limit), total, offset, limit },
      });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen/kategorie/unknown_person`);
    const categories = page.getByRole("group", { name: "Archivkategorien" });
    const count = categories.getByText("1.200", { exact: true });
    await count.waitFor();
    const categoryGeometry = await categories.evaluate((section) => {
      return [...section.querySelectorAll("button")].map((button) => {
        const label = button.firstElementChild;
        const count = button.lastElementChild;
        const range = document.createRange();
        range.selectNodeContents(count);
        const labelEnd = label.getBoundingClientRect().right;
        const countBox = count.getBoundingClientRect();
        return {
          lines: range.getClientRects().length,
          countFollowsLabel: labelEnd < countBox.left,
          rightEdge: Math.round(countBox.right),
        };
      });
    });
    assert.ok(categoryGeometry.every((row) => row.lines === 1 && row.countFollowsLabel));
    assert.equal(new Set(categoryGeometry.map((row) => row.rightEdge)).size, 1);
    await page.getByText("500 von 1.200 Gesichtern geladen", { exact: true }).waitFor();
    const more = page.getByRole("button", { name: /^Weitere \d+ Gesichter laden$/ });
    while (await more.count()) {
      await more.click().catch(() => undefined);
      await page.waitForTimeout(150);
    }
    await more.waitFor({ state: "detached" });
    assert.equal(await page.getByText(/von 1\.200 Gesichtern geladen/).count(), 0);
    assert.deepEqual(
      pages.map((item) => item.offset),
      [0, 500, 1000],
      "Archive pages were read twice or skipped",
    );
    console.log(
      "PASS archive paging: large queues load 500 faces at a time with the total and „Weitere Gesichter laden“",
    );
  } finally {
    await page.close();
  }
}

async function mixedLibraryAssignment(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  const clusters = [4201, 4202].map((id) => ({
    cluster_id: id,
    cluster_label: `Testgruppe ${id}`,
    person_name: null,
    face_count: 1,
  }));
  const details = clusters.map((cluster) => ({
    ...cluster,
    faces: [
      {
        id: cluster.cluster_id + 100,
        image_id: 1,
        cluster_id: cluster.cluster_id,
        review_status: "active",
        person_name: null,
        bbox_x: 5,
        bbox_y: 5,
        bbox_w: 25,
        bbox_h: 25,
      },
    ],
  }));
  let writes = 0;
  try {
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters,
          review_groups: [],
          first_cluster: details[0],
          assignment_library_id: "before-restore",
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: clusters }));
    await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/clusters/4201/faces", (route) =>
      route.fulfill({
        json: { ...details[0], assignment_library_id: "before-restore" },
      }),
    );
    await page.route("**/api/clusters/4202/faces", (route) =>
      route.fulfill({
        json: { ...details[1], assignment_library_id: "after-restore" },
      }),
    );
    await page.route("**/api/persons", (route) =>
      route.fulfill({ json: [{ id: 1, name: "Andrea" }] }),
    );
    await page.route("**/api/faces/batch", (route) => {
      writes += 1;
      return route.fulfill({ status: 409, json: { detail: "Unerwartete Zuweisungsanfrage" } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen/ohne-namen`);
    await page.getByRole("button", { name: "Gruppen auswählen", exact: true }).click();
    for (const cluster of clusters) {
      await page
        .locator(`.cluster-open-row[data-cluster-id="${cluster.cluster_id}"]`)
        .getByRole("checkbox")
        .check();
    }
    const selection = page.getByRole("region", { name: "Ausgewählte Gruppen" });
    await selection.getByText("2 Gruppen ausgewählt · 2 Gesichter", { exact: true }).waitFor();
    await page
      .getByRole("region", { name: "Ausgewählte Gruppen" })
      .getByRole("button", { name: "Person zuweisen", exact: true })
      .click();
    await page
      .getByRole("combobox", {
        name: "Person für die ausgewählten Gruppen suchen oder neuen Namen eingeben",
      })
      .fill("Andrea");
    await page
      .getByRole("dialog", { name: "Person zuweisen" })
      .getByRole("button", { name: "Person zuweisen", exact: true })
      .click();
    await page
      .getByRole("dialog", { name: "Person zuweisen" })
      .getByRole("alert")
      .filter({ hasText: "unterschiedlichen Bibliotheksständen" })
      .waitFor();
    assert.equal(writes, 0, "A mixed-library selection reached the mutation endpoint");
    console.log("PASS assignment epochs: a mixed-library selection cannot be submitted");
  } finally {
    await page.close();
  }
}

async function reviewRecoveryFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  const cluster = {
    cluster_id: 4301,
    cluster_label: "Beständige Gruppen-ID",
    person_name: null,
    face_count: 1,
  };
  const archive = {
    group_key: "not_face",
    label: "Keine Gesichter",
    face_count: 1,
    cluster_count: 1,
  };
  const makeFace = (id, clusterId, status) => ({
    id,
    image_id: 1,
    cluster_id: clusterId,
    person_name: null,
    review_status: status,
    bbox_x: 5,
    bbox_y: 5,
    bbox_w: 25,
    bbox_h: 25,
  });
  let library = "review-before-restore";
  let groupFaceId = 4302;
  const retryAllowed = (scope) =>
    page.evaluate((key) => Boolean(window.reviewTestRetries[key]), scope);
  const retry = async (button, scope) => {
    await button.evaluate(
      (element, key) =>
        element.addEventListener(
          "click",
          () => {
            window.reviewTestRetries[key] = true;
          },
          { once: true },
        ),
      scope,
    );
    await button.click();
  };
  try {
    await page.addInitScript(() => {
      window.reviewTestRetries = {};
      window.EventSource = class ReviewTestEvents extends EventTarget {
        static CONNECTING = 0;
        readyState = 1;
        constructor() {
          super();
          window.reviewTestEvents = this;
          setTimeout(() => this.onopen?.(), 0);
        }
        close() {
          this.readyState = 2;
        }
      };
    });
    await page.route("**/api/library-identity", (route) =>
      route.fulfill({ json: { library_id: library } }),
    );
    await page.route("**/api/clusters-overview", async (route) =>
      !(await retryAllowed("sidebar"))
        ? route.fulfill({ status: 503, json: {} })
        : route.fulfill({
            json: { clusters: [cluster], review_groups: [archive], first_cluster: null },
          }),
    );
    await page.route("**/api/clusters", async (route) =>
      !(await retryAllowed("sidebar"))
        ? route.fulfill({ status: 503, json: {} })
        : route.fulfill({ json: [cluster] }),
    );
    await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [archive] }));
    await page.route("**/api/clusters/4301/faces", async (route) =>
      !(await retryAllowed("group"))
        ? route.fulfill({ status: 503, json: {} })
        : route.fulfill({
            json: {
              ...cluster,
              faces: [makeFace(groupFaceId, cluster.cluster_id, "active")],
              assignment_library_id: library,
            },
          }),
    );
    await page.route(/\/api\/face-review-groups\/not_face\/faces(\?.*)?$/, async (route) =>
      !(await retryAllowed("archive"))
        ? route.fulfill({ status: 503, json: {} })
        : route.fulfill({
            json: {
              ...archive,
              faces: [makeFace(4309, null, "not_face")],
              assignment_library_id: library,
            },
          }),
    );
    let actualWrite;
    await page.route("**/api/faces/batch", (route) => {
      actualWrite = route.request().postDataJSON();
      return route.fulfill({ json: { status: "ok", updated_count: 1 } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen/ohne-namen`);
    await page
      .getByRole("alert")
      .filter({ hasText: "Die Gesichtsgruppen konnten nicht geladen werden" })
      .waitFor();
    assert.equal(
      await page.getByText("Keine offenen Gesichtsgruppen.", { exact: true }).count(),
      0,
    );
    await retry(
      page.getByRole("button", { name: "Gesichtsgruppen erneut laden", exact: true }),
      "sidebar",
    );
    const retryGroup = page.getByRole("button", { name: "Gesichter erneut laden", exact: true });
    await retryGroup.waitFor();
    await retry(retryGroup, "group");
    await page.getByRole("button", { name: "Originalfoto zu Gesicht 4302 öffnen" }).waitFor();

    await page.evaluate(() => {
      location.hash = "#/gesichter-pruefen/kategorie/not_face";
    });
    const retryArchive = page.getByRole("button", {
      name: "Archivgesichter erneut laden",
      exact: true,
    });
    await retryArchive.waitFor();
    assert.equal(
      await page.getByText("Keine Gesichtsgruppen in diesem Bereich.", { exact: true }).count(),
      0,
    );
    await retry(retryArchive, "archive");
    await page.getByRole("button", { name: "Originalfoto zu Gesicht 4309 öffnen" }).waitFor();

    await page.evaluate(() => {
      location.hash = "#/einstellungen/daten";
    });
    await page.locator('[data-workspace-page="settings"].page-pane--active').waitFor();
    library = "review-after-restore";
    groupFaceId = 4303;
    await page.evaluate((libraryId) => {
      window.reviewTestEvents.dispatchEvent(
        new MessageEvent("clusters", {
          data: JSON.stringify({ reason: "database_import", library_id: libraryId }),
        }),
      );
    }, library);
    await page.waitForFunction(
      (libraryId) => history.state?.faceManagerWorkspace?.libraryId === libraryId,
      library,
    );
    await page.evaluate(() => {
      location.hash = "#/gesichter-pruefen/ohne-namen";
    });
    await page.getByRole("button", { name: "Gesichter auswählen", exact: true }).click();
    await page.getByRole("checkbox", { name: "Gesicht 4303 auswählen" }).press("Space");
    assert.equal(await page.getByRole("checkbox", { name: "Gesicht 4302 auswählen" }).count(), 0);
    await page.getByRole("button", { name: "Weitere Gruppenaktionen", exact: true }).click();
    const removed = page.waitForResponse("**/api/faces/batch");
    await page
      .getByRole("button", { name: "Aus Gesichtsgruppe lösen (1 Gesicht)", exact: true })
      .click();
    await removed;
    assert.deepEqual(actualWrite, {
      action: "remove_from_cluster",
      cluster_id: 4301,
      face_ids: [4303],
      expected_library_id: library,
      expected_faces: [{ id: 4303, cluster_id: 4301, review_status: "active", person_name: null }],
    });
    console.log(
      "PASS review recovery: list and detail errors are retriable, hidden review cache clears on restore",
    );
  } finally {
    // Retry routes read page state; a background refresh can still be in flight on teardown.
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await page.close();
  }
}
