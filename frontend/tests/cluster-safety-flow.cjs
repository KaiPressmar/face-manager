const assert = require("node:assert/strict");

const libraryId = "cluster-safety-test";
const group = (id, name) => ({
  cluster_id: id,
  cluster_label: "Gruppe " + id,
  person_name: name,
  face_count: 1,
});
const crop =
  '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><rect width="40" height="40" fill="#456"/></svg>';

async function guardedLegacyManagement(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  const anna = {
    id: 1,
    name: "Anna Beispiel",
    photo_count: 1,
    representative_face_id: null,
    assignment_library_id: libraryId,
  };
  const ben = { id: 2, name: "Ben Beispiel" };
  const assigned = group(31, anna.name);
  const unnamed = group(32, null);
  const groups = [assigned, unnamed];
  const writes = [];
  try {
    const clusterDetails = ({ cluster_id, person_name, ...item }) => ({
      ...item,
      cluster_id,
      person_name,
      assignment_library_id: libraryId,
      faces: [
        {
          id: cluster_id,
          image_id: 1,
          cluster_id,
          person_name,
          review_status: "active",
          bbox_x: 5,
          bbox_y: 5,
          bbox_w: 25,
          bbox_h: 25,
        },
      ],
    });
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters: groups,
          review_groups: [],
          first_cluster: clusterDetails(assigned),
          assignment_library_id: libraryId,
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: groups }));
    await page.route(/\/api\/clusters\/3[12]\/faces$/, (route) => {
      const id = Number(new URL(route.request().url()).pathname.split("/")[3]);
      return route.fulfill({ json: clusterDetails(groups.find((item) => item.cluster_id === id)) });
    });
    await page.route("**/api/persons", (route) => route.fulfill({ json: [anna, ben] }));
    await page.route("**/api/person-directory/1", (route) => route.fulfill({ json: anna }));
    await page.route("**/api/persons/1", (route) => {
      writes.push(route.request().postDataJSON());
      return route.fulfill({ json: { person_id: ben.id } });
    });
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) => route.fulfill({ json: [] }));
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/faces/batch", (route) =>
      route.fulfill({ json: { cluster_id: unnamed.cluster_id } }),
    );

    await page.goto(webBase + "/#/gesichter-pruefen/gruppe/31");
    await page.getByRole("button", { name: "Person bearbeiten", exact: true }).click();
    const management = page.getByRole("dialog", { name: "Person verwalten", exact: true });
    await management.getByRole("button", { name: "Ändern", exact: true }).click();
    await management
      .getByRole("textbox", { name: "Vollständiger Name", exact: true })
      .fill(ben.name);
    await management.getByRole("button", { name: "Zusammenführung prüfen", exact: true }).click();
    assert.deepEqual(
      writes,
      [],
      "Entering an existing name sent an unconfirmed whole-profile write",
    );
    const confirmation = page.getByRole("dialog", { name: "Personen zusammenführen", exact: true });
    await confirmation.getByText(/Alle zugeordneten Gesichter wechseln/).waitFor();
    await confirmation
      .getByRole("button", { name: "Personen zusammenführen", exact: true })
      .click();
    await confirmation.waitFor({ state: "hidden" });
    assert.deepEqual(writes, [
      {
        name: ben.name,
        expected_target_person_id: ben.id,
        expected_library_id: libraryId,
        expected_source_name: anna.name,
      },
    ]);

    await page.goto(webBase + "/#/gesichter-pruefen/gruppe/32");
    const face = page.getByRole("checkbox", { name: "Gesicht 32 auswählen", exact: true });
    await face.check();
    await page.getByRole("button", { name: /^Ohne Namen / }).click();
    assert.ok(await face.isChecked(), "Clicking the active work area discarded the face selection");
    await page
      .locator(".cluster-detail-topbar")
      .getByRole("button", { name: "Person zuweisen", exact: true })
      .click();
    const person = page.getByRole("combobox", {
      name: "Person suchen oder neuen Namen eingeben",
      exact: true,
    });
    await person.fill(ben.name);
    await page.getByText("Vorhandenes Profil „Ben Beispiel“ verwenden.", { exact: true }).waitFor();
    await person.fill("Neue Testperson");
    await page
      .getByText("Kein vorhandenes Profil mit diesem Namen gefunden.", { exact: true })
      .waitFor();
    await page
      .getByRole("button", {
        name: "„Neue Testperson“ anlegen und 1 Gesicht zuordnen",
        exact: true,
      })
      .click();
    await page
      .getByRole("button", { name: "Weitere passende Gesichter prüfen", exact: true })
      .click();
    await page.waitForURL("**/#/gesichter-pruefen/vorschlaege");
    console.log(
      "PASS clustering safety: guarded whole-profile merger and explicit first-naming follow-up",
    );
  } finally {
    await page.close();
  }
}

async function acceptedProposalUndo(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 740, errors);
  const proposal = {
    cluster_id: 3,
    person_id: 1,
    person_name: "Anna Beispiel",
    confidence: 0.9,
    best_distance: 0.15,
    runner_up_margin: 0.35,
    support_count: 1,
    face_count: 1,
    support_ratio: 1,
    recommended: true,
    proposal_token: "undoable-suggestion",
    face_ids: [17501],
    preview_face_ids: [17501],
    reference_face_ids: [],
  };
  const acceptedAction = {
    id: "saved-proposal",
    action: "accept_person_suggestions",
    face_count: 1,
    person_name: null,
    created_at: "2026-10-01T12:00:00Z",
    undone: false,
  };
  const writes = [];
  let accepted = false;
  try {
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({ json: accepted ? [] : [proposal] }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/17501\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: crop }),
    );
    await page.route("**/api/person-suggestions/accept", (route) => {
      writes.push(route.request().postDataJSON());
      accepted = true;
      return route.fulfill({ json: { accepted_count: 1, history_action: acceptedAction } });
    });
    const history = () => ({
      library_id: libraryId,
      revision: accepted ? 1 : 2,
      undo: accepted ? acceptedAction : null,
      redo: null,
      entries: accepted ? [acceptedAction] : [],
    });
    await page.route("**/api/faces/action-history", (route) => route.fulfill({ json: history() }));
    await page.route("**/api/faces/action-history/undo", (route) => {
      writes.push(route.request().postDataJSON());
      accepted = false;
      return route.fulfill({
        json: { action: { ...acceptedAction, undone: true }, history: history() },
      });
    });
    await page.goto(webBase + "/#/gesichter-pruefen/vorschlaege/person/3");
    await page
      .getByRole("button", { name: "1 ausgewähltes Gesicht zuordnen", exact: true })
      .click();
    await page.getByRole("button", { name: "Rückgängig", exact: true }).click();
    await page
      .getByRole("status")
      .filter({ hasText: "Rückgängig gemacht: 1 Gesicht aus bestätigten Vorschlägen zugeordnet." })
      .waitFor();
    await page
      .getByRole("button", { name: "Vorschlag für Anna Beispiel prüfen", exact: true })
      .waitFor();
    assert.deepEqual(writes, [
      {
        assignments: [
          {
            cluster_id: 3,
            person_id: 1,
            proposal_token: proposal.proposal_token,
            face_ids: [17501],
            scope: "detail",
          },
        ],
        record_history: true,
      },
      { action_id: acceptedAction.id, revision: 1, library_id: libraryId },
    ]);
    console.log(
      "PASS clustering safety: recorded proposal acceptance can be undone in compact view",
    );
  } finally {
    await page.close();
  }
}

