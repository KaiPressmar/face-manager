async function setMapFilters(page, open = true) {
  const toggle = page.getByRole("button", { name: "Kartenfilter", exact: true });
  await toggle.waitFor();
  if ((await toggle.getAttribute("aria-expanded")) !== String(open)) await toggle.click();
}

async function openMapTool(page, name) {
  const button = page.getByRole("button", { name, exact: true });
  await button.waitFor();
  if ((await button.getAttribute("aria-expanded")) !== "true") await button.click();
}

function openMapPosition(page) {
  return openMapTool(page, "Karte positionieren");
}

function openMapDisplay(page) {
  return openMapTool(page, "Kartendarstellung");
}

const styles = { standard: "Standard", landscape: "Landschaft", satellite: "Satellit" };
async function setMapStyle(page, value) {
  await openMapDisplay(page);
  await page
    .getByRole("group", { name: "Kartenstil", exact: true })
    .getByRole("button", { name: styles[value], exact: true })
    .click();
}

async function getMapStyle(page) {
  await openMapDisplay(page);
  const choice = await page
    .getByRole("group", { name: "Kartenstil", exact: true })
    .getByRole("button", { pressed: true })
    .innerText();
  return Object.keys(styles).find((value) => styles[value] === choice.trim());
}

async function openPhotoActions(page) {
  const toggle = page.getByRole("button", { name: "Weitere Fotoaktionen", exact: true });
  await toggle.waitFor();
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
}

module.exports = {
  setMapFilters,
  openMapPosition,
  openPhotoActions,
  openMapDisplay,
  setMapStyle,
  getMapStyle,
};
