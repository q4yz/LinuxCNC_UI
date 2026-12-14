// Structural guard for the 3D viewer's diagnostic instrumentation.
//
// The viewer previously throttled the toolhead-position render trigger
// (a dead-zone + trailing-edge timer) to cope with the servo thread's
// up-to-10Hz position stream. That throttle hid the actual behavior
// instead of explaining it, so it has been removed in favor of
// unconditional, logged renders: every performance-sensitive path now
// logs when it fires, so real hardware behavior (does the viewer
// render constantly even at rest? does a rebuild path fire when it
// shouldn't?) can be observed directly instead of guessed at.
//
// Run with: ``node --test frontend/tests/test-toolhead-render-throttle.ts``

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "../..");
const viewerPath = resolve(repoRoot, "frontend/src/components/NgcCoordinateSystemViewer.vue");

function read(): string {
  return readFileSync(viewerPath, "utf-8");
}

test("the toolhead-position dead-zone/throttle has been fully removed", () => {
  const text = read();
  assert.doesNotMatch(text, /TOOLHEAD_EPSILON_SQ/, "dead-zone threshold must no longer exist");
  assert.doesNotMatch(text, /TOOLHEAD_RENDER_MIN_INTERVAL_MS/, "throttle interval must no longer exist");
  assert.doesNotMatch(text, /pendingToolheadRenderTimer/, "trailing-edge timer must no longer exist");
  assert.doesNotMatch(text, /lastRenderedToolheadPosition/, "throttle's last-position cache must no longer exist");
  assert.doesNotMatch(text, /lastToolheadRenderAt/, "throttle's last-render timestamp must no longer exist");
});

test("updateToolheadPosition unconditionally sets position and requests a render, logging every call", () => {
  const text = read();
  const fnBody = text.match(/const updateToolheadPosition = \(\) => \{[\s\S]*?\n\}/)?.[0] ?? "";
  assert.ok(fnBody, "expected to find updateToolheadPosition()");
  assert.match(fnBody, /toolheadGroup\.position\.set\(x, y, z\)/, "must set the toolhead's transform every call");
  assert.match(
    fnBody,
    /console\.count\(['"]\[NgcViewer] updateToolheadPosition/,
    "must count every invocation so real-hardware call frequency is observable in devtools",
  );
  assert.match(fnBody, /requestRender\(\)/, "must request a render unconditionally, with no dead-zone/throttle gate");
});

test("the position watch is not deep — position is always wholly reassigned, never mutated in place", () => {
  const text = read();
  assert.match(
    text,
    /watch\(\(\) => store\.status\.position, updateToolheadPosition\)/,
    "the watch must not carry { deep: true }",
  );
});

test("animate() is demand-driven and does not spam console.log on every WebGL frame", () => {
  const text = read();
  const animateBlock = text.match(/const animate = \(\) => \{[\s\S]*?\n\}/)?.[0] ?? "";
  assert.ok(animateBlock, "expected to find animate()");
  assert.doesNotMatch(animateBlock, /console\.log/, "animate() must not log on every rendered frame");
  assert.match(animateBlock, /scheduleFrame\(\)/, "animate() must reschedule only when active work remains");
});
