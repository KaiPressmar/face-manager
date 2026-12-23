const assert = require("node:assert/strict");

const libraryId = "person-names-flow";
const anna = {
  id: 1,
  name: "Anna Müller",
  first_name: "Anna",
  last_name: "Müller",
  nickname: null,
  name_needs_review: true,
  label: "Anna M.",
};
const other = {
  id: 2,
  name: "Anna Schmidt",
  first_name: "Anna",
  last_name: "Schmidt",
  nickname: null,
  name_needs_review: false,
  label: "Anna S.",
};
const tom = {
  id: 3,
  name: "Tom Beispiel",
  first_name: "Tom",
  last_name: "Beispiel",
  nickname: null,
  name_needs_review: false,
  label: "Tom",
};
const decoded = (url) => decodeURIComponent(url.replace(/\+/g, " "));

async function filterChips(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors, { legacyPersonNames: false });
  const requests = [];
  try {
    await page.addInitScript(() =>
      localStorage.setItem("face-manager:help-introduction-v1", "seen"),
    );
    await page.route("**/api/persons", (route) =>
      route.fulfill({
        json: [
          {
            ...anna,
            name: "Anna Beispiel",
            first_name: "Anna",
            last_name: "Beispiel",
            label: "Anna B.",
            name_needs_review: false,
          },
          { ...tom, name: "Ben Beispiel", first_name: "Ben", label: "Ben" },
          other,
        ],
      }),
    );
    page.on("request", (request) => requests.push(request.url()));
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("button", { name: "Filter", exact: true }).click();
    const chip = page.getByRole("button", { name: "Anna B., Anna Beispiel", exact: true });
    await chip.waitFor();
    assert.equal(await chip.textContent(), "Anna B.");
    assert.equal(await chip.getAttribute("title"), "Anna Beispiel");
    await chip.click();
    await page
      .getByRole("button", {
        name: "Personenfilter entfernen: Anna B., Anna Beispiel",
        exact: true,
      })
      .waitFor();
    for (
      let attempt = 0;
      attempt < 50 && !requests.some((url) => decoded(url).includes("Anna Beispiel"));
      attempt += 1
    ) {
      await page.waitForTimeout(100);
    }
    assert.ok(
      requests.some((url) => decoded(url).includes("Anna Beispiel")),
      "The filter value must stay the full name",
    );
    assert.ok(
      !requests.some((url) => decoded(url).includes("Anna B.")),
      "The short label leaked into a request",
    );
    console.log("PASS person names: filter chips show short names with the full name as tooltip");
  } finally {
    await page.close();
  }
}

