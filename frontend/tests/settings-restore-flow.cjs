const assert = require('node:assert/strict');

module.exports = async function settingsRestoreFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  let releaseThemeWrite;
  let releaseExternalRead;
  try {
    const response = await page.request.get(`${webBase}/api/settings`);
    assert.ok(response.ok());
    const settings = await response.json();
    const previous = { ...settings, library_id: 'previous-library', ui_theme: 'system',
      preview_cache_limit_mib: 768, preview_cache_limit_error: false };
    const restored = { ...previous, library_id: 'restored-library', ui_theme: 'dark',
      preview_cache_limit_mib: 2048 };
    const externalRestore = { ...restored, library_id: 'restored-in-another-tab' };
    const retryRestore = { ...restored, library_id: 'restored-after-transient-error' };
    let snapshot = previous;
    let verifiedLibraryId = previous.library_id;
    let restoredReads = 0;
    let retryReads = 0;
    const themeWrites = [];
    let noteThemeWrite;
    const themeWriteStarted = new Promise((resolve) => { noteThemeWrite = resolve; });
    const pendingWrite = new Promise((resolve) => { releaseThemeWrite = resolve; });
    const pendingExternalRead = new Promise((resolve) => { releaseExternalRead = resolve; });
    await page.addInitScript(() => {
      window.EventSource = class TestEventSource extends EventTarget {
        constructor() {
          super();
          window.settingsRestoreEvents = this;
          queueMicrotask(() => this.onopen?.(new Event('open')));
        }
        close() {}
      };
    });
    await page.route('**/api/library-identity', (route) => route.fulfill({ json: { library_id: verifiedLibraryId } }));
    await page.route('**/api/settings', async (route) => {
      if (route.request().method() === 'GET') {
        if (snapshot === restored) restoredReads++;
        if (snapshot === retryRestore && retryReads++ === 0) {
          return route.fulfill({ status: 503, json: { detail: 'Einstellungen kurz nicht verfügbar' } });
        }
        if (snapshot === externalRestore) {
          await pendingExternalRead;
          return route.fulfill({ json: externalRestore });
        }
        return route.fulfill({ json: snapshot });
      }
      const libraryId = route.request().headers()['x-library-id'];
      const mode = route.request().postDataJSON().ui_theme;
      themeWrites.push([libraryId, mode]);
      if (snapshot === externalRestore) {
        if (libraryId !== externalRestore.library_id) return route.fulfill({ status: 409, json: { detail: 'Bibliothek gewechselt' } });
        return route.fulfill({ json: { ...externalRestore, ui_theme: mode } });
      }
      noteThemeWrite();
      await pendingWrite;
      return route.fulfill({ json: { ...previous, ui_theme: 'light' } });
    });

    await page.route('**/api/database/restore-preview', (route) => route.fulfill({ json: {
      photos: 1, people: 0, albums: 0, checksum: 'a'.repeat(64),
    } }));
    await page.route('**/api/database/import', (route) => {
      snapshot = restored;
      return route.fulfill({ json: { status: 'imported' } });
    });

    await page.goto(`${webBase}/#/einstellungen/daten`);
    const cache = page.getByRole('combobox', { name: 'Cache-Größe', exact: true });
    const theme = page.getByRole('combobox', { name: 'Farbschema der Anwendung' });
    await cache.waitFor();
    assert.equal(await cache.inputValue(), '768');
    await theme.selectOption('light');
    await themeWriteStarted;
    await theme.selectOption('system');

    await page.locator('input[type=file][accept*=".sqlite"]').first().setInputFiles({
      name: 'Beispielsicherung.sqlite', mimeType: 'application/octet-stream', buffer: Buffer.from('fixture'),
    });
    const confirmation = page.getByRole('dialog', { name: 'Bibliothek aus Sicherung wiederherstellen?' });
    await confirmation.getByRole('button', { name: 'Bibliothek wiederherstellen' }).click();
    await page.getByText('Die Sicherung wurde wiederhergestellt.', { exact: true }).waitFor();
    assert.ok(restoredReads > 0);
    assert.equal(await cache.inputValue(), '2048');
    assert.equal(await theme.inputValue(), 'dark');

    const completedWrite = page.waitForResponse((result) =>
      result.request().method() === 'PUT' && result.url().endsWith('/api/settings'));
    releaseThemeWrite();
    await (await completedWrite).finished();
    await page.evaluate(() => new Promise((resolve) => {
      requestAnimationFrame(() => requestAnimationFrame(resolve));
    }));
    assert.deepEqual(themeWrites, [['previous-library', 'light']]);
    assert.equal(await theme.inputValue(), 'dark');

    snapshot = externalRestore;
    verifiedLibraryId = externalRestore.library_id;
    const externalReadStarted = page.waitForRequest((request) =>
      request.method() === 'GET' && request.url().endsWith('/api/settings'));
    await page.evaluate((libraryId) => {
      window.settingsRestoreEvents.dispatchEvent(new MessageEvent('clusters', {
        data: JSON.stringify({ reason: 'database_import', library_id: libraryId }),
      }));
    }, verifiedLibraryId);
    await externalReadStarted;
    const externalWrite = page.waitForResponse((result) =>
      result.request().method() === 'PUT' && result.url().endsWith('/api/settings'));
    await theme.selectOption('light');
    const persisted = await externalWrite;
    assert.ok(persisted.ok(), 'A post-restore theme change wrote against the previous library');
    assert.deepEqual(themeWrites[1], [verifiedLibraryId, 'light']);
    const externalRead = page.waitForResponse((result) =>
      result.request().method() === 'GET' && result.url().endsWith('/api/settings'));
    releaseExternalRead();
    await (await externalRead).finished();
    await page.evaluate(() => new Promise((resolve) => {
      requestAnimationFrame(() => requestAnimationFrame(resolve));
    }));
    assert.equal(await theme.inputValue(), 'light', 'A later settings read replaced the newly selected theme');

    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole('heading', { name: 'Bilder', exact: true }).waitFor();
    snapshot = retryRestore;
    verifiedLibraryId = retryRestore.library_id;
    await page.evaluate((libraryId) => {
      window.settingsRestoreEvents.dispatchEvent(new MessageEvent('clusters', {
        data: JSON.stringify({ reason: 'database_import', library_id: libraryId }),
      }));
    }, verifiedLibraryId);
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'dark');
    assert.equal(retryReads, 2, 'Theme should retry the transient failure without opening Settings');
    console.log('PASS restore settings: restored cache and theme, stale queued write skipped, concurrent edit preserved and transient failure retried from Bilder');
  } finally {
    releaseThemeWrite?.();
    releaseExternalRead?.();
    await page.close();
  }
};
