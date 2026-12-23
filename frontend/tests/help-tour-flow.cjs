const assert = require("node:assert/strict");

const invitationText = "Möchtest du Face Manager kennenlernen?";
const topicNames = [
  "Bilder hinzufügen",
  "Gesichtern Namen geben",
  "Fotos auf der Karte finden",
  "Eine Reise als Album sammeln",
  "Ein Bild fürs Fotobuch speichern",
  "Dateinamen vorab prüfen",
  "Zuordnungen und Einstellungen sichern",
  "Fortschritt und Hilfe finden",
  "Alben und Entwürfe finden",
];
const introHeadings = [
  "Bilder hinzufügen",
  "Importe verfolgen",
  "Bilder finden",
  "Gesichtern Namen geben",
  "Personenprofil",
  "Fotos auf der Karte finden",
  "Einstellungen",
];
const emptyPhotoNote =
  "Sobald deine Bibliothek Fotos enthält, findest du den Zeitraum bei den Filtern.";
const getHelp = (page) => page.getByRole("button", { name: "Hilfe", exact: true });
const getMenu = (page) => page.getByRole("dialog", { name: "Hilfe", exact: true });
const getIntro = (page) => page.getByRole("dialog", { name: "Erste Schritte", exact: true });
const getTopic = (page, name) => page.getByRole("dialog", { name, exact: true });
const hash = (page) => new URL(page.url()).hash;
const focused = (locator) => locator.evaluate((element) => element === document.activeElement);
const modalCount = (page) => page.locator('[role="dialog"][aria-modal="true"]').count();

async function chooseTopic(page, name) {
  const menu = getMenu(page);
  await menu.waitFor();
  await menu
    .getByRole("combobox", { name: "Hilfethema", exact: true })
    .selectOption({ label: name });
  return menu;
}

async function showTips(page, name, route) {
  const menu = await chooseTopic(page, name);
  assert.equal(hash(page), route, "Selecting a topic navigated before Tipps anzeigen");
  await menu.getByRole("button", { name: "Tipps anzeigen", exact: true }).click();
  const topic = getTopic(page, name);
  await topic.waitFor();
  return topic;
}

async function checkSpotlight(page, anchor) {
  // Tracking is scheduled for the next animation frame after scrolling or resizing.
  await page.waitForFunction((name) => {
    const spot = document.querySelector(`.help-tour__spotlight[data-anchor="${name}"]`);
    const candidates = [...document.querySelectorAll(`[data-help-anchor="${name}"]`)];
    const target = candidates.find((element) => {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return (
        rect.width > 0 &&
        rect.height > 0 &&
        style.visibility !== "hidden" &&
        rect.left >= 0 &&
        rect.top >= 0 &&
        rect.right <= innerWidth &&
        rect.bottom <= innerHeight
      );
    });
    const panel = document.querySelector(".help-tour");
    if (!spot || !target || !panel) return false;
    const a = spot.getBoundingClientRect();
    const b = target.getBoundingClientRect();
    const p = panel.getBoundingClientRect();
    const contains =
      a.left <= b.left + 1 &&
      a.top <= b.top + 1 &&
      a.right >= b.right - 1 &&
      a.bottom >= b.bottom - 1;
    const overlapsPanel =
      a.left < p.right && a.right > p.left && a.top < p.bottom && a.bottom > p.top;
    return contains && !overlapsPanel;
  }, anchor);
}

