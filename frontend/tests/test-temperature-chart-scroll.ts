// The temperature chart keeps updating while the page scrolls: it used to
// pause its tick until the scroll settled (useDashboardScrollState), which
// only looked frozen.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const src = resolve(dirname(fileURLToPath(import.meta.url)), "../src");

test("TemperaturePanel ticks its chart regardless of scrolling", () => {
  const text = readFileSync(resolve(src, "components/temperature/TemperaturePanel.vue"), "utf8");
  assert.doesNotMatch(text, /isScrolling/);
  assert.match(text, /tickHandle = setInterval\(\(\) => \{\s*currentTime\.value = Date\.now\(\)/);
});

test("nothing pauses on the Dashboard's scroll any more", () => {
  assert.equal(existsSync(resolve(src, "composables/useDashboardScrollState.ts")), false);
  assert.doesNotMatch(readFileSync(resolve(src, "views/DashboardView.vue"), "utf8"), /markScrolling|@scroll/);
});
