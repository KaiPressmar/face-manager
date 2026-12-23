const assert = require("node:assert/strict");

module.exports = async function savedFiltersFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1240, 780, errors);
  const trigger = page.getByRole("button", { name: "Gespeicherte Filter", exact: true });
  const dialog = page.getByRole("dialog", { name: "Gespeicherte Filter", exact: true });
  const photoFilters = page.getByRole("button", { name: "Filter", exact: true });
  const openPhotoFilters = async () => {
    if ((await photoFilters.getAttribute("aria-expanded")) === "false") await photoFilters.click();
  };
  const photoSearch = page.getByRole("searchbox", { name: "Fotos suchen" });
  const reviewSearch = page.getByRole("searchbox", { name: "Gesichtsgruppe suchen" });
  const reviewFilterMenu = page
    .getByRole("complementary", { name: "Gesichtsgruppen und Suche" })
    .getByRole("button", { name: /^Filter$/ });
  const savingFilter = (response) =>
    response.url().includes("/api/ui-preferences/saved-filters/") &&
    response.request().method() === "PATCH";
  const save = async (name) => {
    await trigger.click();
    await dialog.getByLabel("Name für den aktuellen Filter", { exact: true }).fill(name);
    const saved = page.waitForResponse(savingFilter);
    await dialog.getByRole("button", { name: "Aktuellen Filter speichern", exact: true }).click();
    assert.ok((await saved).ok());
    await dialog.getByRole("button", { name, exact: true }).waitFor();
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
  };
  try {
    await page.goto(`${webBase}/#/bilder`);
    await photoSearch.fill("Berlin");
    await openPhotoFilters();

    await page.getByLabel("Aufgenommen ab").fill("2024-01-01");
    await page.getByRole("button", { name: "Zeitraum anwenden", exact: true }).click();
    await save("Berlin-Testfilter");
    await page
      .getByRole("navigation", { name: "Hauptnavigation" })
      .getByRole("link", { name: "Bilder", exact: true })
      .click();
    assert.equal(await photoSearch.inputValue(), "");
    await page.reload();
    await openPhotoFilters();
    await trigger.click();
    await dialog.getByRole("button", { name: "Berlin-Testfilter", exact: true }).click();
    assert.equal(await photoSearch.inputValue(), "Berlin");
    await page.getByRole("button", { name: "Aufnahmezeitraum entfernen", exact: true }).waitFor();

    await page.goto(`${webBase}/#/gesichter-pruefen/ohne-namen`);
    await reviewSearch.fill("Offene");
    await reviewFilterMenu.click();
    await save("Offene-Testgruppen");
    await page
      .getByRole("button", { name: /^Vorschläge/ })
      .first()
      .click();
    await trigger.click();
    await dialog.getByRole("button", { name: "Offene-Testgruppen", exact: true }).click();
    await reviewSearch.waitFor();
    await page.waitForFunction(
      () => document.querySelector('[aria-label="Gesichtsgruppe suchen"]')?.value === "Offene",
    );

    await page.route("**/api/library-identity", (route) =>
      route.fulfill({ json: { library_id: "saved-filter-separate-library" } }),
    );
    await page.goto(`${webBase}/#/bilder`);
    await page.reload();
    await openPhotoFilters();
    await trigger.click();
    assert.equal(
      await dialog.getByRole("button", { name: "Berlin-Testfilter", exact: true }).count(),
      0,
    );
    await page.unroute("**/api/library-identity");
    await page.reload();
    await openPhotoFilters();
    await trigger.click();
    await dialog.getByRole("button", { name: "Berlin-Testfilter", exact: true }).waitFor();
    const removeSaved = async (name) => {
      const saved = page.waitForResponse(savingFilter);
      const remove = dialog.getByRole("button", { name: `„${name}“ löschen`, exact: true });
      await remove.click();
      const confirmation = page.getByRole("dialog", { name: "Gespeicherten Filter löschen?" });
      await confirmation.getByRole("button", { name: "Abbrechen" }).click();
      await remove.and(page.locator(":focus")).waitFor();
      await remove.click();
      await confirmation.getByRole("button", { name: "Filter löschen" }).click();
      assert.ok((await saved).ok());
      await remove.waitFor({ state: "detached" });
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "hidden" });
    };
    await removeSaved("Berlin-Testfilter");
    await page.goto(`${webBase}/#/gesichter-pruefen/ohne-namen`);
    await reviewSearch.waitFor();
    await reviewFilterMenu.click();
    await trigger.click();
    await removeSaved("Offene-Testgruppen");

    console.log(
      "PASS saved filters: dated photo and review predicates, reload, explicit application, and library isolation",
    );
  } finally {
    await page.close();
  }
};
