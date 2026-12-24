const { openPhotoActions } = require("./map-controls.cjs");
const assert = require("node:assert/strict");

const marker = (page) => page.evaluate(() => window.history.state.faceManagerWorkspace);
const waitForEntry = (page, id) =>
  page.waitForFunction((entryId) => window.history.state?.faceManagerWorkspace?.id === entryId, id);

// During a query change the old thumbnails remain visible. Wait until the
// restored result is interactive before tearing down its document.
async function waitForPhotos(page) {
  const pane = page.locator('[data-workspace-page="people"].page-pane--active');
  await pane.locator("[data-image-id]").first().waitFor();
  await pane.locator(".photo-library-select:enabled").waitFor({ state: "attached" });
}

module.exports = async function workspaceNavigationFlow(
  browser,
  errors,
  newPage,
  webBase,
  storageBlocked = false,
) {
  const page = await newPage(browser, 1212, 799, errors);
  try {
    if (storageBlocked)
      await page.addInitScript(() => {
        Object.defineProperty(window, "sessionStorage", {
          get() {
            throw new DOMException("Session storage is disabled", "SecurityError");
          },
        });
      });
    await page.route("**/api/changelog/current", (route) =>
      route.fulfill({
        json: {
          seen: false,
          fresh_install: true,
          versions: [
            {
              version: "1.0.0",
              date: null,
              sections: [{ title: "Neu", items: ["Neue Funktionen"] }],
            },
          ],
        },
      }),
    );
    await page.goto(`${webBase}/#/bilder`);
    const controls = page.getByRole("navigation", { name: "Ansichtsverlauf" });
    const sidebar = page.getByRole("navigation", { name: "Hauptnavigation" });
    const back = controls.getByRole("button", { name: "Zurück", exact: true });
    const forward = controls.getByRole("button", { name: "Vorwärts", exact: true });
    const picturesNav = sidebar.getByRole("link", { name: "Bilder", exact: true });
    assert.equal(await picturesNav.getAttribute("href"), "#/bilder");
    assert.equal(
      await sidebar.getByRole("link", { name: "Personen", exact: true }).getAttribute("href"),
      "#/gesichter-pruefen/verzeichnis",
    );
    await page.getByRole("button", { name: "Einführung starten" }).waitFor();
    assert.equal(
      await page.getByRole("dialog").count(),
      0,
      "Fresh installation displayed automatic upgrade notes",
    );
    const railToggle = page.getByRole("button", { name: "Seitenleiste verkleinern" });
    const main = page.getByRole("main");
    const width = await main.evaluate((element) => element.clientWidth);
    await railToggle.click();
    assert.ok((await main.evaluate((element) => element.clientWidth)) > width);
    assert.equal(await picturesNav.getAttribute("aria-current"), "page");
    assert.equal(await sidebar.getByRole("link").count(), 6);
    await page.setViewportSize({ width: 390, height: 844 });
    await sidebar.getByText("Bilder", { exact: true }).waitFor();
    await sidebar.getByRole("button", { name: "Mehr" }).waitFor();
    await page.setViewportSize({ width: 1212, height: 799 });
    await page.getByRole("button", { name: "Seitenleiste erweitern" }).click();
    await page.keyboard.press("Control+f");
    await page
      .getByRole("searchbox", { name: "Fotos suchen" })
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("Control+o");
    const importDialog = page.getByRole("dialog", { name: "Bilderordner hinzufügen" });
    await importDialog.waitFor();
    let queuedDrop = false;
    page.on("request", (request) => {
      if (request.method() === "POST" && new URL(request.url()).pathname === "/api/imports")
        queuedDrop = true;
    });
    await page.evaluate(() => {
      for (const detail of [
        { paths: ["/Albums/Example", "/Albums/Example"], ignored: 1 },
        { paths: ["/Albums/Other"], ignored: 0 },
      ]) {
        window.dispatchEvent(new CustomEvent("face-manager:folder-drop", { detail }));
      }
    });
    await importDialog.getByText("2 ausgewählte Ordner", { exact: true }).waitFor();
    await importDialog
      .getByText("Einige abgelegte Elemente konnten nicht als Ordner übernommen werden.")
      .waitFor();
    await page.keyboard.press("Escape");
    await importDialog.waitFor({ state: "hidden" });
    assert.equal(
      queuedDrop,
      false,
      "Dropping or cancelling a folder unexpectedly started an import",
    );
    const first = await marker(page);
    assert.equal(await back.isDisabled(), true);
    const pictures = page.locator('[data-workspace-page="people"] > .page-content');
    await waitForPhotos(page);
    const skipLink = page.getByRole("link", { name: "Zum Hauptinhalt", exact: true });
    await skipLink.press("Enter");
    assert.ok(
      await page.getByRole("main").evaluate((element) => element === document.activeElement),
    );
    assert.equal(
      new URL(page.url()).hash,
      "#/bilder",
      "Skipping navigation changed the current route",
    );
    assert.equal((await marker(page)).id, first.id, "Skipping navigation added a history entry");
    const savedScroll = await pictures.evaluate((pane) => {
      pane.scrollTop = 400;
      return pane.scrollTop;
    });
    assert.ok(savedScroll > 150, "Fixture does not have enough photos to test scroll restoration");
    await picturesNav.press("Enter");
    const second = await marker(page);
    assert.notEqual(first.id, second.id);
    assert.equal(new URL(page.url()).hash, "#/bilder");
    await page.waitForFunction(
      () =>
        document.querySelector('[data-workspace-page="people"] > .page-content').scrollTop === 0,
    );
    await back.click();
    await waitForEntry(page, first.id);
    await page.waitForFunction(
      (top) =>
        Math.abs(
          document.querySelector('[data-workspace-page="people"] > .page-content').scrollTop - top,
        ) <= 2,
      savedScroll,
    );
    await page.keyboard.press("Alt+ArrowRight");
    await waitForEntry(page, second.id);

    await sidebar.getByRole("link", { name: "Personen", exact: true }).click();
    const review = await marker(page);
    await sidebar.getByRole("link", { name: "Karte", exact: true }).click();
    const map = await marker(page);
    const cdp = await page.context().newCDPSession(page);
    await page.evaluate(() => {
      window.pywebview = {};
    });
    const mouseButton = async (button, buttons) => {
      await cdp.send("Input.dispatchMouseEvent", {
        type: "mousePressed",
        button,
        buttons,
        x: 250,
        y: 145,
        clickCount: 1,
      });
      await cdp.send("Input.dispatchMouseEvent", {
        type: "mouseReleased",
        button,
        buttons: 0,
        x: 250,
        y: 145,
        clickCount: 1,
      });
    };
    await mouseButton("back", 8);
    await waitForEntry(page, review.id);
    await mouseButton("forward", 16);
    await waitForEntry(page, map.id);
    // A native host may deliver an auxiliary click without moving its browser cursor.
    const hostButton = (button) =>
      page.evaluate(
        (value) =>
          document.body.dispatchEvent(
            new MouseEvent("auxclick", { button: value, bubbles: true, cancelable: true }),
          ),
        button,
      );
    await hostButton(3);
    await waitForEntry(page, review.id);
    await hostButton(4);
    await waitForEntry(page, map.id);
    await page.evaluate(() => {
      delete window.pywebview;
    });
    await cdp.detach();
    await back.click();
    await waitForEntry(page, review.id);
    await page.reload();
    await waitForEntry(page, review.id);
    await forward.waitFor();
    assert.equal(
      await forward.isEnabled(),
      true,
      "Reload discarded Forward in the middle of history",
    );
    const help = page.getByRole("button", { name: "Hilfe", exact: true });
    await help.click();
    const dialog = page.getByRole("dialog", { name: "Hilfe" });
    await dialog.waitFor();
    await page.evaluate(() => window.history.back());
    await dialog.waitFor({ state: "hidden" });
    await waitForEntry(page, review.id);
    await page.waitForFunction(() => document.activeElement?.id === "app-help-trigger");
    assert.equal(await forward.isEnabled(), true, "Overlay Back discarded existing Forward");
    await forward.click();
    await waitForEntry(page, map.id);
    assert.equal(await dialog.count(), 0, "Forward reopened a dismissed modal");

    await openPhotoActions(page);
    await page
      .locator("#gps-map-results")
      .getByRole("button", { name: "In „Bilder“ öffnen", exact: true })
      .click();
    await page.waitForFunction(() => history.state?.geoSelection?.bounds);
    const selection = await marker(page);
    await waitForPhotos(page);
    await page.reload();
    await waitForEntry(page, selection.id);
    assert.equal(new URL(page.url()).hash, "#/bilder/auswahl");
    await page.getByRole("button", { name: "Kartenausschnitt entfernen" }).waitFor();
    await waitForPhotos(page);
    await back.click();
    await waitForEntry(page, map.id);

    await help.click();
    await dialog.waitFor();
    assert.equal(await page.evaluate(() => window.faceManagerBack()), true);
    await dialog.waitFor({ state: "hidden" });
    assert.equal((await marker(page)).id, map.id);
    assert.equal(await page.evaluate(() => window.faceManagerBack()), true);
    await waitForEntry(page, review.id);

    await page.setViewportSize({ width: 320, height: 740 });
    const locationBar = page.locator(".workspace-location");
    assert.equal(await locationBar.evaluate((bar) => bar.scrollWidth <= bar.clientWidth), true);
    console.log(
      "PASS workspace history: same-route reset, keyboard, browser overlay Back and Forward, native bridge, fresh install and 320px",
    );

    await page.setViewportSize({ width: 1212, height: 799 });
    if (storageBlocked) {
      await page.evaluate(() => {
        location.hash = "#/einstellungen/dateinamen";
      });
      await page.waitForFunction(() => history.state?.settingsSection === "dateinamen");
      assert.equal(
        await forward.isEnabled(),
        false,
        "Direct navigation did not discard the old forward branch",
      );
      await page.evaluate(() => history.go(-2));
      await waitForEntry(page, second.id);
      await page
        .getByRole("button", { name: "Kartenausschnitt entfernen" })
        .waitFor({ state: "hidden" });
      await waitForPhotos(page);
      await page.reload();
      await waitForPhotos(page);
      await forward.click();
      await waitForEntry(page, review.id);
      await page.reload();
      assert.equal(
        await forward.isEnabled(),
        true,
        "Reload discarded a forward entry created by a direct hash change",
      );
      await forward.click();
      await page.waitForFunction(() => location.hash === "#/einstellungen/dateinamen");
    }
    await page.setViewportSize({ width: 320, height: 740 });
    const fromCompactSettings = await marker(page);
    const more = sidebar.getByRole("button", { name: /^Mehr/ });
    await more.press("Enter");
    const settings = sidebar.getByRole("link", { name: "Einstellungen", exact: true });
    await settings.waitFor();
    await settings.press("Escape");
    await more.and(page.locator(":focus")).waitFor();
    await settings.waitFor({ state: "hidden" });
    await more.press("Enter");
    await settings.click();
    await page.getByRole("heading", { name: "Einstellungen", exact: true }).waitFor();
    assert.equal(await more.getAttribute("aria-expanded"), "false");
    await back.click();
    await waitForEntry(page, fromCompactSettings.id);

    await page.clock.setFixedTime(new Date(2026, 11, 22, 12));
    const theme = page.getByRole("button", { name: /^Farbschema der Anwendung/ });
    const activities = page.getByRole("button", { name: /^Aktivitäten(?: \(.+\))?$/ });
    for (const viewport of [
      { width: 320, height: 568 },
      { width: 1680, height: 900 },
    ]) {
      await page.setViewportSize(viewport);
      if (viewport.width === 1680) {
        for (let step = 0; step < 5; step++) await page.keyboard.press("Control+Equal");
        await page.waitForFunction(() => document.documentElement.style.zoom === "2");
      } else {
        const compactChrome = await page
          .locator(".workspace-header")
          .evaluate((element) => element.getBoundingClientRect().bottom);
        assert.ok(compactChrome <= 128, `Compact chrome covers ${compactChrome}px`);
      }
      for (const [trigger, panel] of [
        [more, page.locator("#additional-navigation")],
        [theme, page.getByRole("menu", { name: "Farbschema der Anwendung" })],
        [activities, page.getByRole("region", { name: "Aktivitäten", exact: true })],
      ]) {
        await trigger.press("Enter");
        await panel.waitFor();
        const bounds = await panel.boundingBox();
        assert.ok(
          bounds &&
            bounds.x >= 0 &&
            bounds.y >= 0 &&
            bounds.x + bounds.width <= viewport.width + 1 &&
            bounds.y + bounds.height <= viewport.height + 1,
          `Floating panel overflows at ${viewport.width}px: ${JSON.stringify(bounds)}`,
        );
        if (trigger === theme) {
          await page.keyboard.press("Home");
          await panel
            .getByRole("menuitemradio", { name: "System" })
            .and(page.locator(":focus"))
            .waitFor();
          await page.keyboard.press("End");
          await panel
            .getByRole("menuitem", { name: "Weihnachtslook ausprobieren" })
            .and(page.locator(":focus"))
            .waitFor();
          await page.keyboard.press("ArrowUp");
          await panel
            .getByRole("menuitemradio", { name: "Dunkel" })
            .and(page.locator(":focus"))
            .waitFor();
        } else if (trigger === activities) {
          const hardware = panel.getByRole("button", { name: /^Hardwarestatus:/ });
          await hardware.focus();
          const hardwareBounds = await hardware.boundingBox();
          assert.ok(
            hardwareBounds &&
              hardwareBounds.y >= 0 &&
              hardwareBounds.y + hardwareBounds.height <= viewport.height + 1,
            `Activity control outside ${viewport.width}px viewport after focus: ${JSON.stringify(hardwareBounds)}`,
          );
        }
        await page.keyboard.press("Escape");
        await panel.waitFor({ state: "hidden" });
        await trigger.and(page.locator(":focus")).waitFor();
      }
    }
    await page.keyboard.press("Control+0");
  } finally {
    await page.close();
  }
  await libraryIdentityFlow(browser, errors, newPage, webBase, storageBlocked);
  await assignmentReviewTabsFlow(browser, errors, newPage, webBase);
  await firstPaintFlow(browser, errors, newPage, webBase);
  await controlShapeFlow(browser, errors, newPage, webBase);
};

