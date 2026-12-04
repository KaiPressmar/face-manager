const assert = require('node:assert/strict');
const source = '/fixture/Reisefotos';
const emptyQueue = { jobs: [], active_job_id: null, active_job_ids: [], running_count: 0, queued_count: 0, paused_count: 0 };
async function test(browser, errors, newPage, webBase, width, height) {
  const page = await newPage(browser, width, height, errors);
  await page.addInitScript(() => {
    window.EventSource = class extends EventTarget {
      static CONNECTING = 0;
      constructor() {
        super();
        window.eventStream = this;
        queueMicrotask(() => this.onopen?.(new Event('open')));
      }
      close() {}
    };
  });
  const publish = (topic, body) => page.evaluate(({topic, body}) =>
    window.eventStream.dispatchEvent(new MessageEvent(topic, {data: JSON.stringify(body)})), {topic, body});
  let rechecked = 0;
  await page.route('**/api/photo-sources/recheck', route => {
    rechecked++;
    return route.fulfill({ status: 202, json: { scheduled: true } });
  });
  await page.route('**/api/photo-sources/availability', route => route.fulfill({json: { unavailable: [] }}));
  await page.route('**/api/imports', route => route.request().method() === 'POST'
    ? route.fulfill({ status: 202, json: {id: 'queued-folder', status: 'queued'} })
    : route.fulfill({ json: emptyQueue }));
  try {
    await page.goto(webBase + '/#/bilder');
    const activityTrigger = page.locator('.activity-center__trigger');
    await activityTrigger.click();
    const popup = page.getByRole('region', {name:'Aktivitäten', exact: true});
    const close = popup.getByRole('button', {name:'Aktivitäten schließen'});
    const pointerHits = button => button.evaluate(element => {
      const r = element.getBoundingClientRect();
      return element.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
    });
    await close.focus();
    await publish('imports', emptyQueue);
    const task = {
      id: 'notice-test', folder_path: source, status: 'completed', stage: 'completed',
      total_images: 1, processed_images: 1, added_images: 1, known_images: 0, total_faces: 0,
      processed_faces: 0, started_at: '2026-12-03T08:03:00Z', finished_at: '2026-12-03T08:04:00Z',
      issue_counts: {}, issues: [],
    };
    await publish('imports', {...emptyQueue, jobs: [task]});
    await publish('photo-sources', {unavailable:[{path:source, folders:[source]}]});
    const warning = popup.getByRole('region', {name:'Foto-Speicherorte nicht erreichbar'});
    await warning.getByText(source, {exact:true}).waitFor();
    assert.equal(await close.evaluate(el => document.activeElement === el), true);
    assert.equal(await pointerHits(close), true);
    const recheck = warning.getByRole('button', {name:'Jetzt erneut prüfen', exact:true});
    const bounds = await popup.boundingBox();
    assert.ok(bounds && bounds.x >= -1 && bounds.x + bounds.width <= width + 1);
    assert.ok(await pointerHits(recheck));
    assert.equal(await page.locator('.topbar-import-notice').count(), 0);
    await recheck.click();
    assert.equal(rechecked, 1);
    await popup.waitFor();
    assert.ok(await pointerHits(close));
    await close.click();
    await popup.waitFor({state:'hidden'});

    // Queue an import, then open activities while the import notice is still visible.
    await page.getByRole('button', {name:'Bilder hinzufügen', exact:true}).click();
    const picker = page.getByRole('dialog', {name:'Bilderordner hinzufügen'});
    const input = picker.getByRole('textbox', {name:'Pfad zum Bilderordner'});
    await input.fill(source);
    await input.press('Enter');
    await picker.getByRole('button', {name:'Bilder hinzufügen', exact:true}).click();
    await picker.waitFor({state:'hidden'});
    const toast = page.locator('.topbar-import-notice');
    await toast.getByText('1 Ordner eingereiht').waitFor();
    await page.evaluate(() => {
      const framesWithBoth = [];
      let measuring = true;
      function frame() {
        if (!measuring) return;
        const notice = document.querySelector('.topbar-import-notice');
        const popup = document.querySelector('.activity-center__popover');
        if (notice && popup) {
          const a = notice.getBoundingClientRect();
          const b = popup.getBoundingClientRect();
          const left = Math.max(a.left, b.left), top = Math.max(a.top, b.top);
          const right = Math.min(a.right, b.right), bottom = Math.min(a.bottom, b.bottom);
          const overlap = Math.max(0, right - left) * Math.max(0, bottom - top);
          framesWithBoth.push({ overlap, width: Math.max(0, right - left), height: Math.max(0, bottom - top),
            capturesPointer: overlap > 0 && notice.contains(document.elementFromPoint((left + right) / 2, (top + bottom) / 2)) });
        }
        requestAnimationFrame(frame);
      }
      requestAnimationFrame(frame);
      window.takeActivityFrames = () => { measuring = false; return framesWithBoth; };
    });
    await activityTrigger.click();
    await popup.waitFor();
    await toast.waitFor({state:'hidden'});
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert.deepEqual(await page.evaluate(() => window.takeActivityFrames()), [],
      'The import notice and activities popover overlapped during opening');
    assert.ok(await pointerHits(close));
    await close.focus();
    await page.keyboard.press('Escape');
    await popup.waitFor({state:'hidden'});
    await activityTrigger.and(page.locator(':focus')).waitFor();
    await toast.waitFor();
    await toast.getByRole('button', {name:'Aktivitäten öffnen', exact:true}).click();
    await popup.waitFor();
    await activityTrigger.and(page.locator(':focus')).waitFor();
    assert.equal(await toast.count(), 0);
    assert.ok(await pointerHits(close));
    await page.mouse.click(10, height - 12);
    await popup.waitFor({state:'hidden'});

    await page.getByRole('button', {name:'Bilder hinzufügen', exact:true}).click();
    await input.fill(source);
    await input.press('Enter');
    await picker.getByRole('button', {name:'Bilder hinzufügen', exact:true}).click();
    await toast.waitFor();
    await publish('imports', {...emptyQueue, jobs: [{...task, id: 'queued-folder'}]});
    await toast.waitFor({state:'hidden'});
    await activityTrigger.click();
    await popup.getByText('Bilder aus „Reisefotos“ hinzufügen', {exact:true}).waitFor();
    console.log(`PASS #198/#223 ${width}×${height}: live activity updates, hit testing, import notice clears after completion`);
  } finally { await page.close(); }
}
module.exports = async function activityNoticeFlow(browser, errors, newPage, webBase) {
  await test(browser, errors, newPage, webBase, 1240, 800);
  await test(browser, errors, newPage, webBase, 390, 844);
};
