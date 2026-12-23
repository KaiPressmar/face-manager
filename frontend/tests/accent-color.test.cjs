const test = require("node:test");
const assert = require("node:assert/strict");
const { readAccent, accentRoles, accentContrast, ACCENT_PRESETS } =
  require("./load-typescript.cjs")("src/utils/accentColor.ts");

test("custom accents accept only full sRGB hex colors", () => {
  assert.equal(readAccent("#09A0fF"), "#09a0ff");
  for (const value of ["#333", "#12abcd00", "rgb(0,0,0)", "", "FF0000", 123, null]) {
    assert.equal(readAccent(value), null);
  }
});

test("derived roles stay legible on the shipped light, dark and immersive surfaces", () => {
  const cases = {
    light: ["#ffffff", "#f3f6f6", "#f9fbfb", "#e9efef"],
    dark: ["#151719", "#1b1e21", "#202427", "#2b3034", "#262b2f", "#000000", "#111318", "#273137"],
  };
  const presets = ACCENT_PRESETS.map(({ value }) => value);
  for (const color of [
    "#000000",
    "#ffffff",
    "#000001",
    "#fffffe",
    "#808080",
    "#ffff00",
    "#f00000",
    "#00ff88",
    "#0000ff",
    ...presets,
  ]) {
    for (const [scheme, surfaces] of Object.entries(cases)) {
      const roles = accentRoles(color, scheme);
      assert.ok(
        accentContrast(roles["selected-text"], roles.selected) >= 4.5,
        `${color} ${scheme} selected text`,
      );
      assert.notEqual(roles.action, roles["action-hover"], `${color} ${scheme} hover feedback`);
      for (const fill of [roles.action, roles["action-hover"]]) {
        assert.ok(
          accentContrast(roles["on-action"], fill) >= 4.5,
          `${color} ${scheme} action text`,
        );
        assert.ok(
          accentContrast(roles["focus-on-action"], fill) >= 3,
          `${color} ${scheme} focus on action`,
        );
      }
      for (const surface of [...surfaces, roles.selected]) {
        assert.ok(
          accentContrast(roles.action, surface) >= 4.5,
          `${color} ${scheme} accent on ${surface}`,
        );
        assert.ok(
          accentContrast(roles.focus, surface) >= 3,
          `${color} ${scheme} focus on ${surface}`,
        );
      }
    }
  }
});