async function firstPaintFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  try {
    await page.route("**/api/albums", async (route) => {
      await gate;
      await route.fulfill({
        json: { albums: [{ id: "a".repeat(32), name: "Urlaub", photo_count: 0, journey: null }] },
      });
    });
    await page.goto(`${webBase}/#/alben`);
    const placeholder = page.locator(".albums-loading .loading-placeholder").first();
    await placeholder.waitFor();
    assert.equal(await placeholder.evaluate((n) => getComputedStyle(n).animationDelay), "0.25s");
    await page.emulateMedia({ reducedMotion: "reduce" });
    assert.equal(await placeholder.evaluate((n) => getComputedStyle(n).animationName), "none");
    const box = await placeholder.boundingBox();
    release();
    const cover = page.locator(".albums-cover span").first();
    await cover.waitFor();
    const loaded = await cover.boundingBox();
    for (const key of ["x", "y", "width", "height"])
      assert.ok(
        Math.abs(loaded[key] - box[key]) <= 1,
        "The first cover moved after the album response",
      );
    await page.goto(`${webBase}/#/einstellungen/daten`);
    const pane = page.locator('[data-workspace-page="settings"] > .page-content');
    await page.waitForFunction(
      () =>
        document.querySelector('[data-workspace-page="settings"] > .page-content')?.scrollTop > 100,
    );
    const nav = page.getByRole("navigation", { name: "Hauptnavigation" });
    await nav.getByRole("link", { name: "Alben", exact: true }).click();
    await cover.waitFor();
    const firstFrame = pane.evaluate(
      (n) =>
        new Promise((resolve) => {
          function check() {
            if (n.closest(".page-pane--active")) resolve(n.scrollTop);
            else requestAnimationFrame(check);
          }
          check();
        }),
    );
    await nav.getByRole("link", { name: "Einstellungen", exact: true }).click();
    assert.equal(await firstFrame, 0, "The settings overview first painted the previous section");
    console.log("PASS loading: first album bounds, reduced motion and first-frame settings scroll");
  } finally {
    release();
    await page.close();
  }
}