async function managePerson(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 800, errors, { legacyPersonNames: false });
  const previews = [];
  const writes = [];
  const undos = [];
  try {
    await page.addInitScript(() =>
      localStorage.setItem("face-manager:help-introduction-v1", "seen"),
    );
    await page.route("**/api/persons", (route) => route.fulfill({ json: [anna, other, tom] }));
    // The first change is journaled, so it can be undone from the profile; the second one is not.
    const journaled = {
      id: "name-change-1",
      action: "rename_person",
      face_count: 0,
      person_name: "Anna Müller",
      previous_name: "Anna Müller",
    };
    await page.route("**/api/faces/action-history", (route) =>
      route.fulfill({
        json: {
          library_id: libraryId,
          revision: 7,
          undo: journaled,
          redo: null,
          entries: [journaled],
        },
      }),
    );
    await page.route("**/api/faces/action-history/undo", (route) => {
      undos.push(route.request().postDataJSON());
      return route.fulfill({
        json: {
          action: journaled,
          history: { library_id: libraryId, revision: 8, undo: null, redo: journaled, entries: [] },
        },
      });
    });
    await page.route("**/api/person-directory/1", (route) =>
      route.fulfill({
        json: {
          ...anna,
          photo_count: 1,
          representative_face_id: null,
          assignment_library_id: libraryId,
        },
      }),
    );
    await page.route(/\/api\/person-directory\/1\/photos/, (route) =>
      route.fulfill({
        json: {
          items: [],
          total: 0,
          offset: 0,
          limit: 32,
          has_more: false,
        },
      }),
    );
    await page.route("**/api/persons/name-preview", (route) => {
      const body = route.request().postDataJSON();
      previews.push(body);
      return route.fulfill({
        json: body.nickname
          ? { label: body.nickname, name_conflict: null, affected: [] }
          : {
              label: "Anna Mei.",
              name_conflict: null,
              affected: [
                null,
                { id: 2, name: "Anna Schmidt", label_before: "Anna S.", label_after: "Anna Sch." },
              ],
            },
      });
    });
    let patchCalls = 0;
    await page.route("**/api/persons/1", (route) => {
      writes.push(route.request().postDataJSON());
      patchCalls += 1;
      return route.fulfill({
        json:
          patchCalls === 1
            ? { status: "ok", person_id: 1, history_action: journaled }
            : { status: "ok", person_id: 1 },
      });
    });
    await page.goto(`${webBase}/#/gesichter-pruefen/person/1`);
    const workspace = page.locator('[data-workspace-page="review"] > .page-content');
    await workspace.getByRole("heading", { name: "Anna M.", exact: true }).waitFor();
    await workspace.getByText("Anna Müller", { exact: true }).waitFor();
    await workspace.getByRole("button", { name: "Person verwalten", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Person verwalten", exact: true });
    await dialog
      .getByRole("note")
      .filter({ hasText: "Prüfe Vor- und Nachnamen. Die Namen wurden automatisch aufgeteilt." })
      .waitFor();
    await dialog.getByText("Mit Zweitnamen", { exact: true }).waitFor();
    await dialog.getByText("Wird statt des Vornamens gezeigt.", { exact: true }).waitFor();
    assert.equal(await dialog.getByRole("textbox", { name: /^Vorname/ }).inputValue(), "Anna");
    assert.equal(await dialog.getByRole("textbox", { name: /^Nachname/ }).inputValue(), "Müller");
    await dialog.getByText("Vollständiger Name:", { exact: false }).waitFor();

    // A nickname never changes the full name; the preview follows after a short pause.
    await dialog.getByRole("textbox", { name: /^Spitzname/ }).fill("Anni");
    await dialog.getByText("Anni", { exact: true }).waitFor();
    assert.equal(previews.length, 1, "The preview was not debounced");
    assert.equal(previews[0].name, undefined);
    assert.deepEqual(
      [previews[0].first_name, previews[0].last_name, previews[0].nickname],
      ["Anna", "Müller", "Anni"],
    );
    await dialog.getByRole("button", { name: "Name speichern", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    assert.deepEqual(writes, [
      {
        first_name: "Anna",
        last_name: "Müller",
        nickname: "Anni",
        expected_name: "Anna Müller",
        name_needs_review: false,
        expected_library_id: libraryId,
      },
    ]);
    // The dialog closes with a visible result and an undo that uses the recorded step.
    const notice = workspace
      .getByRole("status")
      .filter({ hasText: "Name gespeichert. Angezeigt als „Anni“." });
    await notice.waitFor();
    await notice.getByRole("button", { name: "Rückgängig", exact: true }).click();
    await workspace.getByRole("status").filter({ hasText: "Rückgängig gemacht." }).waitFor();
    assert.deepEqual(undos, [{ library_id: libraryId, revision: 7, action_id: "name-change-1" }]);

    // The preview still shows valid affected people if another row is malformed.
    writes.length = 0;
    previews.length = 0;
    await workspace.getByRole("button", { name: "Person verwalten", exact: true }).click();
    await dialog.getByRole("textbox", { name: /^Nachname/ }).fill("Meier");
    await dialog.getByText("Anna Meier", { exact: false }).first().waitFor();
    await dialog.getByText(/Anna Schmidt wird künftig als „Anna Sch\.“ angezeigt\./).waitFor();
    assert.equal(previews.at(-1).name, "Anna Meier");
    await dialog.getByRole("button", { name: "Name speichern", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    assert.equal(writes.length, 1);
    assert.equal(writes[0].name, "Anna Meier");
    assert.equal(writes[0].expected_name, "Anna Müller");
    assert.equal(writes[0].last_name, "Meier");
    const second = workspace
      .getByRole("status")
      .filter({ hasText: "Name gespeichert. Angezeigt als „Anna Mei.“." });
    await second.waitFor();
    assert.equal(
      await second.getByRole("button", { name: "Rückgängig", exact: true }).count(),
      0,
      "An unjournaled change offered an undo",
    );
    await second.getByRole("button", { name: "Schließen", exact: true }).click();
    await second.waitFor({ state: "detached" });
    console.log(
      "PASS person names: managing a person previews the display name and saves parts and full name separately",
    );
  } finally {
    await page.close();
  }
}

async function settingsNameForm(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1280, 900, errors, { legacyPersonNames: false });
  let current;
  let saved;
  try {
    await page.addInitScript(() =>
      localStorage.setItem("face-manager:help-introduction-v1", "seen"),
    );
    await page.route("**/api/settings", async (route) => {
      if (route.request().method() === "PUT") {
        saved = route.request().postDataJSON();
        current = { ...current, ...saved };
        return route.fulfill({ json: current });
      }
      const response = await route.fetch();
      const json = await response.json();
      current = {
        filename_person_name_form: "full",
        filename_person_name_form_default: "full",
        ...json,
        ...(current ? { filename_person_name_form: current.filename_person_name_form } : {}),
      };
      return route.fulfill({ response, json: current });
    });
    await page.goto(`${webBase}/#/einstellungen/dateinamen`);
    const forms = page.getByRole("group", { name: "Namensform im Dateinamen", exact: true });
    await page.getByRole("heading", { name: "Welcher Name?", exact: true }).waitFor();
    assert.equal(
      await forms.getByRole("button", { name: /^Vollständiger Name/ }).getAttribute("aria-pressed"),
      "true",
    );
    const preview = page.locator(".filename-format-result > code");
    assert.match(await preview.textContent(), /Anna Maria Müller.*Tom Schmidt/);
    await forms.getByRole("button", { name: /^Vorname/ }).click();
    // The first-name form writes the given name without middle names.
    assert.match(await preview.textContent(), /Anna, Tom/);
    assert.doesNotMatch(await preview.textContent(), /Maria|Müller|Schmidt/);
    await forms.getByRole("button", { name: /^Spitzname, sonst Vorname/ }).click();
    assert.match(await preview.textContent(), /Anni.*Tom/);
    await page.getByRole("button", { name: "Dateinamen-Regeln speichern" }).click();
    await page
      .getByText("Einstellungen für Personennamen im Dateinamen gespeichert.", { exact: true })
      .waitFor();
    assert.equal(saved.filename_person_name_form, "nickname");
    console.log("PASS person names: settings offer the name form with live examples");
  } finally {
    await page.close();
  }
}

module.exports = async function personNamesFlow(browser, errors, newPage, webBase) {
  await filterChips(browser, errors, newPage, webBase);
  await managePerson(browser, errors, newPage, webBase);
  await settingsNameForm(browser, errors, newPage, webBase);
};
