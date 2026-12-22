const assert = require("node:assert/strict");
const { openPhotoActions } = require("./map-controls.cjs");

const marker = (page) => page.evaluate(() => window.history.state.faceManagerWorkspace);
const waitForEntry = (page, id) =>
  page.waitForFunction((entryId) => window.history.state?.faceManagerWorkspace?.id === entryId, id);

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
    await pictures.locator("[data-image-id]").first().waitFor();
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
      .getByRole("button", { name: "In Bilder öffnen", exact: true })
      .click();
    await page.waitForFunction(() => history.state?.geoSelection?.bounds);
    const selection = await marker(page);
    await page.reload();
    await waitForEntry(page, selection.id);
    assert.equal(new URL(page.url()).hash, "#/bilder/auswahl");
    await page.getByRole("button", { name: "Kartenausschnitt entfernen" }).waitFor();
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
      await page.reload();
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
            "The final activity control remains outside the viewport with keyboard focus",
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
};

/**
 * „Mögliche Fehler“ keeps the tab bar of „Gesichter prüfen“: every other area is one click away (#315). The
 * areas beginners rarely need wait behind „Mehr“, and the „?“ explanations work with the keyboard (#321).
 */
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
      // The current area behind „Mehr“ stays visible as the selected tab next to it; on a phone „Mehr“
      // itself is marked and names it, and the open list shows it as the current area.
      const current = tabs.getByRole("button", { name: "Mögliche Fehler", exact: true });
      // The bar here shows no counts: they belong to the review page and would be stale here.
      assert.equal(await tabs.locator("b").count(), 0);
      const more = tabs.getByRole("button", { name: /^Mehr Prüfbereiche/ });
      const allAssignments = tabs.getByRole("button", { name: "Alle Zuordnungen", exact: true });
      assert.equal(await more.getAttribute("aria-expanded"), "false");
      assert.equal(await allAssignments.count(), 0, "Secondary areas show without „Mehr“");
      if (width < 600) {
        assert.equal(
          await more.getAttribute("aria-label"),
          "Mehr Prüfbereiche, geöffnet: Mögliche Fehler",
        );
        assert.equal(await more.getAttribute("data-current"), "true");
        assert.equal(await current.count(), 0, "The current area crowds the phone tab bar");
      }
      const barBefore = await tabs.boundingBox();
      await more.press("Enter");
      await allAssignments.waitFor();
      assert.deepEqual(await tabs.boundingBox(), barBefore, "Opening More shifted the review bar");
      const menuBox = await allAssignments.boundingBox();
      assert.ok(menuBox && menuBox.y >= 0 && menuBox.y + menuBox.height <= height + 1);
      assert.equal(await current.getAttribute("aria-current"), "page");
      assert.equal(await tabs.locator('[aria-current="page"]').count(), 1);
      await page.keyboard.press("Escape");
      await allAssignments.waitFor({ state: "hidden" });
      assert.equal(
        await more.evaluate((element) => element === document.activeElement),
        true,
        "Esc lost the focus of „Mehr“",
      );

      // The wide bar explains „Vorschläge“ and „Aussortiert“; on a phone the tabs need the room.
      assert.equal(
        await tabs.getByRole("button", { name: "Was bedeutet „Aussortiert“?" }).count(),
        width < 600 ? 0 : 1,
      );
      // „?“ explains a term: reachable with the keyboard, Esc closes it, and it stays inside the window.
      const hint = page.getByRole("button", { name: "Was bedeutet „Mögliche Fehler“?" });
      await hint.focus();
      await page.keyboard.press("Enter");
      assert.equal(await hint.getAttribute("aria-expanded"), "true");
      const panel = page.locator(`[id="${await hint.getAttribute("aria-controls")}"]`);
      await panel.getByText(/Zuordnungen, bei denen Face Manager Zweifel hat/).waitFor();
      const box = await panel.boundingBox();
      assert.ok(
        box && box.x >= 0 && box.x + box.width <= width + 1,
        `The explanation leaves the window at ${width} px`,
      );
      assert.ok(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        `The tab bar scrolls sideways at ${width} px`,
      );
      await page.keyboard.press("Escape");
      await panel.waitFor({ state: "hidden" });
      assert.equal(
        await hint.evaluate((element) => element === document.activeElement),
        true,
        "Esc lost the focus of „?“",
      );

      await tabs.getByRole("button", { name: "Vorschläge", exact: true }).click();
      await page.waitForURL("**/#/gesichter-pruefen/vorschlaege");
      await page
        .getByRole("navigation", { name: "Prüfbereiche" })
        .getByRole("button", { name: /^Vorschläge/ })
        .and(page.locator('[aria-current="page"]'))
        .waitFor();
      await page.goBack();
      await page.waitForURL("**/#/gesichter-pruefen/zuordnungen");
      await page
        .getByRole("navigation", { name: "Prüfbereiche" })
        .getByRole("button", { name: "Ohne Namen", exact: true })
        .click();
      await page.waitForURL("**/#/gesichter-pruefen/ohne-namen");
    } finally {
      await page.close();
    }
  }
  console.log(
    "PASS review tabs: „Mögliche Fehler“ keeps the tab bar with the current area marked, „Mehr“ and „?“ work with the keyboard, at 1280, 640 (200 % zoom), 390 and 320 px",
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
      .getByRole("button", { name: "In Bilder öffnen", exact: true })
      .click();
    const selection = await marker(page);
    await page.reload();
    await page.getByRole("button", { name: "Kartenausschnitt entfernen" }).waitFor();
    assert.equal((await marker(page)).generation, selection.generation);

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