/** One stable local navigation across directory and review queues at every width. */
async function assignmentReviewTabsFlow(browser, errors, newPage, webBase) {
  for (const [width, height] of [
    [1280, 800],
    [640, 400],
    [390, 740],
    [320, 640],
  ]) {
    const page = await newPage(browser, width, height, errors);
    try {
      await page.goto(`${webBase}/#/gesichter-pruefen/zuordnungen`);
      const tabs = page.getByRole("navigation", { name: "Prüfbereiche" });
      await tabs.waitFor();
      assert.equal(await tabs.count(), 1, "More than one tab bar is shown");
      // The review takes the focus once it is loaded; only then is the focus the reviewer's.
      await page.locator("[data-workspace-entry-heading]:focus").waitFor();
      const current = tabs.locator('[aria-current="page"]');
      const heading = page.getByRole("heading", { name: "Personen", exact: true, level: 1 });
      assert.match(await current.innerText(), /Mögliche Fehler/);
      assert.ok((await heading.boundingBox()).y <= (await tabs.boundingBox()).y);
      const picker = tabs.locator("[data-section-switch]");
      const compact = width < 700;
      assert.equal(await picker.isVisible(), compact);
      if (compact) await picker.click();
      await tabs.getByRole("button", { name: /^Vorschläge/ }).click();
      await page.waitForURL("**/#/gesichter-pruefen/vorschlaege");
      await current.filter({ hasText: "Vorschläge" }).waitFor();
      // Wait for the interactive destination before testing its own keyboard state.
      await page.locator(".page-pane--active .review-loading").waitFor({ state: "hidden" });
      await tabs.locator('[aria-busy="true"]').first().waitFor({ state: "hidden" });
      const errorsButton = tabs.getByRole("button", { name: /^Mögliche Fehler/ });
      if (compact) {
        await picker.focus();
        const barBefore = await tabs.boundingBox();
        await page.keyboard.press("Enter");
        await errorsButton.waitFor();
        const barAfter = await tabs.boundingBox();
        for (const key of ["x", "y", "width", "height"]) {
          assert.ok(
            Math.abs(barBefore[key] - barAfter[key]) <= 1,
            "Opening the switcher moved the navigation",
          );
        }
        await errorsButton.scrollIntoViewIfNeeded();
        const box = await errorsButton.boundingBox();
        assert.ok(box.y >= 0 && box.y + box.height <= height + 1);
        await page.keyboard.press("Escape");
        await errorsButton.waitFor({ state: "hidden" });
        assert.ok(await picker.evaluate((n) => n === document.activeElement));
      } else {
        await errorsButton.waitFor();
        await tabs.getByRole("button", { name: /^Alle Personen/ }).waitFor();
      }
      assert.equal(await current.count(), 1);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.goBack();
      await page.waitForURL("**/#/gesichter-pruefen/zuordnungen");
      await current.filter({ hasText: "Mögliche Fehler" }).waitFor();
      if (compact) await picker.click();
      await tabs.getByRole("button", { name: /^Ohne Namen/ }).click();
      await page.waitForURL("**/#/gesichter-pruefen/ohne-namen");
    } finally {
      await page.close();
    }
  }
  console.log(
    "PASS review tabs: „Mögliche Fehler“ keeps the tab bar with the current area marked, direct destinations and compact keyboard navigation, at 1280, 640 (200 % zoom), 390 and 320 px",
  );
}

