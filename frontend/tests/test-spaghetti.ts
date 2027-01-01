// Spaghetti detection: its settings, the notice and the state dialog.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const src = resolve(dirname(fileURLToPath(import.meta.url)), "../src");
const read = (p: string) => readFileSync(resolve(src, p), "utf-8");

test("off by default, and it only warns until told to pause", () => {
  const settings = read("settings/definitions/smart.ts");
  assert.match(settings, /"smart\.spaghetti", false/);
  assert.match(settings, /"smart\.spaghetti_action",\s+"warn"/);
});

test("the notice shows everywhere, from the 1 Hz snapshot", () => {
  assert.match(read("App.vue"), /<SpaghettiNotice \/>/);
  assert.match(read("mappers/baseThreadMapper.ts"), /w\.spaghetti/);
  assert.match(read("stores/baseThread.ts"), /spaghetti\.value = snapshot\.spaghetti/);
});

test("ignoring a print needs the motion permission; the licence is shown", () => {
  assert.match(read("components/vision/SpaghettiNotice.vue"), /:disabled="!auth\.can\('machine\.motion'\)"/);
  assert.match(read("components/vision/SpaghettiStatus.vue"), /state\.detector\.license/);
});

test("talks to the backend only through the facade", () => {
  for (const file of ["SpaghettiNotice", "SpaghettiStatus"]) {
    assert.doesNotMatch(read(`components/vision/${file}.vue`), /generated\/api|fetch\(/);
  }
});
