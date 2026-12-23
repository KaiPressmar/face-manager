const assert = require("node:assert/strict");
const guards = require("./browser-guards.cjs");

const reviewRoot = "#/gesichter-pruefen/person";
const libraryId = "person-profile-review-browser-fixture";
const portrait =
  '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';

const people = [
  {
    id: 1,
    name: "Anna Beispiel",
    clusterId: 31,
    faceId: 9101,
    caseId: "a".repeat(64),
    evidenceId: 9201,
  },
  {
    id: 2,
    name: "Ben Beispiel",
    clusterId: 42,
    faceId: 9102,
    caseId: "b".repeat(64),
    evidenceId: 9202,
  },
];

const profilePath = (person) => `${reviewRoot}/${person.id}`;
const suggestionsPath = (person) => `${profilePath(person)}/vorschlaege`;
const proposalPath = (person, clusterId = person.clusterId) =>
  `${suggestionsPath(person)}/gruppe/${clusterId}`;
const findingsPath = (person) => `${profilePath(person)}/zuordnungen`;
const casePath = (person) => `${findingsPath(person)}/hinweis/${person.caseId}`;

const proposal = (person) => ({
  cluster_id: person.clusterId,
  person_id: person.id,
  person_name: person.name,
  recommended: true,
  proposal_token: `profile-proposal-${person.id}`,
  face_ids: [person.faceId],
  preview_face_ids: [person.faceId],
  reference_face_ids: [],
  face_count: 1,
  support_count: 1,
});

const finding = (person) => ({
  id: person.caseId,
  kind: "outlier",
  reason_code: "unusual_cluster",
  person_id: person.id,
  person_name: person.name,
  faces: [
    {
      face_id: person.evidenceId,
      image_id: person.evidenceId,
      cluster_id: person.clusterId + 100,
      person_id: person.id,
      person_name: person.name,
      review_status: "active",
      assignment_origin: "automatic",
      filename: `${person.name.split(" ")[0]}-Hinweis.jpg`,
    },
  ],
  reference_face_ids: [],
});

