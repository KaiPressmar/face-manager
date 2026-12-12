const assert = require('node:assert/strict');
const guards = require('./browser-guards.cjs');

const reviewRoot = '#/gesichter-pruefen/person';
const libraryId = 'person-profile-review-browser-fixture';
const portrait = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';

const people = [
  { id: 1, name: 'Anna Beispiel', clusterId: 31, faceId: 9101, caseId: 'a'.repeat(64), evidenceId: 9201 },
  { id: 2, name: 'Ben Beispiel', clusterId: 42, faceId: 9102, caseId: 'b'.repeat(64), evidenceId: 9202 },
];

const profilePath = (person) => `${reviewRoot}/${person.id}`;
const suggestionsPath = (person) => `${profilePath(person)}/vorschlaege`;
const proposalPath = (person, clusterId = person.clusterId) => `${suggestionsPath(person)}/gruppe/${clusterId}`;
const casePath = (person) => `${profilePath(person)}/zuordnungen/hinweis/${person.caseId}`;

const proposal = (person) => ({
  cluster_id: person.clusterId, person_id: person.id, person_name: person.name, recommended: true,
  proposal_token: `profile-proposal-${person.id}`, face_ids: [person.faceId], preview_face_ids: [person.faceId],
  reference_face_ids: [], face_count: 1, support_count: 1,
});