async function generalReviewEntry(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  try {
    const unnamed = group(32, null);
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters: [unnamed],
          review_groups: [],
          first_cluster: null,
          assignment_library_id: libraryId,
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: [unnamed] }));
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) => route.fulfill({ json: [] }));
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.goto(`${webBase}/#/gesichter-pruefen`);
    await page
      .getByRole("button", { name: /^Ohne Namen / })
      .and(page.locator('[aria-current="page"]'))
      .waitFor();
    assert.equal(new URL(page.url()).hash, "#/gesichter-pruefen");
    await page.goto(`${webBase}/#/gesichter-pruefen/vorschlaege`);
    await page
      .getByRole("button", { name: /^Vorschläge / })
      .and(page.locator('[aria-current="page"]'))
      .waitFor();
    assert.equal(new URL(page.url()).hash, "#/gesichter-pruefen/vorschlaege");
  } finally {
    await page.close();
  }
}

/**
 * „Ohne Namen“ stacks every unnamed group. The header (title, „Ganze Gruppe auswählen“, actions) acts on
 * the selected group, so the stack must show that group whenever the selection moves on its own: after
 * an assignment continues with the next group and after the order changes (P2-01, P2-09).
 */
async function openStackFollowsSelection(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  const sizes = [30, 12, 28, 14, 26, 16, 24, 18, 22, 20];
  let groups = [
    group(40, "Anna Beispiel"),
    ...sizes.map((size, index) => ({ ...group(41 + index, null), face_count: size })),
  ];
  const anna = { id: 1, name: "Anna Beispiel" };
  const ben = { id: 2, name: "Ben Beispiel" };
  const writes = [];
  let history = { library_id: libraryId, revision: 1, undo: null, redo: null, entries: [] };
  const makeFace = (id, clusterId) => ({
    id,
    image_id: id,
    cluster_id: clusterId,
    person_name: null,
    review_status: "active",
    bbox_x: 5,
    bbox_y: 5,
    bbox_w: 25,
    bbox_h: 25,
  });
  const header = page.locator(".cluster-detail-topbar");
  const wholeGroup = header.locator("[data-select-whole-group]");
  const person = page.getByRole("combobox", {
    name: "Person suchen oder neuen Namen eingeben",
    exact: true,
  });
  /** Title of the header, the highlighted card and the card at the top of the visible stack. */
  const shownGroups = () =>
    page.evaluate(() => {
      const content = document.querySelector(".cluster-detail-layout__content");
      const overflow = getComputedStyle(content).overflowY;
      const scroller =
        overflow === "auto" || overflow === "scroll" ? content : content.closest(".page-content");
      const view = scroller.getBoundingClientRect();
      const top = Math.max(view.top, content.getBoundingClientRect().top);
      const cards = [...document.querySelectorAll(".cluster-group-card")];
      const visible = cards.find((card) => card.getBoundingClientRect().bottom > top + 40);
      return {
        header: document.querySelector(".cluster-detail-topbar__entity strong")?.textContent,
        active: document.querySelector(".cluster-group-card--active")?.getAttribute("aria-label"),
        visible: visible?.getAttribute("aria-label"),
      };
    });
  const expectShown = async (label, reason) => {
    await page
      .waitForFunction((expected) => {
        const active = document.querySelector(".cluster-group-card--active");
        return (
          document.querySelector(".cluster-detail-topbar__entity strong")?.textContent ===
            expected &&
          active?.getAttribute("aria-label") === expected &&
          active.querySelector('input[type="checkbox"]')
        );
      }, label)
      .catch(async (error) => {
        assert.fail(
          `${reason}: ${JSON.stringify(await shownGroups())} (${error.message.split("\n")[0]})`,
        );
      });
    // Scrolling happens two frames after the faces arrived.
    await page.waitForTimeout(250);
    assert.deepEqual(await shownGroups(), { header: label, active: label, visible: label }, reason);
  };
  try {
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters: groups,
          review_groups: [],
          first_cluster: null,
          assignment_library_id: libraryId,
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: groups }));
    await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/clusters\/\d+\/faces$/, (route) => {
      const id = Number(new URL(route.request().url()).pathname.split("/")[3]);
      const summary = groups.find((item) => item.cluster_id === id);
      if (!summary) return route.fulfill({ status: 404, json: { detail: "not found" } });
      return route.fulfill({
        json: {
          ...summary,
          assignment_library_id: libraryId,
          faces: Array.from({ length: summary.face_count }, (_, index) =>
            makeFace(id * 100 + index, id),
          ),
        },
      });
    });
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: crop }),
    );
    await page.route("**/api/persons", (route) => route.fulfill({ json: [anna, ben] }));
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) => route.fulfill({ json: [] }));
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/action-history(\?.*)?$/, (route) =>
      route.fulfill({ json: history }),
    );
    await page.route("**/api/faces/action-history/undo", (route) => {
      const payload = route.request().postDataJSON();
      writes.push(payload);
      const undone = { ...history.undo, undone: true };
      groups = [...groups, removed.pop()].sort((left, right) => left.cluster_id - right.cluster_id);
      history = {
        ...history,
        revision: history.revision + 1,
        undo: null,
        redo: undone,
        entries: [undone],
      };
      return route.fulfill({ json: { action: undone, history } });
    });
    const removed = [];
    await page.route("**/api/faces/batch", (route) => {
      const payload = route.request().postDataJSON();
      writes.push(payload);
      const clusterId = Math.floor(payload.face_ids[0] / 100);
      removed.push(groups.find((item) => item.cluster_id === clusterId));
      groups = groups.filter((item) => item.cluster_id !== clusterId);
      const action = {
        id: `assign-${clusterId}`,
        action: "assign_person",
        face_count: payload.face_ids.length,
        person_name: payload.person_name,
        created_at: "2026-10-01T12:00:00Z",
        undone: false,
      };
      history = {
        ...history,
        revision: history.revision + 1,
        undo: action,
        entries: [action, ...history.entries],
      };
      return route.fulfill({
        json: {
          status: "ok",
          cluster_id: 40,
          updated_count: payload.face_ids.length,
          history_action: action,
        },
      });
    });

    await page.goto(webBase + "/#/gesichter-pruefen/gruppe/44");
    await expectShown("Gruppe 44", "Opening a group from the list did not show it");
    const moreActions = header.getByRole("button", {
      name: "Weitere Gruppenaktionen",
      exact: true,
    });
    await moreActions.click();
    await wholeGroup.click();
    const assignmentEntry = header.getByRole("button", { name: "Person zuweisen", exact: true });
    await assignmentEntry.and(page.locator(":focus")).waitFor();
    await assignmentEntry.press("Enter");
    await person.and(page.locator(":focus")).waitFor();
    // Enter takes the only matching person into the field, the next Enter assigns; Enter never creates one.
    await person.fill("Ben");
    await page.getByText("1 passende Person – Enter übernimmt sie.", { exact: true }).waitFor();
    await person.press("Enter");
    await page.getByText("Vorhandenes Profil „Ben Beispiel“ verwenden.", { exact: true }).waitFor();
    assert.equal(await person.inputValue(), "Ben Beispiel");
    assert.equal(writes.length, 0, "Enter on a partial name assigned before the person was shown");
    await person.press("Enter");
    await expectShown(
      "Gruppe 45",
      "After an assignment the stack showed another group than the header",
    );
    assert.equal(writes.length, 1);
    assert.equal(writes[0].person_name, "Ben Beispiel");
    assert.deepEqual(
      writes[0].face_ids,
      Array.from({ length: 14 }, (_, index) => 4400 + index),
    );
    // Keyboard work continues in the next group instead of at the page start.
    await assignmentEntry.and(page.locator(":focus")).waitFor();
    await moreActions.click();
    assert.match(await wholeGroup.textContent(), /^Ganze Gruppe auswählen \(26 Gesichter\)$/);
    await page.keyboard.press("Escape");

    // The notice offers the change history's undo for exactly this assignment.
    const notice = page
      .locator(".review-workflow-feedback")
      .filter({ hasText: "14 Gesichter „Ben Beispiel“ zugeordnet." });
    const undo = notice.getByRole("button", { name: "Zuordnung rückgängig", exact: true });
    assert.equal(await undo.getAttribute("aria-keyshortcuts"), "Control+Z");
    assert.match((await undo.getAttribute("title")) || "", /Strg\+Z/);
    await undo.click();
    await page
      .getByRole("status")
      .filter({ hasText: "Rückgängig gemacht: 14 Gesichter „Ben Beispiel“ zugeordnet." })
      .waitFor();
    assert.deepEqual(writes[1], { library_id: libraryId, revision: 2, action_id: "assign-44" });
    await page
      .getByRole("button", { name: /^Gruppe 44 / })
      .first()
      .waitFor();
    // The history moves focus in the next animation frame after its notice renders.
    await page
      .waitForFunction(
        () => document.activeElement && document.activeElement.localName !== "body",
        null,
        { timeout: 2000 },
      )
      .catch(() => assert.fail("Undo from the notice dropped focus"));

    await page
      .getByRole("complementary", { name: "Gesichtsgruppen und Suche" })
      .getByRole("button", { name: /^Filter/ })
      .click();
    await page.getByRole("combobox", { name: "Reihenfolge", exact: true }).selectOption("smallest");
    await expectShown("Gruppe 45", "After sorting the stack showed another group than the header");
    await page.getByRole("combobox", { name: "Größe", exact: true }).selectOption("2-3");
    await page.getByRole("combobox", { name: "Größe", exact: true }).selectOption("11+");
    await expectShown(
      "Gruppe 42",
      "After filtering by size the stack showed another group than the header",
    );
    console.log(
      "PASS clustering safety: header and visible group stay the same after assigning and sorting",
    );
  } finally {
    await page.close();
  }
}

