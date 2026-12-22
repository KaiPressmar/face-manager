const assert = require("node:assert/strict");

module.exports = async function ubuntuStatusFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 1040, 770, errors);
  const version = "9.8.7";
  let outcome = "pending";
  let checks = 0;
  const hardware = {
    cpu_name: "Linux-Testprozessor",
    architecture: "x86_64",
    graphics: [],
    graphics_complete: true,
  };
  const pendingText = "Für diesen Installationsversuch wurde noch kein Abschluss gemeldet.";
  try {
    await page.route("**/api/runtime", (route) =>
      route.fulfill({
        json: {
          hardware,
          provider_state: "idle",
          provider_reason: "not_checked",
          provider_initialized: false,
        },
      }),
    );
    await page.route("**/api/runtime/gpu-diagnostic", (route) =>
      route.fulfill({
        json: {
          provider_state: "active",
          provider_reason: "cuda_active",
          compute_mode: "gpu",
          provider_initialized: true,
          hardware: { ...hardware, graphics: [{ vendor: "NVIDIA", pci_id: "10de:2601" }] },
        },
      }),
    );
    await page.route("**/api/updates/download", (route) => {
      checks += 1;
      return route.fulfill({
        json: {
          status: "idle",
          ubuntu_installation: { version, status: outcome, exit_code: 0 },
        },
      });
    });
    await page.route("**/api/updates/check?force=*", (route) =>
      route.fulfill({
        json: { current_version: "0.24.1", enabled: false, update_available: false },
      }),
    );
    await page.clock.install();
    await page.goto(`${webBase}/#/einstellungen/updates`);
    await page.getByText(pendingText, { exact: false }).waitFor();
    outcome = "installed";
    await page.clock.runFor(1700);
    await page.getByText("APT hat die Installation abgeschlossen.", { exact: false }).waitFor();
    const whenInstalled = checks;
    await page.clock.runFor(3400);
    assert.equal(checks, whenInstalled, "Settings must stop polling after installation completes");

    outcome = "pending";
    await page.evaluate(
      (latest_version) =>
        window.dispatchEvent(
          new CustomEvent("face-manager:update-available", {
            detail: {
              current_version: "0.24.1",
              latest_version,
              update_available: true,
              build_variant: "linux",
            },
          }),
        ),
      version,
    );
    const updateDialog = page.getByRole("dialog", { name: `Face Manager ${version}` });
    await updateDialog.getByText(pendingText, { exact: false }).waitFor();
    await updateDialog.getByRole("button", { name: "Update-Hinweis schließen" }).click();
    await updateDialog.waitFor({ state: "hidden" });
    const whenClosed = checks;
    await page.clock.runFor(3400);
    assert.equal(
      checks,
      whenClosed,
      "Dismissing the pending update dialog must stop its status requests",
    );

    await page.getByRole("button", { name: /^Aktivitäten(?: \(.+\))?$/ }).click();
    const badge = page.getByRole("button", { name: "Hardwarestatus: Geräteübersicht" });
    await badge.click();
    const panel = page.getByRole("region", { name: "Hardwarestatus", exact: true });
    await panel.getByText("Kein PCI-Grafikgerät erkannt.", { exact: true }).waitFor();
    await panel.getByRole("button", { name: "Hardware prüfen", exact: true }).click();
    await panel.getByText("NVIDIA · PCI 10de:2601", { exact: true }).waitFor();
    await panel.getByText("NVIDIA CUDA ist verwendbar.", { exact: true }).waitFor();
    assert.equal(
      await badge.count(),
      1,
      "A diagnostic result must not replace the live provider status",
    );
    console.log("PASS Ubuntu status: pending update polling, close cleanup and refreshed hardware");
  } finally {
    await page.close();
  }
};
