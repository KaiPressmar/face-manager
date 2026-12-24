const assert = require("node:assert/strict");

const reviewRoute = "#/gesichter-pruefen";
const personName = "Anna Beispiel";

function action(scope, name) {
  const options = { name, exact: typeof name === "string" };
  return scope.getByRole("button", options).or(scope.getByRole("link", options));
}

async function assertFits(page, workspace) {
  assert.ok(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    "The person workspace introduced horizontal page scroll",
  );
  assert.ok(
    await workspace.evaluate((element) => element.scrollWidth <= element.clientWidth + 1),
    "The person workspace does not fit its available width",
  );
}

module.exports = async function personDirectoryFlow(browser, errors, newPage, webBase) {
  await checkSectionFrames(browser, errors, newPage, webBase);
  const page = await newPage(browser, 1120, 600, errors, { colorScheme: "dark" });
  let assignmentWrites = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/faces/batch") {
      assignmentWrites += 1;
    }
  });
  try {
    await page.addInitScript(() => {
      localStorage.setItem("face-manager:help-introduction-v1", "seen");
      window.EventSource = class ObservedEventSource extends window.EventSource {
        constructor(...args) {
          super(...args);
          window.directoryTestEvents = this;
        }
      };
    });
    const identity = await (await page.request.get(webBase + "/api/library-identity")).json();
    await page.route("**/api/assignment-review/activity", (route) =>
      route.fulfill({
        json: { library_id: identity.library_id, phase: "idle", checked_faces: 40 },
      }),
    );
    let scan = { pending: false, complete: true, checked_faces: 40, suggestions: 13 };
    await page.route("**/api/assignment-review/status", (route) => route.fulfill({ json: scan }));
    await page.route("**/api/face-review-groups", (route) =>
      route.fulfill({
        json: [
          { group_key: "unknown_person", face_count: 7 },
          { group_key: "not_face", face_count: 4 },
          { group_key: "unassigned", face_count: 60 },
        ],
      }),
    );
    // Portraits show their initials until the image has loaded; the image then fades in over them.
    const crop =
      '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#456"/></svg>';
    let releaseCrops;
    const cropsHeld = new Promise((resolve) => {
      releaseCrops = resolve;
    });
    await page.route(/\/api\/faces\/\d+\/crop/, async (route) => {
      await cropsHeld;
      return route.fulfill({ contentType: "image/svg+xml", body: crop });
    });
    const directorySorts = [];
    let signalPageRequest;
    let releasePage;
    const pageRequested = new Promise((resolve) => {
      signalPageRequest = resolve;
    });
    const pendingPage = new Promise((resolve) => {
      releasePage = resolve;
    });
    const directoryRequest = (url) =>
      url.pathname === "/api/person-directory" && url.searchParams.get("search") === "";
    await page.route(directoryRequest, async (route) => {
      const offset = Number(new URL(route.request().url()).searchParams.get("offset"));
      directorySorts.push(new URL(route.request().url()).searchParams.get("sort"));
      if (offset === 0) {
        return route.fulfill({
          json: {
            items: [
              { id: 1, name: personName, photo_count: 1, representative_face_id: 11 },
              { id: 2, name: "Ben Beispiel", photo_count: 1 },
            ],
            offset: 0,
            limit: 2,
            total: 3,
            has_more: true,
            review_counts: { open_groups: 12, suggestions: 3 },
          },
        });
      }
      if (signalPageRequest) {
        signalPageRequest();
        signalPageRequest = undefined;
        await pendingPage;
      }
      return route.fulfill({
        json: {
          items: [{ id: 3, name: "Carla Beispiel", photo_count: 1 }],
          offset: 2,
          limit: 2,
          total: 3,
          has_more: false,
        },
      });
    });
    await page.goto(`${webBase}/#/bilder`);
    const nav = page.getByRole("navigation", { name: "Hauptnavigation" });
    const history = page.getByRole("navigation", { name: "Ansichtsverlauf" });
    const back = action(history, "Zurück");
    const forward = action(history, "Vorwärts");
    const workspace = page.locator('[data-workspace-page="review"] > .page-content');
    // A group of choices is one Tab stop. Native sliders still own their arrows.
    const pictureView = action(page, "Ansicht");
    await pictureView.press("ArrowDown");
    const pictureOrder = page.getByRole("group", { name: "Sortierung", exact: true });
    await page.keyboard.press("End");
    await pictureOrder.getByRole("button").last().and(page.locator(":focus")).waitFor();
    await page.keyboard.press("Tab");
    const grouping = page.getByRole("group", { name: "Gruppierung nach Dateidatum" });
    await grouping.getByRole("button", { pressed: true }).and(page.locator(":focus")).waitFor();
    await page.keyboard.press("ArrowDown");
    await grouping.getByRole("button", { name: "Jahr" }).and(page.locator(":focus")).waitFor();
    await page.keyboard.press("Tab");
    const gridSize = page.getByRole("slider", { name: "Bildgröße im Raster" });
    await gridSize.and(page.locator(":focus")).waitFor();
    await page.keyboard.press("ArrowDown");
    await gridSize.and(page.locator(":focus")).waitFor();
    await page.keyboard.press("Escape");
    await pictureView.and(page.locator(":focus")).waitFor();
    await action(nav, "Personen").press("Enter");
    await page.waitForFunction(() => window.history.state?.reviewView === "directory");
    const directoryHash = new URL(page.url()).hash;
    assert.notEqual(directoryHash, reviewRoute, "The main Personen entry bypassed the directory");

    const search = workspace
      .locator(".person-directory--overview")
      .getByRole("searchbox", { name: "Person suchen" });
    const profileNav = workspace.getByRole("navigation", { name: "Bereiche der Person" });
    const photos = profileNav.getByRole("link", { name: "Fotos", exact: true });
    const correct = profileNav.getByRole("link", { name: "Zuordnungen prüfen", exact: true });
    // The real server shortens unique first names, mocked pages keep the full name.
    const portrait = action(workspace, /^Anna\b/);
    await portrait.waitFor();
    assert.equal(await profileNav.count(), 0, "The directory showed a profile navigation");
    const annaTile = workspace.locator('[data-directory-person="1"]');
    const initials = annaTile.locator(".person-directory__preview-fallback");
    await initials.waitFor();
    assert.equal(
      (await initials.textContent()).trim(),
      "AN",
      "The initials were not shown before the image loaded",
    );
    const annaImage = annaTile.locator("img");
    assert.equal(
      await annaImage.getAttribute("loading"),
      "eager",
      "A first portrait was loaded lazily",
    );
    assert.equal(await annaImage.getAttribute("fetchpriority"), "high");
    assert.equal(await annaImage.getAttribute("data-loaded"), null);
    assert.equal(
      await annaImage.evaluate((image) => getComputedStyle(image).opacity),
      "0",
      "A pending image covered the initials",
    );
    // The tabs are the only entry into the review work.
    assert.equal(await action(workspace, "Gesichter prüfen").count(), 0);
    await action(workspace, "Änderungsverlauf").waitFor();
    const areas = workspace.getByRole("navigation", { name: "Prüfbereiche" });
    await action(areas, "Alle Personen 3").and(page.locator('[aria-current="page"]')).waitFor();
    await action(areas, "Ohne Namen 12").waitFor();
    await action(areas, "Vorschläge 3").waitFor();
    await action(areas, "Mögliche Fehler 13").waitFor();
    await action(areas, "Aussortiert 11").waitFor();
    // Horizontal arrows move focus without changing the route.
    await action(areas, "Alle Personen 3").press("ArrowRight");
    await action(areas, "Vorschläge 3").and(page.locator(":focus")).waitFor();
    await page.keyboard.press("End");
    await action(areas, "Aussortiert 11").and(page.locator(":focus")).waitFor();
    await page.keyboard.press("ArrowRight");
    await action(areas, "Alle Personen 3").and(page.locator(":focus")).waitFor();
    assert.equal(new URL(page.url()).hash, directoryHash);
    const publishScan = async (result) => {
      scan = result;
      await page.evaluate(() =>
        window.directoryTestEvents.dispatchEvent(
          new MessageEvent("assignment-review", { data: "{}" }),
        ),
      );
    };
    await publishScan({ ...scan, complete: false });
    await action(areas, "Mögliche Fehler –").waitFor();
    await publishScan({ ...scan, complete: true, suggestions: 0 });
    await action(areas, "Mögliche Fehler 0").waitFor();
    await publishScan({ ...scan, pending: true, complete: false });
    await action(areas, "Mögliche Fehler –").waitFor();
    assert.equal(
      new Set(
        await areas
          .getByRole("button")
          .evaluateAll((buttons) => buttons.map((button) => button.offsetTop)),
      ).size,
      1,
    );
    assert.equal(await areas.locator("[data-section-switch]").count(), 0);
    releaseCrops();
    await annaImage.and(page.locator("[data-loaded]")).waitFor();
    await page.waitForFunction(
      () =>
        getComputedStyle(document.querySelector('[data-directory-person="1"] img')).opacity === "1",
    );
    // The overview uses the wider layout (min(100 %, 72 rem)) instead of 58 rem.
    assert.notEqual(
      await workspace
        .locator(".person-directory--overview")
        .evaluate((element) => getComputedStyle(element).maxWidth),
      "928px",
      "The directory stayed at the old 58 rem width",
    );
    await action(workspace, "Weitere Personen laden").click();
    await pageRequested;
    const refresh = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return directoryRequest(url) && url.searchParams.get("offset") === "0";
    });
    try {
      await page.evaluate(() =>
        window.directoryTestEvents.dispatchEvent(
          new MessageEvent("clusters", {
            data: JSON.stringify({ reason: "assign_person" }),
          }),
        ),
      );
      await refresh;
    } finally {
      releasePage();
    }
    await action(workspace, /^Carla Beispiel\b/).waitFor();
    await portrait.waitFor();
    // Enlarging the portraits changes neither the search nor the result set.
    const originalWidth = (await annaImage.boundingBox()).width;
    await action(workspace, "Ansicht").click();
    const portraitSize = workspace.getByRole("group", { name: "Porträtgröße" });
    await action(portraitSize, "Groß").click();
    await action(workspace, "Ansicht").and(page.locator(":focus")).waitFor();
    assert.ok((await annaImage.boundingBox()).width > originalWidth);
    await action(workspace, /^Carla Beispiel\b/).waitFor();
    assert.equal(await search.inputValue(), "");
    // The sort order is chosen next to the search, asked of the server and remembered for the session.
    const directorySort = workspace.getByRole("button", { name: "Sortierung", exact: true });
    await directorySort.press("ArrowUp");
    const sortSelect = workspace.getByRole("group", { name: "Sortieren nach" });
    await action(sortSelect, "Anzahl Gesichter").and(page.locator(":focus")).waitFor();
    await page.keyboard.press("Home");
    await action(sortSelect, "Name").and(page.locator(":focus")).waitFor();
    await page.keyboard.press("ArrowDown");
    assert.equal(await action(sortSelect, "Name").getAttribute("aria-pressed"), "true");
    assert.ok(
      directorySorts.every((value) => value === null),
      "The default order was sent to the server",
    );
    const sorted = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return (
        directoryRequest(url) &&
        url.searchParams.get("sort") === "faces" &&
        url.searchParams.get("offset") === "0"
      );
    });
    await action(sortSelect, "Anzahl Gesichter").and(page.locator(":focus")).waitFor();
    await page.keyboard.press("Enter");
    await sorted;
    await directorySort.and(page.locator(":focus")).waitFor();
    assert.equal(
      await page.evaluate(() => sessionStorage.getItem("face-manager:person-directory-sort")),
      "faces",
    );
    await portrait.waitFor();
    await page.reload();
    await portrait.waitFor();
    await directorySort.press("Enter");
    await action(sortSelect, "Anzahl Gesichter").and(page.locator(":focus")).waitFor();
    assert.equal(
      await action(sortSelect, "Anzahl Gesichter").getAttribute("aria-pressed"),
      "true",
      "The sort order was not remembered",
    );
    await action(sortSelect, "Name").click();
    assert.equal(
      await page.evaluate(() => sessionStorage.getItem("face-manager:person-directory-sort")),
      "name",
    );
    await page.unroute(directoryRequest);
    await search.fill("Diese Person gibt es nicht");
    await workspace.getByText(/Keine Personen.*gefunden/).waitFor();
    assert.equal(await portrait.count(), 0, "An unmatched search still showed a portrait");
    await search.press("Home");
    await search.press("ArrowRight");
    assert.equal(await search.evaluate((field) => field.selectionStart), 1);
    await search.press("Escape");
    assert.equal(await search.inputValue(), "");
    await search.and(page.locator(":focus")).waitFor();
    await portrait.waitFor();
    await search.fill("Anna");
    await portrait.waitFor();
    await action(workspace, /^Ben\b/).waitFor({ state: "hidden" });
    await assertFits(page, workspace);

    await action(nav, "Personen").click();
    assert.equal(
      await search.inputValue(),
      "",
      "The active navigation item retained the directory search",
    );
    await action(workspace, /^Ben\b/).waitFor();
    await back.press("Enter");
    await page.waitForFunction(
      () => document.querySelector(".person-directory input[type=search]")?.value === "Anna",
    );
    await forward.press("Enter");
    await page.waitForFunction(
      () => document.querySelector(".person-directory input[type=search]")?.value === "",
    );
    await back.press("Enter");
    await action(workspace, /^Ben\b/).waitFor({ state: "hidden" });

    await portrait.press("Enter");
    await page.waitForURL(`**/${reviewRoute}/person/1`);
    const profileHash = new URL(page.url()).hash;
    const profileName = workspace.getByRole("heading", { name: /^Anna(?: Beispiel)?$/ });
    await profileName.waitFor();
    assert.equal(await photos.getAttribute("href"), profileHash);
    // From the profile the person's photos are one link away; the person is passed by its full name.
    const showPhotos = workspace.getByRole("link", { name: "In Bilder anzeigen", exact: true });
    assert.equal(
      await showPhotos.getAttribute("href"),
      `#/bilder/person/${encodeURIComponent(personName)}`,
    );
    assert.equal(await correct.getAttribute("href"), `${profileHash}/korrigieren`);
    assert.equal(await photos.getAttribute("aria-current"), "page");
    assert.equal(await profileNav.locator('[aria-current="page"]').count(), 1);
    assert.equal(
      await correct.evaluate((link) => {
        // Observe default prevention after React's handler, then suppress the
        // browser's new tab so the fixture stays in one window.
        let intercepted;
        document.addEventListener(
          "click",
          (event) => {
            intercepted = event.defaultPrevented;
            event.preventDefault();
          },
          { once: true },
        );
        link.dispatchEvent(
          new MouseEvent("click", { bubbles: true, cancelable: true, ctrlKey: true }),
        );
        return intercepted;
      }),
      false,
      "A Ctrl-click was handled as in-app navigation",
    );
    assert.equal(new URL(page.url()).hash, profileHash);
    const original = workspace.getByRole("button", { name: /^Foto öffnen:/ }).first();
    await original.press("Enter");
    const gallery = page.getByRole("dialog", { name: "Bildansicht", exact: true });
    const fullPhoto = gallery.locator("img.gallery-image").first();
    await fullPhoto.waitFor();
    await page.waitForFunction(
      (photo) => photo.complete && photo.naturalWidth > 0,
      await fullPhoto.elementHandle(),
    );
    assert.ok(await gallery.evaluate((element) => element.contains(document.activeElement)));
    await page.keyboard.press("Escape");
    await gallery.waitFor({ state: "hidden" });
    await original.and(page.locator(":focus")).waitFor();

    await correct.press("Enter");
    await page.waitForURL(`**/${profileHash}/korrigieren`);
    await workspace.getByRole("heading", { name: `Zuordnungen von ${personName}` }).waitFor();
    assert.equal(await correct.getAttribute("aria-current"), "page");
    assert.equal(await profileNav.locator('[aria-current="page"]').count(), 1);
    await workspace.getByRole("button", { name: "Gesichter auswählen", exact: true }).click();
    const face = workspace.getByRole("checkbox", { name: /^Gesicht .* auswählen$/ }).first();
    await face.waitFor();
    const assignmentButton = workspace.getByRole("button", {
      name: "Person zuweisen",
      exact: true,
    });
    assert.equal(
      await assignmentButton.count(),
      0,
      "Correction offered assignment before choosing any faces",
    );
    assert.equal(
      await face.isChecked(),
      false,
      "Correction preselected a face that was already assigned",
    );
    await face.press("Space");
    assert.ok(await face.isChecked());
    await assignmentButton.click();
    const picker = page.getByRole("dialog", { name: "Person zuweisen" });
    await picker.getByRole("combobox").waitFor();
    await page.keyboard.press("Escape");
    await assertFits(page, workspace);

    await back.press("Enter");
    await page.waitForURL(`**/${profileHash}`);
    await profileName.waitFor();
    await correct.and(page.locator(":focus")).waitFor();
    await back.press("Enter");
    await page.waitForURL(`**/${directoryHash}`);
    await portrait.and(page.locator(":focus")).waitFor();
    assert.equal(await search.inputValue(), "Anna", "Back discarded the directory search");
    assert.equal(assignmentWrites, 0, "Previewing a correction wrote to the library");

    await forward.press("Enter");
    await page.waitForURL(`**/${profileHash}`);
    const directoryLink = workspace.getByRole("link", { name: "Alle Personen", exact: true });
    assert.equal(await directoryLink.getAttribute("href"), directoryHash);
    await directoryLink.click();
    await page.waitForURL(`**/${directoryHash}`);
    await search.waitFor();
    assert.equal(await search.inputValue(), "Anna", "Alle Personen discarded the directory search");
    await page.goBack();
    await page.waitForURL(`**/${profileHash}`);
    await action(workspace, "Person verwalten").click();
    const management = page.getByRole("dialog", { name: "Person verwalten" });
    await action(management, "Zusammenführen").click();
    const mergeTarget = management.getByRole("combobox", { name: "Zielperson suchen" });
    await mergeTarget.fill("Ben");
    await management.getByRole("option", { name: "Ben Beispiel" }).waitFor();
    await mergeTarget.press("Escape");
    assert.ok(
      await management.isVisible(),
      "Escape closed the person dialog before closing the picker",
    );
    await mergeTarget.press("ArrowDown");
    await mergeTarget.press("Enter");
    await action(management, "Zusammenführung prüfen").click();
    await page
      .getByRole("dialog", { name: "Personen zusammenführen" })
      .getByText(/Alle zugeordneten Gesichter wechseln zu „Ben Beispiel“/)
      .waitFor();
    await page.keyboard.press("Escape");
    await management.waitFor({ state: "hidden" });
    await page.setViewportSize({ width: 320, height: 568 });
    await page.reload();
    await profileName.waitFor();
    await assertFits(page, workspace);
    await original.waitFor();
    assert.ok(
      await original.evaluate((tile) => {
        const bounds = tile.getBoundingClientRect();
        const viewport = tile.closest(".page-content").getBoundingClientRect();
        const visibleTop = Math.max(bounds.top, viewport.top, 0);
        const visibleBottom = Math.min(bounds.bottom, viewport.bottom);
        return (
          visibleBottom - visibleTop >= 20 &&
          tile.contains(document.elementFromPoint(bounds.left + bounds.width / 2, visibleTop + 10))
        );
      }),
      "The first compact profile photo is not clickable without scrolling",
    );
    const profilePhotos = workspace.locator(
      ".person-directory__grid--photos .person-directory__tile",
    );
    const [firstPhoto, secondPhoto] = await Promise.all([
      profilePhotos.first().boundingBox(),
      profilePhotos.nth(1).boundingBox(),
    ]);
    assert.ok(
      firstPhoto && secondPhoto && Math.abs(firstPhoto.y - secondPhoto.y) < 1,
      "A 320 px profile should have two photos on its first row",
    );
    const manageCompact = action(workspace, "Person verwalten");
    await manageCompact.click();
    await management.waitFor();
    assert.ok(
      await management.locator("footer").evaluate((footer) => {
        const bounds = footer.getBoundingClientRect();
        return bounds.top >= 0 && bounds.bottom <= innerHeight;
      }),
      "The name editor's actions should be visible without scrolling the form",
    );
    await action(management, "Ändern").click();
    await management
      .getByRole("textbox", { name: "Vollständiger Name", exact: true })
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("Escape");
    await manageCompact.and(page.locator(":focus")).waitFor();

    await correct.focus();
    const photoScroll = await workspace.evaluate((element) => {
      element.scrollTop = 96;
      return element.scrollTop;
    });
    assert.ok(photoScroll > 0, "The compact fixture did not scroll");
    await page.keyboard.press("Enter");
    await page.waitForURL(`**/${profileHash}/korrigieren`);
    const reviewTools = profileNav.getByRole("button", { name: "Weitere Prüfungen", exact: true });
    await reviewTools.click();
    await profileNav.getByRole("button", { name: "Mögliche Fehler", exact: true }).click();
    await page.waitForURL(`**/${profileHash}/zuordnungen`);
    await workspace.getByRole("heading", { name: "Zuordnungen prüfen", exact: true }).waitFor();
    assert.equal(await correct.getAttribute("aria-current"), "true");
    await page.waitForFunction(
      () =>
        document.querySelector('[data-workspace-page="review"] > .page-content').scrollTop === 0,
    );
    await page.goBack();
    await page.waitForURL(`**/${profileHash}/korrigieren`);
    await page.goBack();
    await page.waitForURL(`**/${profileHash}`);
    await correct.and(page.locator(":focus")).waitFor();
    await page.waitForFunction(
      (top) =>
        Math.abs(
          document.querySelector('[data-workspace-page="review"] > .page-content').scrollTop - top,
        ) <= 2,
      photoScroll,
    );
    await back.press("Enter");
    await page.waitForURL(`**/${directoryHash}`);
    await search.waitFor();
    await assertFits(page, workspace);

    // Direct review destinations also work in the compact directory.
    const menu = areas.locator("[data-section-switch]");
    await menu.press("ArrowUp");
    await action(areas, /^Aussortiert/)
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("ArrowDown");
    await action(areas, /^Vorschläge/)
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("ArrowDown");
    await action(areas, /^Ohne Namen/)
      .and(page.locator(":focus"))
      .waitFor();
    await page.keyboard.press("Escape");
    await menu.and(page.locator(":focus")).waitFor();
    await menu.press("Enter");
    await action(areas, /^Vorschläge/).press("Enter");
    await page.waitForURL(`**/${reviewRoute}/vorschlaege`);
    await action(areas, /^Vorschläge/)
      .and(page.locator('[aria-current="page"]'))
      .waitFor();
    await page.goBack();
    await page.waitForURL(`**/${directoryHash}`);
    await menu.waitFor();
    assert.equal(await menu.getAttribute("aria-expanded"), "false");
    assert.equal(await areas.count(), 1);
    await assertFits(page, workspace);

    await page.goto(`${webBase}/${reviewRoute}`);
    await menu.waitFor();
    assert.equal(await search.count(), 0, "A bare legacy review link entered the directory");
    assert.equal(await profileNav.count(), 0, "The global review showed a profile navigation");
    const errorsArea = action(areas, /^Mögliche Fehler/);
    assert.equal(await errorsArea.count(), 0);
    await menu.press("Enter");
    await action(areas, /^Aussortiert/).waitFor();
    await errorsArea.waitFor();
    await menu.and(page.locator('[aria-expanded="true"]')).waitFor();
    await page.keyboard.press("Escape");
    await errorsArea.waitFor({ state: "hidden", timeout: 5000 });
    const clusters = await page.request.get(`${webBase}/api/clusters`);
    assert.ok(clusters.ok());
    const cluster = (await clusters.json()).find((item) => item.person_name === personName);
    assert.ok(cluster, "The fixture has no correction group for Anna");
    const correctionGroup = `${profileHash}/korrigieren/gruppe/${cluster.cluster_id}`;
    await page.goto(`${webBase}/${correctionGroup}`);
    await workspace.getByRole("heading", { name: `Zuordnungen von ${personName}` }).waitFor();
    assert.equal(new URL(page.url()).hash, correctionGroup);
    assert.equal(await correct.getAttribute("aria-current"), "page");

    await page.goto(`${webBase}/${reviewRoute}/person/999999`);
    await workspace.getByText("Diese Person ist in der Bibliothek nicht mehr vorhanden.").waitFor();
    await directoryLink.click();
    await page.waitForURL(`**/${directoryHash}`);
    await search.fill("Anna");
    await portrait.waitFor();
    await action(workspace, /^Ben\b/).waitFor({ state: "hidden" });
    console.log(
      "PASS person directory: search, profile links, direct correction, photos, focus, history and compact layout",
    );
  } finally {
    await page.close();
  }
};

