const assert = require("node:assert/strict");

module.exports = async function familyVisits(browser, errors, newPage, webBase, screenshot) {
  const page = await newPage(browser, 1370, 860, errors);
  try {
    await page.goto(webBase + "/#/weltkarte");
    await page.getByRole("searchbox", { name: "Fotoorte suchen" }).fill("Berlin");
    await page
      .getByRole("button", { name: /^Berlin .*Fotos/ })
      .first()
      .click();
    await page.getByRole("button", { name: "Besuche", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Besuche" });
    const year = dialog.getByLabel("Jahr");
    await year
      .locator('option[value="2018"],option:text-is("2018")')
      .first()
      .waitFor({ state: "attached" });
    await year.selectOption({ label: "2018" });
    const rows = dialog.locator(".map-visits__list button");
    await rows.first().waitFor();
    console.log("2018", await rows.first().innerText());
    await dialog.getByLabel("Ansicht").selectOption("event");
    assert.ok((await rows.count()) > 5);
    for (const colorScheme of ["light", "dark"]) {
      await page.emulateMedia({ colorScheme });
      await page.waitForFunction(
        (c) => document.documentElement.dataset.colorScheme === c,
        colorScheme,
      );
      await screenshot(page, "family-" + colorScheme);
    }
    await rows.first().click();
    const detail = page.locator(".album-suggestion-dialog");
    await detail.getByRole("button", { name: /Album mit .* erstellen/ }).waitFor();
    await page.keyboard.press("Escape");
    await detail.waitFor({ state: "hidden" });
    await dialog.getByLabel("Ansicht").selectOption("vacation");
    await rows.first().waitFor();
    assert.match(await rows.first().innerText(), /Urlaub/);
    await dialog.getByLabel("Ansicht").selectOption("outing");
    await rows.first().waitFor();
    assert.match(await rows.first().innerText(), /Ausflug/);
    await page.setViewportSize({ width: 365, height: 690 });
    await screenshot(page, "family-mobile");
    assert.ok(
      await rows.first().evaluate((el) => el.scrollHeight <= el.clientHeight + 1),
      "Visit content overflows",
    );
    assert.ok(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
    await dialog.getByLabel("Ansicht").selectOption("days");
    await dialog.getByLabel("Monat").selectOption("2018-03");
    await rows.first().waitFor();
    assert.match(await rows.first().innerText(), /Mär/);
    await page.setViewportSize({ width: 1370, height: 860 });
    await rows.first().click();
    await dialog.waitFor({ state: "hidden" });
    await page
      .locator("#gps-result-count")
      .getByText(/^\d{1,2} Fotos?$/)
      .waitFor();
    await page.goto(webBase + "/#/alben/vorschlaege");
    await page.getByRole("combobox", { name: "Aufnahmejahr" }).selectOption("2018");
    const kind = page.getByRole("combobox", { name: "Vorschlagstyp" });
    await kind.selectOption("recurring");
    await page.getByRole("searchbox", { name: "Albumvorschlag suchen" }).fill("Berlin");
    const proposal = page.getByRole("button", { name: /^Vorschlag .*Berlin.* prüfen/ });
    await proposal.first().waitFor();
    await kind.selectOption("outing");
    await proposal.first().click();
    await detail.getByRole("textbox", { name: "Albumname" }).fill("Familienausflug 2018");
    await detail.getByRole("button", { name: /Album mit .* erstellen/ }).click();
    await page.getByRole("button", { name: "Albumfilter entfernen" }).waitFor();
    await page.goBack();
    await page.getByRole("combobox", { name: "Vorschlagsstatus" }).selectOption("saved");
    await page.getByRole("button", { name: "Album Familienausflug 2018 öffnen" }).waitFor();
    await page.goto(webBase + "/#/alben");
    await page
      .getByRole("button", { name: "Reise auf Karte zeigen · Familienausflug 2018" })
      .click();
    await page.getByRole("button", { name: "Fotobuchbild gestalten", exact: true }).click();
    await page.getByRole("dialog", { name: /Fotobuchbild/ }).waitFor();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Zurück zu Alben", exact: true }).click();
    await page.getByRole("button", { name: "Album Familienausflug 2018 anzeigen" }).waitFor();
    console.log("PASS Berlin, day, event, outing, holiday, linked album and book");
  } catch (e) {
    await screenshot(page, "family-error");
    throw e;
  } finally {
    await page.close();
  }
};