/**
 * While Pro Person is computing, „Einzelne Gruppen“ is usable. Once the person works there, the finished
 * Pro Person view must not replace the list under the pointer; it only offers itself (P1-02).
 */
async function suggestionModeStaysWhileInUse(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  let batchReady = false;
  let announce = false;
  const anna = { id: 1, name: "Anna Beispiel" };
  const entry = {
    person_id: anna.id,
    person_name: anna.name,
    token: "1.1.only",
    face_count: 2,
    group_count: 1,
    group_offset: 0,
    groups: [
      {
        cluster_id: 61,
        face_ids: [6101, 6102],
        face_confidences: [0.9, 0.9],
        preview_face_ids: [6101, 6102],
        face_count: 2,
        confidence: 0.9,
        min_confidence: 0.85,
        best_distance: 0.3,
        min_votes: 3,
        min_margin: 0.1,
      },
    ],
  };
  try {
    await page.route("**/api/persons", (route) => route.fulfill({ json: [anna] }));
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({
        headers: { "X-Person-Suggestions-Pending": "0", "X-Person-Suggestions-Reviewable": "1" },
        json: [
          {
            cluster_id: 62,
            person_id: anna.id,
            person_name: anna.name,
            recommended: true,
            confidence: 0.9,
            proposal_token: "groups-proposal",
            face_ids: [6201],
            preview_face_ids: [6201],
            reference_face_ids: [],
            face_count: 1,
            support_count: 1,
          },
        ],
      }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: crop }),
    );
    await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, (route) =>
      route.fulfill({
        json: batchReady
          ? {
              library_id: libraryId,
              generation: 2,
              pending: false,
              reviewable: true,
              total: 1,
              offset: 0,
              limit: 10,
              items: [entry],
            }
          : {
              library_id: libraryId,
              generation: 1,
              pending: true,
              reviewable: false,
              total: 0,
              offset: 0,
              limit: 10,
              items: [],
            },
      }),
    );
    // The live stream tells the page when the per-person pass is done.
    await page.route("**/api/events", (route) => {
      const body = "retry: 1000\n\n" + (announce ? "event: person-suggestions\ndata: {}\n\n" : "");
      announce = false;
      return route.fulfill({ contentType: "text/event-stream", body });
    });

    let releaseGroups;
    const groupsHeld = new Promise((resolve) => {
      releaseGroups = resolve;
    });
    await page.route("**/api/clusters-overview", async (route) => {
      await groupsHeld;
      return route.fulfill({
        json: {
          clusters: [group(63, null)],
          review_groups: [],
          first_cluster: null,
          assignment_library_id: libraryId,
        },
      });
    });

    await page.goto(webBase + "/#/gesichter-pruefen/vorschlaege");
    // A count that is still loading is announced as such and not read out as a dash.
    const unnamedTab = page
      .getByRole("navigation", { name: "Prüfbereiche" })
      .getByRole("button", { name: "Ohne Namen wird geladen", exact: true });
    await unnamedTab.and(page.locator('[aria-busy="true"]')).waitFor();
    releaseGroups();
    await page
      .getByRole("navigation", { name: "Prüfbereiche" })
      .getByRole("button", { name: "Ohne Namen 1", exact: true })
      .waitFor();
    const modes = page.getByRole("group", { name: "Vorschläge anzeigen" });
    const groupsMode = modes.getByRole("button", { name: /^Einzelne Gruppen/ });
    await groupsMode.and(page.locator('[aria-pressed="true"]')).waitFor();
    await modes
      .getByRole("button", { name: "Pro Person noch nicht bereit", exact: true })
      .waitFor();
    // Pending is not proof of running work; the individual group list remains usable.
    await page
      .getByRole("status")
      .filter({
        hasText:
          "Die Vorschläge unter „Pro Person“ stehen zur Aktualisierung an. Einzelne Gruppen kannst du schon prüfen.",
      })
      .waitFor();
    const proposal = page.getByRole("button", {
      name: "Vorschlag für Anna Beispiel prüfen",
      exact: true,
    });
    await proposal.hover();
    await page.mouse.wheel(0, 40);

    batchReady = true;
    announce = true;
    const offer = page.getByRole("status").filter({ hasText: "Pro Person ist jetzt bereit (1)." });
    await offer.waitFor();
    assert.equal(
      await groupsMode.getAttribute("aria-pressed"),
      "true",
      "The finished Pro Person view replaced the list in use",
    );
    assert.equal(await proposal.isVisible(), true);
    await offer.getByRole("button", { name: "Anzeigen", exact: true }).click();
    await modes
      .getByRole("button", { name: /^Pro Person 1$/ })
      .and(page.locator('[aria-pressed="true"]'))
      .waitFor();
    await offer.waitFor({ state: "hidden" });
    console.log(
      "PASS clustering safety: finished Pro Person view waits while single groups are in use",
    );
  } finally {
    await page.close();
  }
}

