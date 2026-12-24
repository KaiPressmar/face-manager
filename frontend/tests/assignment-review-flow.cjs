const assert = require("node:assert/strict");

const person = { id: 1, name: "Anna Beispiel" };
const libraryId = "assignment-review-browser-fixture";
const profile = "#/gesichter-pruefen/person/1";
const review = `${profile}/zuordnungen`;
const face = (id, cluster, filename) => ({
  face_id: id,
  image_id: id,
  cluster_id: cluster,
  person_id: person.id,
  person_name: person.name,
  review_status: "active",
  assignment_origin: "unknown",
  filename,
});
const first = face(3, 1, "Tokio-002.jpg");
const second = face(6, 8, "Sydney-005.jpg");
const archiveOnly = face(9, 9, "Tokio-008.jpg");
const hint = {
  id: "a".repeat(64),
  kind: "outlier",
  person_id: person.id,
  person_name: person.name,
  faces: [first, second],
  reference_face_ids: [12],
  reason_code: "unusual_cluster",
};
const weakPair = {
  id: "e".repeat(64),
  kind: "weak_pair",
  person_id: null,
  person_name: null,
  reason_code: "weak_two_face_link",
  faces: [first, second].map((item) => ({
    ...item,
    cluster_id: 17,
    person_id: null,
    person_name: null,
    assignment_origin: "automatic",
  })),
  reference_face_ids: [],
};
const neutralComparison = {
  id: "f".repeat(64),
  kind: "profile_comparison",
  reason_code: "conflicting_profile_appearances",
  person_id: person.id,
  person_name: person.name,
  faces: [first],
  comparison_faces: [second],
  cohort_face_count: 5,
  comparison_face_count: 4,
  reference_face_ids: [],
  has_limited_quality: true,
};
const exactCopy = {
  ...hint,
  id: "9".repeat(64),
  kind: "same_photo",
  reason_code: "distinct_faces_exact_photo_copies",
  reference_face_ids: [],
  has_limited_quality: true,
};
const unnamedCopy = {
  ...weakPair,
  id: "8".repeat(64),
  kind: "unnamed_copy_conflict",
  reason_code: "distinct_faces_unnamed_exact_copies",
};
const trustedConflict = {
  ...hint,
  id: "7".repeat(64),
  kind: "outlier",
  reason_code: "trusted_profile_conflict",
  target_person_id: 2,
  target_person_name: "Sophie Beispiel",
};
const archiveCase = (item, id) => ({
  id,
  archive_token: id,
  kind: "archive",
  person_id: person.id,
  person_name: person.name,
  faces: [item],
  reference_face_ids: [],
  restore_status: "unknown_person",
  source_name: "Bibliothek-alt.sqlite",
  source_date: "2025-12-15T12:00:00Z",
});
const archiveCases = [archiveCase(first, "b".repeat(64)), archiveCase(archiveOnly, "c".repeat(64))];
const conflictingBackup = {
  id: "d".repeat(64),
  kind: "archive",
  person_id: person.id,
  person_name: person.name,
  faces: [second],
  reference_face_ids: [],
  reason_code: "conflicting_backup_evidence",
};