module.exports = async function personProfileReviewFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 844, errors);
  const [anna, ben] = people;
  const accepted = new Set();
  const writes = [];
  const suggestionReads = [];
  const assignmentReads = [];
  const archive = {
    items: [],
    total: 0,
    has_more: false,
    checked_backups: 0,
    skipped_conflicts: 0,
    dismissed_count: 0,
    latest_batch: null,
  };

  try {
    await page.route(
      (url) => url.pathname === "/api/person-suggestions",
      (route) => {
        const { searchParams } = new URL(route.request().url());
        const personId = Number(searchParams.get("person_id"));
        suggestionReads.push({ personId, limit: searchParams.get("limit") });
        return route.fulfill({
          headers: {
            "X-Assignment-Library-Id": libraryId,
            "X-Person-Suggestions-Pending": "0",
            "X-Person-Suggestions-Reviewable": "1",
          },
          json: people
            .filter((person) => (!personId || person.id === personId) && !accepted.has(person.id))
            .map(proposal),
        });
      },
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/person-suggestions/accept", (route) => {
      const data = route.request().postDataJSON();
      writes.push(data);
      for (const assignment of data.assignments) accepted.add(assignment.person_id);
      return route.fulfill({ json: { status: "ok", accepted_count: data.assignments.length } });
    });
    await page.route(
      (url) => url.pathname === "/api/assignment-review",
      (route) => {
        const { searchParams } = new URL(route.request().url());
        const personId = Number(searchParams.get("person_id"));
        const person = people.find((item) => item.id === personId);
        assignmentReads.push({ personId, includeArchive: searchParams.get("include_archive") });
        const items = (person ? [person] : people).map(finding);
        if (personId === anna.id) {
          items.unshift({
            ...finding(anna),
            id: "c".repeat(64),
            kind: "same_photo",
            reason_code: undefined,
          });
        }
        return route.fulfill({
          json: {
            library_id: libraryId,
            items,
            total: items.length,
            has_more: false,
            complete: true,
            scanned_count: items.length,
            person: person ? { id: person.id, name: person.name } : null,
            face: null,
            history_available: true,
            history_blocked_reason: null,
            archive,
          },
        });
      },
    );
    await page.route(/\/api\/faces\/(?:910[12]|920[12])\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: portrait }),
    );

    const navigation = page.getByRole("navigation", { name: "Bereiche der Person" });
    const photos = navigation.getByRole("link", { name: "Fotos", exact: true });
    const corrections = navigation.getByRole("link", {
      name: "Zuordnungen prüfen",
      exact: true,
    });
    const chooseReviewTool = async (name) => {
      await navigation
        .getByRole("button", { name: "Weitere Prüfungen", exact: true })
        .press("Enter");
      await navigation
        .getByRole("group", { name: "Weitere Prüfungen" })
        .getByRole("button", { name, exact: true })
        .press("Enter");
    };
    const proposalRow = (person) =>
      page.locator("[data-proposal-open]").filter({ hasText: person.name.split(" ")[0] });
    const findingRow = (person) => page.locator(`[data-case-id="${person.caseId}"]`);
    const proposalDetail = page.getByRole("region", { name: "Gruppe prüfen", exact: true });

    await page.goto(`${webBase}/${profilePath(anna)}`);
    await photos.waitFor();
    assert.equal(await photos.getAttribute("aria-current"), "page");
    assert.ok(
      await navigation.evaluate((nav) => nav.scrollWidth <= nav.clientWidth + 1),
      "Person navigation overflowed at 390 px",
    );
    await guards.assertNoBrokenWords(
      page,
      'nav[aria-label="Bereiche der Person"] a',
      "Person profile tabs at 390 px",
    );
    await guards.assertNoHorizontalOverflow(page, {
      widths: [320, 390],
      context: "Person profile",
    });
    assert.equal(await proposalRow(anna).count(), 0);
    assert.equal(await findingRow(anna).count(), 0);

    const correctionPath = `${profilePath(anna)}/korrigieren`;
    await corrections.press("Enter");
    await page.waitForURL(`${webBase}/${correctionPath}`);
    assert.equal(await corrections.getAttribute("aria-current"), "page");
    await chooseReviewTool("Mögliche Fehler");
    await page.waitForURL(`${webBase}/${findingsPath(anna)}`);
    await findingRow(anna).press("Enter");
    await page.getByRole("heading", { name: /^Passt dieses Gesicht zur Person\?/ }).waitFor();
    await page.getByRole("button", { name: /Zu den Hinweisen/ }).press("Enter");
    await findingRow(anna).and(page.locator(":focus")).waitFor();
    assert.equal(await findingRow(ben).count(), 0);
    assert.equal(await corrections.getAttribute("aria-current"), "true");

    await chooseReviewTool("Passende Gesichter");
    await page.waitForURL(`${webBase}/${suggestionsPath(anna)}`);
    assert.equal(await proposalRow(ben).count(), 0);
    await proposalRow(anna).click();
    await page.waitForURL(`${webBase}/${proposalPath(anna)}`);
    await proposalDetail
      .getByRole("heading", { name: /^Gehören diese Gesichter zu „Anna/ })
      .waitFor();
    assert.equal(await corrections.getAttribute("aria-current"), "true");
    await proposalDetail
      .getByRole("button", { name: "1 ausgewähltes Gesicht zuordnen", exact: true })
      .click();
    await page.waitForURL(`${webBase}/${suggestionsPath(anna)}`);
    await proposalDetail.waitFor({ state: "hidden" });
    assert.deepEqual(writes, [
      {
        record_history: true,
        assignments: [
          {
            cluster_id: anna.clusterId,
            person_id: anna.id,
            proposal_token: proposal(anna).proposal_token,
            face_ids: [anna.faceId],
            scope: "detail",
          },
        ],
      },
    ]);

    await page.goto(`${webBase}/${proposalPath(anna, ben.clusterId)}`);
    await page.getByText("Dieser Vorschlag ist nicht mehr offen.", { exact: true }).waitFor();
    assert.equal(
      await proposalDetail.count(),
      0,
      "Another person’s proposal was opened using the wrong profile",
    );
    assert.equal(writes.length, 1);
    await page.goto(`${webBase}/${suggestionsPath(ben)}`);
    await proposalRow(ben).waitFor();
    assert.equal(await proposalRow(anna).count(), 0);
    await page.goto(`${webBase}/${findingsPath(ben)}`);
    await findingRow(ben).waitFor();
    assert.equal(await findingRow(anna).count(), 0);
    assert.ok(suggestionReads.some(({ personId }) => personId === anna.id));
    assert.ok(suggestionReads.some(({ personId }) => personId === ben.id));
    assert.ok(assignmentReads.some(({ personId }) => personId === anna.id));
    assert.ok(assignmentReads.some(({ personId }) => personId === ben.id));
    await page.goto(`${webBase}/${casePath(ben)}`);
    await page.getByRole("heading", { name: /^Passt dieses Gesicht zur Person\?/ }).waitFor();
    console.log(
      "PASS profile review: both scoped sections, exact links, Back, confirmation and foreign proposal guard",
    );
  } finally {
    await page.close();
  }
  await waitingBoxes(browser, errors, newPage, webBase);
  await declinedProposals(browser, errors, newPage, webBase);
  await guessedCore(browser, errors, newPage, webBase);
};

