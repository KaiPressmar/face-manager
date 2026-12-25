// #321-D settings order, expert marker and recluster confirmation; address-bar section edits; #320 heading focus;
// #321 preselected person in the address.
const assert = require("node:assert/strict");

const SECTION_ORDER = ["darstellung", "modelle", "dateinamen", "erkennung", "updates", "daten"];

async function settingsOrder(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1440, 900, errors);
  const reclusters = [];
  try {
    await page.route("**/api/clusters/recluster", (route) => {
      reclusters.push(route.request().method());
      return route.fulfill({ status: 202, json: { scheduled: true, status: "running" } });
    });
    await page.goto(`${webBase}/#/einstellungen`);
    await page.getByRole("heading", { name: "Einstellungen", exact: true }).waitFor();
    await page.locator("#settings-darstellung").waitFor();
    const nav = page.getByRole("navigation", { name: "Bereiche" });
    assert.deepEqual(
      await page
        .locator(".settings-sections > .settings-group")
        .evaluateAll((nodes) => nodes.map((node) => node.id.replace("settings-", ""))),
      SECTION_ORDER,
      "The sections are not in navigation order",
    );
    const labels = await nav.getByRole("button").allTextContents();
    assert.match(labels[0], /^Darstellung$/);
    assert.equal(labels[1], "Modelle und Suche");
    assert.match(labels[3], /^Erkennung und Gruppierung\s*Für Fortgeschrittene$/);
    await nav
      .getByRole("button", { name: "Darstellung", exact: true })
      .and(page.locator('[aria-current="location"]'))
      .waitFor();
    await page.locator("#settings-erkennung .settings-advanced-tag").waitFor();

    const taskSearch = page.getByRole("searchbox", { name: "Einstellungen finden" });
    const findSetting = page.getByRole("button", { name: "Einstellungen finden", exact: true });
    const finder = page.getByRole("navigation", { name: "Daten und Wartung" });
    await finder.getByRole("list", { name: "Bibliothek verwalten" }).waitFor();
    await finder.getByRole("list", { name: "Suche und Diagnose" }).waitFor();
    await page.keyboard.press("Control+f");
    await taskSearch.and(page.locator(":focus")).waitFor();
    await taskSearch.fill("Bildähnlichkeit herunterladen");
    await taskSearch.press("Enter");
    await page.locator("#settings-modelle h2:focus").waitFor();
    assert.match(page.url(), /#\/einstellungen\/modelle$/);
    await taskSearch.fill("Fehlerprotokoll");
    await taskSearch.press("Enter");
    await page.locator("#settings-diagnostics:focus").waitFor();
    await taskSearch.fill("Backup");
    await taskSearch.press("Enter");
    await page
      .getByRole("heading", { name: "Daten sichern und wiederherstellen" })
      .and(page.locator(":focus"))
      .waitFor();
    assert.match(page.url(), /#\/einstellungen\/sicherung$/);

    // Editing the section in the address bar while on the page scrolls there (it used to be ignored).
    await page.evaluate(() => {
      location.hash = "#/einstellungen/dateinamen";
    });
    await nav
      .getByRole("button", { name: "Dateinamen", exact: true })
      .and(page.locator('[aria-current="location"]'))
      .waitFor();
    await page.waitForFunction(() => {
      const scroller = document.querySelector(".page-pane--active .page-content");
      const top =
        document.getElementById("settings-dateinamen").getBoundingClientRect().top -
        scroller.getBoundingClientRect().top;
      return top >= -2 && top < 140;
    });
    await page.evaluate(() => {
      location.hash = "#/einstellungen/daten";
    });
    await nav
      .getByRole("button", { name: "Daten und Wartung", exact: true })
      .and(page.locator('[aria-current="location"]'))
      .waitFor();

    // The recluster needs a confirmation and says how long it can take.
    await page.evaluate(() => {
      location.hash = "#/einstellungen/erkennung";
    });
    const recluster = page.getByRole("button", {
      name: "Gesichtsgruppen jetzt neu ordnen",
      exact: true,
    });
    await recluster.click();
    const dialog = page.getByRole("dialog", {
      name: "Gesichtsgruppen jetzt neu ordnen?",
      exact: true,
    });
    await dialog.waitFor();
    await dialog.getByText(/Minuten bis Stunden/).waitFor();
    assert.deepEqual(reclusters, [], "The recluster started before the confirmation");
    await dialog.getByRole("button", { name: "Abbrechen", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    assert.deepEqual(reclusters, []);
    await recluster.and(page.locator(":focus")).waitFor();
    await recluster.click();
    await dialog.getByRole("button", { name: "Jetzt neu ordnen", exact: true }).click();
    await page
      .getByText("Die Gesichtsgruppen werden jetzt neu geordnet.", { exact: true })
      .waitFor();
    assert.deepEqual(reclusters, ["POST"]);

    // A fresh load of a lower section highlights exactly that section, also in the compact layout.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${webBase}/#/einstellungen/daten`);
    const switcher = page.getByRole("combobox", { name: "Einstellungsbereich" });
    await switcher.waitFor();
    await page.waitForTimeout(600);
    assert.equal(
      await switcher.inputValue(),
      "daten",
      "A fresh load of #/einstellungen/daten highlights another section",
    );
    const maintenance = page.getByRole("navigation", { name: "Daten und Wartung" });
    const library = maintenance.getByRole("list", { name: "Bibliothek verwalten" });
    const analysis = maintenance.getByRole("list", { name: "Suche und Diagnose" });
    assert.ok((await library.boundingBox()).y < (await analysis.boundingBox()).y);
    await analysis.getByRole("button", { name: "Inhaltssuche" }).click();
    await page.locator("#settings-inhaltssuche:focus").waitFor();
    assert.match(page.url(), /#\/einstellungen\/inhaltssuche$/);
    assert.ok(
      (await page.locator("#settings-inhaltssuche").boundingBox()).y >=
        (await switcher.boundingBox()).y + (await switcher.boundingBox()).height,
    );
    await page.waitForFunction(
      () => document.querySelector(".settings-navigation select")?.value === "modelle",
    );
    const switcherBefore = await switcher.boundingBox();
    await findSetting.click();
    await taskSearch.and(page.locator(":focus")).waitFor();
    await taskSearch.fill("existiert nicht");
    const findDialog = page.getByRole("dialog", { name: "Einstellungen finden" });
    await findDialog
      .getByRole("status")
      .getByText("Keine passende Einstellung gefunden.")
      .waitFor();
    assert.deepEqual(await switcher.boundingBox(), switcherBefore);
    await page.keyboard.press("Escape");
    assert.equal(await taskSearch.inputValue(), "", "Escape clears the search before closing");
    await taskSearch.and(page.locator(":focus")).waitFor();
    await page.keyboard.press("Escape");
    await findDialog.waitFor({ state: "hidden" });
    await findSetting.and(page.locator(":focus")).waitFor();
    await findSetting.press("Enter");
    await taskSearch.fill("Backup");
    await taskSearch.press("Enter");
    await page
      .getByRole("heading", { name: "Daten sichern und wiederherstellen" })
      .and(page.locator(":focus"))
      .waitFor();
    await page.goto(`${webBase}/#/einstellungen`);
    await page.reload();
    await page.getByRole("combobox", { name: "Einstellungsbereich" }).waitFor();
    assert.equal(
      await page.getByRole("combobox", { name: "Einstellungsbereich" }).inputValue(),
      "darstellung",
    );

    // „Wie genau soll gruppiert werden?“ explains itself with „?“, also at 320 px (#321).
    await page.setViewportSize({ width: 320, height: 640 });
    await page.goto(`${webBase}/#/einstellungen/erkennung`);
    await page
      .getByRole("heading", { name: "Wie genau soll gruppiert werden?", exact: true })
      .waitFor();
    const precision = page.getByRole("button", {
      name: "Was bedeutet „Wie genau soll gruppiert werden?“?",
    });
    await precision.press("Enter");
    const precisionText = page.locator(`[id="${await precision.getAttribute("aria-controls")}"]`);
    await precisionText.getByText(/nur sehr ähnliche Gesichter/).waitFor();
    const precisionBox = await precisionText.boundingBox();
    assert.ok(
      precisionBox && precisionBox.x >= 0 && precisionBox.x + precisionBox.width <= 320,
      "The explanation leaves a 320 px window",
    );
    assert.ok(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      "The explanation scrolls a 320 px window sideways",
    );
    await page.keyboard.press("Escape");
    await precisionText.waitFor({ state: "hidden" });
    assert.equal(
      await page.getByRole("slider", { name: "Genauigkeit der Gruppierung" }).count(),
      1,
    );
    console.log(
      "PASS settings: Darstellung first, expert marker, recluster confirmation, address-bar sections and grouping explanation",
    );
  } finally {
    await page.close();
  }
}

async function headingFocus(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1440, 900, errors);
  try {
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("heading", { name: "Bilder", exact: true }).waitFor();
    await page.keyboard.press("Tab");
    const outline = await page.evaluate(() => {
      const heading = document.querySelector(".page-pane--active h1");
      heading.tabIndex = -1;
      heading.focus();
      return getComputedStyle(heading).outlineStyle;
    });
    assert.equal(outline, "none", "A programmatically focused page heading is boxed");
    // Real controls keep their visible keyboard focus ring.
    await page.getByRole("button", { name: "Hilfe", exact: true }).focus();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Tab");
    assert.notEqual(
      await page
        .getByRole("button", { name: "Hilfe", exact: true })
        .evaluate((button) => getComputedStyle(button).outlineStyle),
      "none",
    );
    console.log(
      "PASS accessibility: programmatic heading focus is unobtrusive, controls keep their focus ring",
    );
  } finally {
    await page.close();
  }
}

async function personAddress(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1440, 900, errors);
  try {
    const persons = await (await page.request.get(`${webBase}/api/persons`)).json();
    assert.ok(persons.length > 0, "The fixture has no person");
    const { name } = persons[0];
    await page.goto(`${webBase}/#/bilder/person/${encodeURIComponent(name)}`);
    const chip = page.locator("[data-remove-filter]").filter({ hasText: name });
    await chip.waitFor();
    await chip.click();
    await chip.waitFor({ state: "hidden" });
    assert.equal(new URL(page.url()).hash, "#/bilder", "The removed person stayed in the address");
    await page.reload();
    await page.getByRole("heading", { name: "Bilder", exact: true }).waitFor();
    await page.locator("[data-image-id]").first().waitFor();
    assert.equal(
      await page.locator("[data-remove-filter]").filter({ hasText: name }).count(),
      0,
      "A reload applied the removed person again",
    );
    console.log("PASS photos: a preselected person leaves the address with its chip");
  } finally {
    await page.close();
  }
}

module.exports = async function settingsOrderFlow(browser, errors, newPage, webBase) {
  await settingsOrder(browser, errors, newPage, webBase);
  await headingFocus(browser, errors, newPage, webBase);
  await personAddress(browser, errors, newPage, webBase);
};
