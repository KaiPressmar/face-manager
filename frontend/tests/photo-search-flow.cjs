const assert = require('node:assert/strict');

module.exports = async function photoSearchFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1240, 780, errors);
  let releaseSlowResponse;
  const slowResponse = new Promise((resolve) => { releaseSlowResponse = resolve; });
  let releaseInitialPagination;
  const initialPagination = new Promise((resolve) => { releaseInitialPagination = resolve; });
  try {
    const sample = await page.request.get(`${webBase}/api/images?all_photos=true&limit=1&offset=60`);
    const { items: [target] } = await sample.json();
    assert.ok(target, 'Fixture must include a photo beyond the first page');

    // Keep auto-prefetch and scroll-driven loading from putting the target in
    // the grid before this test exercises searching the full library.
    await page.route((url) => url.pathname === '/api/images'
      && !url.searchParams.has('search') && Number(url.searchParams.get('offset')) > 0, async (route) => {
      await initialPagination;
      await route.continue();
    });
    await page.goto(`${webBase}/#/bilder`);
    const photo = page.getByRole('button', { name: `${target.filename} in Galerie öffnen`, exact: true });
    const search = page.getByRole('searchbox', { name: 'Fotos suchen' });
    await page.locator('.image-gallery-card__open:enabled').first().waitFor();
    assert.equal(await photo.count(), 0, 'Late photo was already loaded before searching');

    await search.fill(target.filename.toUpperCase());
    await page.getByRole('search', { name: 'Fotobibliothek' })
      .getByRole('button', { name: 'Suchen', exact: true }).click();
    await photo.and(page.locator(':enabled')).waitFor();
    assert.equal(await page.locator('.image-gallery-card__open').count(), 1);
    releaseInitialPagination();

    await page.getByRole('navigation', { name: 'Hauptnavigation' })
      .getByRole('button', { name: 'Personen', exact: true }).click();
    await page.getByRole('heading', { name: 'Personen', exact: true }).waitFor();
    await page.getByRole('navigation', { name: 'Ansichtsverlauf' })
      .getByRole('button', { name: 'Zurück', exact: true }).click();
    await photo.and(page.locator(':enabled')).waitFor();
    assert.equal(await search.inputValue(), target.filename.toUpperCase());

    const stale = 'verzögerter Suchbegriff, kein Treffer';
    await page.route((url) => url.pathname === '/api/images' && url.searchParams.get('search') === stale, async (route) => {
      await slowResponse;
      await route.fulfill({ json: { items: [], total: 0, offset: 0, limit: 40, has_more: false, available_persons: [] } });
    });
    const stalledRequest = page.waitForRequest((request) => new URL(request.url()).searchParams.get('search') === stale);
    await search.fill(stale);
    await stalledRequest;
    await search.fill(target.filename.toUpperCase());
    await photo.and(page.locator(':enabled')).waitFor();
    releaseSlowResponse();

    await page.setViewportSize({ width: 320, height: 680 });
    await search.fill('Kein Treffer für %_');
    await page.getByRole('heading', { name: 'Keine Bilder in dieser Auswahl' }).waitFor();
    assert.equal(await photo.count(), 0);
    assert.equal(await page.getByRole('button', { name: /Filter zurücksetzen$/ }).count(), 1);
    const pane = page.locator('[data-workspace-page="people"] > .page-content');
    const fits = () => pane.evaluate((element) => element.scrollWidth === element.clientWidth);
    assert.equal(await fits(), true, 'Photo search must fit a 320px workspace');

    await page.getByRole('button', { name: 'Suche leeren', exact: true }).click();
    await page.locator('.image-gallery-card__open:enabled').first().waitFor();
    assert.equal(await search.inputValue(), '');
    assert.equal(await search.evaluate((element) => document.activeElement === element), true);
    await page.evaluate(() => { document.documentElement.style.fontSize = '200%'; });
    assert.equal(await fits(), true, 'Photo search and selection controls must fit at 200% text size');
    console.log('PASS photo search: full library, history, latest input, literal symbols, empty results and compact keyboard focus');
  } finally {
    releaseInitialPagination();
    releaseSlowResponse();
    await page.close();
  }
};
