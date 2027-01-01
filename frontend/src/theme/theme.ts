// The colour theme: dark or light, and the primary colour.
//
// Settings > Appearance holds the choice; this puts it on <html>, where
// style.css and the Tailwind classes read it.

import { computed, watchEffect } from "vue";
import { primaryColor, themeMode } from "../settings/definitions/appearance";
import { DEFAULT_PRIMARY, primaryVariables, type ThemeMode } from "./palette";

/** Also read by the inline script in index.html. */
const MODE_KEY = "kutter.themeMode";
const PRIMARY_KEY = "kutter.primaryColor";

/** The last choice, kept in this browser until the stored settings arrive. */
// @intent:INT-0572 The colour theme: dark or light, and the primary colour
function remembered<T>(key: string, validate: (raw: unknown) => T | undefined, fallback: T): T {
  try {
    return validate(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback; // private mode
  }
}

const startMode = remembered<ThemeMode>(MODE_KEY, (raw) => themeMode.validate(raw), "dark");
const startPrimary = remembered(PRIMARY_KEY, (raw) => primaryColor.validate(raw), DEFAULT_PRIMARY);

export const currentMode = computed<ThemeMode>(() => (themeMode.isLoaded ? themeMode.value : null) ?? startMode);
const currentPrimary = computed(() => (primaryColor.isLoaded ? primaryColor.value : null) ?? startPrimary);

/**
 * The theme's colours for what CSS does not reach: charts, canvases, 3D scenes.
 * ``pending`` / ``cut`` (toolpath lines) are drawn lighter than written: Three.js
 * takes the numbers of a colour buffer as linear light.
 */
export const sceneColors = computed(() =>
  currentMode.value === "light"
    ? { background: "#ffffff", grid: "#cbd5e1", text: "#374151", mutedText: "#4b5563", line: "#dfe3e8", pending: "#0520d3", cut: "#b5052f" }
    : { background: "#1f2937", grid: "#334155", text: "#d1d5db", mutedText: "#9ca3af", line: "#374151", pending: "#60a5fa", cut: "#f472b6" },
);

/** Keep <html> on the chosen theme, from before the first render on. */
// @intent:INT-0572 The colour theme: dark or light, and the primary colour
export function startTheme(): void {
  watchEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = currentMode.value;
    for (const [name, value] of Object.entries(primaryVariables(currentPrimary.value, currentMode.value))) {
      root.style.setProperty(name, value);
    }
    if (!themeMode.isLoaded) return;
    try {
      localStorage.setItem(MODE_KEY, currentMode.value);
      localStorage.setItem(PRIMARY_KEY, currentPrimary.value);
    } catch { /* private mode: the next load starts dark */ }
  }, { flush: "sync" });
}
