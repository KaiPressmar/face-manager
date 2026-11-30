const assert = require('node:assert/strict');

module.exports = async function albumDraftAnnotationsFlow(browser, errors, newPage, webBase, apiBase) {
  const page = await newPage(browser, 1080, 860, errors);
  let albumId;
  try {
    const photos = await page.request.get(`${apiBase}/map/images?west=-180&east=180&south=-90&north=90&limit=6`);
    assert.ok(photos.ok());
    const { items } = await photos.json();
    assert.equal(items.length, 6);
    const [olderFrom, originalFrom, secondFrom, olderTo, originalTo, secondTo] = items.map(({ id }) => id);
    const creation = await page.request.post(`${apiBase}/albums`, { data: {
      name: 'Fotobuch mit älteren Aufnahmen', image_ids: items.map(({ id }) => id),
      journey: { from_date: '2025-01-01', to_date: '2025-12-31', detail: 'trip' },
    } });
    assert.equal(creation.status(), 201, await creation.text());
    ({ id: albumId } = await creation.json());

    let revision = 0;
    const stop = (id, imageIds, index) => ({
      id: String(id), number: index, section: 1, image_ids: imageIds, inferred_image_ids: [], uncertain: false,
      latitude: 41 + index, longitude: -110 + index, start: '2025-01-10T12:00:00', end: '2025-01-10T13:00:00',
    });
    await page.route('**/api/map/journey?**', (route) => {
      const stops = revision === 0 ? [stop(originalFrom, [originalFrom, secondFrom], 1), stop(originalTo, [originalTo, secondTo], 2)]
        : revision === 1 ? [stop(olderFrom, [olderFrom, originalFrom, secondFrom], 1), stop(olderTo, [olderTo, originalTo, secondTo], 2)]
          : [stop(olderFrom, [olderFrom, originalFrom], 1), stop(secondFrom, [secondFrom], 2), stop(olderTo, [olderTo, originalTo, secondTo], 3)];
      return route.fulfill({ json: {
        stops,
        connections: stops.slice(1).map((to, index) => ({ from: stops[index], to, from_stop_id: stops[index].id, to_stop_id: to.id })),
        photo_count: revision ? 6 : 4, missing_location_count: 0, missing_time_count: 0, uncertain_count: 0, indexing: false,
      } });
    });
    const book = page.getByRole('dialog', { name: 'Fotobuchbild erstellen' });
    const close = () => book.getByRole('button', { name: 'Schließen', exact: true }).click();
    const preview = book.locator('.gps-album-dialog__preview[aria-busy="false"] img');
    const open = async () => {
      await page.goto(`${webBase}/#/weltkarte/album/${albumId}`);
      await page.getByRole('button', { name: /^(Fotobuchbild gestalten|Fotobuchentwurf öffnen)$/ }).click();
      await preview.waitFor();
    };
    const sections = async () => {
      await book.getByText('Stopps beschriften', { exact: true }).click();
      await book.getByText('Route gestalten', { exact: true }).click();
    };
    const name = book.getByLabel('Eigener Ortsname', { exact: true });
    const mode = () => book.getByRole('group', { name: 'Verkehrsmittel pro Etappe' }).getByRole('combobox').first();
    const format = book.getByRole('combobox', { name: 'Format', exact: true });
    const waitForDraft = async () => {
      await book.getByText('Entwurf im Album gespeichert.', { exact: true }).waitFor();
      return (await (await page.request.get(`${apiBase}/albums/${albumId}`)).json()).layout_draft;
    };
    const save = () => book.getByRole('button', { name: 'Entwurf im Album speichern', exact: true }).click();
    const checkPreview = (text) => page.waitForFunction(async (value) => {
      const svg = document.querySelector('.gps-album-dialog__preview[aria-busy="false"] img');
      if (!svg) return false;
      try { return (await (await fetch(svg.src)).text()).includes(value); } catch { return false; }
    }, text);

    await open();
    await sections();
    await name.fill('  Alter Hafen  ');
    await mode().selectOption('train');
    await book.getByText('Eigene Farben', { exact: true }).click();
    await book.getByRole('textbox', { name: 'Papierfarbe als Hexcode' }).fill(' #AbC ');
    await format.selectOption('custom');
    const width = book.getByLabel('Breite (px)', { exact: true });
    await width.fill('3200');
    await checkPreview('width="3200"');
    await width.fill('999999');
    await format.selectOption('a4');
    await checkPreview('#aabbcc');
    await checkPreview('Alter Hafen');
    await save();
    const saved = await waitForDraft();
    assert.equal(saved.colors.paper, '#aabbcc');
    assert.deepEqual(saved.dimensions, { width: 3200, height: 3000 });
    assert.equal(saved.placeNames[originalFrom], 'Alter Hafen');
    assert.equal(saved.transports[`${originalFrom}:${originalTo}`], 'train');
    assert.ok(saved.stopAnchors[originalFrom].includes(String(secondFrom)));
    assert.ok(saved.stopAnchors[originalTo].includes(String(secondTo)));
    await close();

    revision = 1;
    await open();
    await sections();
    assert.equal(await name.inputValue(), 'Alter Hafen');
    assert.equal(await mode().inputValue(), 'train');
    assert.equal(await book.getByText('Nicht zugeordnete Beschriftungen und Verkehrsmittel', { exact: true }).count(), 0);
    await close();

    revision = 2;
    await open();
    await sections();
    assert.equal(await name.inputValue(), '');
    assert.equal(await mode().inputValue(), '');
    await book.getByLabel('Titel', { exact: true }).fill('Ambiguer Entwurf');
    await save();
    const pending = await waitForDraft();
    assert.deepEqual(pending.placeNames, saved.placeNames);
    assert.deepEqual(pending.transports, saved.transports);
    assert.deepEqual(pending.stopAnchors, saved.stopAnchors);
    await book.getByText('Nicht zugeordnete Beschriftungen und Verkehrsmittel', { exact: true }).click();
    await book.getByRole('combobox', { name: 'Ortsname „Alter Hafen“ zuordnen' }).selectOption(String(secondFrom));
    await book.getByRole('combobox', { name: 'Verkehrsmittel „Zug“ zuordnen' }).selectOption(`${secondFrom}:${olderTo}`);
    await save();
    const recovered = await waitForDraft();
    assert.deepEqual(recovered.placeNames, { [secondFrom]: 'Alter Hafen' });
    assert.deepEqual(recovered.transports, { [`${secondFrom}:${olderTo}`]: 'train' });
    console.log('PASS photobook draft normalization, stable stop and leg annotations, and explicit ambiguity recovery');
  } finally {
    if (albumId) await page.request.delete(`${apiBase}/albums/${albumId}`);
    await page.close();
  }
};
