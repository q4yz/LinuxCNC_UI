// The empty-bed check: its settings, the notice and the set-up dialog.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const src = resolve(dirname(fileURLToPath(import.meta.url)), "../src");
const read = (p: string) => readFileSync(resolve(src, p), "utf-8");

test("off by default, with its own switch and tab", () => {
  assert.match(read("settings/definitions/smart.ts"), /"smart\.bed_check", false/);
  assert.match(read("settings/definitions/index.ts"), /import "\.\/smart"/);
  assert.match(read("views/SettingsView.vue"), /id: "Smart detection"/);
});

test("a refused homing shows everywhere, from the 1 Hz snapshot", () => {
  assert.match(read("App.vue"), /<BedCheckNotice \/>/);
  assert.match(read("mappers/baseThreadMapper.ts"), /w\.bed_check/);
  assert.match(read("stores/baseThread.ts"), /bedCheck\.value = snapshot\.bedCheck/);
});

test("allowing a homing needs the motion permission and says what to do next", () => {
  const notice = read("components/vision/BedCheckNotice.vue");
  assert.match(notice, /:disabled="!auth\.can\('machine\.motion'\)"/);
  assert.match(notice, /Home or start the print again/);
});

test("talks to the backend only through the facade", () => {
  for (const file of ["BedCheckNotice", "BedCheckSetup", "BedPicture"]) {
    assert.doesNotMatch(read(`components/vision/${file}.vue`), /generated\/api|fetch\(/);
  }
});