async function checkDesktopTour(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 900, errors);
  const help = getHelp(page);
  const invitation = page.getByText(invitationText, { exact: true });

  try {
    await page.route("**/api/updates/check?**", (route) =>
      route.fulfill({
        json: {
          enabled: true,
          current_version: "0.16.0",
          update_available: false,
          check_interval_seconds: 3600,
        },
      }),
    );
    await page.goto(`${webBase}/#/bilder`);
    await invitation.waitFor();
    assert.equal(await modalCount(page), 0, "The invitation opened a modal");
    // The invitation floats over the page: closing it must not move the content (#321).
    const searchTop = async () => {
      await page.locator("[data-image-id]").first().waitFor();
      await page.waitForTimeout(400);
      return page
        .locator(".photo-library-search")
        .first()
        .evaluate((element) => element.getBoundingClientRect().top);
    };
    const topWithInvitation = await searchTop();
    await page
      .getByRole("button", { name: "Hinweis für diese Sitzung schließen", exact: true })
      .click();
    await invitation.waitFor({ state: "hidden" });
    assert.equal(await searchTop(), topWithInvitation, "The invitation shifted the page content");
    assert.equal(hash(page), "#/bilder");
    await page.reload();
    await invitation.waitFor();
    assert.equal(
      await searchTop(),
      topWithInvitation,
      "The invitation shifted the page content after reload",
    );
    // As long as the tour has not been done, "Rundtour starten" is the main action of the help card.
    await help.click();
    const freshMenu = getMenu(page);
    await freshMenu.waitFor();
    assert.equal(
      await freshMenu
        .getByRole("button", { name: "Tipps anzeigen", exact: true })
        .getAttribute("class"),
      null,
      "Tipps anzeigen is primary although the tour has not been done",
    );
    assert.match(
      (await freshMenu
        .getByRole("button", { name: "Rundtour starten", exact: true })
        .getAttribute("class")) ?? "",
      /help-tour__primary/,
    );
    await page.keyboard.press("Escape");
    await freshMenu.waitFor({ state: "hidden" });
    await help.focus();
    assert.ok(await focused(help), "The invitation trapped focus");
    await invitation.waitFor({ state: "hidden" });
    assert.equal(hash(page), "#/bilder");

    await page.reload();
    await page.getByRole("heading", { name: "Bilder", exact: true }).waitFor();
    assert.equal(await invitation.count(), 0, "The dismissed invitation returned after reload");
    await help.press("Enter");
    const menu = getMenu(page);
    await menu.waitFor();
    const select = menu.getByRole("combobox", { name: "Hilfethema", exact: true });
    const menuControls = menu.locator("button:visible:enabled, select:visible:enabled");
    assert.equal(
      await menu.getByRole("button", { name: "Tipps anzeigen", exact: true }).getAttribute("class"),
      null,
    );
    await menuControls.first().focus();
    await page.keyboard.press("Shift+Tab");
    assert.ok(await focused(menuControls.last()), "Shift+Tab did not wrap inside Help");
    await page.keyboard.press("Tab");
    assert.ok(await focused(menuControls.first()), "Tab did not wrap inside Help");
    assert.equal(await select.locator("option:checked").textContent(), topicNames[0]);
    assert.deepEqual(await select.locator("option").allTextContents(), topicNames);
    await select.focus();
    await select.selectOption({ label: topicNames[2] });
    assert.equal(hash(page), "#/bilder");
    assert.ok(await focused(select), "Choosing a topic interrupted the selector");
    await select.selectOption({ label: topicNames[0] });
    await menu.getByRole("button", { name: "Rundtour starten", exact: true }).click();
    const intro = getIntro(page);
    await intro.waitFor();
    for (let index = 0; index < introHeadings.length; index += 1) {
      const heading = intro.getByRole("heading", { name: introHeadings[index], exact: true });
      await heading.waitFor();
      if (index > 0) {
        assert.ok(await focused(heading), "The next intro step did not focus its heading");
        await intro.getByRole("button", { name: "Zurück", exact: true }).click();
        await intro.getByRole("heading", { name: introHeadings[index - 1], exact: true }).waitFor();
        await intro.getByRole("button", { name: "Weiter", exact: true }).click();
        await heading.waitFor();
      }
      if (introHeadings[index] === "Importe verfolgen") {
        assert.equal(
          await intro.getByRole("button", { name: "Aktivitäten öffnen", exact: true }).count(),
          0,
          "The Aktivitäten step offers an action that would close the tour",
        );
      }
      assert.equal(hash(page), "#/bilder", "The intro navigated unexpectedly");
      if (index < introHeadings.length - 1)
        await intro.getByRole("button", { name: "Weiter", exact: true }).click();
    }
    await intro.getByRole("button", { name: "Alle Themen", exact: true }).click();
    await menu.waitFor();
    await page.keyboard.press("Escape");
    await menu.waitFor({ state: "hidden" });
    assert.ok(await focused(help), "Escape did not restore focus to Help");

    await help.click();
    const photos = await showTips(page, topicNames[0], "#/bilder");
    await photos.getByRole("heading", { name: "Ordner importieren", exact: true }).waitFor();
    await checkSpotlight(page, "import");
    await page.evaluate(() => {
      const marker = document.querySelector('[data-help-anchor="import"]');
      marker.dataset.testPreviousDisplay = marker.style.display;
      marker.style.display = "none";
    });
    await page.waitForFunction(
      () => !document.querySelector('.help-tour__spotlight[data-anchor="import"]'),
    );
    const centered = await photos.boundingBox();
    assert.ok(
      Math.abs(centered.x + centered.width / 2 - 640) <= 2,
      "The missing anchor did not center the card",
    );
    assert.ok(
      Math.abs(centered.y + centered.height / 2 - 450) <= 2,
      "The missing anchor did not center the card vertically",
    );
    assert.ok(
      await photos.getByRole("button", { name: "Weiter", exact: true }).isVisible(),
      "The missing anchor blocked Next",
    );
    await page.evaluate(() => {
      const marker = document.querySelector('[data-help-anchor="import"]');
      marker.style.display = marker.dataset.testPreviousDisplay;
      delete marker.dataset.testPreviousDisplay;
    });
    await checkSpotlight(page, "import");
    for (let step = 0; step < 3; step++) await page.keyboard.press("Control+Equal");
    await page.waitForFunction(() => Number(document.documentElement.style.zoom) === 1.5);
    await checkSpotlight(page, "import");
    await page.keyboard.press("Control+0");
    await page.waitForFunction(() => Number(document.documentElement.style.zoom) === 1);
    await page.setViewportSize({ width: 1100, height: 760 });
    await checkSpotlight(page, "import");
    await page.setViewportSize({ width: 1280, height: 900 });
    await photos.getByRole("button", { name: "Weiter", exact: true }).click();
    await photos.getByRole("heading", { name: "Ordner im Blick behalten", exact: true }).waitFor();
    await photos.getByRole("button", { name: "Weiter", exact: true }).click();
    await photos
      .getByRole("heading", { name: "Aufnahmezeitraum eingrenzen", exact: true })
      .waitFor();
    assert.equal(
      await photos.getByText(emptyPhotoNote, { exact: true }).count(),
      0,
      "The populated library displayed an empty-library note",
    );
    await photos.getByRole("button", { name: "Zurück", exact: true }).click();
    await photos.getByRole("heading", { name: "Ordner im Blick behalten", exact: true }).waitFor();
    await photos.getByRole("button", { name: "Zurück", exact: true }).click();
    await photos.getByRole("heading", { name: "Ordner importieren", exact: true }).waitFor();

    await page.evaluate(() =>
      window.dispatchEvent(
        new CustomEvent("face-manager:update-available", {
          detail: {
            enabled: true,
            current_version: "0.16.0",
            latest_version: "99.0.0",
            update_available: true,
            check_interval_seconds: 3600,
          },
        }),
      ),
    );
    await page.getByTitle("Verfügbares Update anzeigen", { exact: true }).waitFor();
    assert.equal(await modalCount(page), 1, "The arriving update interrupted the tour");
    await photos.getByRole("button", { name: "Bilder hinzufügen", exact: true }).click();
    const importDialog = page.getByRole("dialog", { name: "Bilderordner hinzufügen", exact: true });
    await importDialog.waitFor();
    assert.equal(await modalCount(page), 1, "The queued update interrupted import");
    assert.equal(hash(page), "#/bilder");
    await importDialog
      .getByRole("button", { name: "Ordnerauswahl schließen", exact: true })
      .click();
    const update = page.getByRole("dialog", { name: "Face Manager 99.0.0", exact: true });
    await update.waitFor();
    await update.getByRole("button", { name: "Update-Hinweis schließen", exact: true }).click();

    await help.click();
    const people = await showTips(page, topicNames[1], "#/bilder");
    await page.waitForURL(/#\/gesichter-pruefen(?:\/[^?#]*)?$/);
    await people.getByRole("heading", { name: "Gesichter prüfen", exact: true }).waitFor();
    await people.getByRole("button", { name: "Vorschläge öffnen und weiter", exact: true }).click();
    await page.waitForURL(/#\/gesichter-pruefen\/vorschlaege(?:\/[^?#]*)?$/);
    await people.getByRole("heading", { name: "Namensvorschläge prüfen", exact: true }).waitFor();
    await checkSpotlight(page, "suggestions");
    await people.getByRole("button", { name: "Ohne Namen öffnen und weiter", exact: true }).click();
    await page.waitForURL(/#\/gesichter-pruefen\/ohne-namen(?:\/[^?#]*)?$/);
    await people.getByRole("heading", { name: "Gesichter zuordnen", exact: true }).waitFor();
    await checkSpotlight(page, "unnamed");
    await people.getByRole("button", { name: "Alle Themen", exact: true }).click();
    await menu.waitFor();
    assert.equal(await select.locator("option:checked").textContent(), topicNames[1]);
    const map = await showTips(page, topicNames[2], hash(page));
    await page.waitForURL(/#\/weltkarte(?:\/[^?#]*)?$/);
    await map.getByRole("heading", { name: "Fotostandorte ansehen", exact: true }).waitFor();
    await map.getByRole("button", { name: "Weiter", exact: true }).click();
    await map.getByRole("heading", { name: "Fotos nach Zeit filtern", exact: true }).waitFor();
    await map.getByRole("button", { name: "Weiter", exact: true }).click();
    await map.getByRole("heading", { name: "Aufnahmeorte suchen", exact: true }).waitFor();
    await map.getByRole("button", { name: "Weiter", exact: true }).click();
    await map.getByRole("heading", { name: "Kartenausschnitt auswählen", exact: true }).waitFor();
    await checkSpotlight(page, "map-area");
    await page.locator('[data-help-anchor="map-area"]').evaluate((marker) => {
      // Collapsed details also hide their contents without removing cached layout boxes.
      marker.parentElement.style.contentVisibility = "hidden";
    });
    await page.waitForFunction(
      () => !document.querySelector('.help-tour__spotlight[data-anchor="map-area"]'),
    );
    assert.ok(
      await map.getByRole("button", { name: "Fertig", exact: true }).isVisible(),
      "The missing anchor blocked Finish",
    );
    await map.getByRole("button", { name: "Fertig", exact: true }).click();
    await map.waitFor({ state: "hidden" });
    await help.click();
    assert.equal(await select.locator("option:checked").textContent(), topicNames[2]);
    await menu.getByRole("button", { name: "Schließen", exact: true }).click();
    assert.ok(await focused(help));
    await help.click();
    assert.equal(
      await select.locator("option:checked").textContent(),
      topicNames[2],
      "Help did not default to the active view",
    );
    await menu.getByRole("button", { name: "Schließen", exact: true }).click();

    await page.goto(`${webBase}/#/einstellungen/erkennung`);
    await page.getByRole("heading", { name: "Einstellungen", exact: true }).waitFor();
    await help.click();
    assert.equal(await select.locator("option:checked").textContent(), topicNames[6]);
    const settings = await showTips(page, topicNames[6], "#/einstellungen/erkennung");
    await settings
      .getByRole("heading", { name: "Daten und Wartung öffnen", exact: true })
      .waitFor();
    await settings
      .getByRole("button", { name: "Daten und Wartung öffnen und weiter", exact: true })
      .click();
    await page.waitForURL(/#\/einstellungen\/daten(?:\/[^?#]*)?$/);
    await settings.getByRole("heading", { name: "Sicherung erstellen", exact: true }).waitFor();
    await checkSpotlight(page, "backup");
    await settings.getByRole("button", { name: "Alle Themen", exact: true }).click();
    const activities = page.getByRole("region", { name: "Aktivitäten", exact: true });
    assert.equal(await activities.count(), 0);
    const activityTopic = await showTips(page, topicNames[7], "#/einstellungen/daten");
    await activityTopic
      .getByRole("heading", { name: "Aktivitäten ansehen", exact: true })
      .waitFor();
    assert.equal(hash(page), "#/einstellungen/daten");
    await activityTopic.getByRole("button", { name: "Aktivitäten öffnen", exact: true }).click();
    await activities.waitFor();
    await activityTopic.waitFor({ state: "hidden" });
    assert.equal(hash(page), "#/einstellungen/daten");
  } finally {
    await page.close();
  }
}

async function checkTouchTour(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 320, 680, errors, { hasTouch: true, isMobile: true });
  const intro = getIntro(page);
  const help = getHelp(page);
  const verifyWidth = async (dialog) => {
    const viewport = await page.evaluate(() => [
      document.documentElement.clientWidth,
      document.documentElement.scrollWidth,
    ]);
    assert.deepEqual(viewport, [320, 320], "Mobile help caused horizontal scrolling");
    assert.ok(
      await dialog.evaluate((element) => element.scrollWidth <= element.clientWidth),
      "The dialog overflowed horizontally",
    );
  };

  try {
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("button", { name: "Einführung starten", exact: true }).tap();
    await intro.waitFor();
    for (let index = 0; index < introHeadings.length; index += 1) {
      await intro.getByRole("heading", { name: introHeadings[index], exact: true }).waitFor();
      await verifyWidth(intro);
      if (index < introHeadings.length - 1)
        await intro.getByRole("button", { name: "Weiter", exact: true }).tap();
    }
    await intro.getByRole("button", { name: "Fertig", exact: true }).tap();
    await intro.waitFor({ state: "hidden" });
    await page.reload();
    assert.equal(await page.getByText("Einführung fortsetzen?", { exact: true }).count(), 0);
    await help.tap();
    const menu = getMenu(page);
    await menu.waitFor();
    await menu.getByRole("button", { name: "Rundtour starten", exact: true }).waitFor();
    await verifyWidth(menu);
    const topic = await showTips(page, topicNames[0], "#/bilder");
    await verifyWidth(topic);
    const instructions = topic.locator(".help-tour__description");
    const fontSize = () =>
      instructions.evaluate((element) => parseFloat(getComputedStyle(element).fontSize));
    const normalSize = await fontSize();
    await page.evaluate(() => {
      document.documentElement.style.fontSize = "200%";
    });
    assert.ok(
      (await fontSize()) >= normalSize * 1.95,
      "Guide instructions did not scale with user font size",
    );
    await verifyWidth(topic);
    await topic.getByRole("button", { name: "Weiter", exact: true }).tap();
    await topic.getByRole("heading", { name: "Ordner im Blick behalten", exact: true }).waitFor();
    await verifyWidth(topic);
    await topic.getByRole("button", { name: "Schließen", exact: true }).tap();
    await topic.waitFor({ state: "hidden" });
  } finally {
    await page.close();
  }
}

async function checkIntroductionResume(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 900, errors);
  try {
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("button", { name: "Einführung starten", exact: true }).click();
    const intro = getIntro(page);
    await intro.getByRole("button", { name: "Weiter", exact: true }).click();
    await intro.getByRole("heading", { name: "Importe verfolgen", exact: true }).waitFor();
    await intro.getByRole("button", { name: "Schließen", exact: true }).click();
    await page.getByText("Einführung fortsetzen?", { exact: true }).waitFor();
    await page.reload();
    await page.getByRole("button", { name: "Einführung fortsetzen", exact: true }).click();
    await intro.getByRole("heading", { name: "Importe verfolgen", exact: true }).waitFor();
    // Progress beyond the old four steps is remembered (step_1 .. step_7).
    for (const heading of introHeadings.slice(2, 6)) {
      await intro.getByRole("button", { name: "Weiter", exact: true }).click();
      await intro.getByRole("heading", { name: heading, exact: true }).waitFor();
    }
    await intro.getByRole("heading", { name: "Fotos auf der Karte finden", exact: true }).waitFor();
    await intro.getByRole("button", { name: "Schließen", exact: true }).click();
    await page.reload();
    await page.getByText("Du kannst bei Schritt 6 weitermachen.", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Einführung fortsetzen", exact: true }).click();
    await intro.getByRole("heading", { name: "Fotos auf der Karte finden", exact: true }).waitFor();
    await intro.getByRole("button", { name: "Weiter", exact: true }).click();
    await intro.getByRole("heading", { name: "Einstellungen", exact: true }).waitFor();
    await intro.getByRole("button", { name: "Einführung überspringen", exact: true }).click();
    await page.reload();
    assert.equal(await page.getByText("Einführung fortsetzen?", { exact: true }).count(), 0);
    await getHelp(page).click();
    // Once the tour is done or skipped, the tips are the main action of the help card.
    const doneMenu = getMenu(page);
    assert.match(
      (await doneMenu
        .getByRole("button", { name: "Tipps anzeigen", exact: true })
        .getAttribute("class")) ?? "",
      /help-tour__primary/,
    );
    assert.equal(
      await doneMenu
        .getByRole("button", { name: "Rundtour starten", exact: true })
        .getAttribute("class"),
      null,
    );
    await doneMenu.getByRole("button", { name: "Rundtour starten", exact: true }).click();
    await intro.getByRole("heading", { name: "Bilder hinzufügen", exact: true }).waitFor();
  } finally {
    await page.close();
  }
}

async function checkEmptyPhotoNote(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 900, errors);
  try {
    await page.route(/\/api\/images\?/, (route) =>
      route.fulfill({ json: { items: [], total: 0, has_more: false } }),
    );
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("button", { name: "Später", exact: true }).click();
    await getHelp(page).click();
    const photos = await showTips(page, topicNames[0], "#/bilder");
    await photos.getByRole("button", { name: "Weiter", exact: true }).click();
    await photos.getByRole("button", { name: "Weiter", exact: true }).click();
    await photos
      .getByRole("heading", { name: "Aufnahmezeitraum eingrenzen", exact: true })
      .waitFor();
    await photos.getByText(emptyPhotoNote, { exact: true }).waitFor();
  } finally {
    await page.close();
  }
}

async function openJourneyTips(page, webBase) {
  await page.goto(`${webBase}/#/weltkarte`);
  const invitation = page.getByText(invitationText, { exact: true });
  await getHelp(page).waitFor();
  if (await invitation.isVisible())
    await page.getByRole("button", { name: "Später", exact: true }).click();
  await getHelp(page).click();
  const journey = await showTips(page, topicNames[3], "#/weltkarte");
  await journey
    .getByRole("heading", { name: "Fotos in zeitlicher Reihenfolge sehen", exact: true })
    .waitFor();
  await journey.getByRole("button", { name: "Verlauf öffnen und weiter", exact: true }).click();
  await journey
    .getByRole("heading", { name: "Eine Reise aus den Vorschlägen wählen", exact: true })
    .waitFor();
  assert.equal(hash(page), "#/weltkarte");
  await page
    .getByRole("button", { name: "Verlauf", exact: true })
    .and(page.locator('[aria-pressed="true"]'))
    .waitFor();
  await checkSpotlight(page, "map-trips");
  return journey;
}

async function checkJourneyFallback(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 900, errors);
  try {
    const journey = await openJourneyTips(page, webBase);
    await journey.getByRole("button", { name: "Reise auswählen", exact: true }).click();
    await journey.waitFor({ state: "hidden" });
    const returnBanner = page.getByRole("region", { name: "Reise als Album sammeln", exact: true });
    await returnBanner.waitFor();
    await page.locator(".gps-map-trips[open]").waitFor();
    await returnBanner.getByRole("button", { name: "Zurück zur Tour", exact: true }).click();
    await journey
      .getByRole("heading", { name: "Eine Reise aus den Vorschlägen wählen", exact: true })
      .waitFor();
    await journey.getByRole("button", { name: "Reise auswählen", exact: true }).click();
    await returnBanner.waitFor();
    await returnBanner.getByRole("button", { name: "Tour beenden", exact: true }).click();
    await returnBanner.waitFor({ state: "hidden" });
    assert.equal(await journey.count(), 0, "Ending the suspended tour reopened it");
  } finally {
    await page.close();
  }
}

async function checkChosenTrip(browser, errors, newPage, webBase, width, height) {
  const page = await newPage(browser, width, height, errors);
  let createdAlbums = 0;
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      /^\/api\/albums(?:\/|$)/.test(new URL(request.url()).pathname)
    )
      createdAlbums += 1;
  });
  try {
    const journey = await openJourneyTips(page, webBase);
    await journey.getByRole("button", { name: "Reise auswählen", exact: true }).click();
    await journey.waitFor({ state: "hidden" });
    const returnBanner = page.getByRole("region", { name: "Reise als Album sammeln", exact: true });
    await returnBanner.waitFor();
    const candidates = page.locator(".gps-map-trips .gps-map-discovery__places button");
    await candidates.first().and(page.locator(":focus")).waitFor();
    await candidates.first().press("Enter");
    await journey
      .getByRole("heading", { name: "Die Reise als Album speichern", exact: true })
      .waitFor();
    await returnBanner.waitFor({ state: "hidden" });
    await checkSpotlight(page, "map-save-trip");
    assert.equal(
      await page.getByRole("dialog", { name: "Reisealbum erstellen", exact: true }).count(),
      0,
    );
    assert.equal(createdAlbums, 0, "Selecting a tour trip created an album without confirmation");
    await journey.getByRole("button", { name: "Fertig", exact: true }).click();
    await page.getByRole("button", { name: "Reisealbum erstellen", exact: true }).waitFor();
    assert.equal(createdAlbums, 0);
  } finally {
    await page.close();
  }
}

