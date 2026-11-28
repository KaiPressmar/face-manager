const assert = require('node:assert/strict');

const paneSelector = '[data-workspace-page="people"] > .page-content';
const bandHeight = 128;

module.exports = async function windowedGalleryFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1024, 650, errors);
  const thumbnail = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="blue"/></svg>';
  const photos = Array.from({ length: 320 }, (_, index) => ({
    id: index + 1001, filename: `Foto ${index + 1}`, directory: '/fixture', image_path: `/fixture/${index + 1}.jpg`,
    content_hash: null, created_at: null, image_width: 100, image_height: 100, location_count: 1, locations: [], faces: [],
  }));
  try {
    await page.route('**/api/images?**', (route) => {
      const params = new URL(route.request().url()).searchParams;
      const offset = Number(params.get('offset'));
      const limit = Number(params.get('limit'));
      const items = photos.slice(offset, offset + limit);
      return route.fulfill({ json: { items, offset, limit, total: photos.length,
        has_more: offset + items.length < photos.length, available_persons: [] } });
    });
    await page.route(/\/api\/images\/\d+\/(thumbnail|file)(\?.*)?$/, (route) =>
      route.fulfill({ contentType: 'image/svg+xml', body: thumbnail }));
    await page.goto(`${webBase}/#/bilder`);

    // Reach the last page through the regular scroll-driven load-more path.
    await page.waitForFunction(({ paneSelector, last }) => {
      const pane = document.querySelector(paneSelector);
      if (!pane) return false;
      if (pane.querySelector(`.image-window__card [data-image-id="${last}"]`)) return true;
      if (pane.querySelector('[data-image-id]')) pane.scrollTop = pane.scrollHeight;
      return false;
    }, { paneSelector, last: photos[photos.length - 1].id }, { polling: 150 });
    const pane = page.locator(paneSelector);
    const scroll = (top) => pane.evaluate(async (element, value) => {
      element.scrollTop = value;
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      return Array.from(element.querySelectorAll('[data-image-id]'), (card) => card.dataset.imageId);
    }, top);
    await scroll(0);

    // Cross an exact overscan boundary that sits inside a single render band.
    // Pixel-based updates would unmount that card, even though both viewports fit in the band.
    const insideBand = await pane.evaluate((element, band) => {
      const grid = element.querySelector('.image-window');
      const gridTop = grid.getBoundingClientRect().top;
      const rawTop = element.getBoundingClientRect().top - gridTop;
      const overscan = Math.max(650, element.clientHeight);
      for (const card of grid.querySelectorAll('[data-image-id]')) {
        const edge = card.getBoundingClientRect().bottom - gridTop + overscan;
        if (Math.floor((edge - 8) / band) === Math.floor((edge + 8) / band)) {
          return Math.round(element.scrollTop + edge - rawTop);
        }
      }
      return null;
    }, bandHeight);
    assert.notEqual(insideBand, null, 'Fixture needs a card boundary inside the scroll band');
    const before = await scroll(insideBand - 6);
    assert.deepEqual(await scroll(insideBand + 6), before, 'A nearby scroll rebuilt the mounted image window');

    const firstVisible = await pane.evaluate((element) => {
      const bounds = element.getBoundingClientRect();
      return Array.from(element.querySelectorAll('[data-image-id]')).find((card) => {
        const rect = card.getBoundingClientRect();
        return rect.top >= bounds.top && rect.bottom <= bounds.bottom;
      })?.dataset.imageId;
    });
    assert.ok(firstVisible, 'The window needs a fully visible card to focus');
    const opener = page.locator(`[data-image-id="${firstVisible}"] .image-gallery-card__open`);
    await opener.focus();
    const deepScroll = await pane.evaluate((element) => Math.floor(element.scrollHeight * 0.7));
    const deepCards = await scroll(deepScroll);
    assert.ok(deepCards.length > 1 && deepCards.length < photos.length / 2);
    await opener.and(page.locator(':focus')).waitFor();

    const hasVisibleCard = () => page.waitForFunction((selector) => {
      const element = document.querySelector(selector);
      const bounds = element.getBoundingClientRect();
      return Array.from(element.querySelectorAll('[data-image-id]')).some((card) => {
        const rect = card.getBoundingClientRect();
        return rect.width > 0 && rect.bottom > bounds.top && rect.top < bounds.bottom;
      });
    }, paneSelector);
    await hasVisibleCard();
    await page.keyboard.press('Enter');
    const gallery = page.getByRole('dialog', { name: 'Bildansicht' });
    await gallery.waitFor();
    await page.keyboard.press('Escape');
    await gallery.waitFor({ state: 'hidden' });
    await opener.and(page.locator(':focus')).waitFor();
    const headingAction = page.getByRole('button', { name: 'Ordner verwalten', exact: true });
    await headingAction.evaluate((button) => button.focus({ preventScroll: true }));
    await opener.waitFor({ state: 'detached' });

    // Some platforms activate a button by pointer without making it the focus target.
    await scroll(insideBand);
    await opener.evaluate((button) => button.click());
    await gallery.waitFor();
    await scroll(deepScroll);
    await page.keyboard.press('Escape');
    await gallery.waitFor({ state: 'hidden' });
    await headingAction.and(page.locator(':focus')).waitFor();
    await opener.waitFor({ state: 'detached' });

    await page.setViewportSize({ width: 375, height: 650 });
    await hasVisibleCard();
    await scroll(0);
    await hasVisibleCard();
    await page.locator('.image-window__card [data-image-id="1001"]').waitFor();
    console.log('PASS windowed gallery: scroll bands, pagination, resize, and pinned keyboard focus');
  } finally {
    await page.close();
  }
};
