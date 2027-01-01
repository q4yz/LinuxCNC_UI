// The 3D viewer: height shading + depth fog on the toolpath lines, the
// eyes that show / hide things, and its jog pad locked while the machine runs
// or is busy.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { HEIGHT_SHADE_MIN, heightShade } from "../src/helpers/toolpathShading";

const read = (path: string) => readFileSync(new URL(`../src/${path}`, import.meta.url), "utf-8");

test("height shade: lowest dark, highest full, flat programs full", () => {
  assert.equal(heightShade(0, 0, 10), HEIGHT_SHADE_MIN);
  assert.equal(heightShade(10, 0, 10), 1);
  assert.ok(Math.abs(heightShade(5, 0, 10) - (HEIGHT_SHADE_MIN + (1 - HEIGHT_SHADE_MIN) / 2)) < 1e-12);
  assert.equal(heightShade(3, 3, 3), 1);
  assert.equal(heightShade(Number.NaN, 0, 10), 1);
  assert.equal(heightShade(20, 0, 10), 1); // clamped
});

test("both viewers shade by height", () => {
  assert.match(read("components/NgcCoordinateSystemViewer.vue"), /heightShade\(z, zMin, zMax\)/);
  assert.match(read("components/toolpathWorker.ts"), /heightShade\(positions\[o \+ 2\], minZ, maxZ\)/);
});

test("only the toolpath fades with distance", () => {
  const viewer = read("components/NgcCoordinateSystemViewer.vue");
  assert.match(viewer, /scene\.fog = new THREE\.Fog/);
  assert.match(viewer, /vertexColors: true, fog: true/);
  assert.match(viewer, /color: sceneColors\.value\.grid, depthWrite: false, fog: false/); // grid
  assert.match(viewer, /color: 0xef4444, fog: false/);                    // machine limits
  assert.match(viewer, /updateFog\(\)/);
});

test("the eyes under the view buttons hide the unprocessed path, the working area and the machine", () => {
  const viewer = read("components/NgcCoordinateSystemViewer.vue");
  for (const flag of ["showUnprocessed", "showWorkArea", "showMachine"]) {
    assert.match(viewer, new RegExp(`<EyeToggle [^>]*v-model="${flag}"`));
  }
  assert.match(viewer, /limitsGroup\.visible = on/);
  assert.match(viewer, /if \(printedOnly\.value && !isCut\) continue/);
});

test("the jog pad is locked while running, paused or busy", () => {
  const viewer = read("components/NgcCoordinateSystemViewer.vue");
  for (const state of ["RUNNING", "PAUSED", "BUSY"]) assert.match(viewer, new RegExp(`SystemState\\.${state}`));
  assert.match(viewer, /const jogStart = \(axis: number, direction: number\) => \{\n {2}if \(jogLocked\.value\) return/);
  assert.match(viewer, /:disabled="jogLocked"/);
  assert.match(viewer, /watch\(jogLocked, \(locked\) => \{ if \(locked\) stopAllJogging\(\) \}\)/);
});
