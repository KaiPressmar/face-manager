async function setMapFilters(page, open = true) {
  const toggle = page.getByRole("button", { name: "Kartenfilter", exact: true });
  await toggle.waitFor();
  if ((await toggle.getAttribute("aria-expanded")) !== String(open)) await toggle.click();
}

async function openMapPosition(page) {
  const details = page
    .locator("details")
    .filter({ has: page.getByText("Karte positionieren", { exact: true }) });
  await details.waitFor();
  if ((await details.getAttribute("open")) === null) await details.locator("summary").click();
}

async function openPhotoActions(page) {
  const toggle = page.getByRole("button", { name: "Weitere Fotoaktionen", exact: true });
  await toggle.waitFor();
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
}

module.exports = { setMapFilters, openMapPosition, openPhotoActions };