async function journeyFlow(browser, errors, newPage, webBase) {
  await checkChosenTrip(browser, errors, newPage, webBase, 1280, 900);
  await checkChosenTrip(browser, errors, newPage, webBase, 420, 760);
  console.log(
    "PASS help tour journey: desktop and compact selection resume at save action without creating an album",
  );
}

async function checkPendingUpdate(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 900, errors);
  let enabled = false;
  let releaseAutomatic;
  const automaticPending = new Promise((resolve) => {
    releaseAutomatic = resolve;
  });
  let settings;
  try {
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "GET") settings = await (await route.fetch()).json();
      if (route.request().method() === "PUT") {
        enabled = route.request().postDataJSON().automatic_update_checks;
      }
      await route.fulfill({ json: { ...settings, automatic_update_checks: enabled } });
    });
    await page.route("**/api/updates/check?**", async (route) => {
      if (new URL(route.request().url()).searchParams.get("force") !== "true") {
        return route.fulfill({
          json: { enabled: false, current_version: "0.22.0", update_available: false },
        });
      }
      const automatic = enabled;
      if (automatic) await automaticPending;
      await route.fulfill({
        json: {
          enabled: automatic,
          current_version: "0.22.0",
          latest_version: automatic ? "99.0.0" : "99.1.0",
          update_available: true,
          skipped: false,
          can_install: false,
          download_available: false,
        },
      });
    });
    await page.goto(`${webBase}/#/einstellungen/updates`);
    const toggle = page.getByRole("checkbox", { name: /Stündliche Prüfung/ });
    const automaticRequested = page.waitForRequest((item) =>
      item.url().includes("/api/updates/check?force=true"),
    );
    await toggle.click();
    await page.getByText("Die stündliche Update-Prüfung ist aktiviert.", { exact: true }).waitFor();
    await automaticRequested;
    await toggle.click();
    await page
      .getByText("Die automatische Update-Prüfung ist deaktiviert.", { exact: true })
      .waitFor();
    assert.equal(await toggle.isChecked(), false);
    const response = page.waitForResponse((item) =>
      item.url().includes("/api/updates/check?force=true"),
    );
    releaseAutomatic();
    await (await response).finished();
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    );
    assert.equal(
      await page.getByRole("dialog", { name: "Face Manager 99.0.0", exact: true }).count(),
      0,
    );
    assert.equal(await page.getByTitle("Verfügbares Update anzeigen", { exact: true }).count(), 0);

    await page.getByRole("button", { name: "Jetzt nach Updates suchen", exact: true }).click();
    await page.getByRole("dialog", { name: "Face Manager 99.1.0", exact: true }).waitFor();
  } finally {
    releaseAutomatic();
    await page.close();
  }
}

async function helpTourFlow(browser, errors, newPage, webBase) {
  await checkDesktopTour(browser, errors, newPage, webBase);
  await checkTouchTour(browser, errors, newPage, webBase);
  await checkIntroductionResume(browser, errors, newPage, webBase);
  await checkEmptyPhotoNote(browser, errors, newPage, webBase);
  await checkJourneyFallback(browser, errors, newPage, webBase);
  console.log(
    "PASS help tour: invitation, menu, intro, topics, spotlight, actions and 320px layout",
  );
  await checkPendingUpdate(browser, errors, newPage, webBase);
  console.log(
    "PASS updates: disabling automatic checks ignores pending results and keeps manual checks available",
  );
}

module.exports = helpTourFlow;
module.exports.journeyFlow = journeyFlow;
