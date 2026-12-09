const assert = require('node:assert/strict');

const libraryId = 'cluster-safety-test';
const group = (id, name) => ({ cluster_id: id, cluster_label: 'Gruppe ' + id, person_name: name, face_count: 1 });
const crop = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><rect width="40" height="40" fill="#456"/></svg>';

async function guardedLegacyManagement(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  const anna = { id: 1, name: 'Anna Beispiel', photo_count: 1, representative_face_id: null, assignment_library_id: libraryId };
  const ben = { id: 2, name: 'Ben Beispiel' };
  const assigned = group(31, anna.name);
  const unnamed = group(32, null);
  const groups = [assigned, unnamed];
  const writes = [];
  try {
    const clusterDetails = ({ cluster_id, person_name, ...item }) => ({
      ...item, cluster_id, person_name, assignment_library_id: libraryId,
      faces: [{ id: cluster_id, image_id: 1, cluster_id, person_name, review_status: 'active',
        bbox_x: 5, bbox_y: 5, bbox_w: 25, bbox_h: 25 }],
    });
    await page.route('**/api/clusters-overview', (route) => route.fulfill({ json: {
      clusters: groups, review_groups: [], first_cluster: clusterDetails(assigned), assignment_library_id: libraryId,
    } }));
    await page.route('**/api/clusters', (route) => route.fulfill({ json: groups }));
    await page.route(/\/api\/clusters\/3[12]\/faces$/, (route) => {
      const id = Number(new URL(route.request().url()).pathname.split('/')[3]);
      return route.fulfill({ json: clusterDetails(groups.find((item) => item.cluster_id === id)) });
    });
    await page.route('**/api/persons', (route) => route.fulfill({ json: [anna, ben] }));
    await page.route('**/api/person-directory/1', (route) => route.fulfill({ json: anna }));
    await page.route('**/api/persons/1', (route) => {
      writes.push(route.request().postDataJSON());
      return route.fulfill({ json: { person_id: ben.id } });
    });
    await page.route('**/api/person-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/review-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/faces/batch', (route) => route.fulfill({ json: { cluster_id: unnamed.cluster_id } }));

    await page.goto(webBase + '/#/gesichter-pruefen/gruppe/31');
    await page.getByRole('button', { name: 'Person bearbeiten', exact: true }).click();
    const management = page.getByRole('dialog', { name: 'Person verwalten', exact: true });
    await management.getByRole('button', { name: 'Ändern', exact: true }).click();
    await management.getByRole('textbox', { name: 'Vollständiger Name', exact: true }).fill(ben.name);
    await management.getByRole('button', { name: 'Zusammenführung prüfen', exact: true }).click();
    assert.deepEqual(writes, [], 'Entering an existing name sent an unconfirmed whole-profile write');
    const confirmation = page.getByRole('dialog', { name: 'Personen zusammenführen', exact: true });
    await confirmation.getByText(/Alle zugeordneten Gesichter wechseln/).waitFor();
    await confirmation.getByRole('button', { name: 'Personen zusammenführen', exact: true }).click();
    await confirmation.waitFor({ state: 'hidden' });
    assert.deepEqual(writes, [{ name: ben.name, expected_target_person_id: ben.id,
      expected_library_id: libraryId, expected_source_name: anna.name }]);

    await page.goto(webBase + '/#/gesichter-pruefen/gruppe/32');
    const face = page.getByRole('checkbox', { name: 'Gesicht 32 auswählen', exact: true });
    await face.check();
    await page.getByRole('button', { name: /^Ohne Namen / }).click();
    assert.ok(await face.isChecked(), 'Clicking the active work area discarded the face selection');
    const person = page.getByRole('combobox', { name: 'Person suchen oder neuen Namen eingeben', exact: true });
    await person.fill(ben.name);
    await page.getByText('Vorhandenes Profil „Ben Beispiel“ verwenden.', { exact: true }).waitFor();
    await person.fill('Neue Testperson');
    await page.getByText('Kein vorhandenes Profil mit diesem Namen gefunden.', { exact: true }).waitFor();
    await page.getByRole('button', { name: '„Neue Testperson“ anlegen und 1 Gesicht zuordnen', exact: true }).click();
    await page.getByRole('button', { name: 'Weitere passende Gesichter prüfen', exact: true }).click();
    await page.waitForURL('**/#/gesichter-pruefen/vorschlaege');
    console.log('PASS clustering safety: guarded whole-profile merger and explicit first-naming follow-up');
  } finally {
    await page.close();
  }
}