const unnamedGroup = (id, faceCount) => ({
  cluster_id: id,
  cluster_label: null,
  person_name: null,
  face_count: faceCount,
});
const faceOf = (id, clusterId) => ({
  id,
  image_id: id,
  cluster_id: clusterId,
  person_name: null,
  review_status: "active",
  bbox_x: 5,
  bbox_y: 5,
  bbox_w: 25,
  bbox_h: 25,
});
const emptyBatch = {
  library_id: libraryId,
  generation: 1,
  pending: false,
  reviewable: true,
  total: 0,
  offset: 0,
  limit: 10,
  items: [],
};

/**
 * „Ohne Namen“ offers the name field right away and names the whole open group by default; a fitting
 * suggestion is one click („Das ist …“); Enter never creates a person; the status line keeps the list in
 * place; a failed reload after a saved assignment continues with the next group once retried (#315, #324).
 */
async function wholeGroupNamingAndRecovery(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  let groups = [unnamedGroup(70, 4), unnamedGroup(71, 3), unnamedGroup(72, 2), unnamedGroup(73, 5)];
  const anna = { id: 1, name: "Anna Beispiel" };
  const ben = { id: 2, name: "Ben Beispiel" };
  const writes = [];
  let listDown = false;
  let history = { library_id: libraryId, revision: 1, undo: null, redo: null, entries: [] };
  const list = page.getByRole("complementary", { name: "Gesichtsgruppen und Suche" });
  const title = page.locator(".cluster-detail-topbar__entity strong").first();
  const person = page.getByRole("combobox", {
    name: "Person suchen oder neuen Namen eingeben",
    exact: true,
  });
  const assign = page
    .getByRole("dialog", { name: "Person zuweisen" })
    .locator(".cluster-assign-bar .cluster-action-button--primary");
  const listTop = () =>
    page.locator(".cluster-workspace").evaluate((element) => element.getBoundingClientRect().top);
  try {
    const unavailable = (route) =>
      route.fulfill({ status: 503, json: { detail: "nicht erreichbar" } });
    await page.route("**/api/clusters-overview", (route) =>
      listDown
        ? unavailable(route)
        : route.fulfill({
            json: {
              clusters: groups,
              review_groups: [],
              first_cluster: null,
              assignment_library_id: libraryId,
            },
          }),
    );
    await page.route("**/api/clusters", (route) =>
      listDown ? unavailable(route) : route.fulfill({ json: groups }),
    );
    await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/clusters\/\d+\/faces$/, (route) => {
      const id = Number(new URL(route.request().url()).pathname.split("/")[3]);
      const summary = groups.find((item) => item.cluster_id === id);
      if (!summary) return route.fulfill({ status: 404, json: { detail: "not found" } });
      return route.fulfill({
        json: {
          ...summary,
          assignment_library_id: libraryId,
          faces: Array.from({ length: summary.face_count }, (_, index) =>
            faceOf(id * 100 + index, id),
          ),
        },
      });
    });
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: crop }),
    );
    await page.route("**/api/persons", (route) => route.fulfill({ json: [anna, ben] }));
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) =>
      route.fulfill({
        json: groups.some((item) => item.cluster_id === 71)
          ? [
              {
                cluster_id: 71,
                person_id: anna.id,
                person_name: anna.name,
                recommended: true,
                confidence: 0.9,
                best_distance: 0.2,
                runner_up_margin: 0.3,
                support_count: 2,
                support_ratio: 1,
                face_count: 3,
                proposal_token: "group-71",
                face_ids: [7100, 7101, 7102],
                preview_face_ids: [7100],
                reference_face_ids: [],
              },
            ]
          : [],
      }),
    );
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, (route) =>
      route.fulfill({ json: emptyBatch }),
    );
    await page.route(/\/api\/faces\/action-history(\?.*)?$/, (route) =>
      route.fulfill({ json: history }),
    );
    await page.route("**/api/faces/batch", (route) => {
      const payload = route.request().postDataJSON();
      writes.push(payload);
      const clusterId = Math.floor(payload.face_ids[0] / 100);
      groups = groups.filter((item) => item.cluster_id !== clusterId);
      const action = {
        id: `assign-${clusterId}`,
        action: "assign_person",
        face_count: payload.face_ids.length,
        person_name: payload.person_name,
        created_at: "2026-10-01T12:00:00Z",
        undone: false,
      };
      history = {
        ...history,
        revision: history.revision + 1,
        undo: action,
        entries: [action, ...history.entries],
      };
      return route.fulfill({
        json: {
          status: "ok",
          cluster_id: 40,
          updated_count: payload.face_ids.length,
          history_action: action,
        },
      });
    });

    await page.goto(webBase + "/#/gesichter-pruefen/gruppe/71");
    // Unnamed groups are titled by their size; the internal number is only a tooltip.
    const card = list.getByRole("button", { name: /^Gruppe mit 3 Gesichtern/ });
    await card.waitFor();
    assert.equal(await card.getAttribute("title"), "Gruppe 71");
    await page.waitForFunction(
      () =>
        document.querySelector(".cluster-detail-topbar__entity strong")?.textContent ===
        "3 Gesichter",
    );
    assert.equal(await title.getAttribute("title"), "Gruppe 71");

    // The name field is there without marking anything and names the whole group.
    const openAssignment = page
      .locator(".cluster-detail-topbar")
      .getByRole("button", { name: "Person zuweisen", exact: true });
    await openAssignment.click();
    await person.waitFor();
    await page.getByText("Ganze Gruppe · 3 Gesichter", { exact: true }).waitFor();
    const chip = page.getByRole("button", { name: "Das ist Anna Beispiel", exact: true });
    await chip.waitFor();
    // Enter with a new name never creates a person; the button names the scope.
    await person.fill("Neue Person");
    await person.press("Enter");
    await page.waitForTimeout(300);
    assert.equal(writes.length, 0, "Enter created a new person");
    assert.equal(await chip.count(), 0, "The suggestion stayed next to a typed name");
    assert.equal(
      (await assign.textContent()).trim(),
      "„Neue Person“ anlegen und alle 3 Gesichter zuordnen",
    );
    await person.fill("Ben Beispiel");
    await page.getByText("Vorhandenes Profil „Ben Beispiel“ verwenden.", { exact: true }).waitFor();
    assert.equal((await assign.textContent()).trim(), "Alle 3 Gesichter „Ben Beispiel“ zuordnen");

    // The notice appears in the reserved status line: the list below does not move.
    const before = await listTop();
    await assign.click();
    const notice = page
      .locator(".review-status-line")
      .filter({ hasText: "3 Gesichter „Ben Beispiel“ zugeordnet." });
    await notice.waitFor();
    await notice.getByRole("button", { name: "Zuordnung rückgängig", exact: true }).waitFor();
    assert.equal(await listTop(), before, "The status line moved the group list");
    assert.deepEqual(writes[0].face_ids, [7100, 7101, 7102]);
    assert.equal(writes[0].person_name, "Ben Beispiel");
    await page.waitForFunction(
      () =>
        document.querySelector(".cluster-detail-topbar__entity strong")?.getAttribute("title") ===
        "Gruppe 72",
    );

    // The write succeeds but the reload after it fails: after „erneut laden“ the work continues with
    // the group after the assigned one, not with the start of the list.
    await openAssignment.click();
    await page.getByText("Ganze Gruppe · 2 Gesichter", { exact: true }).waitFor();
    await person.fill("Anna Beispiel");
    await page
      .getByText("Vorhandenes Profil „Anna Beispiel“ verwenden.", { exact: true })
      .waitFor();
    listDown = true;
    await assign.click();
    const retry = page.getByRole("button", { name: "Gesichtsgruppen erneut laden", exact: true });
    await retry.waitFor();
    assert.equal(writes.length, 2);
    listDown = false;
    await retry.click();
    await retry.waitFor({ state: "hidden" });
    await page.waitForFunction(
      () =>
        document.querySelector(".cluster-detail-topbar__entity strong")?.getAttribute("title") ===
        "Gruppe 73",
    );
    await openAssignment.click();
    await page.getByText("Ganze Gruppe · 5 Gesichter", { exact: true }).waitFor();
    console.log(
      "PASS clustering safety: whole-group name field, suggestion chip, steady status line and retry after a failed reload",
    );
  } finally {
    await page.close();
  }
}

