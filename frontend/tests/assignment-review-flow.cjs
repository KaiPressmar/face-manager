const assert = require('node:assert/strict');

const person = { id: 1, name: 'Anna Beispiel' };
const libraryId = 'assignment-review-browser-fixture';
const profile = '#/gesichter-pruefen/person/1';
const review = `${profile}/zuordnungen`;
const face = (id, cluster, filename) => ({
  face_id: id, image_id: id, cluster_id: cluster, person_id: person.id, person_name: person.name,
  review_status: 'active', assignment_origin: 'unknown', filename,
});
const first = face(3, 1, 'Tokio-002.jpg');
const second = face(6, 8, 'Sydney-005.jpg');
const archiveOnly = face(9, 9, 'Tokio-008.jpg');
const hint = {
  id: 'a'.repeat(64), kind: 'outlier', person_id: person.id, person_name: person.name,
  faces: [first, second], reference_face_ids: [12], reason_code: 'unusual_cluster',
};
const archiveCase = (item, id) => ({
  id, archive_token: id, kind: 'archive', person_id: person.id, person_name: person.name,
  faces: [item], reference_face_ids: [], restore_status: 'unknown_person', source_name: 'Bibliothek-alt.sqlite',
  source_date: '2025-12-15T12:00:00Z',
});
const archiveCases = [archiveCase(first, 'b'.repeat(64)), archiveCase(archiveOnly, 'c'.repeat(64))];
const conflictingBackup = {
  id: 'd'.repeat(64), kind: 'archive', person_id: person.id, person_name: person.name, faces: [second],
  reference_face_ids: [], reason_code: 'conflicting_backup_evidence',
};