async function acceptedProposalUndo(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 740, errors);
  const proposal = {
    cluster_id: 3, person_id: 1, person_name: 'Anna Beispiel', confidence: 0.9, best_distance: 0.15,
    runner_up_margin: 0.35, support_count: 1, face_count: 1, support_ratio: 1, recommended: true,
    proposal_token: 'undoable-suggestion', face_ids: [17501], preview_face_ids: [17501], reference_face_ids: [],
  };
  const acceptedAction = { id: 'saved-proposal', action: 'accept_person_suggestions', face_count: 1, person_name: null,
    created_at: '2026-10-01T12:00:00Z', undone: false };
  const writes = [];
  let accepted = false;
  try {
    await page.route('**/api/person-suggestions', (route) => route.fulfill({ json: accepted ? [] : [proposal] }));
    await page.route('**/api/review-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/17501\/crop\?/, (route) => route.fulfill({ contentType: 'image/svg+xml', body: crop }));
    await page.route('**/api/person-suggestions/accept', (route) => {
      writes.push(route.request().postDataJSON());
      accepted = true;
      return route.fulfill({ json: { accepted_count: 1, history_action: acceptedAction } });
    });
    const history = () => ({ library_id: libraryId, revision: accepted ? 1 : 2, undo: accepted ? acceptedAction : null,
      redo: null, entries: accepted ? [acceptedAction] : [] });
    await page.route('**/api/faces/action-history', (route) => route.fulfill({ json: history() }));
    await page.route('**/api/faces/action-history/undo', (route) => {
      writes.push(route.request().postDataJSON());
      accepted = false;
      return route.fulfill({ json: { action: { ...acceptedAction, undone: true }, history: history() } });
    });
    await page.goto(webBase + '/#/gesichter-pruefen/vorschlaege/person/3');
    await page.getByRole('button', { name: '1 ausgewähltes Gesicht zuordnen', exact: true }).click();
    await page.getByRole('button', { name: 'Rückgängig', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Rückgängig gemacht: 1 Gesicht aus bestätigten Vorschlägen zugeordnet.' }).waitFor();
    await page.getByRole('button', { name: 'Vorschlag für Anna Beispiel prüfen', exact: true }).waitFor();
    assert.deepEqual(writes, [{ assignments: [{ cluster_id: 3, person_id: 1, proposal_token: proposal.proposal_token,
      face_ids: [17501], scope: 'detail' }], record_history: true },
    { action_id: acceptedAction.id, revision: 1, library_id: libraryId }]);
    console.log('PASS clustering safety: recorded proposal acceptance can be undone in compact view');
  } finally {
    await page.close();
  }
}

async function generalReviewEntry(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  try {
    const unnamed = group(32, null);
    await page.route('**/api/clusters-overview', (route) => route.fulfill({ json: {
      clusters: [unnamed], review_groups: [], first_cluster: null, assignment_library_id: libraryId,
    } }));
    await page.route('**/api/clusters', (route) => route.fulfill({ json: [unnamed] }));
    await page.route('**/api/person-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/review-suggestions', (route) => route.fulfill({ json: [] }));
    await page.goto(`${webBase}/#/gesichter-pruefen`);
    await page.getByRole('button', { name: /^Ohne Namen / }).and(page.locator('[aria-current="page"]')).waitFor();
    assert.equal(new URL(page.url()).hash, '#/gesichter-pruefen');
    await page.goto(`${webBase}/#/gesichter-pruefen/vorschlaege`);
    await page.getByRole('button', { name: /^Vorschläge / }).and(page.locator('[aria-current="page"]')).waitFor();
    assert.equal(new URL(page.url()).hash, '#/gesichter-pruefen/vorschlaege');
  } finally {
    await page.close();
  }
}

module.exports = async function clusterSafetyFlow(browser, errors, newPage, webBase) {
  await guardedLegacyManagement(browser, errors, newPage, webBase);
  await acceptedProposalUndo(browser, errors, newPage, webBase);
  await generalReviewEntry(browser, errors, newPage, webBase);
};
