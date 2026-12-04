// The Files page: the G-code / NGC, Timelapse and Statistics switch, the
// renamed tab, and the statistics' formatting.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { formatDuration, formatFilament } from "../src/helpers/printStats";

const src = resolve(dirname(fileURLToPath(import.meta.url)), "../src");
const read = (p: string) => readFileSync(resolve(src, p), "utf-8");

test("the tab is called Files and switches between programs, timelapse and statistics", () => {
  assert.match(read("components/AppSidebar.vue"), /id: 'programs', label: 'Files'/);
  const view = read("views/FilesView.vue");
  for (const id of ["programs", "timelapse", "statistics"]) assert.match(view, new RegExp(`id: '${id}'`));
  assert.match(view, /<FileManager v-if="tab === 'programs'"/);
  assert.match(view, /<TimelapsePanel v-else-if="tab === 'timelapse'"/);
  assert.match(view, /<PrintStatistics v-else/);
  assert.match(view, /route\.query\.tab/, "the tab rides in the URL");
});

test("the new panels reach the backend through facades only", () => {
  for (const file of ["components/files/TimelapsePanel.vue", "components/files/PrintStatistics.vue"]) {
    const text = read(file);
    assert.doesNotMatch(text, /generated\/api/);
    assert.match(text, /<BaseCard title=/);
  }
});

test("durations and filament read like a person would write them", () => {
  assert.equal(formatDuration(40), "40 s");
  assert.equal(formatDuration(12 * 60), "12 min");
  assert.equal(formatDuration(3600 + 5 * 60), "1 h 5 min");
  assert.equal(formatDuration(2 * 86400 + 3 * 3600), "2 d 3 h");
  assert.equal(formatFilament(null), "–");
  assert.equal(formatFilament(850.4), "850 mm");
  assert.equal(formatFilament(12345), "12.3 m");
  assert.equal(formatFilament(250000), "250 m");
});

test("timelapse: the last prints on top (newest first, empty slots), the saved below", () => {
  const panel = readFileSync(new URL("../src/components/files/TimelapsePanel.vue", import.meta.url), "utf-8");
  assert.match(panel, /items\.value\.filter\(\(i\) => !i\.saved\)\.slice\(0, recentLimit\.value\)/);
  assert.match(panel, /items\.value\.filter\(\(i\) => i\.saved\)/);
  const recentAt = panel.indexOf('data-test="timelapse-recent"');
  const savedAt = panel.indexOf('data-test="timelapse-saved"');
  assert.ok(recentAt > 0 && savedAt > recentAt);
  assert.match(panel, /<hr class="border-gray-700">/);
  assert.match(panel, /data-test="timelapse-save"/);
  assert.match(panel, /timelapseFacade\.save\(item\.id\)/);
  assert.match(panel, /v-for="n in emptySlots"/);
});