module.exports = async function assignmentReviewFlow(browser, errors, newPage, webBase, screenshot) {
  const page = await newPage(browser, 390, 740, errors);
  const archiveWrites = [];
  const faceWrites = [];
  const referenceWrites = [];
  const scans = [];
  const undoAction = {
    id: 'face-action', action: 'move_to_unnamed', face_count: 1, person_name: null,
    created_at: '2026-11-30T12:00:00Z', undone: false,
  };
  let latestBatch = null;
  let archived = [];
  let remaining = hint.faces;
  let trusted = [];
  let history = { library_id: libraryId, revision: 0, undo: null, redo: null, entries: [] };

  try {
    await page.route((url) => url.pathname === '/api/assignment-review', (route) => {
      const params = new URL(route.request().url()).searchParams;
      const focus = Number(params.get('face_id'));
      const scanAfter = Number(params.get('scan_after'));
      scans.push(scanAfter);
      const items = !scanAfter && remaining.length ? [{ ...hint, faces: remaining }] : [];
      const backupItems = [...archiveCases, conflictingBackup]
        .filter((item) => !archived.includes(item.id) && (!focus || item.faces[0].face_id === focus));
      return route.fulfill({ json: {
        library_id: libraryId, items, total: items.length, has_more: false, scanned_count: 3,
        complete: Boolean(focus), comparison_limited: Boolean(scanAfter), next_scan_after: scanAfter || focus ? null : 1000,
        background_status: { pending: Boolean(focus), checked_faces: 0, suggestions: 0, complete: false },
        person: params.has('person_id') || focus ? person : null,
        face: [first, second, archiveOnly].find((item) => item.face_id === focus) ?? null,
        history_available: true, history_blocked_reason: null,
        archive: {
          items: backupItems, total: backupItems.length, has_more: false, checked_backups: 2, skipped_conflicts: 1,
          dismissed_count: 0, latest_batch: latestBatch,
          diagnostics: { available_backups: 1, skipped_backups: 0, scan_limited: false, backup_sources: [] },
        },
      } });
    });
    await page.route('**/api/assignment-review/archive/apply', (route) => {
      const body = route.request().postDataJSON();
      archiveWrites.push(body);
      archived = body.tokens;
      latestBatch = { batch_id: 'archive-batch', count: archived.length };
      return route.fulfill({ json: latestBatch });
    });
    await page.route('**/api/assignment-review/archive/undo', (route) => {
      archiveWrites.push(route.request().postDataJSON());
      const previous = latestBatch;
      latestBatch = null;
      archived = [];
      return route.fulfill({ json: previous });
    });
    await page.route('**/api/assignment-review/references/1?*', (route) => route.fulfill({ json: {
      items: [{ ...first, is_trusted: trusted.includes(first.face_id) }, { ...second, is_trusted: trusted.includes(second.face_id) }],
      total: 2, has_more: false,
    } }));
    await page.route('**/api/assignment-review/references', (route) => {
      const body = route.request().postDataJSON();
      referenceWrites.push(body);
      trusted = body.face_ids;
      return route.fulfill({ json: { updated_count: trusted.length, history_action: null } });
    });
    await page.route('**/api/faces/batch', (route) => {
      const body = route.request().postDataJSON();
      faceWrites.push(body);
      if (faceWrites.length === 1) return route.fulfill({ status: 409, json: { detail: 'Die Gesichtsauswahl wurde geändert.' } });
      remaining = remaining.filter((item) => !body.face_ids.includes(item.face_id));
      history = { ...history, undo: undoAction, revision: 1, entries: [undoAction] };
      return route.fulfill({ json: { updated_count: body.face_ids.length, history_action: undoAction } });
    });
    await page.route('**/api/faces/action-history', (route) => route.fulfill({ json: history }));
    await page.route('**/api/faces/action-history/undo', (route) => {
      assert.deepEqual(route.request().postDataJSON(), { action_id: undoAction.id, library_id: libraryId, revision: 1 });
      remaining = hint.faces;
      history = { ...history, undo: null, redo: undoAction, revision: 2 };
      return route.fulfill({ json: { action: undoAction, history } });
    });

    await page.goto(`${webBase}/${profile}`);
    await page.getByRole('button', { name: 'Auffällige Zuordnungen prüfen', exact: true }).press('Enter');
    await page.waitForURL(`**/${review}`);
    await page.getByRole('heading', { name: 'Zuordnungen prüfen' }).waitFor();
    assert.equal(archiveWrites.length + faceWrites.length, 0, 'Opening the review wrote an assignment');
    const archiveTab = page.getByRole('button', { name: /^Frühere Aussortierung\s+3$/ });
    await archiveTab.click();
    const conflictOpener = page.getByRole('button', { name: /^Widersprüchlicher Sicherungshinweis/ });
    await conflictOpener.press('Enter');
    await page.getByRole('heading', { name: /^Widersprüchlicher Sicherungshinweis/ }).waitFor();
    assert.equal(await page.getByRole('button', { name: 'Früheren Archivstatus wiederherstellen' }).count(), 0);
    await page.getByRole('button', { name: /Zu den Hinweisen/ }).press('Enter');
    await conflictOpener.and(page.locator(':focus')).waitFor();
    const profileFaces = page.getByText('Gesichter im Profil', { exact: true });
    await profileFaces.click();
    const profileSelection = page.locator('details').filter({ has: profileFaces });
    await profileSelection.getByRole('checkbox', { name: `Gesicht ${first.face_id} auswählen` }).check();
    await profileSelection.getByRole('checkbox', { name: `Gesicht ${second.face_id} auswählen` }).check();
    await profileSelection.getByText(/2 Gesichter ausgewählt/).waitFor();
    assert.ok(await profileSelection.getByRole('button', { name: 'Zu „Ohne Namen“ verschieben' }).isEnabled());
    await profileFaces.click();
    const archivedFirst = page.getByRole('checkbox', { name: `Früheren Archivstatus für ${first.filename} auswählen` });
    const archivedOther = page.getByRole('checkbox', { name: `Früheren Archivstatus für ${archiveOnly.filename} auswählen` });
    assert.equal(await archivedFirst.isChecked(), false);
    await archivedOther.and(page.locator('input:enabled')).waitFor();
    await page.getByRole('button', { name: 'Geladene Treffer auswählen' }).click();
    assert.ok(await archivedFirst.isChecked());
    assert.ok(await archivedOther.isChecked());
    await archivedOther.press('Space');
    assert.equal(await archivedOther.isChecked(), false);
    await page.getByRole('button', { name: 'Archivstatus für 1 Gesicht wiederherstellen' }).click();
    const confirmation = page.getByRole('dialog', { name: 'Früheren Archivstatus wiederherstellen?' });
    await confirmation.getByRole('button', { name: 'Archivstatus wiederherstellen' }).click();
    await archivedFirst.waitFor({ state: 'hidden' });
    assert.deepEqual(archiveWrites[0], { tokens: [archiveCases[0].id], library_id: libraryId, person_id: person.id });
    await page.reload();
    await page.getByRole('button', { name: 'Letzte Archivkorrektur rückgängig machen' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Archivkorrektur rückgängig machen' }).click();
    await archivedFirst.waitFor();
    assert.deepEqual(archiveWrites[1], { batch_id: 'archive-batch', library_id: libraryId });

    const currentTab = page.getByRole('button', { name: /^Aktuelle Hinweise/ });
    await currentTab.click();
    const caseButton = page.getByRole('button', { name: /^Ungewöhnlich/ });
    await caseButton.press('Enter');
    await page.getByRole('heading', { name: 'Gesichter zum Prüfen', exact: true }).waitFor();
    await page.getByText(/Der Ausschnitt öffnet das Originalfoto/).waitFor();
    const firstCheck = page.getByRole('checkbox', { name: `Gesicht ${first.face_id} auswählen`, exact: true });
    const secondCheck = page.getByRole('checkbox', { name: `Gesicht ${second.face_id} auswählen`, exact: true });
    const move = page.getByRole('button', { name: 'Zu „Ohne Namen“ verschieben', exact: true });
    assert.ok(await move.isDisabled());
    await firstCheck.and(page.locator('input:enabled')).waitFor();
    await firstCheck.press('Space');
    assert.equal(await secondCheck.isChecked(), false);
    assert.ok(await page.locator('.assignment-review__detail').evaluate((detail) =>
      detail.scrollWidth <= detail.clientWidth + 1), 'Selecting a face makes the review wider than its container');
    await move.click();
    await page.getByRole('button', { name: 'Zuordnungen neu laden' }).click();
    await firstCheck.and(page.locator('input:enabled')).waitFor();
    assert.equal(await firstCheck.isChecked(), false, 'Stale review retained an old selection');
    await firstCheck.press('Space');
    await move.click();
    const correctionFeedback = page.locator('.assignment-review__feedback', { hasText: '1 Gesicht zu „Ohne Namen“ verschoben.' });
    const undoButton = correctionFeedback.getByRole('button', { name: 'Rückgängig', exact: true });
    await undoButton.waitFor();
    await correctionFeedback.and(page.locator(':focus')).waitFor();
    await page.keyboard.press('Tab');
    assert.ok(await undoButton.evaluate((button) => button === document.activeElement), 'Undo is not the next keyboard action');
    await page.keyboard.press('Enter');
    await page.getByText(/Rückgängig gemacht: 1 Gesicht zu „Ohne Namen“/).waitFor();
    assert.equal(faceWrites.length, 2);
    assert.deepEqual(faceWrites[1], {
      action: 'move_to_unnamed', face_ids: [first.face_id], review_source_person_id: person.id, expected_library_id: libraryId,
      expected_faces: [{ id: first.face_id, cluster_id: first.cluster_id, review_status: 'active', person_name: person.name,
        assignment_origin: 'unknown', is_trusted: false }],
    });

    await page.setViewportSize({ width: 320, height: 720 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'Small review has horizontal overflow');
    await page.goto(`${webBase}/#/gesichter-pruefen/zuordnungen/gesicht/${first.face_id}`);
    await page.getByRole('heading', { name: `Zuordnung zu ${person.name}` }).waitFor();
    assert.equal(await page.getByText('Auffällige Zuordnungen werden im Hintergrund gesucht.', { exact: true }).count(), 0,
      'Exact face review advertised an unrelated library-wide background scan');
    const directFace = page.getByRole('checkbox', { name: `Gesicht ${first.face_id} auswählen`, exact: true });
    assert.equal(await directFace.isChecked(), false);
    await directFace.and(page.locator('input:enabled')).waitFor();
    await directFace.press('Space');
    await page.getByRole('button', { name: 'Als Referenz bestätigen', exact: true }).click();
    await page.getByText(new RegExp(`als Referenz für „${person.name}“ bestätigt`)).waitFor();
    assert.deepEqual(referenceWrites[0].face_ids, [first.face_id]);
    await page.getByRole('button', { name: `Originalfoto für ${first.filename} öffnen` }).click();
    const highlighted = page.getByRole('dialog', { name: 'Bildansicht', exact: true });
    await highlighted.locator(`[data-face-id="${first.face_id}"].hologram-overlay--highlighted .hologram-box`).waitFor();
    await page.keyboard.press('Escape');
    await highlighted.waitFor({ state: 'hidden' });

    await page.goto(`${webBase}/${profile}`);
    await page.getByRole('button', { name: /^Foto öffnen:/ }).first().press('Enter');
    const original = page.getByRole('dialog', { name: 'Bildansicht', exact: true });
    await original.getByRole('button', { name: 'Bilddetails' }).click();
    await original.getByRole('button', { name: new RegExp(`${person.name}: Zuordnung prüfen`) }).click();
    await page.waitForURL('**/#/gesichter-pruefen/zuordnungen/gesicht/*');

    await page.goto(`${webBase}/#/gesichter-pruefen/zuordnungen`);
    await currentTab.click();
    const firstHint = await caseButton.boundingBox();
    assert.ok(firstHint && firstHint.y < 720, 'The compact view hid all hints below the fold');
    await screenshot(page, 'assignment-review');
    await page.getByRole('button', { name: 'Nächster Prüfbereich' }).click();
    await page.getByText('Im geprüften Teil wurden keine Hinweise gefunden.').waitFor();
    const limitedNotice = page.getByText('Vergleich nur teilweise möglich.');
    await limitedNotice.and(page.locator(':focus')).waitFor();
    await page.getByText('Warum ist der Vergleich begrenzt?', { exact: true }).press('Enter');
    await page.getByText(/berücksichtigt Face Manager nur einen Teil/).waitFor();
    assert.ok(scans.includes(1000), 'Next scan reused the first face range');
    await page.setViewportSize({ width: 1212, height: 799 });
    assert.ok(await limitedNotice.isVisible(), 'Desktop review concealed the limited comparison');
    await page.getByRole('button', { name: 'Vorheriger Prüfbereich' }).click();
    await caseButton.waitFor();
    console.log('PASS assignment review: profile selection, exact photo, conflicting backup, partial restore, stale move, undo, references and scan continuation');
  } finally {
    await page.close();
  }
};
