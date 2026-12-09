const assert = require('node:assert/strict');

const exampleBytes = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0uUAAAAASUVORK5CYII=', 'base64');

module.exports = async function visualSearchFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1240, 780, errors);
  const requests = [];
  let enabled = false;
  let paused = false;
  let prepare = false;
  let indexCleared = false;
  let failExample = true;
  let storageLimited = false;
  let priorityMode = false;
  let priorityRequests = 0;
  const status = () => ({
    enabled, paused, state: !enabled ? 'disabled' : paused ? 'paused' : prepare ? 'indexing' : 'pending',
    indexed: prepare && !indexCleared && (!priorityMode || priorityRequests > 1) ? 12 : 0,
    total: 85, unavailable: 0, limit: 50000, encoder_version: 'fixture',
    phase: priorityMode ? 'indexing' : undefined,
    storage_limited: storageLimited,
  });
  const gallery = page.getByRole('dialog', { name: 'Bildansicht', exact: true });
  const dialog = page.getByRole('dialog', { name: 'Ähnliche Fotos suchen', exact: true });
  const openSimilarity = gallery.getByRole('button', { name: 'Ähnliche Fotos', exact: true });
  const searchModes = page.getByRole('button', { name: 'Sucharten', exact: true });
  const openExampleSearch = async () => {
    await searchModes.click();
    await page.getByRole('button', { name: 'Mit Bild suchen', exact: true }).click();
  };
  const visualRoutes = '**/api/visual-search/**';
  let albumId;
  try {
    const sample = await page.request.get(`${webBase}/api/images?all_photos=true&limit=3`);
    const { items: [source, first, second] } = await sample.json();
    assert.ok(second, 'Visual search needs at least three fixture photos');
    const items = [
      { id: first.id, filename: first.filename, score: 0.45, is_variant: true },
      { id: second.id, filename: second.filename, score: 0.85 },
    ];
    await page.addInitScript(() => {
      window.unrelatedVisualSearchNotices = 0;
      window.addEventListener('face-manager:operation-blocked', () => { window.unrelatedVisualSearchNotices += 1; });
    });
    await page.route(visualRoutes, async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const endpoint = url.pathname.split('/').at(-1);
      requests.push(`${request.method()} ${endpoint}`);
      if (endpoint === 'status') {
        if (request.method() === 'PATCH') {
          const change = request.postDataJSON();
          if ('enabled' in change) enabled = change.enabled;
          if ('paused' in change) paused = change.paused;
        }
        return route.fulfill({ json: status() });
      }
      if (endpoint === 'index' && request.method() === 'DELETE') {
        indexCleared = true;
        paused = true;
        return route.fulfill({ json: status() });
      }
      if (endpoint === 'query' && priorityMode && ++priorityRequests === 1) {
        assert.equal(request.postDataJSON().image_id, source.id);
        return route.fulfill({ status: 409, headers: { 'X-Face-Manager-Reference-Pending': '1' },
          json: { detail: 'Das Referenzfoto wird vorbereitet.' } });
      }
      if (endpoint === 'example') {
        assert.deepEqual(request.postDataBuffer(), exampleBytes);
        assert.equal(request.headers()['content-type'], 'image/png');
        if (failExample) {
          failExample = false;
          return route.fulfill({ status: 409, json: { detail: 'Eine Bildsuche läuft bereits.' } });
        }
      }
      return route.fulfill({ json: { items, status: status() } });
    });

    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole('button', { name: `${source.filename} in Galerie öffnen`, exact: true }).click();
    await gallery.waitFor();
    assert.deepEqual(requests, [], 'Opening an ordinary photo started visual search');
    await openSimilarity.click();
    const enable = dialog.getByRole('button', { name: 'Visuelle Suche aktivieren', exact: true });
    await enable.waitFor();
    assert.ok(requests.every((request) => request === 'GET status'), 'Reading the setup started model preparation');
    assert.equal(await page.evaluate(() => window.faceManagerBack()), true);
    await dialog.waitFor({ state: 'hidden' });
    await openSimilarity.and(page.locator(':focus')).waitFor();

    await openSimilarity.press('Enter');
    await enable.click();
    await dialog.getByText('Die Vorbereitung startet', { exact: false }).waitFor();
    prepare = true;
    await dialog.getByRole('heading', { name: 'Bildvergleich' }).waitFor();
    await dialog.getByRole('button', { name: `${first.filename} Vergleichen`, exact: true }).waitFor();
    assert.ok(requests.includes('POST query'));
    await dialog.getByRole('button', { name: 'Vorbereitung pausieren' }).click();
    await dialog.getByRole('button', { name: 'Vorbereitung fortsetzen' }).waitFor();
    await dialog.getByText('Durchsucht wurden die bereits vorbereiteten Fotos.', { exact: false }).waitFor();
    const compareSecond = dialog.getByRole('button', { name: `${second.filename} Vergleichen`, exact: true });
    await compareSecond.click();
    await dialog.getByRole('heading', { name: 'Bildvergleich' }).and(page.locator(':focus')).waitFor();
    await dialog.getByRole('button', { name: 'Zur Trefferliste' }).press('Enter');
    await compareSecond.and(page.locator(':focus')).waitFor();

    await dialog.locator('input[type="file"]').setInputFiles({ name: 'Beispiel.png', mimeType: 'image/png', buffer: exampleBytes });
    await dialog.getByRole('alert').filter({ hasText: 'Eine Bildsuche läuft bereits.' }).waitFor();
    assert.equal(await page.evaluate(() => window.unrelatedVisualSearchNotices), 0);
    await dialog.getByRole('button', { name: 'Suche wiederholen' }).click();
    await dialog.getByRole('heading', { name: 'Bildvergleich' }).waitFor();
    await dialog.getByText('Beispiel.png', { exact: true }).waitFor();
    await page.setViewportSize({ width: 320, height: 630 });
    assert.equal(await dialog.evaluate((element) => element.scrollWidth === element.clientWidth), true);

    await dialog.getByRole('button', { name: 'Treffer in Bilder öffnen' }).click();
    await dialog.waitFor({ state: 'hidden' });
    await gallery.waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: 'Filter für ähnliche Fotos entfernen' }).waitFor();

    await page.setViewportSize({ width: 1240, height: 780 });
    priorityMode = true;
    paused = false;
    await page.goto(`${webBase}/#/bilder`);
    await openExampleSearch();
    const examplesBefore = requests.filter((request) => request === 'POST example').length;
    await dialog.locator('input[type="file"]').setInputFiles({ name: 'Beispiel.png', mimeType: 'image/png', buffer: exampleBytes });
    await dialog.getByText('Die Suche startet, sobald erste Fotos vorbereitet sind.').waitFor();
    assert.equal(requests.filter((request) => request === 'POST example').length, examplesBefore);
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    await searchModes.and(page.locator(':focus')).waitFor();
    await page.getByRole('button', { name: `${source.filename} in Galerie öffnen`, exact: true }).click();
    await openSimilarity.click();
    await dialog.getByText('Das Ausgangsfoto wird mit Vorrang vorbereitet.', { exact: false }).waitFor();
    await dialog.getByRole('heading', { name: 'Bildvergleich' }).waitFor();
    assert.equal(priorityRequests, 2, 'The registered reference should queue and retry once despite an empty index');
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    await page.keyboard.press('Escape');
    await gallery.waitFor({ state: 'hidden' });
    priorityMode = false;
    const albumName = 'Vorlage für die Bildsuche';
    const created = await page.request.post(`${webBase}/api/albums`, {
      data: { name: albumName, image_ids: [source.id, first.id] },
    });
    assert.ok(created.ok(), await created.text());
    albumId = (await created.json()).id;
    await page.getByRole('button', { name: 'Alben', exact: true }).click();
    await page.getByRole('button', { name: `Album ${albumName} anzeigen`, exact: true }).click();
    await openExampleSearch();
    await dialog.getByRole('combobox', { name: 'Suchbereich', exact: true }).selectOption('scope');
    const scopedExample = page.waitForRequest((request) => new URL(request.url()).searchParams.get('album_id') === albumId);
    await dialog.locator('input[type="file"]').setInputFiles({ name: 'Albumbeispiel.png', mimeType: 'image/png', buffer: exampleBytes });
    await scopedExample;
    await dialog.getByRole('heading', { name: 'Bildvergleich' }).waitFor();

    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    await page.getByRole('navigation', { name: 'Hauptnavigation' })
      .getByRole('link', { name: 'Personen', exact: true }).click();
    const profile = page.locator('[data-directory-person]').first();
    await profile.waitFor();
    const personId = Number(await profile.getAttribute('data-directory-person'));
    await profile.click();
    await page.locator('.person-directory__grid--photos button').first().click();
    await openSimilarity.click();
    const scopedQuery = page.waitForRequest((request) =>
      new URL(request.url()).pathname === '/api/visual-search/query' && request.postDataJSON().person_id === personId);
    await dialog.getByRole('combobox', { name: 'Suchbereich', exact: true }).selectOption('scope');
    await scopedQuery;
    await dialog.getByRole('heading', { name: 'Bildvergleich' }).waitFor();

    await dialog.getByText('Visuelle Suche verwalten', { exact: true }).click();
    await dialog.getByRole('button', { name: 'Suchindex löschen', exact: true }).click();
    await dialog.getByRole('button', { name: 'Suchindex jetzt löschen', exact: true }).click();
    await dialog.getByRole('heading', { name: 'Bildvergleich' }).waitFor({ state: 'hidden' });
    assert.ok(requests.includes('DELETE index'));
    storageLimited = true;
    await page.goto(`${webBase}/#/einstellungen/daten`);
    const visualSettings = page.getByRole('region', { name: 'Bildähnlichkeit', exact: true });
    await visualSettings.getByText('Die Vorbereitung wartet auf freien Speicherplatz.', { exact: false }).waitFor();
    console.log('PASS visual search: opt-in, partial pause, nested Back, comparison, raw local example, album and person scope, compact results and clear');
  } finally {
    if (albumId) await page.request.delete(`${webBase}/api/albums/${albumId}`);
    await page.close();
  }
};