/**
 * „Unsicherste zuerst“ while the outliers are still ranked, and a person whose typical faces are only a guess:
 * nothing of Dora is confirmed, the larger group is someone else (#294-7), and a split-off part of one group has
 * a negative id (#294-6). „Das ist Dora“ confirms twelve central faces through the reference endpoint.
 */
async function guessedCore(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1024, 900, errors);
  const dora = { id: 1, name: "Dora" };
  const face = (id, extra = {}) => ({
    face_id: id,
    image_id: id,
    cluster_id: 61,
    provenance: "automatic",
    is_manual: false,
    is_confirmed: false,
    can_confirm: true,
    ...extra,
  });
  // The right group: 14 faces, the second is ruled out for Dora and must never be confirmed.
  const right = Array.from({ length: 14 }, (_, index) =>
    face(9300 + index, index === 1 ? { can_confirm: false } : {}),
  );
  const core = {
    face_count: 9,
    confirmed: false,
    confirmed_face_count: 0,
    preview_faces: Array.from({ length: 9 }, (_, index) => face(9400 + index, { cluster_id: 62 })),
  };
  const group = (faces, extra = {}) => ({
    group_id: 61,
    cluster_ids: [61],
    face_count: faces.length,
    face_ids: faces.map((item) => item.face_id),
    faces,
    preview_face_ids: faces.slice(0, 6).map((item) => item.face_id),
    distance_to_core: 0.84,
    core_face_count: 9,
    larger_than_core: faces.length > 9,
    nearest_other_person_id: null,
    nearest_other_person_name: null,
    suggested_person_id: null,
    suggested_person_name: null,
    contains_confirmed: false,
    confirmed_face_count: 0,
    contains_manual: false,
    manual_face_count: 0,
    reason: "Gruppe passt nicht zu den übrigen Gesichtern",
    reason_code: "foreign_group",
    ...extra,
  });
  const mixed = group(
    [
      face(9500, { cluster_id: 63 }),
      face(9501, { cluster_id: 63 }),
      face(9502, { cluster_id: 63 }),
    ],
    { group_id: -9501, cluster_ids: [63], larger_than_core: false },
  );
  let outliersReady = false;
  let confirmed = false;
  const writes = [];
  try {
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: portrait }),
    );
    await page.route(/\/api\/persons\/1\/outliers\?/, (route) =>
      route.fulfill({
        json: {
          person_id: dora.id,
          person_name: dora.name,
          library_id: libraryId,
          generation: 4,
          pending: false,
          outliers_pending: !outliersReady,
          core_confirmed: confirmed,
          total: outliersReady ? 1 : 0,
          offset: 0,
          limit: 50,
          foreign_group_count: 2,
          foreign_face_count: 17,
          items: outliersReady
            ? [
                {
                  face_id: 9600,
                  image_id: 9600,
                  cluster_id: 62,
                  score: 0.3,
                  reason: "Weit vom typischen Aussehen",
                  reason_code: "atypical",
                  suggested_person_id: null,
                  suggested_person_name: null,
                  related_person_id: null,
                  provenance: "automatic",
                  is_manual: false,
                  is_confirmed: false,
                },
              ]
            : [],
        },
      }),
    );
    await page.route(/\/api\/persons\/1\/outlier-groups$/, (route) =>
      route.fulfill({
        json: {
          person_id: dora.id,
          person_name: dora.name,
          library_id: libraryId,
          generation: 4,
          pending: false,
          outliers_pending: !outliersReady,
          core: confirmed ? { ...core, confirmed: true } : core,
          items: confirmed ? [mixed] : [group(right), mixed],
        },
      }),
    );
    await page.route("**/api/assignment-review/references", (route) => {
      writes.push(route.request().postDataJSON());
      confirmed = true;
      return route.fulfill({
        json: { updated_count: writes.at(-1).face_ids.length, history_action: null },
      });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen/person/${dora.id}/zuordnungen/auffaelligste`);
    const view = page.locator(".person-outliers");
    await view
      .getByRole("status")
      .filter({ hasText: "Die Reihenfolge wird noch berechnet …" })
      .waitFor();
    // The flagged groups are published with the proposals and show at once.
    await view.getByRole("heading", { name: "Auffällige Gruppen", exact: true }).waitFor();
    const hint = view
      .getByRole("note")
      .filter({ hasText: "Für Dora ist noch kein Gesicht als Referenz bestätigt." });
    await hint.waitFor();
    assert.match(
      await hint.innerText(),
      /Als typisch gilt deshalb die größte Gruppe \(9 Gesichter, Beispiele unten\)\. .*„Das ist Dora“\./,
    );
    assert.equal(
      await view.locator(".person-outliers__core[data-emphasised]").count(),
      1,
      "A larger group does not emphasise the hint",
    );
    await view.getByRole("region", { name: "Als typisch verwendet" }).waitFor();
    assert.equal(
      await view.locator(".person-outliers__group").count(),
      2,
      "The split-off part of a group is missing",
    );
    await view.getByText(GROUP_SIZE_HINT).waitFor();

    outliersReady = true; // The view looks again while the ranking is pending.
    await view.locator('[data-face-id="9600"]').waitFor({ timeout: 12000 });
    assert.equal(await view.getByText("Die Reihenfolge wird noch berechnet …").count(), 0);

    const shortcuts = view.getByRole("button", { name: "Tastenkürzel", exact: true });
    await shortcuts.scrollIntoViewIfNeeded();
    const galleryGrid = view.getByRole("list", { name: "Gesichter, unsicherste zuerst" });
    const firstCandidate = galleryGrid.getByRole("checkbox", {
      name: "Gesicht 9600 auswählen",
    });
    assert.equal(
      await galleryGrid.getByRole("button", { name: "Kein Gesicht", exact: true }).count(),
      0,
    );
    await firstCandidate.check();
    const selectedTools = view.getByRole("toolbar", { name: "Auswahl und Sammelaktionen" });
    await selectedTools.getByRole("status").filter({ hasText: "1 Gesicht ausgewählt" }).waitFor();
    await selectedTools
      .getByRole("button", { name: "Weitere Aktionen für die Auswahl" })
      .press("Enter");
    await selectedTools.getByRole("button", { name: "Kein Gesicht", exact: true }).waitFor();
    await page.keyboard.press("Escape");
    await selectedTools.getByRole("button", { name: "Auswahl aufheben", exact: true }).click();
    assert.equal(await firstCandidate.isChecked(), false);
    const inspectGroup = view
      .getByRole("button", { name: "Gesichter ansehen", exact: true })
      .first();
    await inspectGroup.press("Enter");
    const groupDialog = view.getByRole("dialog", { name: "Gesichter der Gruppe prüfen" });
    await groupDialog.waitFor();
    await page.keyboard.press("Escape");
    await inspectGroup.and(page.locator(":focus")).waitFor();
    const multiSelect = selectedTools.getByRole("button", { name: "Mehrfachauswahl" });
    await multiSelect.focus();
    const beforeMultiSelect = await galleryGrid.boundingBox();
    await multiSelect.press("Enter");
    await selectedTools
      .getByRole("button", { name: "Automatisch zugeordnete auswählen" })
      .waitFor();
    assert.deepEqual(
      await galleryGrid.boundingBox(),
      beforeMultiSelect,
      "Selection tools moved the face grid",
    );
    await page.keyboard.press("Escape");
    await multiSelect.and(page.locator(":focus")).waitFor();
    await shortcuts.focus();
    const beforeShortcuts = await galleryGrid.boundingBox();
    await shortcuts.press("Enter");
    const shortcutsDialog = view.getByRole("dialog", { name: "Tastenkürzel", exact: true });
    await shortcutsDialog.getByText("Originalfoto öffnen", { exact: true }).waitFor();
    assert.deepEqual(await galleryGrid.boundingBox(), beforeShortcuts, "Help moved the face grid");
    await page.keyboard.press("Escape");
    await shortcutsDialog.waitFor({ state: "hidden" });
    await shortcuts.and(page.locator(":focus")).waitFor();

    const confirm = view.getByRole("button", {
      name: "Das ist Dora: 12 Gesichter dieser Gruppe als Referenz bestätigen",
      exact: true,
    });
    assert.equal(await confirm.innerText(), "Das ist Dora");
    await confirm.focus();
    await page.keyboard.press("Enter");
    await view
      .getByRole("status")
      .filter({
        hasText: "12 Gesichter als Referenz bestätigt. Die Einordnung wird neu berechnet …",
      })
      .waitFor();
    const expectedIds = right
      .filter((item) => item.can_confirm)
      .slice(0, 12)
      .map((item) => item.face_id);
    assert.deepEqual(writes, [
      {
        library_id: libraryId,
        person_id: dora.id,
        face_ids: expectedIds,
        trusted: true,
        expected_faces: expectedIds.map((id) => ({
          id,
          cluster_id: 61,
          review_status: "active",
          person_name: "Dora",
          assignment_origin: "automatic",
          is_trusted: false,
        })),
      },
    ]);
    // Once a face is confirmed the core is no guess: the hint and the buttons go away.
    await hint.waitFor({ state: "detached" });
    assert.equal(await view.getByRole("button", { name: /^Das ist Dora/ }).count(), 0);
    await guards.assertNoHorizontalOverflow(page, {
      widths: [320, 390],
      context: "Outlier view with a guessed core",
    });
    console.log(
      "PASS profile review: pending outliers, guessed core hint and „Das ist …“ confirm central faces",
    );
  } finally {
    await page.close();
  }
}

const GROUP_SIZE_HINT = "Diese Gruppe ist größer als der Rest – prüfe, welche Seite richtig ist.";

/** Review routes distinguish a pending check from an empty result and retain earlier suggestions. */
async function waitingBoxes(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1024, 800, errors);
  const [anna, ben] = people;
  try {
    // Anna has an earlier suggestion and a newer check is pending; Ben has nothing yet and his check is pending.
    await page.route(
      (url) => url.pathname === "/api/person-suggestions",
      (route) => {
        const personId = Number(new URL(route.request().url()).searchParams.get("person_id"));
        return route.fulfill({
          headers: {
            "X-Assignment-Library-Id": libraryId,
            "X-Person-Suggestions-Pending": "1",
            "X-Person-Suggestions-Reviewable": "1",
          },
          json: personId === anna.id ? [proposal(anna)] : [],
        });
      },
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(
      (url) => url.pathname === "/api/assignment-review",
      (route) =>
        route.fulfill({
          json: {
            library_id: libraryId,
            items: [],
            total: 0,
            has_more: false,
            complete: false,
            scanned_count: 0,
            person: null,
            face: null,
            history_available: true,
            history_blocked_reason: null,
            archive: {
              items: [],
              total: 0,
              has_more: false,
              checked_backups: 0,
              skipped_conflicts: 0,
              dismissed_count: 0,
              latest_batch: null,
            },
            background_status: { pending: true, checked_faces: 0, suggestions: 0, complete: false },
          },
        }),
    );
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: portrait }),
    );
    await page.goto(`${webBase}/${findingsPath(ben)}`);
    const findings = page.locator(".assignment-review");
    await findings.getByText("Sobald Hinweise gefunden werden, erscheinen sie hier.").waitFor();
    assert.equal(
      await findings.getByText("Für diese Auswahl gibt es derzeit nichts zu prüfen.").count(),
      0,
      "A pending review was presented as an empty result",
    );

    await page.goto(`${webBase}/${suggestionsPath(anna)}`);
    const earlier = page.locator("[data-proposal-open]").first();
    await earlier.waitFor();
    await page
      .getByRole("status")
      .filter({
        hasText: "Vorschläge werden aktualisiert. Vorhandene Vorschläge kannst du weiter prüfen.",
      })
      .waitFor({ timeout: 6000 });
    assert.equal(
      await earlier.isVisible(),
      true,
      "The earlier suggestion disappeared while the check ran",
    );
    console.log("PASS profile review: pending checks remain distinct and keep earlier suggestions");
  } finally {
    await page.close();
  }
}

/** Declined faces can be proposed again from a person's suggestions. */
async function declinedProposals(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1024, 800, errors);
  const [anna] = people;
  let declined = [
    { face_id: 9101, dismissed_at: "2026-12-10 10:00:00" },
    { face_id: 9102, dismissed_at: "2026-12-09 10:00:00" },
  ];
  const restores = [];
  try {
    await page.route(
      (url) => url.pathname === "/api/person-suggestions",
      (route) =>
        route.fulfill({
          headers: { "X-Person-Suggestions-Pending": "0", "X-Person-Suggestions-Reviewable": "1" },
          json: [],
        }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: portrait }),
    );
    await page.route(/\/api\/person-batch-suggestions\/dismissals\?/, (route) => {
      const params = new URL(route.request().url()).searchParams;
      assert.equal(params.get("person_id"), String(anna.id));
      return route.fulfill({
        json: {
          person_id: anna.id,
          person_name: anna.name,
          total: declined.length,
          offset: 0,
          limit: 48,
          items: declined,
        },
      });
    });
    await page.route("**/api/person-batch-suggestions/dismiss", (route) => {
      assert.equal(route.request().method(), "DELETE");
      const body = route.request().postDataJSON();
      restores.push(body);
      declined = declined.filter((item) => !body.face_ids.includes(item.face_id));
      return route.fulfill({ json: { status: "ok", restored_count: body.face_ids.length } });
    });
    await page.goto(`${webBase}/${profilePath(anna)}/vorschlaege`);
    const box = page.locator(".person-dismissals");
    const summary = box.getByText("Abgelehnte Vorschläge (2)", { exact: true });
    await summary.click();
    await box.getByText(/Hier kannst du die Entscheidung aufheben/).waitFor();
    await box.getByRole("button", { name: "Gesicht 1 wieder vorschlagen", exact: true }).click();
    await box
      .getByRole("status")
      .filter({ hasText: /1 Gesicht wird .* wieder vorgeschlagen/ })
      .waitFor();
    assert.deepEqual(restores, [{ person_id: anna.id, face_ids: [9101] }]);
    await box.getByText("Abgelehnte Vorschläge (1)", { exact: true }).waitFor();
    await box.getByRole("button", { name: /^Alle 1 Gesicht wieder vorschlagen$/ }).click();
    assert.deepEqual(restores.at(-1), { person_id: anna.id, face_ids: [9102] });
    // With nothing left to review the box says so once and then goes away with the next reload of the profile.
    await box.getByRole("status").filter({ hasText: "wieder vorgeschlagen" }).waitFor();
    console.log(
      "PASS profile review: declined batch suggestions are listed and can be proposed again",
    );
  } finally {
    await page.close();
  }
}
