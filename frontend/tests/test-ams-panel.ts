// The AMS card: a page panel, the facade / composable behind it, and
// the rules its buttons follow.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, "../src");
const read = (p: string) => readFileSync(resolve(src, p), "utf-8");
const panel = read("components/filament/AmsPanel.vue");

test("the AMS card is a page panel, on the Running page by default", async () => {
  const { PANEL_IDS, DEFAULT_LAYOUTS } = await import(pathToFileURL(resolve(src, "layout/pagePanels.ts")).href);
  assert.ok(PANEL_IDS.includes("ams"));
  const running = DEFAULT_LAYOUTS.running.layouts[1].columns.flat().map((i: { panel: string }) => i.panel);
  assert.ok(running.includes("ams"));
  assert.match(read("layout/panelComponents.ts"), /ams: AmsPanel/);
});

test("hidden without an [ams]; a BaseCard; talks to the backend only through the facade", () => {
  assert.match(panel, /<BaseCard v-if="configured" title="AMS"/);
  assert.doesNotMatch(panel, /generated\/api|fetch\(/);
  assert.match(read("composables/useAms.ts"), /amsFacade\.change\(slot\)/);
  assert.match(read("facades/amsFacade.ts"), /AmsService\.amsChangeTool\(\{ slot \}\)/);
});

test("loading needs the link, an idle machine, a slot with filament and the motion permission", () => {
  assert.match(panel, /connected\.value && !changing\.value && !busy\.value && machineIdle\.value && auth\.can\("machine\.motion"\)/);
  assert.match(panel, /:disabled="!canChange \|\| !slot\.ready"/);
  // feeding drives the unit only: the heaters permission
  assert.match(panel, /auth\.can\("heaters\.control"\)/);
});

test("slots are named like the slicer's tools (T0-T3) everywhere", () => {
  assert.match(panel, /T\{\{ slot\.index \}\}/);
  assert.match(panel, /return `T\$\{current\.value\}`/);
  assert.doesNotMatch(panel, /slot \{\{ n \}\}/);
});

test("a failed change shows the reason and lets the operator say what is loaded", () => {
  assert.match(panel, /v-else-if="state\?\.last_error \|\| askSlot"/);
  assert.match(panel, /ams\.setCurrent\(correction\.value\)/);
});

test("E-stop stops the unit: no change or feed until reset; the buffer reading shows", () => {
  assert.match(panel, /const unitEnabled = computed\(\(\) => state\.value\?\.enabled !== false\)/);
  assert.match(panel, /const canChange = computed\(\(\) => unitEnabled\.value && !slotUnknown\.value &&/);
  assert.match(panel, /const canUnit = computed\(\(\) => unitEnabled\.value &&/);
  assert.match(panel, /data-testid="ams-gated"/);
  assert.match(panel, /data-testid="ams-buffer"/);
});

test("a slot's filament is set on the card, through the facade", () => {
  assert.match(panel, /<AmsMaterialEditor/);
  assert.match(panel, /:disabled="!auth\.can\('machine\.tune'\)"/);
  assert.match(read("facades/amsFacade.ts"), /AmsService\.amsSetMaterial\(index, material\) : AmsService\.amsClearMaterial\(index\)/);
});

test("known filament types bring start temperatures; names pass the backend's check", async () => {
  const { FILAMENT_TYPES, filamentType } = await import(pathToFileURL(resolve(src, "core/filamentTypes.ts")).href);
  assert.equal(filamentType(" petg ")?.nozzle, 240);
  assert.equal(filamentType("unobtainium"), undefined);
  for (const type of FILAMENT_TYPES) assert.match(type.name, /^[A-Z0-9][A-Z0-9 +-]{0,31}$/);
});
