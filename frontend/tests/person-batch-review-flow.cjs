const assert = require('node:assert/strict');

// Batch review per person: keyboard selection, „accept all“ including groups not seen yet,
// a stale batch that keeps the exclusions, a person that stays settled after accepting,
// a busy library that is retried, „Nicht diese Person“, and a selection above the server
// limit that is saved in steps and stops at a photo conflict.
module.exports = async function personBatchReviewFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1180, 812, errors);
  const portrait = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';
  const person = (person_id, person_name, token, groups) => ({ person_id, person_name, token, groups, gone: new Set() });
  const range = (start, count) => Array.from({ length: count }, (_, index) => start + index);
  // Anna: 48 faces in 45 groups, so the first page (40 groups) leaves 5 faces unseen.
  const anna = person(1, 'Anna Beispiel', '1.1.first', [
    [31, [2001, 2002, 2003]], [32, [2004, 2005]], [33, [2006]], ...range(0, 42).map((index) => [100 + index, [2100 + index]]),
  ]);
  const ben = person(2, 'Ben Muster', '1.2.only', [[41, [3101, 3102]]]);
  // Carla: 5.100 faces, more than one call may carry.
  const carla = person(3, 'Carla Test', '1.3.only', range(0, 51).map((index) => [500 + index, range(10000 + index * 100, 100)]));
  const people = [anna, ben, carla];
  const entry = (item, groupOffset, groupLimit) => {
    const groups = item.groups.map(([cluster_id, ids]) => [cluster_id, ids.filter((id) => !item.gone.has(id))])
      .filter(([, ids]) => ids.length)
      .map(([cluster_id, face_ids]) => ({
        cluster_id, face_ids, face_confidences: face_ids.map(() => 0.9), preview_face_ids: face_ids.slice(0, 6),
        face_count: face_ids.length, confidence: 0.9, min_confidence: 0.85, best_distance: 0.3, min_votes: 3, min_margin: 0.1,
      }));
    return {
      person_id: item.person_id, person_name: item.person_name, token: item.token,
      face_count: groups.reduce((sum, group) => sum + group.face_ids.length, 0), group_count: groups.length,
      group_offset: groupOffset, groups: groups.slice(groupOffset, groupOffset + groupLimit),
    };
  };
  const reads = [];
  const accepts = [];
  const dismissals = [];
  let dismissAttempts = 0;
  let readsWhenAnnaAccepted = -1;
  let releaseFirstChunk;
  const firstChunk = new Promise((resolve) => { releaseFirstChunk = resolve; });

  try {
    // Per-group proposals stay empty, so the batch is the only content of "Vorschläge".
    await page.route('**/api/person-suggestions', (route) => route.fulfill({
      headers: { 'X-Person-Suggestions-Pending': '0', 'X-Person-Suggestions-Reviewable': '1' }, json: [],
    }));
    await page.route('**/api/review-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/\d+\/crop\?/, (route) => route.fulfill({ contentType: 'image/svg+xml', body: portrait }));
    await page.route(/\/api\/person-batch-suggestions(\?.*)?$/, (route) => {
      const params = new URL(route.request().url()).searchParams;
      const personId = Number(params.get('person_id')) || undefined;
      const groupOffset = Number(params.get('group_offset')) || 0;
      const groupLimit = Number(params.get('group_limit')) || 40;
      reads.push({ personId, groupOffset, groupLimit });
      const items = people.map((item) => entry(item, groupOffset, groupLimit))
        .filter((item) => item.face_count > 0 && (personId === undefined || item.person_id === personId));
      return route.fulfill({ json: {
        library_id: 'fixture', generation: 1, pending: false, reviewable: true,
        total: items.length, offset: 0, limit: 10, items,
      } });
    });
    await page.route('**/api/person-batch-suggestions/accept', async (route) => {
      const body = route.request().postDataJSON();
      accepts.push(body);
      const calls = accepts.filter((item) => item.person_id === body.person_id).length;
      const ok = (item) => {
        body.face_ids.forEach((id) => item.gone.add(id));
        return route.fulfill({ json: {
          status: 'ok', accepted_count: body.face_ids.length, cluster_ids: [],
          history_action: { id: `history-${accepts.length}`, action: 'accept_person_batch', face_count: body.face_ids.length },
        } });
      };
      if (body.person_id === 1) {
        if (calls === 1) {
          // Someone else changed the proposals meanwhile: the token is outdated.
          anna.token = '1.1.second';
          return route.fulfill({ status: 409, json: { detail: 'Die Sammelvorschläge haben sich geändert.' } });
        }
        readsWhenAnnaAccepted = reads.length;
        return ok(anna);
      }
      if (calls === 1) {
        await firstChunk;
        return ok(carla);
      }
      if (calls === 2) {
        return route.fulfill({ status: 409, json: {
          code: 'person_suggestion_photo_conflict', detail: 'Zwei Gesichter stammen aus demselben Foto.', conflicts: [[15050, 15051]],
        } });
      }
      return ok(carla);
    });
    await page.route('**/api/person-batch-suggestions/dismiss', (route) => {
      dismissAttempts += 1;
      if (dismissAttempts === 1) {
        return route.fulfill({ status: 503, headers: { 'Retry-After': '1' }, json: { detail: 'Die Bibliothek ist beschäftigt.' } });
      }
      const body = route.request().postDataJSON();
      dismissals.push(body);
      body.face_ids.forEach((id) => ben.gone.add(id));
      return route.fulfill({ json: { dismissed_count: body.face_ids.length } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen`);
    const modes = page.getByRole('group', { name: 'Vorschläge anzeigen' });
    await modes.getByRole('button', { name: /Pro Person/ }).and(page.locator('[aria-pressed="true"]')).waitFor();
    const card = page.locator('[data-person-batch="1"]');
    await card.getByRole('heading', { name: '48 Gesichter in 45 Gruppen sehen aus wie Anna Beispiel' }).waitFor();
    const queue = page.getByRole('navigation', { name: 'Personen mit Sammelvorschlägen' });
    assert.equal(await queue.getByRole('button').count(), 3);
    await card.getByRole('button', { name: 'Alle 48 Gesichter „Anna Beispiel“ zuordnen' }).waitFor();

    const tile = (faceId) => page.locator(`[data-batch-face="${faceId}"]`);
    const checked = async (faceId) => (await tile(faceId).getAttribute('aria-checked')) === 'true';
    for (const faceId of [2001, 2002, 2003, 2004, 2005, 2006]) assert.equal(await checked(faceId), true);

    // Click deselects one face; J moves to the next group, X excludes it.
    await tile(2001).click();
    assert.equal(await checked(2001), false);
    await page.keyboard.press('j');
    await tile(2004).and(page.locator(':focus')).waitFor();
    await page.keyboard.press('x');
    assert.equal(await checked(2004), false);
    assert.equal(await checked(2005), false);
    // The main action covers every proposed face but the excluded ones, also those not seen yet.
    const acceptAnna = card.getByRole('button', { name: '45 Gesichter „Anna Beispiel“ zuordnen', exact: true });
    await acceptAnna.waitFor();
    await card.getByRole('button', { name: 'Nur geladene Gruppen zuordnen (40 Gesichter)' }).waitFor();
    await card.getByText(/45 von 48 Gesichtern ausgewählt, davon 5 in Gruppen, die noch nicht geladen sind/).waitFor();
    await card.getByRole('button', { name: 'Nicht diese Person (3 Gesichter)' }).waitFor();
    // Enter goes through the confirmation: 5 of 45 faces are unseen (>= 10 %).
    await page.keyboard.press('Enter');
    const confirm = card.getByRole('group', { name: 'Zuordnung bestätigen' });
    await confirm.getByText('5 von 45 Gesichtern hast du noch nicht gesehen.').waitFor();
    const safe = confirm.getByRole('button', { name: 'Nur 40 geladene zuordnen' });
    await safe.and(page.locator(':focus')).waitFor();
    assert.equal(accepts.length, 0, 'Enter assigned before the confirmation');
    // Esc cancels and returns to the main action.
    await page.keyboard.press('Escape');
    await confirm.waitFor({ state: 'detached' });
    await acceptAnna.and(page.locator(':focus')).waitFor();
    assert.equal(accepts.length, 0);
    // J/K/X work from the action bar too, and Enter on another button is not intercepted.
    await card.getByRole('button', { name: 'Zu den Gesichtern' }).click();
    await page.locator('[data-batch-face]:focus').first().waitFor();
    await card.getByRole('button', { name: 'Überspringen' }).focus();
    await page.keyboard.press('j');
    await page.locator('[data-batch-face]:focus').first().waitFor();
    await tile(2004).focus();
    await page.keyboard.press('Enter');
    await confirm.waitFor();
    await safe.and(page.locator(':focus')).waitFor();
    await page.keyboard.press('Enter');
    // A double Enter assigns only the loaded faces (the stale token answers 409 here).
    // The stale batch reloads; the exclusions stay.
    await card.getByText(/Deine Abwahl bleibt erhalten\./).waitFor();
    const loadedSelection = [2002, 2003, 2006, ...range(2100, 37)];
    assert.deepEqual(accepts[0], { person_id: 1, token: '1.1.first', face_ids: loadedSelection, record_history: true });
    assert.equal(await checked(2001), false);
    assert.equal(await checked(2004), false, 'Enter toggled the focused face');
    assert.equal(await checked(2005), false);
    // The main action asks again; "Alle 45 zuordnen" loads the unseen groups and covers everything.
    await acceptAnna.click();
    await card.getByRole('group', { name: 'Zuordnung bestätigen' }).getByRole('button', { name: 'Alle 45 zuordnen' }).click();
    await page.getByText('45 Gesichter „Anna Beispiel“ zugeordnet.').waitFor();
    const annaSelection = [2002, 2003, 2006, ...range(2100, 42)];
    assert.ok(reads.some((read) => read.personId === 1 && read.groupOffset === 40 && read.groupLimit === 200),
      'The groups not seen yet were not loaded before accepting');
    assert.equal(accepts.length, 2);
    assert.equal(accepts[1].token, '1.1.second');
    assert.deepEqual(accepts[1].face_ids, annaSelection);

    // The queue moves on. Anna is still listed with the faces left out, but stays settled.
    const benCard = page.locator('[data-person-batch="2"]');
    await benCard.getByRole('heading', { name: '2 Gesichter in 1 Gruppe sehen aus wie Ben Muster' }).waitFor();
    const reloaded = () => reads.slice(readsWhenAnnaAccepted).some((read) => read.personId === undefined);
    for (let attempt = 0; attempt < 50 && !reloaded(); attempt += 1) await page.waitForTimeout(100);
    assert.ok(reloaded(), 'The batch did not reload after accepting');
    await page.waitForTimeout(300);
    assert.equal(await card.count(), 0, 'The accepted person came back with the faces left out');
    assert.equal(await queue.getByRole('button', { name: /Anna Beispiel/ }).count(), 0);

    await tile(3101).and(page.locator(':focus')).waitFor();
    await page.keyboard.press('Space');
    assert.equal(await checked(3101), false);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await benCard.evaluate((section) => section.scrollWidth <= section.clientWidth + 1),
      'The batch card must fit within a compact viewport');

    // A busy library is retried once, with a visible notice.
    await benCard.getByRole('button', { name: 'Nicht diese Person (1 Gesicht)' }).click();
    await page.locator('.library-busy-notice[role="status"]').getByText('Bibliothek ist kurz beschäftigt – wird wiederholt …').waitFor();
    await benCard.getByRole('heading', { name: '1 Gesicht in 1 Gruppe sieht aus wie Ben Muster' }).waitFor();
    assert.equal(dismissAttempts, 2);
    assert.deepEqual(dismissals, [{ person_id: 2, face_ids: [3101] }]);
    await page.setViewportSize({ width: 1180, height: 812 });

    // More faces than one call carries: saved in steps with progress; a conflict stops it midway.
    await queue.getByRole('button', { name: /Carla Test/ }).click();
    const carlaCard = page.locator('[data-person-batch="3"]');
    await carlaCard.getByRole('heading', { name: '5.100 Gesichter in 51 Gruppen sehen aus wie Carla Test' }).waitFor();
    await carlaCard.getByRole('button', { name: 'Alle 5.100 Gesichter „Carla Test“ zuordnen' }).click();
    await carlaCard.getByText(/Gesichtern hast du noch nicht gesehen\./).waitFor();
    await carlaCard.getByRole('button', { name: 'Alle 5.100 zuordnen' }).click();
    await page.locator('.person-batch-progress').getByText('0 von 5.100 Gesichtern „Carla Test“ zugeordnet …').waitFor();
    await page.getByRole('progressbar', { name: 'Fortschritt für „Carla Test“' }).waitFor();
    releaseFirstChunk();
    await carlaCard.getByText('5.000 von 5.100 Gesichtern wurden „Carla Test“ bereits zugeordnet.').waitFor();
    await carlaCard.getByText('Zwei Gesichter stammen aus demselben Foto.').waitFor();
    const carlaCalls = accepts.filter((item) => item.person_id === 3);
    assert.deepEqual(carlaCalls.map((item) => item.face_ids.length), [5000, 100]);
    assert.ok(carlaCalls.every((item) => item.token === '1.3.only'), 'Every step uses the reviewed snapshot');
    assert.deepEqual(carlaCalls[1].face_ids, range(15000, 100));
    // The conflicting group is shown in full, although it was never loaded before.
    await carlaCard.getByRole('button', { name: 'Ersten Widerspruch anzeigen' }).click();
    await tile(15050).and(page.locator(':focus')).waitFor();
    const acceptCarla = carlaCard.locator('.person-batch-card__actions .primary-button');
    assert.equal(await acceptCarla.isDisabled(), true);
    await page.keyboard.press('Space');
    await carlaCard.getByRole('button', { name: '99 Gesichter „Carla Test“ zuordnen', exact: true }).click();
    await page.getByText('99 Gesichter „Carla Test“ zugeordnet.').waitFor();
    assert.deepEqual(accepts.at(-1).face_ids, range(15000, 100).filter((id) => id !== 15050));

    // The per-group view stays one click away.
    await modes.getByRole('button', { name: /Einzelne Gruppen/ }).click();
    await page.locator('.person-batch-review').waitFor({ state: 'detached' });
  } finally {
    await page.close();
  }
};
