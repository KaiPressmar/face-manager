type Rgb = [number, number, number];
type ColorScheme = "dark" | "light";

export const ACCENT_PRESETS = [
  { label: "Blau", value: "#356bd5" },
  { label: "Türkis", value: "#008285" },
  { label: "Grün", value: "#3d844a" },
  { label: "Gold", value: "#c79824" },
  { label: "Rosa", value: "#aa5386" },
] as const;

export function readAccent(value: unknown): string | null {
  return typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value) ? value.toLowerCase() : null;
}

function channels(color: string): Rgb {
  return [1, 3, 5].map((offset) => Number.parseInt(color.slice(offset, offset + 2), 16)) as Rgb;
}

function blend(first: string, second: string, amount: number): string {
  const end = channels(second);
  return (
    "#" +
    channels(first)
      .map((value, i) =>
        Math.round(value + (end[i] - value) * amount)
          .toString(16)
          .padStart(2, "0"),
      )
      .join("")
  );
}

function luminance(color: string) {
  const [r, g, b] = channels(color).map((value) => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function accentContrast(first: string, second: string): number {
  const a = luminance(first);
  const b = luminance(second);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

function increaseContrast(
  source: string,
  toward: string,
  surfaces: readonly string[],
  minimum: number,
): string {
  const passes = (color: string) =>
    surfaces.every((surface) => accentContrast(color, surface) >= minimum);
  if (passes(source)) return source;
  let lower = 0;
  let upper = 1;
  for (let attempt = 0; attempt < 12; attempt++) {
    const middle = (lower + upper) / 2;
    if (passes(blend(source, toward, middle))) upper = middle;
    else lower = middle;
  }
  return blend(source, toward, upper);
}

export function accentRoles(color: string, scheme: ColorScheme) {
  const light = scheme === "light";
  const toward = light ? "#000000" : "#ffffff";
  // Include all neutral theme surfaces and the solid immersive dark background.
  const surfaces = light
    ? ["#f8f7f3", "#f0eee8", "#fffefa", "#eeece6"]
    : ["#191a20", "#14151b", "#22232b", "#2c2d37", "#262730", "#000000", "#111318", "#273137"];
  const selected = blend(light ? "#fffefa" : "#22232b", color, light ? 0.13 : 0.21);
  const restingSurfaces = [...surfaces, selected];
  const action = increaseContrast(color, toward, restingSurfaces, 4.5);
  const stronger = blend(action, toward, 0.16);
  const hover = stronger === action ? blend(action, surfaces[0], 0.16) : stronger;
  const onAction = light ? "#ffffff" : "#000000";
  return {
    action,
    "action-hover": hover,
    "on-action": onAction,
    selected,
    "selected-text": increaseContrast(color, toward, [selected], 4.5),
    focus: increaseContrast(color, toward, restingSurfaces, 3),
    "focus-on-action": onAction,
  };
}
