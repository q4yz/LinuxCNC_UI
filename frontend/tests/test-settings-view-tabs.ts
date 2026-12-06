// SettingsView — tabs generated from the central settings registry.
//
// Pins the contract of the generated view: one tab per registry
// category (plus the per-browser 3D Viewer tab), only the active tab is
// mounted, every row renders the setting's own editor, and the page is
// not gated on the machine backend (settings live in the system service).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "../..");
const viewPath = resolve(repoRoot, "frontend/src/views/SettingsView.vue");
const rowPath = resolve(repoRoot, "frontend/src/settings/components/SettingRow.vue");

const read = (p: string) => readFileSync(p, "utf-8");

test("tabs come from the registry's categories grouped into consolidated tabs", () => {
  const text = read(viewPath);
  assert.match(text, /settingsRegistry/);
  assert.match(text, /Object\.keys\(categories\.value\)/);
  assert.match(text, /const TAB_GROUPS/);
  // plus the Users tab for admins (#131)
  assert.match(text, /\[\.\.\.grouped, \.\.\.extras, \.\.\.\(auth\.authenticated && auth\.can\("users\.manage"\) \? \[USERS_TAB\] : \[\]\)\]/);
});

test("each tab button switches activeTab on click", () => {
  const text = read(viewPath);
  assert.match(text, /@click="activeTab = tab"/);
  assert.match(text, /:aria-selected="activeTab === tab"/);
});

test("only the active tab is mounted (v-if, never v-show)", () => {
  const text = read(viewPath);
  assert.match(text, /v-if="activeTab === USERS_TAB"/);
  assert.match(text, /v-else :key="activeTab"/);
  assert.doesNotMatch(text, /v-show=/, "v-show would mount every tab and read every critical setting");
});

test("rows render each setting's own editor — no hand-written panels", () => {
  const view = read(viewPath);
  assert.match(view, /<SettingRow v-for="setting in section\.settings"/);
  assert.doesNotMatch(view, /MachineSettingsPanel|TemperatureSettingsPanel|<CameraSettings/);
  assert.match(read(rowPath), /<component :is="setting\.component" :setting="setting" \/>/);
});

test("SettingRow explains settings via HelpTooltip instead of inline description paragraphs", () => {
  const row = read(rowPath);
  assert.match(row, /<HelpTooltip/);
  assert.match(row, /:text="setting\.description"/);
  assert.doesNotMatch(row, /<p[^>]*>\{\{\s*setting\.description\s*\}\}<\/p>/);
});

test("the page itself is not gated on the machine backend", () => {
  // Settings are served by the system service; only an editor that needs
  // machine data (the camera device list) wraps itself in MachineGate.
  assert.doesNotMatch(read(viewPath), /<MachineGate/);
});

test("critical settings are read fresh when their row mounts", () => {
  assert.match(read(rowPath), /if \(props\.setting\.critical\) void props\.setting\.load\(\)/);
});
