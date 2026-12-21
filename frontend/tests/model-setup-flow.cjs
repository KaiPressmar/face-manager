const assert = require('node:assert/strict');

module.exports = async function modelSetupFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 844, errors, { freshModelSetup: true });
  const actions = [];
  let faceInstalled = false;
  let visualInstalled = false;
  let semanticInstalled = false;
  const semanticStatus = () => ({
    enabled: false, paused: false, indexed: 0, total: 0, unavailable: 0, limit: 50000,
    state: 'disabled', model_installed: semanticInstalled, model_health: semanticInstalled ? 'ready' : 'missing',
    model_bytes: 377366538, model_download_url: 'https://example.invalid/siglip.zip', encoder_version: 'fixture',
  });
  try {
    await page.route('**/api/updates/check?**', (route) => route.fulfill({ json: { update_available: false } }));
    await page.route('**/api/images?**', (route) => route.fulfill({
      json: { items: [], total: 0, offset: 0, limit: 40, has_more: false, available_persons: [] },
    }));
    await page.route('**/api/setup/face-model', (route) => route.fulfill({ json: { installed: faceInstalled } }));
    await page.route('**/api/setup/face-model/import', (route) => {
      const request = route.request();
      assert.equal(request.method(), 'POST');
      assert.equal(request.headers()['x-face-model-authorized'], 'true');
      assert.equal(request.headers()['content-type'], 'application/zip');
      actions.push('face');
      faceInstalled = true;
      return route.fulfill({ json: { installed: true } });
    });
    await page.route('**/api/setup/visual-model', (route) => route.fulfill({ json: { installed: visualInstalled } }));
    await page.route('**/api/setup/visual-model/download', (route) => {
      assert.equal(route.request().headers()['x-model-setup'], '1');
      actions.push('visual');
      visualInstalled = true;
      return route.fulfill({ json: { installed: true } });
    });
    await page.route('**/api/semantic-search/status', (route) => route.fulfill({ json: semanticStatus() }));
    await page.route('**/api/semantic-search/model/download', (route) => {
      assert.equal(route.request().method(), 'POST');
      actions.push('semantic');
      semanticInstalled = true;
      return route.fulfill({ json: semanticStatus() });
    });

    await page.goto(`${webBase}/#/bilder`);
    const dialog = page.getByRole('dialog', { name: 'Modelle einrichten', exact: true });
    await dialog.waitFor();
    assert.deepEqual(actions, [], 'Merely opening the setup must not download or import a model.');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
    assert.equal(await dialog.getByRole('region').count(), 3);
    await dialog.getByRole('button', { name: 'Modell für ähnliche Fotos herunterladen' }).click();
    await dialog.getByRole('button', { name: 'Modell herunterladen und installieren', exact: true }).click();
    await dialog.getByRole('region', { name: 'Fotos nach Inhalt suchen' }).getByRole('button', { name: 'Inhaltssuche aktivieren' }).waitFor();
    assert.deepEqual(actions, ['visual', 'semantic']);
    const saved = page.waitForResponse((response) =>
      response.url().endsWith('/api/ui-preferences') && response.request().method() === 'PATCH' && response.ok());
    await dialog.getByRole('button', { name: 'Später einrichten' }).click();
    await dialog.waitFor({ state: 'hidden' });
    await saved;

    await page.reload();
    await page.getByRole('heading', { name: 'Deine Fotos an einem Ort' }).waitFor();
    assert.equal(await dialog.count(), 0, 'Explicit dismissal must persist across reloads.');
    await page.goto(`${webBase}/#/einstellungen/daten`);
    await page.getByRole('navigation', { name: 'Daten und Wartung' }).getByRole('button', { name: 'Modelle', exact: true }).click();
    const face = page.getByRole('region', { name: 'Gesichtserkennung', exact: true });
    await face.waitFor();
    const upload = face.getByRole('button', { name: 'Gesichtsmodell importieren' });
    await face.getByLabel('Gesichtsmodell (ZIP)').setInputFiles({
      name: 'fixture.zip', mimeType: 'application/zip', buffer: Buffer.from('mock archive'),
    });
    assert.equal(await upload.isDisabled(), true, 'An archive alone does not authorize an import.');
    await face.getByRole('checkbox', { name: 'Ich bin zur vorgesehenen Nutzung berechtigt.' }).check();
    await upload.click();
    await face.getByText('Modell installiert.', { exact: true }).waitFor();
    await face.getByText('Berechtigtes ZIP-Paket importieren', { exact: true }).waitFor();
    assert.deepEqual(actions, ['visual', 'semantic', 'face']);
    console.log('PASS model setup: explicit downloads, skip persists and authorized ZIP import remains in settings');
  } finally {
    await page.close();
  }
};
