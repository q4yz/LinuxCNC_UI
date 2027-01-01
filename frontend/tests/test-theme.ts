// Dark / light theme and the primary colour (src/theme).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, "../src");
const mod = (p: string) => import(pathToFileURL(resolve(here, p)).href);

const { DEFAULT_PRIMARY, primaryVariables } = await mod("../src/theme/palette.ts");
const { primaryColor, themeMode } = await mod("../src/settings/definitions/appearance.ts");

const lightness = (css: string) => Number(/^oklch\(([\d.]+)/.exec(css)?.[1]);

test("the default colour in the dark theme is Tailwind's blue", () => {
  const vars = primaryVariables(DEFAULT_PRIMARY, "dark");
  assert.match(vars["--color-blue-600"], /^oklch\(0\.54\d 0\.24\d 26[23]\.\d\)$/);
  assert.match(vars["--color-blue-300"], /^oklch\(0\.809 0\.105 25[12]\.\d\)$/);
  assert.equal(vars["--color-on-primary"], "#fff");
});

test("text on a button is black on a bright colour, white on a dark one", () => {
  for (const [hex, text] of [["#facc15", "#000"], ["#ffffff", "#000"], ["#7c3aed", "#fff"], ["#000000", "#fff"]]) {
    for (const mode of ["dark", "light"]) {
      assert.equal(primaryVariables(hex, mode)["--color-on-primary"], text, `${hex} ${mode}`);
    }
  }
});

test("coloured text is pale on dark and dark on light, whatever colour is picked", () => {
  for (const hex of ["#facc15", "#000000", "#ffffff", DEFAULT_PRIMARY]) {
    assert.ok(lightness(primaryVariables(hex, "dark")["--color-blue-300"]) > 0.75);
    assert.ok(lightness(primaryVariables(hex, "light")["--color-blue-300"]) < 0.5);
  }
});

test("a button never has the colour of the page", () => {
  assert.ok(lightness(primaryVariables("#000000", "dark")["--color-blue-600"]) > 0.4);
  assert.ok(lightness(primaryVariables("#ffffff", "light")["--color-blue-600"]) < 0.9);
});

test("the settings take only what the theme can show", () => {
  assert.equal(themeMode.validate("light"), "light");
  assert.equal(themeMode.validate("blue"), undefined);
  assert.equal(primaryColor.validate("#FF8800"), "#ff8800");
  for (const bad of ["red", "#fff", "#ff8800; x", 7, null]) assert.equal(primaryColor.validate(bad), undefined);
});

test("no text-white on the primary colour or on a grey surface", () => {
  const wrong: string[] = [];
  for (const file of readdirSync(src, { recursive: true }) as string[]) {
    if (!/\.(vue|ts)$/.test(file)) continue;
    for (const [classes] of readFileSync(resolve(src, file), "utf-8").matchAll(/"[^"`']*"|'[^"`']*'/g)) {
      if (/(^|[\s"'])text-white/.test(classes) && !/(^|[\s"'])(bg-(red|green|amber)-600|font-extrabold)/.test(classes)) wrong.push(`${file}: ${classes}`);
    }
  }
  assert.deepEqual(wrong, [], "use text-on-primary or text-strong (style.css)");
});
