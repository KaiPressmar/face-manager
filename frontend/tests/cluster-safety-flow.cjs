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

/**
 * „Ohne Namen“ stacks every unnamed group. The header (title, „Ganze Gruppe auswählen“, actions) acts on
 * the selected group, so the stack must show that group whenever the selection moves on its own: after
 * an assignment continues with the next group and after the order changes (P2-01, P2-09).
 */
async function openStackFollowsSelection(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  const sizes = [30, 12, 28, 14, 26, 16, 24, 18, 22, 20];
  let groups = [group(40, 'Anna Beispiel'), ...sizes.map((size, index) => ({ ...group(41 + index, null), face_count: size }))];
  const anna = { id: 1, name: 'Anna Beispiel' };
  const ben = { id: 2, name: 'Ben Beispiel' };
  const writes = [];
  let history = { library_id: libraryId, revision: 1, undo: null, redo: null, entries: [] };
  const makeFace = (id, clusterId) => ({ id, image_id: id, cluster_id: clusterId, person_name: null, review_status: 'active',
    bbox_x: 5, bbox_y: 5, bbox_w: 25, bbox_h: 25 });
  const header = page.locator('.cluster-detail-topbar');
  const wholeGroup = header.locator('[data-select-whole-group]');
  const person = page.getByRole('combobox', { name: 'Person suchen oder neuen Namen eingeben', exact: true });
  /** Title of the header, the highlighted card and the card at the top of the visible stack. */
  const shownGroups = () => page.evaluate(() => {
    const content = document.querySelector('.cluster-detail-layout__content');
    const overflow = getComputedStyle(content).overflowY;
    const scroller = overflow === 'auto' || overflow === 'scroll' ? content : content.closest('.page-content');
    const view = scroller.getBoundingClientRect();
    const top = Math.max(view.top, content.getBoundingClientRect().top);
    const cards = [...document.querySelectorAll('.cluster-group-card')];
    const visible = cards.find((card) => card.getBoundingClientRect().bottom > top + 40);
    return {
      header: document.querySelector('.cluster-detail-topbar__entity strong')?.textContent,
      active: document.querySelector('.cluster-group-card--active')?.getAttribute('aria-label'),
      visible: visible?.getAttribute('aria-label'),
    };
  });
  const expectShown = async (label, reason) => {
    await page.waitForFunction((expected) => {
      const active = document.querySelector('.cluster-group-card--active');
      return document.querySelector('.cluster-detail-topbar__entity strong')?.textContent === expected
        && active?.getAttribute('aria-label') === expected && active.querySelector('input[type="checkbox"]');
    }, label).catch(async (error) => {
      assert.fail(`${reason}: ${JSON.stringify(await shownGroups())} (${error.message.split('\n')[0]})`);
    });
    // Scrolling happens two frames after the faces arrived.
    await page.waitForTimeout(250);
    assert.deepEqual(await shownGroups(), { header: label, active: label, visible: label }, reason);
  };
  try {
    await page.route('**/api/clusters-overview', (route) => route.fulfill({ json: {
      clusters: groups, review_groups: [], first_cluster: null, assignment_library_id: libraryId,
    } }));
    await page.route('**/api/clusters', (route) => route.fulfill({ json: groups }));
    await page.route('**/api/face-review-groups', (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/clusters\/\d+\/faces$/, (route) => {
      const id = Number(new URL(route.request().url()).pathname.split('/')[3]);
      const summary = groups.find((item) => item.cluster_id === id);
      if (!summary) return route.fulfill({ status: 404, json: { detail: 'not found' } });
      return route.fulfill({ json: { ...summary, assignment_library_id: libraryId,
        faces: Array.from({ length: summary.face_count }, (_, index) => makeFace(id * 100 + index, id)) } });
    });
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) => route.fulfill({ contentType: 'image/svg+xml', body: crop }));
    await page.route('**/api/persons', (route) => route.fulfill({ json: [anna, ben] }));
    await page.route('**/api/person-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/review-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/action-history(\?.*)?$/, (route) => route.fulfill({ json: history }));
    await page.route('**/api/faces/action-history/undo', (route) => {
      const payload = route.request().postDataJSON();
      writes.push(payload);
      const undone = { ...history.undo, undone: true };
      groups = [...groups, removed.pop()].sort((left, right) => left.cluster_id - right.cluster_id);
      history = { ...history, revision: history.revision + 1, undo: null, redo: undone, entries: [undone] };
      return route.fulfill({ json: { action: undone, history } });
    });
    const removed = [];
    await page.route('**/api/faces/batch', (route) => {
      const payload = route.request().postDataJSON();
      writes.push(payload);
      const clusterId = Math.floor(payload.face_ids[0] / 100);
      removed.push(groups.find((item) => item.cluster_id === clusterId));
      groups = groups.filter((item) => item.cluster_id !== clusterId);
      const action = { id: `assign-${clusterId}`, action: 'assign_person', face_count: payload.face_ids.length,
        person_name: payload.person_name, created_at: '2026-10-01T12:00:00Z', undone: false };
      history = { ...history, revision: history.revision + 1, undo: action, entries: [action, ...history.entries] };
      return route.fulfill({ json: { status: 'ok', cluster_id: 40, updated_count: payload.face_ids.length, history_action: action } });
    });

    await page.goto(webBase + '/#/gesichter-pruefen/gruppe/44');
    await expectShown('Gruppe 44', 'Opening a group from the list did not show it');
    await wholeGroup.click();
    await person.and(page.locator(':focus')).waitFor();
    // Enter takes the only matching person into the field, the next Enter assigns; Enter never creates one.
    await person.fill('Ben');
    await page.getByText('1 passende Person – Enter übernimmt sie.', { exact: true }).waitFor();
    await person.press('Enter');
    await page.getByText('Vorhandenes Profil „Ben Beispiel“ verwenden.', { exact: true }).waitFor();
    assert.equal(await person.inputValue(), 'Ben Beispiel');
    assert.equal(writes.length, 0, 'Enter on a partial name assigned before the person was shown');
    await person.press('Enter');
    await expectShown('Gruppe 45', 'After an assignment the stack showed another group than the header');
    assert.equal(writes.length, 1);
    assert.equal(writes[0].person_name, 'Ben Beispiel');
    assert.deepEqual(writes[0].face_ids, Array.from({ length: 14 }, (_, index) => 4400 + index));
    // Keyboard work continues in the next group instead of at the page start.
    await wholeGroup.and(page.locator(':focus')).waitFor();
    assert.match(await wholeGroup.textContent(), /^Ganze Gruppe auswählen \(26 Gesichter\)$/);

    // The notice offers the change history's undo for exactly this assignment.
    const notice = page.locator('.review-workflow-feedback').filter({ hasText: '14 Gesichter „Ben Beispiel“ zugeordnet.' });
    const undo = notice.getByRole('button', { name: 'Zuordnung rückgängig', exact: true });
    assert.equal(await undo.getAttribute('aria-keyshortcuts'), 'Control+Z');
    assert.match(await undo.textContent(), /Strg\+Z/);
    await undo.click();
    await page.getByRole('status').filter({ hasText: 'Rückgängig gemacht: 14 Gesichter „Ben Beispiel“ zugeordnet.' }).waitFor();
    assert.deepEqual(writes[1], { library_id: libraryId, revision: 2, action_id: 'assign-44' });
    await page.getByRole('button', { name: /^Gruppe 44 / }).first().waitFor();
    assert.notEqual(await page.evaluate(() => document.activeElement?.localName), 'body', 'Undo from the notice dropped focus');

    await page.getByRole('combobox', { name: 'Reihenfolge', exact: true }).selectOption('smallest');
    await expectShown('Gruppe 45', 'After sorting the stack showed another group than the header');
    await page.getByRole('combobox', { name: 'Größe', exact: true }).selectOption('2-3');
    await page.getByRole('combobox', { name: 'Größe', exact: true }).selectOption('11+');
    await expectShown('Gruppe 42', 'After filtering by size the stack showed another group than the header');
    console.log('PASS clustering safety: header and visible group stay the same after assigning and sorting');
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
  const anna = { id: 1, name: 'Anna Beispiel' };
  const entry = {
    person_id: anna.id, person_name: anna.name, token: '1.1.only', face_count: 2, group_count: 1, group_offset: 0,
    groups: [{ cluster_id: 61, face_ids: [6101, 6102], face_confidences: [0.9, 0.9], preview_face_ids: [6101, 6102],
      face_count: 2, confidence: 0.9, min_confidence: 0.85, best_distance: 0.3, min_votes: 3, min_margin: 0.1 }],
  };
  try {
    await page.route('**/api/persons', (route) => route.fulfill({ json: [anna] }));
    await page.route('**/api/person-suggestions', (route) => route.fulfill({
      headers: { 'X-Person-Suggestions-Pending': '0', 'X-Person-Suggestions-Reviewable': '1' },
      json: [{ cluster_id: 62, person_id: anna.id, person_name: anna.name, recommended: true, confidence: 0.9,
        proposal_token: 'groups-proposal', face_ids: [6201], preview_face_ids: [6201], reference_face_ids: [],
        face_count: 1, support_count: 1 }],
    }));
    await page.route('**/api/review-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) => route.fulfill({ contentType: 'image/svg+xml', body: crop }));
    await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, (route) => route.fulfill({ json: batchReady
      ? { library_id: libraryId, generation: 2, pending: false, reviewable: true, total: 1, offset: 0, limit: 10, items: [entry] }
      : { library_id: libraryId, generation: 1, pending: true, reviewable: false, total: 0, offset: 0, limit: 10, items: [] } }));
    // The live stream tells the page when the per-person pass is done.
    await page.route('**/api/events', (route) => {
      const body = 'retry: 1000\n\n' + (announce ? 'event: person-suggestions\ndata: {}\n\n' : '');
      announce = false;
      return route.fulfill({ contentType: 'text/event-stream', body });
    });

    let releaseGroups;
    const groupsHeld = new Promise((resolve) => { releaseGroups = resolve; });
    await page.route('**/api/clusters-overview', async (route) => {
      await groupsHeld;
      return route.fulfill({ json: { clusters: [group(63, null)], review_groups: [], first_cluster: null,
        assignment_library_id: libraryId } });
    });

    await page.goto(webBase + '/#/gesichter-pruefen/vorschlaege');
    // A count that is still loading is announced as such and not read out as a dash.
    const unnamedTab = page.getByRole('navigation', { name: 'Prüfbereiche' }).getByRole('button', { name: 'Ohne Namen wird geladen', exact: true });
    await unnamedTab.and(page.locator('[aria-busy="true"]')).waitFor();
    releaseGroups();
    await page.getByRole('navigation', { name: 'Prüfbereiche' }).getByRole('button', { name: 'Ohne Namen 1', exact: true }).waitFor();
    const modes = page.getByRole('group', { name: 'Vorschläge anzeigen' });
    const groupsMode = modes.getByRole('button', { name: /^Einzelne Gruppen/ });
    await groupsMode.and(page.locator('[aria-pressed="true"]')).waitFor();
    await modes.getByRole('button', { name: 'Pro Person wird berechnet …', exact: true }).waitFor();
    await page.getByText('Pro Person wird noch berechnet. Bis dahin kannst du hier unter „Einzelne Gruppen“ schon Vorschläge prüfen.',
      { exact: true }).waitFor();
    const proposal = page.getByRole('button', { name: 'Vorschlag für Anna Beispiel prüfen', exact: true });
    await proposal.hover();
    await page.mouse.wheel(0, 40);

    batchReady = true;
    announce = true;
    const offer = page.getByRole('status').filter({ hasText: 'Pro Person ist jetzt bereit (1).' });
    await offer.waitFor();
    assert.equal(await groupsMode.getAttribute('aria-pressed'), 'true', 'The finished Pro Person view replaced the list in use');
    assert.equal(await proposal.isVisible(), true);
    await offer.getByRole('button', { name: 'Anzeigen', exact: true }).click();
    await modes.getByRole('button', { name: /^Pro Person 1$/ }).and(page.locator('[aria-pressed="true"]')).waitFor();
    await offer.waitFor({ state: 'hidden' });
    console.log('PASS clustering safety: finished Pro Person view waits while single groups are in use');
  } finally {
    await page.close();
  }
}

module.exports = async function clusterSafetyFlow(browser, errors, newPage, webBase) {
  await suggestionModeStaysWhileInUse(browser, errors, newPage, webBase);
  await openStackFollowsSelection(browser, errors, newPage, webBase);
  await guardedLegacyManagement(browser, errors, newPage, webBase);
  await acceptedProposalUndo(browser, errors, newPage, webBase);
  await generalReviewEntry(browser, errors, newPage, webBase);
};