const finding = (person) => ({
  id: person.caseId, kind: 'outlier', reason_code: 'unusual_cluster', person_id: person.id, person_name: person.name,
  faces: [{
    face_id: person.evidenceId, image_id: person.evidenceId, cluster_id: person.clusterId + 100,
    person_id: person.id, person_name: person.name, review_status: 'active', assignment_origin: 'automatic',
    filename: `${person.name.split(' ')[0]}-Hinweis.jpg`,
  }],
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
    items: [], total: 0, has_more: false, checked_backups: 0, skipped_conflicts: 0,
    dismissed_count: 0, latest_batch: null,
  };

  try {
    await page.route((url) => url.pathname === '/api/person-suggestions', (route) => {
      const { searchParams } = new URL(route.request().url());
      const personId = Number(searchParams.get('person_id'));
      suggestionReads.push({ personId, limit: searchParams.get('limit') });
      return route.fulfill({
        headers: {
          'X-Assignment-Library-Id': libraryId,
          'X-Person-Suggestions-Pending': '0',
          'X-Person-Suggestions-Reviewable': '1',
        },
        json: people.filter((person) => (!personId || person.id === personId) && !accepted.has(person.id)).map(proposal),
      });
    });
    await page.route('**/api/review-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/person-suggestions/accept', (route) => {
      const data = route.request().postDataJSON();
      writes.push(data);
      for (const assignment of data.assignments) accepted.add(assignment.person_id);
      return route.fulfill({ json: { status: 'ok', accepted_count: data.assignments.length } });
    });
    await page.route((url) => url.pathname === '/api/assignment-review', (route) => {
      const { searchParams } = new URL(route.request().url());
      const personId = Number(searchParams.get('person_id'));
      const person = people.find((item) => item.id === personId);
      assignmentReads.push({ personId, includeArchive: searchParams.get('include_archive') });
      const items = (person ? [person] : people).map(finding);
      if (personId === anna.id) {
        items.unshift({ ...finding(anna), id: 'c'.repeat(64), kind: 'same_photo', reason_code: undefined });
      }
      return route.fulfill({ json: {
        library_id: libraryId, items, total: items.length, has_more: false, complete: true, scanned_count: items.length,
        person: person ? { id: person.id, name: person.name } : null,
        face: null, history_available: true, history_blocked_reason: null, archive,
      } });
    });
    await page.route(/\/api\/faces\/(?:910[12]|920[12])\/crop\?/, (route) =>
      route.fulfill({ contentType: 'image/svg+xml', body: portrait }));

    const navigation = page.getByRole('navigation', { name: 'Bereiche der Person' });
    const photos = navigation.getByRole('link', { name: 'Fotos', exact: true });
    const corrections = navigation.getByRole('link', { name: 'Gesichter korrigieren', exact: true });
    const suggestions = navigation.getByRole('link', { name: 'Vorschläge', exact: true });
    const positive = page.getByRole('region', { name: 'Passende Gesichter', exact: true });
    const negative = page.getByRole('region', { name: 'Auffällige Zuordnungen', exact: true });
    const card = (region, destination) => region.locator(`a[href="${destination}"]`);
    const proposalDetail = page.getByRole('region', { name: 'Gruppe prüfen', exact: true });

    await page.goto(`${webBase}/${profilePath(anna)}`);
    await card(positive, proposalPath(anna)).waitFor();
    await card(negative, casePath(anna)).waitFor();
    assert.ok(await navigation.evaluate((nav) => nav.scrollWidth <= nav.clientWidth + 1),
      'Person navigation overflowed at 390 px');
    await guards.assertNoBrokenWords(page, 'nav[aria-label="Bereiche der Person"] a', 'Person profile tabs at 390 px');
    await guards.assertNoHorizontalOverflow(page, { widths: [320, 390], context: 'Person profile' });
    assert.equal(await suggestions.getAttribute('href'), suggestionsPath(anna));
    assert.equal(await photos.getAttribute('aria-current'), 'page');
    assert.equal(await card(positive, proposalPath(ben)).count(), 0);
    assert.equal(await card(negative, casePath(ben)).count(), 0);
    assert.ok(suggestionReads.some(({ personId, limit }) => personId === anna.id && limit === '3'));
    assert.ok(assignmentReads.some(({ personId, includeArchive }) => personId === anna.id && includeArchive === 'false'));

    await page.setViewportSize({ width: 320, height: 568 });
    const reveal = page.getByText('Vorschläge und Prüfhinweise', { exact: true });
    await reveal.waitFor();
    await card(positive, proposalPath(anna)).waitFor({ state: 'hidden' });
    await reveal.click();
    await card(positive, proposalPath(anna)).waitFor();
    await page.setViewportSize({ width: 390, height: 844 });

    const correctionPath = `${profilePath(anna)}/korrigieren`;
    await corrections.press('Enter');
    await page.waitForURL(`${webBase}/${correctionPath}`);
    await card(positive, proposalPath(anna)).waitFor();
    await card(negative, casePath(anna)).press('Enter');
    await page.waitForURL(`${webBase}/${casePath(anna)}`);
    await page.getByRole('heading', { name: /^Ungewöhnliche Gesichtsgruppe · Anna/ }).waitFor();
    await page.goBack();
    await page.waitForURL(`${webBase}/${correctionPath}`);
    await card(negative, casePath(anna)).waitFor();
    assert.equal(await corrections.getAttribute('aria-current'), 'page');

    await card(positive, proposalPath(anna)).click();
    await page.waitForURL(`${webBase}/${proposalPath(anna)}`);
    await proposalDetail.getByRole('heading', { name: /^Zuordnung zu Anna/ }).waitFor();
    assert.equal(await suggestions.getAttribute('aria-current'), 'page');
    await proposalDetail.getByRole('button', { name: '1 ausgewähltes Gesicht zuordnen', exact: true }).click();
    await page.waitForURL(`${webBase}/${suggestionsPath(anna)}`);
    await proposalDetail.waitFor({ state: 'hidden' });
    assert.deepEqual(writes, [{ record_history: true, assignments: [{
      cluster_id: anna.clusterId, person_id: anna.id, proposal_token: proposal(anna).proposal_token,
      face_ids: [anna.faceId], scope: 'detail',
    }] }]);

    await page.goto(`${webBase}/${proposalPath(anna, ben.clusterId)}`);
    await page.getByText('Dieser Vorschlag ist nicht mehr offen.', { exact: true }).waitFor();
    assert.equal(await proposalDetail.count(), 0, 'Another person’s proposal was opened using the wrong profile');
    assert.equal(writes.length, 1);
    assert.equal(await suggestions.getAttribute('href'), suggestionsPath(anna));

    await page.goto(`${webBase}/${profilePath(ben)}`);
    await card(positive, proposalPath(ben)).waitFor();
    await card(negative, casePath(ben)).waitFor();
    assert.equal(await card(positive, proposalPath(anna)).count(), 0);
    assert.equal(await card(negative, casePath(anna)).count(), 0);
    assert.ok(suggestionReads.some(({ personId, limit }) => personId === ben.id && limit === '3'));
    assert.ok(assignmentReads.some(({ personId, includeArchive }) => personId === ben.id && includeArchive === 'false'));
    console.log('PASS profile review: both scoped sections, exact links, Back, confirmation and foreign proposal guard');
  } finally {
    await page.close();
  }
};