/** Record intermediate paints, including lazy modules and delayed API responses. */
async function checkSectionFrames(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors);
  try {
    // Background work may legitimately finish during the measurement. Hold the
    // published status constant here; the directory flow tests actual updates.
    const identity = await (await page.request.get(webBase + "/api/library-identity")).json();
    await page.route("**/api/assignment-review/activity", (route) =>
      route.fulfill({
        json: { library_id: identity.library_id, phase: "idle", checked_faces: 40 },
      }),
    );
    await page.route("**/api/assignment-review/status", (route) =>
      route.fulfill({
        json: { pending: false, complete: true, checked_faces: 40, suggestions: 9 },
      }),
    );
    await page.route(
      /\/(?:api\/(?:assignment-review|person-directory|clusters-overview|person-suggestions)|src\/components\/clusters\/(?:AssignmentReview|ClusterPage)\.tsx)/,
      async (route) => {
        await new Promise((resolve) => setTimeout(resolve, 220));
        await route.fallback();
      },
    );
    await page.goto(`${webBase}/${reviewRoute}/verzeichnis`);
    const nav = page.getByRole("navigation", { name: "Prüfbereiche" });
    await nav.getByRole("button", { name: /^Ohne Namen [\d.]+$/ }).waitFor();
    await nav.locator('[aria-busy="true"]').first().waitFor({ state: "hidden" });
    await page.evaluate(async () => {
      await document.fonts.ready;
      const root = document.querySelector('[data-workspace-page="review"]');
      const visible = (selector) =>
        [...root.querySelectorAll(selector)].find((element) => element.offsetWidth);
      const rect = (element) => {
        if (!element) return null;
        const { x, y, width, height } = element.getBoundingClientRect();
        return [x, y, width, height].map(Math.round);
      };
      window.personFrames = [];
      const record = () => {
        const nav = visible(".person-review-navigation");
        const search = visible('input[type="search"]');
        const frame = {
          route: location.hash,
          heading: rect(visible("h1")),
          links: nav && Array.from(nav.querySelectorAll("button, a"), rect),
          counts: nav && Array.from(nav.querySelectorAll("b"), (element) => element.textContent),
          search: rect(search)?.[1],
          fallback: Boolean(visible(".review-loading")),
        };
        const key = JSON.stringify(frame);
        if (key !== window.personFrames.at(-1)) window.personFrames.push(key);
        requestAnimationFrame(record);
      };
      record();
    });
    for (const [name, ready] of [
      [/^Ohne Namen/, ".cluster-nav-search__meta"],
      [/^Vorschläge/, ".review-queue__filters"],
      [/^Mögliche Fehler/, ".assignment-review__controls"],
      [/^Aussortiert/, ".cluster-nav-overview--archive"],
      [/^Alle Personen/, ".person-directory__search"],
    ]) {
      await nav.getByRole("button", { name }).click();
      await page.locator(ready).waitFor();
      await page
        .getByText("Zuordnungen werden geladen …", { exact: true })
        .waitFor({ state: "hidden" });
      await page.evaluate(
        () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
      );
    }
    const paints = await page.evaluate(() => window.personFrames.map((frame) => JSON.parse(frame)));
    const initial = paints[0];
    for (const frame of paints) {
      assert.deepEqual(frame.heading, initial.heading, "The title shifted between sections");
      assert.deepEqual(
        frame.links,
        initial.links,
        "Section links moved or disappeared while loading",
      );
      assert.deepEqual(
        frame.counts,
        initial.counts,
        "A transition dropped a count at " + frame.route,
      );
      if (!frame.fallback) assert.equal(frame.search, initial.search, "Loading moved the search");
    }
    console.log(
      "PASS people layout: stable heading, destinations, totals and search during delayed responses",
    );
  } finally {
    await page.close();
  }
}
