const assert = require('node:assert/strict');

module.exports = async function personSuggestionBatchFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1180, 812, errors);
  const portrait = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';
  const suggestions = Array.from({ length: 26 }, (_, index) => {
    const faceIds = [1000 + index * 2, 1001 + index * 2];
    return {
      cluster_id: index + 10, person_id: 1, person_name: 'Anna Beispiel', recommended: index < 25,
      proposal_token: `proposal-${index}`, face_ids: faceIds, preview_face_ids: faceIds, reference_face_ids: [],
      face_count: faceIds.length,
    };
  });
  let listing = suggestions;
  const submissions = [];

  try {
    await page.route('**/api/person-suggestions', (route) => route.fulfill({ json: listing }));
    await page.route('**/api/review-suggestions', (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/faces\/10[0-5]\d\/crop\?/, (route) => route.fulfill({
      contentType: 'image/svg+xml', body: portrait,
    }));
    await page.route('**/api/person-suggestions/accept', async (route) => {
      const { assignments } = route.request().postDataJSON();
      submissions.push(assignments);
      if (submissions.length === 1) {
        await route.fulfill({ status: 409, json: {
          code: 'person_suggestion_photo_conflict',
          detail: 'Prüfe die betroffenen Gesichtsausschnitte.',
          conflicts: [[1000, 1048]],
        } });
        return;
      }
      listing = [suggestions[25]];
      await route.fulfill({ json: { status: 'ok', accepted_count: assignments.length } });
    });

    await page.goto(`${webBase}/#/gesichter-pruefen`);
    const group = page.getByRole('region', { name: 'Vorschläge für Anna Beispiel', exact: true });
    const inbox = page.locator('.review-inbox');
    const bulk = inbox.getByRole('region', { name: 'Sammelbestätigung' });
    const open = group.getByRole('button', { name: 'Vorschläge für Anna Beispiel auswählen' });
    await open.waitFor();
    assert.equal(await group.getByRole('article').count(), 18);
    await open.click();
    const mark = bulk.getByRole('button', { name: 'Alle verfügbaren Empfehlungen markieren' });
    await mark.and(bulk.locator('button:enabled')).waitFor();
    assert.equal(await group.getByRole('article').count(), 26);
    assert.equal(await inbox.getByRole('button', { name: 'Weitere Personenvorschläge anzeigen' }).count(), 0);
    await mark.click();
    const save = bulk.getByRole('button', { name: '50 Gesichter zuordnen' });
    await save.click();

    await bulk.getByRole('alert').getByText('Prüfe die betroffenen Gesichtsausschnitte.').waitFor();
    assert.equal(submissions[0].length, 25);
    assert.deepEqual(submissions[0][24].face_ids, [1048, 1049]);
    const affectedCrops = group.locator('[data-review-conflict]');
    assert.deepEqual(await affectedCrops.evaluateAll((crops) => crops.map((crop) => crop.dataset.reviewFace)), ['1000', '1048']);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await group.evaluate((section) => section.scrollWidth <= section.clientWidth + 1),
      'Grouped selection controls must fit within a compact viewport');
    await bulk.getByRole('button', { name: 'Ersten Widerspruch anzeigen' }).click();
    const firstConflict = group.locator('[data-review-face="1000"] input');
    await firstConflict.and(page.locator(':focus')).waitFor();
    await firstConflict.uncheck();
    await affectedCrops.first().waitFor({ state: 'detached' });
    await bulk.getByRole('button', { name: '49 Gesichter zuordnen' }).click();
    await bulk.waitFor({ state: 'hidden' });
    assert.deepEqual(submissions[1], submissions[0].map((item, index) => index === 0 ? { ...item, face_ids: [1001] } : item));
    console.log('PASS grouped suggestions: 25 recommendations, exact conflicts, keyboard focus, and preserved retry selection');
  } finally {
    await page.close();
  }
};