async function libraryIdentityFlow(browser, errors, newPage, webBase, storageBlocked) {
  const page = await newPage(browser, 1212, 799, errors);
  let library = "workspace-library-a";
  let verification;
  let releaseVerification;
  try {
    await page.addInitScript((blocked) => {
      if (blocked) Reflect.deleteProperty(window, "sessionStorage");
      window.EventSource = class WorkspaceTestEvents extends EventTarget {
        static CONNECTING = 0;
        readyState = 1;
        constructor() {
          super();
          window.workspaceTestEvents = this;
          setTimeout(() => this.onopen?.(), 0);
        }
        close() {
          this.readyState = 2;
        }
      };
    }, storageBlocked);
    await page.route("**/api/library-identity", async (route) => {
      if (verification) await verification;
      return route.fulfill({ json: { library_id: library } });
    });
    const waitForLibrary = (id) =>
      page.waitForFunction(
        (libraryId) => history.state?.faceManagerWorkspace?.libraryId === libraryId,
        id,
      );
    await page.goto(`${webBase}/#/einstellungen/dateinamen`);
    await waitForLibrary(library);
    assert.equal(
      new URL(page.url()).hash,
      "#/einstellungen/dateinamen",
      "A valid first direct route was dropped before identity handshake",
    );

    const first = await marker(page);
    library = "workspace-library-b";
    verification = new Promise((resolve) => {
      releaseVerification = resolve;
    });
    await page.reload();
    await page.getByText("Bibliothek wird geprüft …", { exact: true }).waitFor();
    assert.equal(
      await page.locator('[data-workspace-page="settings"]').count(),
      0,
      "Saved workspace mounted before identity verification",
    );
    releaseVerification();
    verification = undefined;
    await waitForLibrary(library);
    await page
      .getByText("Die Bibliothek wurde gewechselt. Die Ansicht wurde zurückgesetzt.", {
        exact: true,
      })
      .waitFor();
    assert.equal(new URL(page.url()).hash, "#/einstellungen");
    assert.equal((await marker(page)).generation, first.generation + 1);

    const publish = (id, reason) =>
      page.evaluate(
        ({ library_id, reason }) => {
          window.workspaceTestEvents.dispatchEvent(
            new MessageEvent("clusters", { data: JSON.stringify({ library_id, reason }) }),
          );
        },
        { library_id: id, reason },
      );
    await publish(library, "database_import");
    assert.equal(
      (await marker(page)).generation,
      first.generation + 1,
      "Same-library restore message reset state twice",
    );
    library = "workspace-library-c";
    await publish(library, "background_progress");
    await waitForLibrary(library);
    assert.equal(
      (await marker(page)).generation,
      first.generation + 2,
      "A missed restore reason did not reset the old library",
    );

    // A snapshot from a skipped intermediate library arrives after a newer
    // library was verified by GET. The intermediate ID was never observed.
    const recheck = page.waitForResponse(
      (response) => response.url().endsWith("/api/library-identity") && response.ok(),
    );
    await publish("workspace-library-unseen-intermediate", "database_import");
    assert.equal(
      (await marker(page)).libraryId,
      library,
      "An unseen delayed SSE replaced the verified library",
    );
    const verified = await (await recheck).json();
    assert.equal(verified.library_id, library);
    assert.equal((await marker(page)).generation, first.generation + 2);
    await publish(library, "settings_update");
    assert.equal(
      (await marker(page)).libraryId,
      library,
      "A stale hint retired the genuine current library",
    );

    const sidebar = page.getByRole("navigation", { name: "Hauptnavigation" });
    const history = page.getByRole("navigation", { name: "Ansichtsverlauf" });
    const oldSettings = await marker(page);
    await sidebar.getByRole("link", { name: "Karte", exact: true }).click();
    library = "workspace-library-d";
    await page.evaluate(() => {
      const source = window.workspaceTestEvents;
      source.readyState = 0;
      source.onerror();
      source.readyState = 1;
      source.onopen();
    });
    await waitForLibrary(library);
    assert.equal((await marker(page)).generation, first.generation + 3);

    await openPhotoActions(page);
    await page
      .locator("#gps-map-results")
      .getByRole("button", { name: "In „Bilder“ öffnen", exact: true })
      .click();
    const selection = await marker(page);
    await waitForPhotos(page);
    await page.reload();
    await page.getByRole("button", { name: "Kartenausschnitt entfernen" }).waitFor();
    assert.equal((await marker(page)).generation, selection.generation);
    await waitForPhotos(page);

    verification = new Promise((resolve) => {
      releaseVerification = resolve;
    });
    await page.reload();
    await page.getByText("Bibliothek wird geprüft …", { exact: true }).waitFor();
    await page.evaluate(() => window.history.go(-2));
    await waitForEntry(page, oldSettings.id);
    releaseVerification();
    verification = undefined;
    await page.getByText("Bibliothek wird geprüft …", { exact: true }).waitFor({ state: "hidden" });
    assert.equal(
      (await marker(page)).generation,
      selection.generation,
      "Going Back before verification changed the active library generation",
    );
    const forward = history.getByRole("button", { name: "Vorwärts", exact: true });
    await forward.click();
    await page.waitForFunction(() => location.hash === "#/weltkarte");
    await forward.click();
    await page.getByRole("button", { name: "Kartenausschnitt entfernen" }).waitFor();

    await history.getByRole("button", { name: "Zurück", exact: true }).click();
    await page.waitForFunction(() => location.hash === "#/weltkarte");
    library = "workspace-library-e";
    await publish(library, "database_import");
    await waitForLibrary(library);
    await history.getByRole("button", { name: "Vorwärts", exact: true }).click();
    await page
      .getByText(
        "Dieser Verlaufseintrag gehört zur vorherigen Bibliothek. Die Übersicht ist geöffnet.",
        { exact: true },
      )
      .waitFor();
    assert.equal(new URL(page.url()).hash, "#/bilder");
    await waitForPhotos(page);

    await sidebar.getByRole("link", { name: "Personen", exact: true }).click();
    const directory = page.getByRole("searchbox", { name: "Person suchen" });
    await directory.fill("Vorherige Bibliothek");
    library = "workspace-library-f";
    await publish(library, "database_import");
    await waitForLibrary(library);
    assert.equal(new URL(page.url()).hash, "#/gesichter-pruefen/verzeichnis");
    await directory.waitFor();
    assert.equal(await directory.inputValue(), "");
    console.log(
      "PASS library identity: startup guard, valid deep link, duplicate/missed and out-of-order SSE, reconnect",
    );
  } finally {
    releaseVerification?.();
    await page.close();
  }
}