/**
 * The suggestion list is read in summary pages (#317): the tab counts every suggestion from the total
 * header, a person late in the alphabet is found by search, an opened proposal reads its faces on its
 * own, „Ohne Namen“ still names the proposed person and offers the chip, a hidden inbox renders nothing,
 * and naming a group of more than 200 faces without marks asks first (Enter cannot skip that).
 */
async function pagedSuggestionsAndLargeGroups(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  const persons = [
    { id: 1, name: "Anna Beispiel" },
    { id: 2, name: "Bert Beispiel" },
    { id: 3, name: "Zora Zuletzt" },
  ];
  const proposal = (clusterId, person, faceIds) => ({
    cluster_id: clusterId,
    person_id: person.id,
    person_name: person.name,
    recommended: true,
    confidence: 0.9,
    best_distance: 0.2,
    runner_up_margin: 0.3,
    support_count: faceIds.length,
    support_ratio: 1,
    face_count: faceIds.length,
    proposal_token: `token-${clusterId}`,
    face_ids: faceIds,
    preview_face_ids: faceIds.slice(0, 2),
    reference_face_ids: [],
  });
  const listed = [
    ...Array.from({ length: 60 }, (_, index) =>
      proposal(1000 + index, persons[0], [100000 + index * 10]),
    ),
    ...Array.from({ length: 69 }, (_, index) =>
      proposal(1100 + index, persons[1], [110000 + index * 10]),
    ),
    proposal(998, persons[2], [99800, 99801, 99802]),
  ];
  const groups = [unnamedGroup(997, 250), unnamedGroup(998, 3)];
  const listRequests = [];
  const accepted = [];
  const writes = [];
  try {
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters: groups,
          review_groups: [],
          first_cluster: null,
          assignment_library_id: libraryId,
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: groups }));
    await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/clusters\/\d+\/faces$/, (route) => {
      const id = Number(new URL(route.request().url()).pathname.split("/")[3]);
      const summary = groups.find((item) => item.cluster_id === id);
      if (!summary) return route.fulfill({ status: 404, json: { detail: "not found" } });
      return route.fulfill({
        json: {
          ...summary,
          assignment_library_id: libraryId,
          faces: Array.from({ length: summary.face_count }, (_, index) =>
            faceOf(id * 100 + index, id),
          ),
        },
      });
    });
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: crop }),
    );
    await page.route("**/api/persons", (route) => route.fulfill({ json: persons }));
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) => {
      const url = new URL(route.request().url());
      listRequests.push(url.search);
      const open = listed.filter((item) => !accepted.includes(item.cluster_id));
      const limit = Number(url.searchParams.get("limit") || open.length);
      const start = Number(url.searchParams.get("cursor") || 0);
      const items = open
        .slice(start, start + limit)
        .map(({ face_ids, ...item }) =>
          url.searchParams.get("fields") === "summary" ? item : { ...item, face_ids },
        );
      const headers = {
        "X-Person-Suggestions-Total": String(open.length),
        "X-Person-Suggestions-Generation": "1",
        "X-Person-Suggestions-Pending": "0",
        "X-Person-Suggestions-Reviewable": "1",
        "X-Assignment-Library-Id": libraryId,
      };
      if (start + limit < open.length)
        headers["X-Person-Suggestions-Next-Cursor"] = String(start + limit);
      return route.fulfill({ json: items, headers });
    });
    await page.route(/\/api\/person-suggestions\/\d+$/, (route) => {
      const id = Number(new URL(route.request().url()).pathname.split("/").pop());
      const item = listed.find((entry) => entry.cluster_id === id && !accepted.includes(id));
      return item
        ? route.fulfill({ json: item })
        : route.fulfill({ status: 404, json: { detail: "gone" } });
    });
    await page.route("**/api/person-suggestions/accept", (route) => {
      const { assignments } = route.request().postDataJSON();
      writes.push(...assignments);
      accepted.push(...assignments.map((item) => item.cluster_id));
      return route.fulfill({
        json: { accepted_count: assignments[0].face_ids.length, history_action: null },
      });
    });
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, (route) =>
      route.fulfill({ json: emptyBatch }),
    );
    await page.route("**/api/faces/batch", (route) => {
      writes.push(route.request().postDataJSON());
      return route.fulfill({
        json: { status: "ok", cluster_id: 40, updated_count: 250, history_action: null },
      });
    });

    await page.goto(webBase + "/#/gesichter-pruefen");
    const navigation = page.getByRole("navigation", { name: "Prüfbereiche" });
    // The tab counts every suggestion although only the first page is loaded.
    await navigation.getByRole("button", { name: "Vorschläge 130", exact: true }).waitFor();
    assert.equal(await page.locator(".review-queue-row").count(), 18);
    assert.ok(
      listRequests.length >= 1 &&
        listRequests.every((search) => /limit=\d+/.test(search) && /fields=summary/.test(search)),
      `Unlimited or full suggestion list requested: ${listRequests.join(" ")}`,
    );
    assert.match(listRequests[0], /limit=50/);
    assert.equal(
      listRequests.filter((search) => /cursor=/.test(search)).length,
      0,
      "More pages were read before they were needed",
    );

    // A person at the end of the alphabet is found by search: the remaining pages are read.
    await page.getByRole("searchbox", { name: "Person suchen", exact: true }).fill("Zora");
    const zora = page.getByRole("button", {
      name: "Vorschlag für Zora Zuletzt prüfen",
      exact: true,
    });
    await zora.waitFor();
    // The opened proposal reads all its faces on its own and accepts exactly those.
    await zora.click();
    const detail = page.getByRole("region", { name: "Gruppe prüfen" });
    const acceptButton = detail.getByRole("button", {
      name: "3 ausgewählte Gesichter zuordnen",
      exact: true,
    });
    await acceptButton.and(detail.locator("button:enabled")).waitFor();
    await acceptButton.click();
    await page
      .locator(".review-status-line")
      .filter({ hasText: "3 Gesichter wurden zugeordnet." })
      .waitFor();
    assert.deepEqual(writes[0], {
      cluster_id: 998,
      person_id: 3,
      proposal_token: "token-998",
      face_ids: [99800, 99801, 99802],
      scope: "detail",
    });
    await navigation.getByRole("button", { name: "Vorschläge 129", exact: true }).waitFor();

    // „Ohne Namen“ reads the whole summary list: the proposed person shows on the open group and in its name field.
    accepted.length = 0;
    await page.goto(webBase + "/#/gesichter-pruefen/gruppe/998");
    await page.reload();
    const list = page.getByRole("complementary", { name: "Gesichtsgruppen und Suche" });
    await list.getByRole("button", { name: /Vorschlag: Zora Zuletzt/ }).waitFor();
    const openAssignment = page
      .locator(".cluster-detail-topbar")
      .getByRole("button", { name: "Person zuweisen", exact: true });
    await openAssignment.click();
    await page.getByRole("button", { name: "Das ist Zora Zuletzt", exact: true }).waitFor();
    // The inbox and its previews are not rendered while „Ohne Namen“ covers them.
    assert.equal(
      await page.locator(".review-inbox").count(),
      0,
      "The hidden suggestion inbox kept rendering",
    );

    // Naming a group of 250 faces without marks asks first; Enter in the dialog cancels, it never confirms.
    await page
      .getByRole("dialog", { name: "Person zuweisen" })
      .getByRole("button", { name: "Abbrechen" })
      .click();
    await list.getByRole("button", { name: /^Gruppe mit 250 Gesichtern/ }).click();
    await openAssignment.click();
    await page.getByText("Ganze Gruppe · 250 Gesichter", { exact: true }).waitFor();
    const person = page.getByRole("combobox", {
      name: "Person suchen oder neuen Namen eingeben",
      exact: true,
    });
    await person.fill("Anna Beispiel");
    await page
      .getByText("Vorhandenes Profil „Anna Beispiel“ verwenden.", { exact: true })
      .waitFor();
    const before = writes.length;
    await person.press("Enter");
    const dialog = page.getByRole("dialog", { name: "Ganze Gruppe zuordnen?", exact: true });
    await dialog.waitFor();
    await page.keyboard.press("Enter");
    await dialog.waitFor({ state: "hidden" });
    assert.equal(writes.length, before, "Enter named 250 faces without confirmation");
    await person.press("Enter");
    await dialog.getByRole("button", { name: "Alle 250 Gesichter zuordnen", exact: true }).click();
    await page.locator(".review-status-line").filter({ hasText: "„Anna Beispiel“" }).waitFor();
    assert.equal(writes.length, before + 1);
    assert.equal(writes[before].face_ids.length, 250);
    console.log(
      "PASS clustering safety: paged suggestions, late names reachable, lazy proposal faces, hidden inbox, large-group confirmation",
    );
  } finally {
    await page.close();
  }
}

