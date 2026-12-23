const assert = require("node:assert/strict");
// Four red frames followed by ten blue ones at 10 fps (VP8, 64×48).
const clipBytes = Buffer.from(
  "GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAANgEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHWTbuMU6uEElTDZ1OsggEoTbuMU6uEHFO7a1OsggM47AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsCrXsYMPQkBNgIxMYXZmNjMuMS4xMDJXQYxMYXZmNjMuMS4xMDJEiYhAleAAAAAAABZUrmvNrgEAAAAAAABE14EBc8WIRc+KF8CVm56cgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4QF9eEA4IawgUC6gTBV7oEA7AEAAAAAAAACAAASVMNn13Nzn2PAgGfImUWjh0VOQ09ERVJEh4xMYXZmNjMuMS4xMDJzc7JjwItjxYhFz4oXwJWbnmfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDEuNDAwMDAwMDAwAB9DtnVBrueBAKPDgQAAgLADAJ0BKkAAMAAARwiFhYiFhIgBohATrVAfwB/QEDnbzxZ5mPLwAP79vaD/5rnchEb/zXb//M6R5jR93/5lsKOWgQBkANEBAAEQDRAAwADCwX+gAERgAKOWgQDIANEBAAEQDRAAwADCwX+gAERgAKOWgQEsANEBAAEQDRAAwADCwX+gAERgAKPEgQGQgHADAJ0BKkAAMAAARwiFhYiFhIgBohATrVAfwBA4RwfvoTZ5cAD+/1zg//5h4/zDx/mHj/5h4/+sr+ZX8yv93YCjloEB9ADRAQABEA0QAMAAwsF/oABEYACjloECWADRAQABEA0QAMAAwsF/oABEYACjloECvADRAQABEA0QAMAAwsF/oABEYACjloEDIADRAQABEA0QAMAAwsF/oABEYACjloEDhADRAQABEA0QAMAAwsF/oABEYACjloED6ADRAQABEA0QAMAAwsF/oABEYACjloEETADRAQABEA0QowADCwX+gAERgACjloEEsADRAQABEA0QAMAAwsF/oABEYACjloEFFADRAQABEA0QAMAAwsF/oABEYAAcU7tro7uPs4EAt4r3gQHxggGE8IEDu5CzggGQt4r3gQHxggGE8IGQ",
  "base64",
);

