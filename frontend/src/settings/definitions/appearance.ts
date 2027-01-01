// How the UI looks (applied by theme/theme.ts).
import { DEFAULT_PRIMARY, type ThemeMode } from "../../theme/palette";
import { ColorSetting } from "../types/ColorSetting";
import { SelectSetting } from "../types/SelectSetting";

export const themeMode = new SelectSetting<ThemeMode>(
  "Appearance",
  "Theme",
  "appearance.theme",
  "dark",
  [
    { value: "dark", label: "Dark" },
    { value: "light", label: "Light" },
  ],
  { description: "Dark or light colours for the whole UI.", order: 0 },
);

export const primaryColor = new ColorSetting(
  "Appearance",
  "Primary colour",
  "appearance.primary_color",
  DEFAULT_PRIMARY,
  [
    { value: DEFAULT_PRIMARY, label: "Blue" },
    { value: "#0f766e", label: "Teal" },
    { value: "#15803d", label: "Green" },
    { value: "#f97316", label: "Orange" },
    { value: "#db2777", label: "Pink" },
    { value: "#7c3aed", label: "Violet" },
  ],
  {
    description:
      "Buttons, selected tabs, sliders and highlights. Pick one of the colours or any other with the colour field. " +
      "Status colours (red, green, amber) stay as they are.",
    order: 1,
  },
);