/** „Alle sichtbaren auswählen“ names how many groups it takes and stops at the limits of one action (#315). */
async function groupSelectionLimits(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1366, 768, errors);
  const groups = Array.from({ length: 12 }, (_, index) => unnamedGroup(81 + index, 1_200));
  const list = page.getByRole("complementary", { name: "Gesichtsgruppen und Suche" });
  try {
    await page.route("**/api/clusters-overview", (route) =>
      route.fulfill({
        json: {
          clusters: groups,
          review_groups: [],
          first_cluster: null,
          assignment_library_id: libraryId,
        },
      }),
    );
    await page.route("**/api/clusters", (route) => route.fulfill({ json: groups }));
    await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/clusters\/\d+\/faces$/, (route) => {
      const id = Number(new URL(route.request().url()).pathname.split("/")[3]);
      return route.fulfill({
        json: {
          ...groups.find((item) => item.cluster_id === id),
          assignment_library_id: libraryId,
          faces: Array.from({ length: 1_200 }, (_, index) => faceOf(id * 10_000 + index, id)),
        },
      });
    });
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
      route.fulfill({ contentType: "image/svg+xml", body: crop }),
    );
    await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) => route.fulfill({ json: [] }));
    await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, (route) =>
      route.fulfill({ json: emptyBatch }),
    );

    await page.goto(webBase + "/#/gesichter-pruefen/ohne-namen");
    const selectionMenu = list.getByRole("button", { name: "Auswahl", exact: true });
    await selectionMenu.click();
    const selectAll = list.getByRole("button", {
      name: "Die ersten 4 Gruppen auswählen",
      exact: true,
    });
    await selectAll.waitFor();
    assert.equal(
      await selectAll.getAttribute("title"),
      "Eine gemeinsame Aktion umfasst höchstens 5.000 Gesichter.",
    );
    await selectAll.click();
    const status = page.getByRole("region", { name: "Ausgewählte Gruppen" }).getByRole("status");
    await status
      .filter({
        hasText:
          "4 von 12 Gruppen ausgewählt (4.800 Gesichter) Eine gemeinsame Aktion umfasst höchstens 5.000 Gesichter.",
      })
      .waitFor();
    const checks = list.locator('.cluster-open-row__check input[type="checkbox"]');
    assert.equal(await checks.nth(3).isChecked(), true);
    assert.equal(
      await checks.nth(4).isDisabled(),
      true,
      "A fifth group of 1.200 faces could still be chosen",
    );
    assert.equal(
      await list.locator(".cluster-open-row__check").nth(4).getAttribute("title"),
      "Eine gemeinsame Aktion umfasst höchstens 5.000 Gesichter.",
    );
    await selectionMenu.click();
    await list
      .getByRole("button", { name: "Keine weitere Gruppe auswählbar", exact: true })
      .and(page.locator(":disabled"))
      .waitFor();
    await page.keyboard.press("Escape");

    // The size filter shows its whole choice in the list, also at 200 % zoom (half the CSS width).
    const size = list.getByRole("combobox", { name: "Größe", exact: true });
    for (const viewport of [
      { width: 1366, height: 768 },
      { width: 683, height: 384 },
    ]) {
      await page.setViewportSize(viewport);
      if (!(await size.isVisible())) await list.getByRole("button", { name: /^Filter/ }).click();
      for (const value of ["11+", "4-10", "all"]) {
        await size.selectOption(value);
        const { text, room } = await size.evaluate((select) => {
          const style = getComputedStyle(select);
          const context = document.createElement("canvas").getContext("2d");
          context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
          // Room for text: the inner width less the padding and the drop-down arrow (about 1.25em).
          const arrow = parseFloat(style.fontSize) * 1.25;
          return {
            text: context.measureText(select.selectedOptions[0].text).width,
            room:
              select.clientWidth -
              parseFloat(style.paddingLeft) -
              parseFloat(style.paddingRight) -
              arrow,
          };
        });
        assert.ok(
          text <= room,
          `Größe „${value}“ is cut off at ${viewport.width} px: ${Math.ceil(text)} > ${Math.floor(room)}`,
        );
      }
    }
    console.log(
      "PASS clustering safety: group selection names its size and stops at the face limit of one action",
    );
  } finally {
    await page.close();
  }
}

