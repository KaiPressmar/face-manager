const assert = require("node:assert/strict");

module.exports = async function appearanceSettingsFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1440, 900, errors, { colorScheme: "dark" });
  let releaseFirstWrite;
  try {
    let firstWriteStarted;
    const beganWriting = new Promise((resolve) => {
      firstWriteStarted = resolve;
    });
    const pauseWrite = new Promise((resolve) => {
      releaseFirstWrite = resolve;
    });
    const requests = [];
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() !== "PUT") return route.continue();
      const body = route.request().postDataJSON();
      if (!Object.hasOwn(body, "ui_accent_color")) return route.continue();
      requests.push(body);
      if (requests.length === 1) {
        firstWriteStarted();
        await pauseWrite;
      }
      return route.continue();
    });

    await page.clock.setFixedTime(new Date(2026, 11, 22, 12));
    await page.goto(`${webBase}/#/einstellungen/darstellung`);
    const appearance = page.locator("#settings-darstellung");
    const design = appearance.getByRole("radiogroup", { name: "Darstellung" });
    const accent = appearance.getByRole("group", { name: "Akzentfarbe" });
    const nav = page.getByRole("navigation", { name: "Bereiche" });
    await nav
      .getByRole("button", { name: "Darstellung", exact: true })
      .and(page.locator('[aria-current="location"]'))
      .waitFor();

    await accent.getByRole("radio", { name: "Eigene Farbe", exact: true }).click();
    const hex = accent.getByRole("textbox", { name: "Hex-Wert" });
    const useColor = accent.getByRole("button", { name: "Farbe übernehmen" });
    await hex.fill("#xyz");
    assert.equal(await hex.getAttribute("aria-invalid"), "true");
    assert.ok(await useColor.isDisabled());
    await hex.fill("#9c741d");
    assert.equal(
      await page.locator("html").getAttribute("data-custom-accent"),
      null,
      "Draft changed the application palette",
    );
    await useColor.click();
    await beganWriting;
    await design.getByRole("radio", { name: "Hell", exact: true }).click();
    await accent.getByRole("radio", { name: "Türkis", exact: true }).click();
    const lastWrite = page.waitForResponse(
      (response) =>
        response.request().method() === "PUT" &&
        response.request().postDataJSON()?.ui_accent_color === "#008285",
    );
    releaseFirstWrite();
    assert.ok((await lastWrite).ok());
    assert.deepEqual(requests.at(-1), { ui_theme: "light", ui_accent_color: "#008285" });

    const hash = new URL(page.url()).hash;
    const historyId = await page.evaluate(() => history.state.faceManagerWorkspace.id);
    await page
      .locator("#settings-dateinamen")
      .evaluate((section) => section.scrollIntoView({ block: "start" }));
    await nav
      .getByRole("button", { name: "Dateinamen", exact: true })
      .and(page.locator('[aria-current="location"]'))
      .waitFor();
    assert.equal(new URL(page.url()).hash, hash);
    assert.equal(await page.evaluate(() => history.state.faceManagerWorkspace.id), historyId);
    await nav.getByRole("button", { name: "Darstellung", exact: true }).press("Enter");
    await appearance
      .getByRole("heading", { name: "Darstellung", exact: true })
      .and(page.locator(":focus"))
      .waitFor();

    await page.reload();
    await accent.getByRole("radio", { name: "Türkis", exact: true }).waitFor();
    assert.ok(await accent.getByRole("radio", { name: "Türkis", exact: true }).isChecked());
    assert.ok(await design.getByRole("radio", { name: "Hell", exact: true }).isChecked());
    const themeMenu = page.getByRole("button", { name: /Farbschema der Anwendung/ });
    await themeMenu.press("ArrowUp");
    const offer = page.getByRole("menuitem", { name: "Weihnachtslook ausprobieren" });
    await offer.and(page.locator(":focus")).waitFor();
    await offer.press("Escape");
    const enableHoliday = appearance.getByRole("button", { name: "Weihnachtslook aktivieren" });
    assert.equal(await page.locator("html").getAttribute("data-holiday-look"), null);
    await enableHoliday.press("Enter");
    await page
      .locator("html[data-holiday-look][data-color-scheme=light][data-custom-accent]")
      .waitFor();
    await page.emulateMedia({ reducedMotion: "reduce" });
    await appearance.getByRole("button", { name: "Schnee kurz rieseln lassen" }).click();
    const staticSnow = appearance.locator(".holiday-settings__snow span").last();
    assert.equal(
      await staticSnow.evaluate((flake) => getComputedStyle(flake).animationName),
      "none",
    );
    await appearance.getByRole("button", { name: "Schnee stoppen" }).click();
    await staticSnow.waitFor({ state: "detached" });
    await page.reload();
    await page
      .locator("html[data-holiday-look][data-color-scheme=light][data-custom-accent]")
      .waitFor();
    await themeMenu.click();
    await page.getByRole("menuitem", { name: "Weihnachtslook ausschalten" }).click();
    await page
      .locator("html:not([data-holiday-look])[data-color-scheme=light][data-custom-accent]")
      .waitFor();
    await page.clock.setFixedTime(new Date(2027, 1, 1, 12));
    await themeMenu.click();
    assert.equal(await offer.count(), 0, "Off-season appearance menu should not promote the look");
    await page.keyboard.press("Escape");
    await enableHoliday.waitFor();
    await page.emulateMedia({ forcedColors: "active" });
    assert.ok(await page.evaluate(() => matchMedia("(forced-colors: active)").matches));
    const reset = page.waitForResponse(
      (response) =>
        response.request().method() === "PUT" &&
        response.request().postDataJSON()?.ui_accent_color === null,
    );
    await accent.getByRole("button", { name: "Akzent zurücksetzen" }).click();
    assert.ok((await reset).ok());
    assert.equal(await page.locator("html").getAttribute("data-custom-accent"), null);
    console.log(
      "PASS appearance: custom preview, atomic rapid save, reload, reset and scrollspy without history",
    );
  } finally {
    releaseFirstWrite?.();
    await page.close();
  }
};
