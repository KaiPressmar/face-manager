const assert = require("node:assert/strict");
const { spawn, execFileSync } = require("node:child_process");
const { existsSync, mkdtempSync, readFileSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");
const { setTimeout: delay } = require("node:timers/promises");
const { chromium, devices } = require("playwright");

const root = resolve(__dirname, "../..");
const python = process.env.PYTHON_BIN || join(root, "backend/.venv/bin/python");

async function retry(check, timeout = 12000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const result = await check();
    if (result) return result;
    await delay(100);
  }
  throw new Error("Timed out waiting for the WLAN workflow");
}

async function main() {
  const tmp = mkdtempSync(join(tmpdir(), "face-manager-wlan-test."));
  let browser;
  let fixture;
  try {
    const data = join(tmp, "data");
    const ready = join(tmp, "ready");
    execFileSync(python, ["scripts/ui-fixture.py", data], { cwd: root, stdio: "inherit" });
    fixture = spawn(python, ["-m", "scripts.lan-ui-fixture", ready], {
      cwd: root,
      env: { ...process.env, FACE_MANAGER_DATA_DIR: data },
      stdio: "inherit",
    });
    const origin = await retry(async () => {
      if (fixture.exitCode !== null) throw new Error(`WLAN fixture exited (${fixture.exitCode})`);
      if (!existsSync(ready)) return null;
      const url = readFileSync(ready, "ascii");
      return (await fetch(`${url}/_test/lan/status`).catch(() => null))?.ok ? url : null;
    });
    const control = async (command, method = "POST") => {
      const response = await fetch(`${origin}/_test/lan/${command}`, { method });
      assert.equal(response.status, 200);
      return response.json();
    };
    browser = await chromium.launch({ args: ["--no-proxy-server"] });
    const first = await browser.newPage({ ...devices["Pixel 7"] });
    const second = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const errors = [];
    for (const page of [first, second]) page.on("pageerror", (error) => errors.push(error.message));

    async function pair(page, url) {
      await page.goto(url);
      await page.getByRole("heading", { name: "Gerät am Computer bestätigen" }).waitFor();
      assert(!page.url().includes("einladung="));
      const pending = await retry(async () => (await control("status", "GET")).pending?.[0]);
      await page.getByLabel(`Vergleichscode ${pending.code}`).waitFor();
      await control(`approve/${pending.id}`);
      await page.getByText("Über WLAN verbunden").waitFor();
    }

    const opening = await control("start");
    assert(opening.invitation, opening.error || "Missing WLAN invitation");
    await pair(first, opening.invitation.url);
    await first.getByRole("heading", { name: "Bilder", exact: true }).waitFor();
    await first.locator(".lan-photo-preview img").first().waitFor();
    await first.waitForFunction(
      () => document.querySelector(".lan-photo-preview img")?.naturalWidth > 0,
    );

    const favorite = first.getByRole("button", { name: /^Favorit:/ }).first();
    const photoName = (await favorite.getAttribute("aria-label")).replace("Favorit: ", "");
    await favorite.tap();
    await first.waitForFunction(
      (name) =>
        Array.from(document.querySelectorAll("button")).some(
          (button) =>
            button.getAttribute("aria-label") === `Favorit: ${name}` &&
            button.getAttribute("aria-pressed") === "true",
        ),
      photoName,
    );
    await retry(async () => {
      const filters = new URLSearchParams({ all_photos: "true", search: photoName });
      const result = await fetch(`${origin}/desktop/api/images?${filters}`);
      const body = await result.json();
      return body.items?.some((photo) => photo.filename === photoName && photo.is_favorite);
    });

    const firstDevice = (await control("status", "GET")).devices[0];
    const secondInvite = await control("invite");
    await pair(second, secondInvite.invitation.url);
    await second.getByRole("heading", { name: "Weltkarte" }).waitFor();
    assert.equal((await control("status", "GET")).devices.length, 2);

    await control(`revoke/${firstDevice.id}`);
    await first.getByRole("heading", { name: "WLAN-Zugriff beendet" }).waitFor();
    assert.equal(await first.locator(".lan-photo-preview img").count(), 0);
    await second.getByRole("heading", { name: "Weltkarte" }).waitFor();
    assert.equal((await control("status", "GET")).devices.length, 1);
    await second.getByRole("button", { name: "Verbindung beenden" }).click();
    await second.getByRole("heading", { name: "WLAN-Zugriff beendet" }).waitFor();
    assert.equal((await control("stop")).active, false);
    assert.deepEqual(errors, []);
    console.log(
      "PASS WLAN browser: pinned WebTransport, two approvals, photo preview, desktop favorite, individual revoke and stop",
    );
  } finally {
    if (browser) await browser.close();
    if (fixture && fixture.exitCode === null) {
      fixture.kill("SIGTERM");
      await Promise.race([new Promise((resolve) => fixture.once("exit", resolve)), delay(3000)]);
      if (fixture.exitCode === null) fixture.kill("SIGKILL");
    }
    rmSync(tmp, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