/** „Gesichter prüfen“ waits briefly for Pro Person before it falls back to „Ohne Namen“ (#315). */
async function startTabWaitsForProPerson(browser, errors, newPage, webBase) {
  const anna = { id: 1, name: "Anna Beispiel" };
  const entry = {
    person_id: anna.id,
    person_name: anna.name,
    token: "1.1.start",
    face_count: 2,
    group_count: 1,
    group_offset: 0,
    groups: [
      {
        cluster_id: 91,
        face_ids: [9101, 9102],
        face_confidences: [0.9, 0.9],
        preview_face_ids: [9101, 9102],
        face_count: 2,
        confidence: 0.9,
        min_confidence: 0.85,
        best_distance: 0.3,
        min_votes: 3,
        min_margin: 0.1,
      },
    ],
  };
  for (const { delay, items, expected, opensMore } of [
    { delay: 1_200, items: [entry], expected: "Vorschläge" },
    { delay: 8_000, items: [entry], expected: "Ohne Namen" },
    // The reviewer opens „Mehr“ before the start tab is decided: the area and the menu stay as they are.
    { delay: 4_500, items: [entry], expected: "Vorschläge", opensMore: true },
  ]) {
    const page = await newPage(browser, 1280, 800, errors);
    let answered = false;
    try {
      await page.route("**/api/clusters-overview", (route) =>
        route.fulfill({
          json: {
            clusters: [unnamedGroup(91, 2), unnamedGroup(92, 1)],
            review_groups: [],
            first_cluster: null,
            assignment_library_id: libraryId,
          },
        }),
      );
      await page.route("**/api/clusters", (route) =>
        route.fulfill({ json: [unnamedGroup(91, 2), unnamedGroup(92, 1)] }),
      );
      await page.route("**/api/face-review-groups", (route) => route.fulfill({ json: [] }));
      await page.route("**/api/persons", (route) => route.fulfill({ json: [anna] }));
      await page.route(/\/api\/person-suggestions(\?.*)?$/, (route) => route.fulfill({ json: [] }));
      await page.route("**/api/review-suggestions", (route) => route.fulfill({ json: [] }));
      await page.route(/\/api\/faces\/\d+\/crop\?/, (route) =>
        route.fulfill({ contentType: "image/svg+xml", body: crop }),
      );
      await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, async (route) => {
        await new Promise((resolve) => setTimeout(resolve, delay));
        answered = true;
        return route
          .fulfill({ json: { ...emptyBatch, total: items.length, items } })
          .catch(() => {});
      });
      const started = Date.now();
      await page.goto(webBase + "/#/gesichter-pruefen");
      // While the start tab is not decided the status line says so, and „Ohne Namen“ is not opened early.
      await page
        .locator(".review-status-line")
        .filter({ hasText: "Prüfbereiche werden geladen …" })
        .waitFor();
      if (opensMore) {
        const tabs = page.getByRole("navigation", { name: "Prüfbereiche" });
        const more = tabs.getByRole("button", { name: "Mehr Prüfbereiche" });
        await more.press("Enter");
        await more.and(page.locator('[aria-expanded="true"]')).waitFor();
        await page
          .locator(".review-status-line")
          .filter({ hasText: "Prüfbereiche werden geladen …" })
          .waitFor({ state: "hidden" });
        // Pro Person answers after the budget; the late answer must not choose a start tab any more.
        for (const deadline = Date.now() + 8_000; !answered && Date.now() < deadline;)
          await page.waitForTimeout(50);
        assert.ok(answered, "Pro Person never answered");
        assert.equal(
          await more.getAttribute("aria-expanded"),
          "true",
          "A late start tab closed the open „Mehr“ menu",
        );
        await tabs
          .getByRole("button", { name: /^Vorschläge\b/ })
          .and(page.locator('[aria-current="page"]'))
          .waitFor({ timeout: 1_000 })
          .catch(() => assert.fail("A late start tab switched the area after the reviewer acted"));
        await page
          .getByRole("group", { name: "Vorschläge anzeigen" })
          .getByRole("button", { name: /^Pro Person 1$/ })
          .waitFor();
        continue;
      }
      const seen = await page.evaluate(
        (watchMs) =>
          new Promise((resolve) => {
            const current = new Set();
            const timer = setInterval(() => {
              const tab = document.querySelector(
                'nav[aria-label="Prüfbereiche"] [aria-current="page"]',
              );
              if (tab) current.add(tab.textContent.replace(/[\d.…]+|wird geladen/g, "").trim());
            }, 50);
            setTimeout(() => {
              clearInterval(timer);
              resolve([...current]);
            }, watchMs);
          }),
        2_000,
      );
      assert.ok(!seen.includes("Ohne Namen"), `„Ohne Namen“ opened within the budget: ${seen}`);
      const tabs = page.getByRole("navigation", { name: "Prüfbereiche" });
      await tabs
        .getByRole("button", { name: new RegExp(`^${expected} `) })
        .and(page.locator('[aria-current="page"]'))
        .waitFor({ timeout: 6_000 });
      await page
        .locator(".review-status-line")
        .filter({ hasText: "Prüfbereiche werden geladen …" })
        .waitFor({ state: "hidden" });
      const waited = Date.now() - started;
      if (expected === "Vorschläge") {
        assert.ok(answered, "The start tab was chosen before Pro Person answered");
        await page
          .getByRole("group", { name: "Vorschläge anzeigen" })
          .getByRole("button", { name: /^Pro Person 1$/ })
          .waitFor();
      } else {
        assert.equal(answered, false);
        assert.ok(
          waited >= 2_500,
          `„Ohne Namen“ opened after ${waited} ms, before Pro Person had its time`,
        );
      }
    } finally {
      await page.close();
    }
  }
  console.log(
    "PASS clustering safety: the start tab waits up to three seconds for Pro Person and never switches after the reviewer acts",
  );
}

module.exports = async function clusterSafetyFlow(browser, errors, newPage, webBase) {
  await suggestionModeStaysWhileInUse(browser, errors, newPage, webBase);
  await openStackFollowsSelection(browser, errors, newPage, webBase);
  await guardedLegacyManagement(browser, errors, newPage, webBase);
  await acceptedProposalUndo(browser, errors, newPage, webBase);
  await generalReviewEntry(browser, errors, newPage, webBase);
  await wholeGroupNamingAndRecovery(browser, errors, newPage, webBase);
  await pagedSuggestionsAndLargeGroups(browser, errors, newPage, webBase);
  await groupSelectionLimits(browser, errors, newPage, webBase);
  await startTabWaitsForProPerson(browser, errors, newPage, webBase);
};