async function controlShapeFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1650, 989, errors);
  try {
    for (const [path, controls] of [
      ["bilder", [".photo-library-search", ".filter-bar__toggle", ".photo-library-select"]],
      ["gesichter-pruefen/verzeichnis", [".search-field input", ".section-nav [aria-current]"]],
      ["weltkarte", [".map-search-field input", ".gps-page__filter-button"]],
      ["alben", [".search-field input", ".section-nav [aria-current]"]],
      ["einstellungen", [".search-field input"]],
    ]) {
      await page.goto(webBase + "/#/" + path);
      for (const selector of [".topbar-import-button", ...controls]) {
        const scope =
          selector === ".topbar-import-button" ? page : page.locator(".page-pane--active");
        const control = scope.locator(selector + ":visible").first();
        await control.waitFor();
        const [radius, expected] = await control.evaluate((element) => {
          const style = getComputedStyle(element);
          return [style.borderRadius, style.getPropertyValue("--radius-control").trim()];
        });
        assert.ok(expected, "Missing control radius");
        assert.equal(radius, expected, path + " " + selector);
      }
      if (path === "bilder") {
        await waitForPhotos(page);
        await page.keyboard.press("Alt+k");
        const dialog = page.getByRole("dialog", { name: "Tastenkürzel" });
        await dialog.waitFor();
        await page.keyboard.press("Alt+a");
        assert.equal(await page.locator("#activity-center-popover").isVisible(), false);
        await page.keyboard.press("Escape");
        await dialog.waitFor({ state: "hidden" });
        await page.keyboard.press("Alt+a");
        await page.locator("#activity-center-popover").waitFor();
        await page.keyboard.press("Alt+a");
        await page.locator("#activity-center-popover").waitFor({ state: "hidden" });
        const rail = page.locator(".workspace-rail-toggle");
        const label = await rail.getAttribute("aria-label");
        await page.keyboard.press("Alt+b");
        assert.notEqual(await rail.getAttribute("aria-label"), label);
        await page.keyboard.press("Alt+b");
      }
      if (path === "bilder" || path === "weltkarte") {
        const filter = page.locator(
          '.page-pane--active [aria-keyshortcuts="Control+Shift+F"]:visible',
        );
        await page.keyboard.press("Control+Shift+f");
        assert.equal(await filter.getAttribute("aria-expanded"), "true");
        await page.keyboard.press("Escape");
        await page.keyboard.press("Control+f");
        await page.waitForSelector(".page-pane--active input:focus");
      }
    }
    console.log(
      "PASS controls: shared corners across photo, person, map, album and settings tools",
    );
  } finally {
    await page.close();
  }
}
