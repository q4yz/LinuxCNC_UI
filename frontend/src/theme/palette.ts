// The shades of the primary colour, computed from the one colour picked.

export type ThemeMode = "dark" | "light";

export const DEFAULT_PRIMARY = "#155dfc"; // Tailwind blue-600

type Shade = 50 | 100 | 200 | 300 | 400 | 500 | 600 | 700 | 800 | 900 | 950;

/** Tailwind's blue in OKLCH: lightness, chroma and the hue's distance from 600, per shade. */
const REFERENCE: Record<Shade, readonly [number, number, number]> = {
  50: [0.97, 0.014, -8.3],
  100: [0.932, 0.032, -7.3],
  200: [0.882, 0.059, -8.8],
  300: [0.809, 0.105, -11.1],
  400: [0.707, 0.165, -8.3],
  500: [0.623, 0.214, -3.1],
  600: [0.546, 0.245, 0],
  700: [0.488, 0.243, 1.5],
  800: [0.424, 0.199, 2.8],
  900: [0.379, 0.146, 2.6],
  950: [0.282, 0.091, 5.1],
};

/** The light theme: pale text shades become dark ones, dark fills pale (as in style.css). */
const LIGHT_SHADE: Record<Shade, Shade> = {
  50: 950, 100: 900, 200: 800, 300: 800, 400: 700, 500: 500, 600: 600, 700: 300, 800: 200, 900: 100, 950: 50,
};

/** The button colour's lightness range: outside it a button disappears in the page. */
const BUTTON_LIGHTNESS: Record<ThemeMode, readonly [number, number]> = { dark: [0.42, 0.97], light: [0, 0.87] };

interface Oklch {
  l: number;
  c: number;
  h: number;
}

// @intent:INT-0573 The shades of the primary colour
function toLinearRgb(hex: string): [number, number, number] {
  return [1, 3, 5].map((i) => {
    const v = parseInt(hex.slice(i, i + 2), 16) / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
}

// @intent:INT-0573 The shades of the primary colour
function toOklch(hex: string): Oklch {
  const [r, g, b] = toLinearRgb(hex);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  const a = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
  const bb = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
  return {
    l: 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    c: Math.hypot(a, bb),
    h: ((Math.atan2(bb, a) * 180) / Math.PI + 360) % 360,
  };
}

/** Relative luminance (WCAG) of an OKLCH colour, clipped to sRGB. */
// @intent:INT-0573 The shades of the primary colour
function luminance({ l, c, h }: Oklch): number {
  const a = c * Math.cos((h * Math.PI) / 180);
  const b = c * Math.sin((h * Math.PI) / 180);
  const L = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const M = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const S = (l - 0.0894841775 * a - 1.291485548 * b) ** 3;
  // @intent:INT-0573 The shades of the primary colour
  const clip = (v: number) => Math.min(1, Math.max(0, v));
  return (
    0.2126 * clip(4.0767416621 * L - 3.3077115913 * M + 0.2309699292 * S) +
    0.7152 * clip(-1.2684380046 * L + 2.6097574011 * M - 0.3413193965 * S) +
    0.0722 * clip(-0.0041960863 * L - 0.7034186147 * M + 1.707614701 * S)
  );
}

// @intent:INT-0573 The shades of the primary colour
const css = ({ l, c, h }: Oklch) => `oklch(${l.toFixed(3)} ${c.toFixed(3)} ${h.toFixed(1)})`;

/**
 * The CSS variables of a primary colour. ``blue-600`` (buttons) is the picked
 * colour, 500 (hover, accents) a little lighter. The text and tint shades keep
 * the lightness of Tailwind's blue, so they stay readable for any colour.
 */
// @intent:INT-0573 The shades of the primary colour
export function primaryVariables(hex: string, mode: ThemeMode): Record<string, string> {
  const picked = toOklch(hex);
  const strength = picked.c / REFERENCE[600][1];
  const [min, max] = BUTTON_LIGHTNESS[mode];
  const button = { ...picked, l: Math.min(max, Math.max(min, picked.l)) };
  const out: Record<string, string> = {};
  for (const shade of Object.keys(REFERENCE).map(Number) as Shade[]) {
    const [l, c, turn] = REFERENCE[mode === "light" ? LIGHT_SHADE[shade] : shade];
    out[`--color-blue-${shade}`] = css({ l, c: c * strength, h: picked.h + turn });
  }
  out["--color-blue-600"] = css(button);
  out["--color-blue-500"] = css({ l: Math.min(0.98, button.l + 0.077), c: REFERENCE[500][1] * strength, h: button.h + REFERENCE[500][2] });
  const light = luminance(button);
  const white = 1.05 / (light + 0.05);
  const black = (light + 0.05) / 0.05;
  out["--color-on-primary"] = white >= black ? "#fff" : "#000";
  return out;
}