module.exports = async function assignmentReviewFlow(
  browser,
  errors,
  newPage,
  webBase,
  screenshot,
) {
  const page = await newPage(browser, 390, 740, errors, { hasTouch: true });
  const archiveWrites = [];
  const faceWrites = [];
  const referenceWrites = [];
  const weakWrites = [];
  const weakReads = [];
  const comparisonReads = [];
  const comparisonDismissals = [];
  const resolutionWrites = [];
  const scans = [];
  const undoAction = {
    id: "face-action",
    action: "move_to_unnamed",
    face_count: 1,
    person_name: null,
    created_at: "2026-11-30T12:00:00Z",
    undone: false,
  };
  let latestBatch = null;
  let archived = [];
  let remaining = hint.faces;
  let trusted = [];
  let weakStatus = "open";
  let weakHistoryAvailable = true;
  let comparisonDismissed = false;
  let showExactCopy = false;
  let showUnnamedCopy = false;
  let exercisePaging = false;
  let activityPhase = "idle";
  let pageInvalidated = false;
  const splitAction = { ...undoAction, id: "weak-split", action: "split_weak_pair", face_count: 2 };
  const confirmAction = { ...splitAction, id: "weak-confirm", action: "confirm_weak_pair" };
  const referenceAction = { ...undoAction, id: "reference-from-case", action: "trust_example" };
  let history = { library_id: libraryId, revision: 0, undo: null, redo: null, entries: [] };

  try {
    const identity = await (await page.request.get(webBase + "/api/library-identity")).json();
    await page.route("**/api/assignment-review/activity", (route) =>
      route.fulfill({
        json: {
          library_id: identity.library_id,
          phase: activityPhase,
          checked_faces: activityPhase === "running" ? 12 : 0,
        },
      }),
    );
    await page.route("**/api/assignment-review/status", (route) =>
      route.fulfill({
        json: {
          pending: activityPhase !== "idle",
          checked_faces: 0,
          suggestions: 0,
          complete: activityPhase === "idle",
        },
      }),
    );
    await page.route(
      (url) => url.pathname === "/api/assignment-review",
      (route) => {
        const params = new URL(route.request().url()).searchParams;
        const focus = Number(params.get("face_id"));
        const scanAfter = Number(params.get("scan_after"));
        const includeWeakPairs = params.get("include_weak_pairs") === "true";
        const includeComparisons = params.get("include_profile_comparisons") === "true";
        assert.ok(!(includeWeakPairs && includeComparisons));
        scans.push(scanAfter);
        weakReads.push(includeWeakPairs);
        comparisonReads.push(includeComparisons);
        if (exercisePaging && Number(params.get("offset")) > 0) {
          assert.equal(params.get("page_source"), "window");
          assert.equal(params.get("page_generation"), "101");
          pageInvalidated = true;
          return route.fulfill({ status: 409, json: { detail: "Die Prüfung hat sich geändert." } });
        }
        const items = includeComparisons
          ? comparisonDismissed
            ? []
            : [neutralComparison]
          : includeWeakPairs
            ? showUnnamedCopy
              ? [unnamedCopy]
              : weakStatus === "open"
                ? [weakPair]
                : []
            : showExactCopy
              ? pageInvalidated
                ? [trustedConflict]
                : [exactCopy, trustedConflict]
              : !scanAfter && remaining.length
                ? [{ ...hint, faces: remaining }]
                : [];
        const backupItems =
          includeWeakPairs || includeComparisons
            ? []
            : [...archiveCases, conflictingBackup].filter(
                (item) =>
                  !archived.includes(item.id) && (!focus || item.faces[0].face_id === focus),
              );
        return route.fulfill({
          json: {
            library_id: libraryId,
            items,
            total: items.length,
            has_more: exercisePaging && !pageInvalidated,
            scanned_count: 3,
            page_source: pageInvalidated ? "cache" : "window",
            page_generation: pageInvalidated ? 102 : 101,
            complete: Boolean(focus) || includeWeakPairs || includeComparisons,
            comparison_limited: Boolean(scanAfter),
            next_scan_after:
              scanAfter || focus || includeWeakPairs || includeComparisons ? null : 1000,
            background_status:
              includeWeakPairs || includeComparisons
                ? undefined
                : {
                    pending: Boolean(focus) || activityPhase !== "idle",
                    checked_faces: 0,
                    suggestions: 0,
                    complete: false,
                  },
            person: params.has("person_id") || focus ? person : null,
            face: [first, second, archiveOnly].find((item) => item.face_id === focus) ?? null,
            history_available: !includeWeakPairs || weakHistoryAvailable,
            history_blocked_reason:
              includeWeakPairs && !weakHistoryAvailable
                ? "Rückgängig ist bei gemeinsamen Ordnern nicht verfügbar."
                : null,
            archive: {
              items: backupItems,
              total: backupItems.length,
              has_more: false,
              checked_backups: 2,
              skipped_conflicts: 1,
              dismissed_count: 0,
              latest_batch: latestBatch,
              diagnostics: {
                available_backups: 1,
                skipped_backups: 0,
                scan_limited: false,
                backup_sources: [],
              },
            },
          },
        });
      },
    );
    await page.route("**/api/assignment-review/weak-pair/split", (route) => {
      const body = route.request().postDataJSON();
      weakWrites.push(body);
      if (weakWrites.length === 1)
        return route.fulfill({
          status: 409,
          json: { detail: "Die Zweiergruppe wurde inzwischen geändert." },
        });
      weakStatus = "split";
      history = { ...history, undo: splitAction, revision: 3, entries: [splitAction] };
      return route.fulfill({ json: { updated_count: 2, history_action: splitAction } });
    });
    await page.route("**/api/assignment-review/dismiss", (route) => {
      const body = route.request().postDataJSON();
      if (body.case_id === neutralComparison.id) {
        comparisonDismissals.push(body);
        comparisonDismissed = true;
        return route.fulfill({ json: { count: 1 } });
      }
      weakWrites.push(body);
      weakStatus = "dismissed";
      return route.fulfill({ json: { count: 1 } });
    });
    await page.route("**/api/assignment-review/archive/apply", (route) => {
      const body = route.request().postDataJSON();
      archiveWrites.push(body);
      archived = body.tokens;
      latestBatch = { batch_id: "archive-batch", count: archived.length };
      return route.fulfill({ json: latestBatch });
    });
    await page.route("**/api/assignment-review/archive/undo", (route) => {
      archiveWrites.push(route.request().postDataJSON());
      const previous = latestBatch;
      latestBatch = null;
      archived = [];
      return route.fulfill({ json: previous });
    });
    await page.route("**/api/assignment-review/references/1?*", (route) =>
      route.fulfill({
        json: {
          items: [
            { ...first, is_trusted: trusted.includes(first.face_id) },
            { ...second, is_trusted: trusted.includes(second.face_id) },
          ],
          total: 2,
          has_more: false,
        },
      }),
    );
    await page.route("**/api/assignment-review/references", (route) => {
      const body = route.request().postDataJSON();
      referenceWrites.push(body);
      trusted = body.face_ids;
      return route.fulfill({ json: { updated_count: trusted.length, history_action: null } });
    });
    await page.route("**/api/assignment-review/resolve", (route) => {
      const body = route.request().postDataJSON();
      resolutionWrites.push(body);
      if (body.action === "confirm_group") {
        weakStatus = "confirmed";
        history = { ...history, undo: confirmAction, revision: 5, entries: [confirmAction] };
        return route.fulfill({ json: { updated_count: 2, history_action: confirmAction } });
      }
      if (body.action === "confirm_references") {
        history = { ...history, undo: referenceAction, revision: 7, entries: [referenceAction] };
        return route.fulfill({
          json: { updated_count: body.face_ids.length, history_action: referenceAction },
        });
      }
      faceWrites.push(body);
      if (faceWrites.length === 1)
        return route.fulfill({
          status: 409,
          json: { detail: "Die Gesichtsauswahl wurde geändert." },
        });
      remaining = remaining.filter((item) => !body.face_ids.includes(item.face_id));
      history = { ...history, undo: undoAction, revision: 1, entries: [undoAction] };
      return route.fulfill({
        json: { updated_count: body.face_ids.length, history_action: undoAction },
      });
    });
    await page.route("**/api/faces/action-history", (route) => route.fulfill({ json: history }));
    await page.route("**/api/faces/action-history/undo", (route) => {
      const body = route.request().postDataJSON();
      if (body.action_id === referenceAction.id) {
        assert.deepEqual(body, {
          action_id: referenceAction.id,
          library_id: libraryId,
          revision: 7,
        });
        history = { ...history, undo: null, redo: referenceAction, revision: 8 };
        return route.fulfill({ json: { action: referenceAction, history } });
      }
      if (body.action_id === confirmAction.id) {
        assert.deepEqual(body, { action_id: confirmAction.id, library_id: libraryId, revision: 5 });
        weakStatus = "open";
        history = { ...history, undo: null, redo: confirmAction, revision: 6 };
        return route.fulfill({ json: { action: confirmAction, history } });
      }
      if (body.action_id === splitAction.id) {
        assert.deepEqual(body, { action_id: splitAction.id, library_id: libraryId, revision: 3 });
        weakStatus = "open";
        history = { ...history, undo: null, redo: splitAction, revision: 4 };
        return route.fulfill({ json: { action: splitAction, history } });
      }
      assert.deepEqual(body, { action_id: undoAction.id, library_id: libraryId, revision: 1 });
      remaining = hint.faces;
      history = { ...history, undo: null, redo: undoAction, revision: 2 };
      return route.fulfill({ json: { action: undoAction, history } });
    });

    await page.goto(`${webBase}/${profile}`);
    const profileNav = page.getByRole("navigation", { name: "Bereiche der Person" });
    const corrections = profileNav.getByRole("link", { name: "Zuordnungen prüfen", exact: true });
    const reviewTools = profileNav.getByRole("button", { name: "Weitere Prüfungen", exact: true });
    const openFindings = async () => {
      await corrections.click();
      await reviewTools.click();
      await profileNav
        .getByRole("group", { name: "Weitere Prüfungen" })
        .getByRole("button", { name: "Mögliche Fehler", exact: true })
        .click();
    };
    const photos = profileNav.getByRole("link", { name: "Fotos", exact: true });
    await openFindings();
    await page.waitForURL(`**/${review}`);
    await page.getByRole("heading", { name: "Zuordnungen prüfen" }).waitFor();
    await reviewTools.waitFor();
    assert.equal(await corrections.getAttribute("aria-current"), "true");
    await photos.click();
    await page.waitForURL(`**/${profile}`);
    // The real server shortens a unique first name to its display name.
    await page
      .getByRole("heading", {
        name: new RegExp(`^(?:${person.name}|${person.name.split(" ")[0]})$`),
      })
      .waitFor();
    assert.equal(await photos.getAttribute("aria-current"), "page");
    await page.goBack();
    await page.waitForURL(`**/${review}`);
    await reviewTools.waitFor();
    assert.equal(await corrections.getAttribute("aria-current"), "true");
    assert.equal(await page.getByRole("button", { name: "Zur Person", exact: true }).count(), 0);
    assert.equal(
      await page.getByRole("checkbox", { name: "Unbenannte Gruppen prüfen" }).count(),
      0,
    );
    assert.equal(
      archiveWrites.length + faceWrites.length,
      0,
      "Opening the review wrote an assignment",
    );
    const assignmentReview = page.locator(".assignment-review");
    const moreReviewTools = assignmentReview.getByRole("button", { name: "Prüfoptionen" });
    const chooseReviewTool = async (name) => {
      await moreReviewTools.click();
      await assignmentReview
        .getByRole("group", { name: "Prüfoptionen" })
        .getByRole("button", { name })
        .click();
    };
    const normalCase = assignmentReview.locator("[data-case-id]").first();
    await normalCase.waitFor();
    assert.equal(
      await page.getByRole("heading", { name: "Frühere Aussortierung", exact: true }).count(),
      0,
      "Backup cases were shown before the current findings",
    );
    const firstCaseBefore = await normalCase.boundingBox();
    await moreReviewTools.click();
    assert.deepEqual(await normalCase.boundingBox(), firstCaseBefore);
    await page.keyboard.press("Escape");
    await moreReviewTools.and(page.locator(":focus")).waitFor();
    await chooseReviewTool(/^Frühere Aussortierung\s+3$/);
    const conflictOpener = page.getByRole("button", {
      name: /^Widersprüchlicher Sicherungshinweis/,
    });
    await conflictOpener.press("Enter");
    await page.getByRole("heading", { name: /^Früheren Archivstatus wiederherstellen/ }).waitFor();
    assert.equal(
      await page.getByRole("button", { name: "Früheren Archivstatus wiederherstellen" }).count(),
      0,
    );
    await page.getByRole("button", { name: /Zu den Hinweisen/ }).press("Enter");
    await conflictOpener.and(page.locator(":focus")).waitFor();
    const profileFaces = page.getByText("Gesichter im Profil", { exact: true });
    await profileFaces.click();
    const profileSelection = page.locator("details").filter({ has: profileFaces });
    await profileSelection
      .getByRole("checkbox", { name: `Gesicht ${first.face_id} auswählen` })
      .check();
    await profileSelection
      .getByRole("checkbox", { name: `Gesicht ${second.face_id} auswählen` })
      .check();
    await profileSelection.getByText(/2 Gesichter ausgewählt/).waitFor();
    assert.ok(
      await profileSelection
        .getByRole("button", { name: "Zu „Ohne Namen“ verschieben" })
        .isEnabled(),
    );
    await profileFaces.click();
    const archivedFirst = page.getByRole("checkbox", {
      name: `Früheren Archivstatus für ${first.filename} auswählen`,
    });
    const archivedOther = page.getByRole("checkbox", {
      name: `Früheren Archivstatus für ${archiveOnly.filename} auswählen`,
    });
    assert.equal(await archivedFirst.isChecked(), false);
    await archivedOther.and(page.locator("input:enabled")).waitFor();
    await page.getByRole("button", { name: "Geladene Treffer auswählen" }).click();
    assert.ok(await archivedFirst.isChecked());
    assert.ok(await archivedOther.isChecked());
    await archivedOther.press("Space");
    assert.equal(await archivedOther.isChecked(), false);
    await page.getByRole("button", { name: "Archivstatus für 1 Gesicht wiederherstellen" }).click();
    const confirmation = page.getByRole("dialog", {
      name: "Früheren Archivstatus wiederherstellen?",
    });
    await confirmation.getByRole("button", { name: "Archivstatus wiederherstellen" }).click();
    await archivedFirst.waitFor({ state: "hidden" });
    assert.deepEqual(archiveWrites[0], {
      tokens: [archiveCases[0].id],
      library_id: libraryId,
      person_id: person.id,
    });
    await page.reload();
    await chooseReviewTool(/^Frühere Aussortierung/);
    await page.getByRole("button", { name: "Letzte Archivkorrektur rückgängig machen" }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Archivkorrektur rückgängig machen" })
      .click();
    await archivedFirst.waitFor();
    assert.deepEqual(archiveWrites[1], { batch_id: "archive-batch", library_id: libraryId });

    await chooseReviewTool("Aktuelle Hinweise");
    const caseButton = page.getByRole("button", { name: /^Ungewöhnlich/ });
    await page.setViewportSize({ width: 320, height: 568 });
    await caseButton.press("Enter");
    await page.getByRole("heading", { name: "Gesichter zum Prüfen", exact: true }).waitFor();
    const firstCrop = page.locator(".assignment-review__face-photo").first();
    await page.waitForFunction(
      (button) => {
        const bounds = button.getBoundingClientRect();
        const top = Math.max(bounds.top, 0);
        const bottom = Math.min(bounds.bottom, innerHeight);
        return (
          bottom - top >= 44 &&
          button.contains(document.elementFromPoint(bounds.left + bounds.width / 2, top + 22))
        );
      },
      await firstCrop.elementHandle(),
    );
    await page.setViewportSize({ width: 390, height: 740 });
    await page.getByRole("heading", { name: "Gesichter zum Prüfen", exact: true }).waitFor();
    const profileActions = page.getByRole("button", {
      name: "Gesamtes Personenprofil bearbeiten",
      exact: true,
    });
    await profileActions.scrollIntoViewIfNeeded();
    const cropGeometry = () =>
      firstCrop.evaluate((crop) => ({
        y: crop.getBoundingClientRect().y,
        contentHeight: crop.closest(".page-content").scrollHeight,
      }));
    const beforeProfileActions = await cropGeometry();
    await profileActions.press("Enter");
    const profileActionPanel = page.getByRole("group", {
      name: "Gesamtes Personenprofil bearbeiten",
      exact: true,
    });
    await profileActionPanel
      .getByText("Diese Aktionen betreffen alle Gesichter des Profils.")
      .waitFor();
    const profilePanelBounds = await profileActionPanel.boundingBox();
    assert.ok(
      profilePanelBounds &&
        profilePanelBounds.x >= 0 &&
        profilePanelBounds.x + profilePanelBounds.width <= 390 &&
        profilePanelBounds.y >= 0 &&
        profilePanelBounds.y + profilePanelBounds.height <= 740,
      "The whole-profile action popover must fit the viewport",
    );
    assert.deepEqual(
      await cropGeometry(),
      beforeProfileActions,
      "Opening tools moved the evidence",
    );
    await page.keyboard.press("Escape");
    await profileActionPanel.waitFor({ state: "hidden" });
    await profileActions.and(page.locator(":focus")).waitFor();
    const firstCheck = page.getByRole("checkbox", {
      name: `Gesicht ${first.face_id} auswählen`,
      exact: true,
    });
    const secondCheck = page.getByRole("checkbox", {
      name: `Gesicht ${second.face_id} auswählen`,
      exact: true,
    });
    const move = page.getByRole("button", { name: "Zu „Ohne Namen“ verschieben", exact: true });
    assert.ok(await move.isDisabled());
    await firstCheck.and(page.locator("input:enabled")).waitFor();
    await firstCheck.press("Space");
    assert.equal(await secondCheck.isChecked(), false);
    await screenshot(page, "people-assignment-review");
    assert.ok(
      await page
        .locator(".assignment-review__detail")
        .evaluate((detail) => detail.scrollWidth <= detail.clientWidth + 1),
      "Selecting a face makes the review wider than its container",
    );
    await move.click();
    await page.getByRole("button", { name: "Zuordnungen neu laden" }).click();
    await firstCheck.and(page.locator("input:enabled")).waitFor();
    assert.equal(await firstCheck.isChecked(), false, "Stale review retained an old selection");
    await firstCheck.press("Space");
    await move.click();
    const correctionFeedback = page.locator(".assignment-review__feedback", {
      hasText: "1 Gesicht zu „Ohne Namen“ verschoben.",
    });
    const undoButton = correctionFeedback.getByRole("button", { name: "Rückgängig", exact: true });
    await undoButton.waitFor();
    await correctionFeedback.and(page.locator(":focus")).waitFor();
    await page.keyboard.press("Tab");
    assert.ok(
      await undoButton.evaluate((button) => button === document.activeElement),
      "Undo is not the next keyboard action",
    );
    await page.keyboard.press("Enter");
    await page.getByText(/Rückgängig gemacht: 1 Gesicht zu „Ohne Namen“/).waitFor();
    assert.equal(faceWrites.length, 2);
    assert.deepEqual(faceWrites[1], {
      action: "move_to_unnamed",
      face_ids: [first.face_id],
      person_id: person.id,
      library_id: libraryId,
      case_id: hint.id,
      case_anchor_id: first.face_id,
      kind: "outlier",
      expected_faces: [
        {
          id: first.face_id,
          cluster_id: first.cluster_id,
          review_status: "active",
          person_name: person.name,
          assignment_origin: "unknown",
          is_trusted: false,
        },
      ],
    });

    await page.setViewportSize({ width: 320, height: 720 });
    await page
      .waitForFunction(() => document.documentElement.scrollWidth <= window.innerWidth)
      .catch(async (error) => {
        const overflowing = await page.evaluate(() =>
          [...document.querySelectorAll("body *")]
            .filter((element) => {
              const bounds = element.getBoundingClientRect();
              return bounds.width && bounds.right > innerWidth + 1;
            })
            .slice(0, 10)
            .map((element) => element.className || element.tagName),
        );
        throw new Error(`Small review has horizontal overflow: ${overflowing.join(", ")}`, {
          cause: error,
        });
      });
    await page.goto(`${webBase}/#/gesichter-pruefen/zuordnungen/gesicht/${first.face_id}`);
    await page.getByRole("heading", { name: `Zuordnung zu ${person.name}` }).waitFor();
    assert.equal(
      await profileNav.count(),
      0,
      "A single-face review displayed the profile navigation",
    );
    assert.equal(
      await page.getByRole("button", { name: "In Aktivitäten ansehen", exact: true }).count(),
      0,
      "Exact face review advertised an unrelated library-wide background scan",
    );
    const directFace = page.getByRole("checkbox", {
      name: `Gesicht ${first.face_id} auswählen`,
      exact: true,
    });
    assert.equal(await directFace.isChecked(), false);
    await directFace.and(page.locator("input:enabled")).waitFor();
    await directFace.press("Space");
    await page.getByRole("button", { name: "Als Referenz bestätigen", exact: true }).click();
    await page.getByText(new RegExp(`als Referenz für „${person.name}“ bestätigt`)).waitFor();
    assert.deepEqual(referenceWrites[0].face_ids, [first.face_id]);
    await page.getByRole("button", { name: `Originalfoto für ${first.filename} öffnen` }).click();
    const highlighted = page.getByRole("dialog", { name: "Bildansicht", exact: true });
    await highlighted
      .locator(`[data-face-id="${first.face_id}"].hologram-overlay--highlighted .hologram-box`)
      .waitFor();
    const markers = highlighted.getByRole("button", { name: "Gesichtsmarkierungen", exact: true });
    await markers.press("Space");
    assert.equal(await markers.getAttribute("aria-pressed"), "false");
    assert.equal(await highlighted.locator(".hologram-overlay").count(), 0);
    await markers.press("Space");
    await highlighted.locator(".hologram-overlay--highlighted .hologram-box").waitFor();
    await page.keyboard.press("Escape");
    await highlighted.waitFor({ state: "hidden" });

    await page.goto(`${webBase}/${profile}`);
    await page
      .getByRole("button", { name: /^Foto öffnen:/ })
      .first()
      .press("Enter");
    const original = page.getByRole("dialog", { name: "Bildansicht", exact: true });
    await original.getByRole("button", { name: "Bilddetails" }).click();
    await original
      .getByRole("button", { name: new RegExp(`${person.name}: Zuordnung prüfen`) })
      .click();
    await page.waitForURL("**/#/gesichter-pruefen/zuordnungen/gesicht/*");

    const personPhotos = await page.request.get(
      `${webBase}/api/person-directory/${person.id}/photos?limit=1`,
    );
    const {
      items: [originPhoto],
    } = await personPhotos.json();
    assert.ok(originPhoto, "A named photo is required for the photo return path");
    await page.goto(`${webBase}/#/bilder`);
    const photoSearch = page.getByRole("searchbox", { name: "Fotos suchen" });
    await photoSearch.fill(originPhoto.filename);
    await page
      .getByRole("search", { name: "Fotobibliothek" })
      .getByRole("button", { name: "Suchen", exact: true })
      .click();
    await page
      .getByRole("button", { name: `${originPhoto.filename} in Galerie öffnen`, exact: true })
      .click();
    await original.getByRole("button", { name: "Bilddetails" }).click();
    await original
      .getByRole("button", { name: new RegExp(`${person.name}: Zuordnung prüfen`) })
      .click();
    await page
      .getByRole("button", { name: `Profil von ${person.name} öffnen`, exact: true })
      .click();
    await openFindings();
    await page.waitForURL(`**/${review}`);
    await page.getByRole("button", { name: "Zurück zum Foto", exact: true }).click();
    await page.waitForURL("**/#/bilder");
    await original.waitFor();
    assert.equal(
      await photoSearch.inputValue(),
      originPhoto.filename,
      "Returning through the profile discarded the photo filter",
    );
    await page.keyboard.press("Escape");
    await original.waitFor({ state: "hidden" });

    await page.goto(`${webBase}/#/gesichter-pruefen/zuordnungen`);
    await caseButton.waitFor();
    const firstHint = await caseButton.boundingBox();
    assert.ok(firstHint && firstHint.y < 720, "The compact view hid all hints below the fold");
    await screenshot(page, "assignment-review");
    await page.getByRole("button", { name: "Nächster Prüfbereich" }).click();
    await page.getByText("Im geprüften Teil wurden keine Hinweise gefunden.").waitFor();
    const limitedNotice = page.getByText("Vergleich nur teilweise möglich.");
    await limitedNotice.and(page.locator(":focus")).waitFor();
    const limits = page.getByRole("button", {
      name: "Vergleichsgrenzen",
      exact: true,
    });
    const beforeLimits = await limitedNotice.boundingBox();
    await limits.press("Enter");
    await page.getByText(/berücksichtigt Face Manager nur einen Teil/).waitFor();
    assert.deepEqual(await limitedNotice.boundingBox(), beforeLimits);
    await page.keyboard.press("Escape");
    await limits.and(page.locator(":focus")).waitFor();
    assert.ok(scans.includes(1000), "Next scan reused the first face range");
    await page.setViewportSize({ width: 1212, height: 799 });
    assert.ok(await limitedNotice.isVisible(), "Desktop review concealed the limited comparison");
    await page.getByRole("button", { name: "Vorheriger Prüfbereich" }).click();
    await caseButton.waitFor();

    assert.equal(weakReads.some(Boolean), false, "Advisory pairs were requested without opting in");
    const openPair = page.getByRole("button", {
      name: /^Zweiergruppe mit wenig Vergleichsmaterial/,
    });
    assert.equal(await openPair.count(), 0);
    await chooseReviewTool("Unbenannte Gruppen prüfen");
    await openPair.waitFor();
    assert.ok(weakReads.at(-1));
    assert.equal(await page.getByRole("button", { name: /^Frühere Aussortierung/ }).count(), 0);
    await page.setViewportSize({ width: 320, height: 720 });
    await openPair.press("Enter");
    const split = page.getByRole("button", {
      name: "In zwei Einzelgesichter trennen",
      exact: true,
    });
    await split.waitFor();
    assert.ok(await split.isDisabled());
    assert.equal(await page.getByRole("button", { name: "Als Referenz bestätigen" }).count(), 0);
    assert.equal(
      await page.getByRole("combobox", { name: "Person suchen oder neuen Namen eingeben" }).count(),
      0,
    );
    assert.equal(await page.getByText("Gesamtes Personenprofil bearbeiten").count(), 0);
    await page.getByRole("button", { name: `Originalfoto für ${first.filename} öffnen` }).click();
    await highlighted
      .locator(`[data-face-id="${first.face_id}"].hologram-overlay--highlighted .hologram-box`)
      .waitFor();
    await page.keyboard.press("Escape");
    await highlighted.waitFor({ state: "hidden" });
    await firstCheck.check();
    assert.ok(await split.isDisabled(), "One selection enabled a split that affects both faces");
    await secondCheck.check();
    assert.ok(
      await page
        .locator(".assignment-review__detail")
        .evaluate((detail) => detail.scrollWidth <= detail.clientWidth + 1),
      "The selected pair overflows the narrow review",
    );
    const cropBoxes = await page
      .locator(".assignment-review__face-photo")
      .evaluateAll((photos) => photos.map((photo) => photo.getBoundingClientRect().top));
    assert.equal(cropBoxes.length, 2);
    assert.equal(
      cropBoxes[0],
      cropBoxes[1],
      "The narrow pair view placed the comparison images on separate rows",
    );
    await screenshot(page, "assignment-review-weak-pair");
    await split.click();
    await page.getByRole("button", { name: "Zuordnungen neu laden" }).click();
    await firstCheck.and(page.locator("input:enabled")).waitFor();
    assert.equal(
      await firstCheck.isChecked(),
      false,
      "A stale pair preserved the prior action selection",
    );
    assert.equal(
      await secondCheck.isChecked(),
      false,
      "A stale pair preserved the second selected face",
    );
    await firstCheck.check();
    assert.ok(await split.isDisabled());
    await secondCheck.check();
    await split.click();
    await page
      .getByText("Gruppe getrennt. Beide Gesichter findest du einzeln unter „Ohne Namen“.", {
        exact: true,
      })
      .waitFor();
    assert.deepEqual(weakWrites[1], {
      library_id: libraryId,
      case_id: weakPair.id,
      face_ids: [first.face_id, second.face_id],
    });
    await page
      .locator(".assignment-review__feedback")
      .getByRole("button", { name: "Rückgängig", exact: true })
      .click();
    await page
      .getByText("Rückgängig gemacht: 2 Gesichter aus einer unbenannten Gruppe getrennt.", {
        exact: true,
      })
      .waitFor();
    await openPair.click();
    const confirmGroup = page.getByRole("button", { name: "Gruppe bestätigen", exact: true });
    assert.ok(await confirmGroup.isDisabled());
    await firstCheck.check();
    assert.ok(await confirmGroup.isDisabled());
    await secondCheck.check();
    await confirmGroup.click();
    await page.getByText("Die Zweiergruppe wurde bestätigt.", { exact: true }).waitFor();
    assert.deepEqual(resolutionWrites.at(-1).face_ids, [first.face_id, second.face_id]);
    assert.equal(resolutionWrites.at(-1).action, "confirm_group");
    await page
      .locator(".assignment-review__feedback")
      .getByRole("button", { name: "Rückgängig", exact: true })
      .click();
    await page
      .getByText("Rückgängig gemacht: 2 Gesichter als gemeinsame Gruppe bestätigt.", {
        exact: true,
      })
      .waitFor();
    weakHistoryAvailable = false;
    await chooseReviewTool("Erneut prüfen");
    await openPair.click();
    await firstCheck.check();
    await secondCheck.check();
    assert.ok(await split.isDisabled(), "An operation requiring Undo was enabled without history");
    await page.getByRole("button", { name: "Hinweis ausblenden", exact: true }).click();
    await page
      .getByText("Hinweis ausgeblendet. Die Gesichter bleiben in derselben Gruppe.", {
        exact: true,
      })
      .waitFor();
    assert.deepEqual(weakWrites[2], { library_id: libraryId, case_id: weakPair.id });
    await chooseReviewTool("Aktuelle Hinweise");
    await caseButton.waitFor();
    assert.equal(weakReads.at(-1), false);
    assert.equal(
      comparisonReads.some(Boolean),
      false,
      "Neutral comparisons were requested without opting in",
    );
    await chooseReviewTool("Profilaufnahmen vergleichen");
    const openComparison = page.getByRole("button", {
      name: /^Unterschiedliche Aufnahmen im Profil/,
    });
    await openComparison.waitFor();
    assert.equal(comparisonReads.at(-1), true);
    await openComparison.press("Enter");
    const detail = page.locator(".assignment-review__detail");
    const evidenceGroups = detail.getByRole("region", { name: /Teilgruppe/ });
    await detail
      .getByRole("heading", { name: /^Ist das dieselbe Person/ })
      .and(page.locator(":focus"))
      .waitFor();
    assert.equal(await evidenceGroups.count(), 2);
    const qualityNote = detail.getByText(/Mindestens ein Ausschnitt ist schwer vergleichbar/);
    assert.equal(await qualityNote.count(), 1);
    assert.equal(await evidenceGroups.nth(0).getByText("5 Gesichter", { exact: true }).count(), 1);
    assert.equal(await evidenceGroups.nth(1).getByText("4 Gesichter", { exact: true }).count(), 1);
    assert.equal(await detail.getByRole("checkbox").count(), 0);
    assert.equal(
      await detail
        .getByRole("button", {
          name: /zuordnen|verschieben|aussortieren|Referenz bestätigen|Zusammenführung/i,
        })
        .count(),
      0,
    );
    assert.equal(await detail.getByRole("button", { name: "Personenprofil öffnen" }).count(), 1);
    const compareOriginals = detail.getByRole("button", {
      name: "Originalfotos vergleichen",
      exact: true,
    });
    await compareOriginals.press("Enter");
    const originalComparison = page.getByRole("dialog", { name: "Fotos vergleichen", exact: true });
    await originalComparison.waitFor();
    const zoomControls = originalComparison.getByRole("group", { name: /^Zoom für/ });
    assert.equal(
      await zoomControls.count(),
      1,
      "Only the active photo has controls in the compact layout",
    );
    const firstZoom = await zoomControls.getAttribute("aria-label");
    const candidate = originalComparison.getByRole("button", { name: "B · Vergleich" });
    await candidate.click();
    assert.equal(await candidate.getAttribute("aria-pressed"), "true");
    assert.equal(await zoomControls.count(), 1);
    assert.notEqual(await zoomControls.getAttribute("aria-label"), firstZoom);
    await page.keyboard.press("Escape");
    await originalComparison.waitFor({ state: "hidden" });
    await compareOriginals.and(page.locator(":focus")).waitFor();
    assert.equal(await detail.getByRole("checkbox", { checked: true }).count(), 0);
    const chooseCompared = detail.getByRole("button", { name: "Gesichter auswählen", exact: true });
    await chooseCompared.press("Enter");
    assert.equal(await detail.getByRole("checkbox", { checked: true }).count(), 0);
    await evidenceGroups
      .nth(1)
      .getByRole("checkbox", { name: `Gesicht ${second.face_id} auswählen` })
      .check();
    assert.equal(await evidenceGroups.nth(0).getByRole("checkbox", { checked: true }).count(), 0);
    await detail.getByRole("button", { name: "Zuordnung als Referenz bestätigen" }).click();
    await page
      .locator(".assignment-review__feedback")
      .getByRole("button", { name: "Rückgängig", exact: true })
      .click();
    await page
      .getByText("Rückgängig gemacht: 1 Gesicht als Referenz bestätigt.", { exact: true })
      .waitFor();
    assert.equal(resolutionWrites.at(-1).case_id, neutralComparison.id);
    assert.deepEqual(resolutionWrites.at(-1).face_ids, [second.face_id]);
    await chooseCompared.press("Enter");
    const profileLink = detail.getByRole("button", { name: "Personenprofil öffnen" });
    await profileLink.press("Enter");
    await page.waitForURL(`**/${profile}`);
    await page.goBack();
    await profileLink.and(page.locator(":focus")).waitFor();
    assert.equal(await evidenceGroups.count(), 2, "Browser Back lost the comparison evidence");
    const comparedGeometry = await evidenceGroups.evaluateAll((groups) =>
      groups.map((group) => ({
        width: group.getBoundingClientRect().width,
        firstCropTop: group.querySelector("ul button").getBoundingClientRect().top,
      })),
    );
    const [left, right] = comparedGeometry;
    assert.ok(
      Math.abs(left.width - right.width) < 1,
      "The comparison groups have different widths",
    );
    assert.ok(
      Math.abs(left.firstCropTop - right.firstCropTop) < 1,
      "Counts misaligned the comparison crops",
    );
    assert.ok(await detail.evaluate((element) => element.scrollWidth <= element.clientWidth + 1));
    for (const [index, member] of [first, second].entries()) {
      const photo = evidenceGroups
        .nth(index)
        .getByRole("button", { name: `Originalfoto für ${member.filename} öffnen` });
      if (index === 0) await photo.press("Enter");
      else await photo.tap();
      await highlighted
        .locator(`[data-face-id="${member.face_id}"].hologram-overlay--highlighted .hologram-box`)
        .waitFor();
      await page.keyboard.press("Escape");
      await photo.and(page.locator(":focus")).waitFor();
    }
    await page.getByRole("button", { name: /Zu den Hinweisen/ }).press("Enter");
    await openComparison.and(page.locator(":focus")).waitFor();
    await openComparison.press("Enter");
    await detail.getByRole("button", { name: "Vergleich ausblenden" }).press("Enter");
    await page
      .locator(".assignment-review__feedback")
      .filter({ hasText: "Profilvergleich ausgeblendet." })
      .and(page.locator(":focus"))
      .waitFor();
    assert.deepEqual(comparisonDismissals, [
      { library_id: libraryId, person_id: person.id, case_id: neutralComparison.id },
    ]);
    await chooseReviewTool("Erneut prüfen");
    await openComparison.waitFor({ state: "hidden" });
    assert.equal(faceWrites.length, 2, "Viewing or dismissing comparisons changed assignments");
    showExactCopy = true;
    await chooseReviewTool("Aktuelle Hinweise");
    await page
      .getByRole("button", { name: /^Getrennte Gesichter auf Kopien desselben Fotos/ })
      .press("Enter");
    await detail
      .getByText(
        "Mehrere Dateien zeigen dasselbe Foto. Die getrennten Ausschnitte sind derselben Person zugeordnet.",
      )
      .waitFor();
    assert.equal(
      await qualityNote.count(),
      0,
      "An exact-copy conflict was weakened by an unrelated quality hint",
    );
    await detail.getByRole("checkbox", { name: `Gesicht ${first.face_id} auswählen` }).check();
    await detail.getByRole("checkbox", { name: `Gesicht ${second.face_id} auswählen` }).check();
    assert.ok(
      await detail.getByRole("button", { name: "Zuordnung als Referenz bestätigen" }).isDisabled(),
    );
    assert.equal(
      await detail.getByRole("combobox").count(),
      0,
      "Multiple known co-photo faces could be assigned to one name",
    );
    await page.getByRole("button", { name: /Zu den Hinweisen/ }).press("Enter");
    // Closing a case returns focus to its list entry on the next animation frame.
    // Wait for it: a key press sent before that frame would reach the closed case.
    await page
      .getByRole("button", { name: /^Getrennte Gesichter auf Kopien desselben Fotos/ })
      .and(page.locator(":focus"))
      .waitFor();
    const trustedConflictOpener = page.getByRole("button", {
      name: /^Möglicher Widerspruch zu bestätigten Referenzen/,
    });
    await trustedConflictOpener.press("Enter");
    await detail.getByText("Vergleichsprofil", { exact: false }).first().waitFor();
    assert.equal(await detail.getByRole("checkbox").count(), 0);
    assert.equal(
      await detail
        .getByRole("button", {
          name: /zuordnen|verschieben|aussortieren|Referenz bestätigen|Zusammenführung/i,
        })
        .count(),
      0,
    );
    assert.equal(await detail.getByRole("button", { name: "Vergleichsprofil öffnen" }).count(), 1);
    await page.getByRole("button", { name: /Zu den Hinweisen/ }).press("Enter");
    await trustedConflictOpener.and(page.locator(":focus")).waitFor();
    showUnnamedCopy = true;
    await chooseReviewTool("Unbenannte Gruppen prüfen");
    await page
      .getByRole("button", { name: /^Getrennte Gesichter auf Kopien desselben Fotos/ })
      .press("Enter");
    await detail
      .getByText(
        "Mehrere Dateien zeigen dasselbe Foto. Die getrennten Ausschnitte liegen in derselben unbenannten Gruppe.",
      )
      .waitFor();
    assert.equal(await detail.getByRole("checkbox").count(), 0);
    assert.equal(
      await detail.getByRole("button", { name: /trennen|Zu „Ohne Namen“ verschieben/i }).count(),
      0,
    );
    assert.equal(await detail.getByRole("button", { name: "Gesichtsgruppe öffnen" }).count(), 1);
    await page.goto(`${webBase}/#/gesichter-pruefen/zuordnungen/gesicht/${second.face_id}`);
    await page
      .getByRole("button", { name: /^Getrennte Gesichter auf Kopien desselben Fotos/ })
      .press("Enter");
    await detail
      .getByRole("button", { name: `Originalfoto für ${first.filename} öffnen` })
      .waitFor();
    assert.equal(
      await detail.getByRole("checkbox", { name: `Gesicht ${first.face_id} auswählen` }).count(),
      0,
    );
    await detail.getByRole("checkbox", { name: `Gesicht ${second.face_id} auswählen` }).check();
    await detail.getByRole("button", { name: "Zuordnung als Referenz bestätigen" }).click();
    const referenceFeedback = page
      .locator(".assignment-review__feedback")
      .filter({ hasText: `1 Gesicht als Referenz für „${person.name}“ bestätigt.` });
    await referenceFeedback.getByRole("button", { name: "Rückgängig", exact: true }).click();
    await page
      .getByText("Rückgängig gemacht: 1 Gesicht als Referenz bestätigt.", { exact: true })
      .waitFor();
    assert.deepEqual(resolutionWrites.at(-1).face_ids, [second.face_id]);
    assert.equal(resolutionWrites.at(-1).face_id, second.face_id);
    assert.equal(resolutionWrites.at(-1).case_anchor_id, first.face_id);

    exercisePaging = true;
    await page.goto(`${webBase}/#/gesichter-pruefen/zuordnungen`);
    const more = page.getByRole("button", { name: "Weitere Hinweise laden" });
    await more.click();
    await page
      .getByText("Die Hinweise wurden aktualisiert. Die Liste beginnt wieder auf der ersten Seite.")
      .waitFor();
    assert.equal(
      await page
        .getByRole("button", { name: /^Getrennte Gesichter auf Kopien desselben Fotos/ })
        .count(),
      0,
    );
    assert.equal(
      await profileNav.count(),
      0,
      "The global assignment review displayed the profile navigation",
    );

    comparisonDismissed = false;
    const scopedCase = `${review}/profilvergleiche/${neutralComparison.id}`;
    await page.goto(`${webBase}/${scopedCase}`);
    await page.reload();
    await detail.getByRole("heading", { name: /^Ist das dieselbe Person/ }).waitFor();
    const historyOpener = page.getByRole("button", { name: "Änderungsverlauf", exact: true });
    await historyOpener.waitFor();
    assert.match((await historyOpener.innerText()).trim(), /^(Änderungsverlauf|Verlauf)$/);
    await historyOpener.press("Enter");
    const historyDialog = page.getByRole("dialog", { name: "Änderungsverlauf", exact: true });
    await historyDialog.waitFor();
    await page.keyboard.press("Escape");
    await historyOpener.and(page.locator(":focus")).waitFor();
    assert.equal(new URL(page.url()).hash, scopedCase);
    await reviewTools.waitFor();
    assert.equal(await corrections.getAttribute("aria-current"), "true");
    assert.equal(await photos.getAttribute("href"), profile);

    exercisePaging = false;
    activityPhase = "waiting";
    await page.goto(`${webBase}/#/gesichter-pruefen/zuordnungen`);
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await page.getByText("Die Prüfung steht noch aus.", { exact: true }).waitFor();
    await page.getByRole("button", { name: "In Aktivitäten ansehen" }).press("Enter");
    const activities = page.getByRole("region", { name: "Aktivitäten", exact: true });
    const reviewTask = activities.locator('[data-activity-task="library:assignment-review"]');
    await reviewTask.and(page.locator(":focus")).waitFor();
    await reviewTask.getByText("Wartet", { exact: true }).waitFor();
    activityPhase = "running";
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await reviewTask
      .getByText("Gesichter werden auf mögliche Fehler geprüft. 12 Gesichter geprüft.", {
        exact: true,
      })
      .waitFor();
    await reviewTask.getByRole("link", { name: "Mögliche Fehler ansehen" }).click();
    await page.waitForURL("**/#/gesichter-pruefen/zuordnungen");
    await activities.waitFor({ state: "hidden" });
    activityPhase = "idle";
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await page.getByRole("button", { name: "Aktivitäten", exact: false }).first().click();
    await activities.waitFor();
    await reviewTask.waitFor({ state: "hidden" });
    console.log(
      "PASS assignment review: profile links and direct case, archive, partial scan, weak pair, neutral comparison and exact copy warnings",
    );
  } finally {
    await page.close();
  }
};