module.exports = async function motionGalleryFlow(browser, errors, newPage, webBase) {
  const page = await newPage(browser, 390, 750, errors);
  try {
    const fixtures = await page.evaluate(async () => {
      const canvas = document.createElement("canvas");
      canvas.width = 64;
      canvas.height = 48;
      const paint = canvas.getContext("2d");
      paint.fillStyle = "red";
      paint.fillRect(0, 0, 64, 48);
      return { poster: canvas.toDataURL("image/png").split(",")[1] };
    });
    const still = {
      id: 9201,
      filename: "Still.png",
      image_path: "/fixture/Still.png",
      created_at: null,
      content_hash: null,
      image_width: 64,
      image_height: 48,
      location_count: 1,
      locations: [],
      faces: [],
    };
    const video = {
      ...still,
      id: 9202,
      filename: "Clip.webm",
      image_path: "/fixture/Clip.webm",
      media_type: "video",
      duration_ms: 1310,
      faces: [
        {
          id: 55,
          video_time_ms: 700,
          bbox_x: 10,
          bbox_y: 10,
          bbox_w: 30,
          bbox_h: 20,
          person_name: null,
          cluster_id: null,
          review_status: "active",
        },
      ],
    };
    const gif = {
      ...still,
      id: 9203,
      filename: "Animation.gif",
      image_path: "/fixture/Animation.gif",
      media_type: "animated_gif",
      duration_ms: 1000,
    };
    const photos = [still, video, gif];
    await page.route("**/api/images?**", (route) => {
      const type = new URL(route.request().url()).searchParams.get("media_type");
      const items = type === "video" ? [video] : type === "photo" ? [still, gif] : photos;
      return route.fulfill({
        json: { items, total: items.length, has_more: false, available_persons: [] },
      });
    });
    await page.route(/\/api\/images\/920[123]\/thumbnail(?:\?.*)?$/, (route) =>
      route.fulfill({ contentType: "image/png", body: Buffer.from(fixtures.poster, "base64") }),
    );
    let codecUnavailable = false;
    let pendingClip;
    await page.route(/\/api\/images\/9202\/file(?:\?.*)?$/, async (route) => {
      await pendingClip;
      const file = codecUnavailable ? Buffer.from("unknown codec fixture") : clipBytes;
      const range = /^bytes=(\d+)-(\d*)$/.exec(route.request().headers().range || "");
      const headers = { "cache-control": "no-store", "accept-ranges": "bytes" };
      if (!range) return route.fulfill({ contentType: "video/webm", body: file, headers });
      const start = Number(range[1]);
      const end = range[2] ? Math.min(Number(range[2]), file.length - 1) : file.length - 1;
      return route.fulfill({
        status: 206,
        contentType: "video/webm",
        body: file.subarray(start, end + 1),
        headers: { ...headers, "content-range": `bytes ${start}-${end}/${file.length}` },
      });
    });
    const videoFrames = [];
    await page.route("**/api/images/9202/frame?**", (route) => {
      const params = new URL(route.request().url()).searchParams;
      videoFrames.push([params.get("time_ms"), params.get("step")]);
      return route.fulfill({
        contentType: "image/png",
        body: Buffer.from(fixtures.poster, "base64"),
        headers: { "X-Frame-Time-Ms": params.has("step") ? "800" : params.get("time_ms") },
      });
    });
    await page.route("**/api/images/9203/file?**", (route) =>
      route.fulfill({
        contentType: "image/gif",
        body: Buffer.from("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7", "base64"),
      }),
    );
    await page.route("**/api/images/9202/media", (route) =>
      route.fulfill({ json: { media_type: "video", duration_ms: 1310, fps: 10 } }),
    );
    await page.route("**/api/images/9203/media", (route) =>
      route.fulfill({
        json: { media_type: "animated_gif", duration_ms: 1000, frame_times_ms: [0, 500] },
      }),
    );
    const gifFrames = [];
    await page.route("**/api/images/9203/frame?**", (route) => {
      gifFrames.push(Number(new URL(route.request().url()).searchParams.get("time_ms")));
      return route.fulfill({
        contentType: "image/png",
        body: Buffer.from(fixtures.poster, "base64"),
      });
    });
    await page.addInitScript(() => {
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          write: async ([item]) => {
            const image = await createImageBitmap(await item.getType("image/png"));
            const canvas = document.createElement("canvas");
            canvas.width = image.width;
            canvas.height = image.height;
            const context = canvas.getContext("2d");
            context.drawImage(image, 0, 0);
            window.copiedMotionFrame = {
              size: [image.width, image.height],
              rgb: [...context.getImageData(1, 1, 1, 1).data].slice(0, 3),
            };
          },
        },
      });
    });
    await page.goto(`${webBase}/#/bilder`);
    await page.getByRole("button", { name: "Filter", exact: true }).click();
    await page
      .getByRole("group", { name: "Medientyp" })
      .getByRole("button", { name: "Videos", exact: true })
      .click();
    const clip = page.getByRole("button", { name: "Clip.webm abspielen", exact: true });
    await clip.waitFor();
    await page.locator('[data-image-id="9201"]').waitFor({ state: "hidden" });
    await page.keyboard.press("Escape");
    await clip.click();
    const gallery = page.getByRole("dialog", { name: "Bildansicht" });
    const player = gallery.locator("video");
    await player.evaluate(async (element) => {
      await element.play();
      element.pause();
    });
    const positioning = gallery.getByRole("combobox", {
      name: "Zu einem Gesicht im Video springen",
    });
    await positioning.selectOption("55");
    await page.waitForFunction(() => {
      const video = document.querySelector("video");
      return video.paused && !video.seeking && Math.abs(video.currentTime - 0.7) < 0.03;
    });
    const overlay = gallery.locator('.gallery-motion [data-face-id="55"] .hologram-box');
    await overlay.waitFor();
    await gallery.getByRole("button", { name: "Einzelbild kopieren" }).click();
    await gallery.getByText("Einzelbild kopiert.", { exact: true }).waitFor();
    const copied = await page.evaluate(() => window.copiedMotionFrame);
    assert.deepEqual(copied.size, [64, 48]);
    assert.ok(copied.rgb[2] > 170, "The frame should come from the blue second part of the clip");
    await gallery.getByRole("button", { name: "Nächstes Einzelbild", exact: true }).click();
    await page.waitForFunction(() => {
      const video = document.querySelector("video");
      return video.paused && !video.seeking && Math.abs(video.currentTime - 0.8) < 0.03;
    });
    assert.ok(videoFrames.some(([time, direction]) => time === "700" && direction === "1"));
    const save = page.waitForEvent("download");
    await gallery.getByRole("button", { name: "PNG speichern …", exact: true }).click();
    assert.match((await save).suggestedFilename(), /^Clip-.+\.png$/);
    await gallery.getByRole("button", { name: "Galerie schließen", exact: true }).click();
    codecUnavailable = true;
    await page.evaluate(() => {
      window.pywebview = {
        api: {
          save_motion_png: async (name, data) => {
            window.nativeMotionSave = { name, data };
            return { status: "saved" };
          },
        },
      };
    });
    await page.getByRole("button", { name: "Medienfilter entfernen" }).click();
    await page.locator('[data-image-id="9201"]').waitFor();
    await clip.click();
    await gallery.getByText("Wiedergabe hier nicht verfügbar.", { exact: false }).waitFor();
    await gallery.getByRole("slider", { name: "Zeitposition im Video" }).fill("600");
    await gallery.getByRole("button", { name: "PNG speichern …", exact: true }).click();
    await gallery.getByText("Einzelbild gespeichert.", { exact: true }).waitFor();
    assert.match((await page.evaluate(() => window.nativeMotionSave)).data, /^iVBOR/);
    assert.ok(videoFrames.some(([time]) => time === "600"));
    const slider = gallery.getByRole("slider", { name: "Zeitposition im Video" });
    await slider.fill("700");
    await overlay.waitFor();
    // A neighbouring frame can be only 33 ms away.
    await slider.fill("733");
    await gallery.locator('.gallery-motion img[src*="time_ms=733"]').waitFor();
    await gallery
      .getByRole("button", { name: "Einzelbild kopieren" })
      .and(page.locator(":enabled"))
      .waitFor();
    assert.equal(await overlay.count(), 0);
    await slider.fill("700");
    await overlay.waitFor();
    await gallery.getByRole("button", { name: "Vorheriges Bild" }).click();
    await slider.waitFor({ state: "detached" });
    let releaseClip;
    pendingClip = new Promise((resolve) => {
      releaseClip = resolve;
    });
    try {
      await gallery.getByRole("button", { name: "Nächstes Bild" }).click();
      await player.waitFor({ state: "attached" });
      assert.equal(await overlay.count(), 0, "A previous visit left a face on the video poster");
    } finally {
      releaseClip();
    }
    await slider.waitFor();
    await gallery.getByRole("button", { name: "Nächstes Bild" }).click();
    const gifSlider = gallery.getByRole("slider", { name: "Zeitposition im GIF" });
    const exportButton = gallery
      .getByRole("button", { name: "Einzelbild kopieren" })
      .and(page.locator(":enabled"));
    await gifSlider.waitFor();
    await exportButton.waitFor();
    // Both changes happen in the same browser task, before the next image request.
    await gifSlider.evaluate((input) => {
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      for (const value of ["500", "0"]) {
        set.call(input, value);
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
    });
    await exportButton.waitFor();
    await gallery.getByRole("button", { name: "GIF abspielen" }).click();
    await gallery.locator('img[src*="/9203/file"]').waitFor();
    await gallery.getByRole("button", { name: "GIF pausieren" }).click();
    await gallery.getByRole("slider", { name: "Zeitposition im GIF" }).fill("500");
    await gallery.getByRole("button", { name: "Einzelbild kopieren" }).click();
    assert.ok(gifFrames.includes(500), "GIF preview and export request the selected timestamp");
    console.log(
      "PASS motion gallery: filter, mobile playback, face seek, exact clipboard, download, codec fallback, native PNG and GIF timeline",
    );
  } finally {
    await page.close();
  }
};
