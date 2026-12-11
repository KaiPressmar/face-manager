const assert = require('node:assert/strict');

// Batch review per person: keyboard selection, a stale batch that keeps the exclusions,
// accept with undo feedback, a busy library that is retried, and "Nicht diese Person".
module.exports = async function personBatchReviewFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1180, 812, errors);
  const portrait = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';
  const group = (clusterId, faceIds) => ({
    cluster_id: clusterId, face_ids: faceIds, face_confidences: faceIds.map(() => 0.9),
    preview_face_ids: faceIds, face_count: faceIds.length, confidence: 0.9, min_confidence: 0.85,
    best_distance: 0.3, min_votes: 3, min_margin: 0.1,
  });
  let annaToken = '1.1.first';
  let annaAccepted = false;
  let benFaces = [2101, 2102];
  const anna = () => ({
    person_id: 1, person_name: 'Anna Beispiel', face_count: 6, group_count: 3, token: annaToken, group_offset: 0,
    groups: [group(31, [2001, 2002, 2003]), group(32, [2004, 2005]), group(33, [2006])],
  });
  const ben = () => ({
    person_id: 2, person_name: 'Ben Muster', face_count: benFaces.length, group_count: 1, token: `1.2.${benFaces.length}`,
    group_offset: 0, groups: [group(41, benFaces)],
  });
  const accepts = [];
  const dismissals = [];
  let dismissAttempts = 0;

  try {
    // Per-group proposals stay empty, so the batch is the only content of "Vorschläge".
    await page.route('**/api/person-suggestions', (route) => route.fulfill({
      headers: { 'X-Person-Suggestions-Pending': '0', 'X-Person-Suggestions-Reviewable': '1' }, json: [],
    }));
    await page.route('**/api/review-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/2\d{3}\/crop\?/, (route) => route.fulfill({ contentType: 'image/svg+xml', body: portrait }));
    await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, (route) => {
      const personId = Number(new URL(route.request().url()).searchParams.get('person_id')) || undefined;
      const items = [...(annaAccepted ? [] : [anna()]), ...(benFaces.length ? [ben()] : [])]
        .filter((item) => personId === undefined || item.person_id === personId);
      return route.fulfill({ json: {
        library_id: 'fixture', generation: 1, pending: false, reviewable: true,
        total: items.length, offset: 0, limit: 10, items,
      } });
    });
    await page.route('**/api/person-batch-suggestions/accept', (route) => {
      const body = route.request().postDataJSON();
      accepts.push(body);
      if (accepts.length === 1) {
        // Someone else changed the proposals meanwhile: the token is outdated.
        annaToken = '1.1.second';
        return route.fulfill({ status: 409, json: { detail: 'Die Sammelvorschläge haben sich geändert.' } });
      }
      annaAccepted = true;
      return route.fulfill({ json: {
        status: 'ok', accepted_count: body.face_ids.length, cluster_ids: [31, 33],
        history_action: { id: 'batch-history-1', action: 'accept_person_batch', face_count: body.face_ids.length },
      } });
    });
    await page.route('**/api/person-batch-suggestions/dismiss', (route) => {
      dismissAttempts += 1;
      if (dismissAttempts === 1) {
        return route.fulfill({ status: 503, headers: { 'Retry-After': '1' }, json: { detail: 'Die Bibliothek ist beschäftigt.' } });
      }
      const body = route.request().postDataJSON();
      dismissals.push(body);
      benFaces = benFaces.filter((id) => !body.face_ids.includes(id));
      return route.fulfill({ json: { dismissed_count: body.face_ids.length } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen`);
    const modes = page.getByRole('group', { name: 'Vorschläge anzeigen' });
    await modes.getByRole('button', { name: /Pro Person/ }).and(page.locator('[aria-pressed="true"]')).waitFor();
    const card = page.locator('[data-person-batch="1"]');
    await card.getByRole('heading', { name: '6 Gesichter in 3 Gruppen sehen aus wie Anna Beispiel' }).waitFor();
    const queue = page.getByRole('navigation', { name: 'Personen mit Sammelvorschlägen' });
    assert.equal(await queue.getByRole('button').count(), 2);

    const tile = (faceId) => page.locator(`[data-batch-face="${faceId}"]`);
    const checked = async (faceId) => (await tile(faceId).getAttribute('aria-checked')) === 'true';
    for (const faceId of [2001, 2002, 2003, 2004, 2005, 2006]) assert.equal(await checked(faceId), true);

    // Click deselects one face; J moves to the next group, X excludes it, Enter accepts.
    await tile(2001).click();
    assert.equal(await checked(2001), false);
    await page.keyboard.press('j');
    await tile(2004).and(page.locator(':focus')).waitFor();
    await page.keyboard.press('x');
    assert.equal(await checked(2004), false);
    assert.equal(await checked(2005), false);
    await card.getByRole('button', { name: '3 Gesichter „Anna Beispiel“ zuordnen' }).waitFor();
    await card.getByRole('button', { name: 'Nicht diese Person (3 Gesichter)' }).waitFor();
    await page.keyboard.press('Enter');

    // The stale batch reloads; the exclusions stay.
    await card.getByText(/Deine Abwahl bleibt erhalten\./).waitFor();
    assert.deepEqual(accepts[0], { person_id: 1, token: '1.1.first', face_ids: [2002, 2003, 2006], record_history: true });
    assert.equal(await checked(2001), false);
    assert.equal(await checked(2004), false, 'Enter toggled the focused face');
    assert.equal(await checked(2005), false);
    const accept = card.getByRole('button', { name: '3 Gesichter „Anna Beispiel“ zuordnen' });
    await accept.click();

    await page.getByText('3 Gesichter „Anna Beispiel“ zugeordnet.').waitFor();
    assert.equal(accepts.length, 2);
    assert.equal(accepts[1].token, '1.1.second');
    assert.deepEqual(accepts[1].face_ids, [2002, 2003, 2006]);

    // The queue moves on to the next person.
    const benCard = page.locator('[data-person-batch="2"]');
    await benCard.getByRole('heading', { name: '2 Gesichter in 1 Gruppe sehen aus wie Ben Muster' }).waitFor();
    await tile(2101).and(page.locator(':focus')).waitFor();
    await page.keyboard.press('Space');
    assert.equal(await checked(2101), false);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await benCard.evaluate((section) => section.scrollWidth <= section.clientWidth + 1),
      'The batch card must fit within a compact viewport');

    // A busy library is retried once, with a visible notice.
    await benCard.getByRole('button', { name: 'Nicht diese Person (1 Gesicht)' }).click();
    await page.locator('.library-busy-notice[role="status"]').getByText('Bibliothek ist kurz beschäftigt – wird wiederholt …').waitFor();
    await benCard.getByRole('heading', { name: '1 Gesicht in 1 Gruppe sieht aus wie Ben Muster' }).waitFor();
    assert.equal(dismissAttempts, 2);
    assert.deepEqual(dismissals, [{ person_id: 2, face_ids: [2101] }]);

    // The per-group view stays one click away.
    await modes.getByRole('button', { name: /Einzelne Gruppen/ }).click();
    await page.locator('.person-batch-review').waitFor({ state: 'detached' });
  } finally {
    await page.close();
  }
};
