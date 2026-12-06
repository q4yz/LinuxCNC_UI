// Structural guard for the I/O card's LED section (`.agent/component/neopixel.md`):
// a colour picker per segment of each [neopixel] chain, "off" per chain.
//
// Run with: ``node --test frontend/tests/test-led-panel.ts``

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

import { colorToHex, hexToColor } from "../src/components/io/ledColor";

const src = resolve(dirname(fileURLToPath(import.meta.url)), "../src");
const read = (rel: string) => readFileSync(resolve(src, rel), "utf-8");

test("hex <-> SET_LED channels", () => {
  assert.deepEqual(hexToColor("#ff8000"), { red: 1, green: 128 / 255, blue: 0 });
  assert.equal(colorToHex({ red: 1, green: 128 / 255, blue: 0 }), "#ff8000");
  assert.equal(colorToHex({ red: 2, green: -1, blue: 0 }), "#ff0000");
});

test("the colours come with the snapshot; only setting is its own request", () => {
  const facade = read("facades/ledsFacade.ts");
  assert.doesNotMatch(facade, /getLeds/);
  const panel = read("components/io/LedControls.vue");
  assert.match(panel, /const \{ leds \} = storeToRefs\(baseThread\)/);
  assert.doesNotMatch(panel, /setInterval/);
  assert.match(facade, /LedsService\.setLed\(id, \{ \.\.\.color, white: 0, index: index \?\? null \}\)/);
});

test("a colour picker per segment, sent with its first LED; off per chain", () => {
  const panel = read("components/io/LedControls.vue");
  assert.match(panel, /v-for="seg in led\.segments"[\s\S]*?type="color"[\s\S]*?@change="pick\(led\.id, seg\.first, \$event\)"/);
  assert.match(panel, /@click="off\(led\.id\)"/);
  assert.match(panel, /<div v-if="leds\.length" class="space-y-4" data-testid="led-panel">/, "hidden on a machine without LEDs");
});

test("one card: the LEDs are a section of the I/O card", () => {
  const io = read("components/io/IoPanel.vue");
  assert.match(io, /import LedControls from "\.\/LedControls\.vue"/);
  assert.match(io, /<div v-if="leds\.length"[\s\S]*?<LedControls \/>/);
  assert.match(io, /:title="leds\.length \? 'I\/O & LEDs' : 'I\/O'"/);
  assert.doesNotMatch(read("layout/panelComponents.ts"), /leds:/);
  assert.match(read("layout/pagePanels.ts"), /\{ id: "io", label: "I\/O & LEDs", gate: "I\/O" \}/);
  assert.doesNotMatch(read("layout/pagePanels.ts"), /\{ id: "leds"/);
});

test("an open colour picker is not reset by the snapshot (the colour snapped back)", () => {
  const panel = read("components/io/LedControls.vue");
  // the value shown is the one being picked while the picker is open
  assert.match(panel, /:value="shown\(led\.id, seg\.first, seg\)"/);
  assert.match(panel, /@input="onInput\(led\.id, seg\.first, \$event\)"/);
  assert.match(panel, /return editing\.value\[key\(id, first\)\] \?\? colorToHex\(color\)/);
});
