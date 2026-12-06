// The 3D view's printed (pink) part must not flip back to pending (blue)
// while LinuxCNC's motion_line reads 0 during an M-code, a wait or a
// sub-program.
//
// Run with: ``node --test frontend/tests/test-printed-line.ts``

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const { NO_PRINTED_LINE, nextPrintedLine } = await import(pathToFileURL(resolve(here, "../src/helpers/printedLine.ts")).href);

const IDLE = 1, READING = 2, PAUSED = 3, WAITING = 4;
const reading = (motionLine: number, interpState = READING, file = "/nc/part.ngc", totalLines = 1000) =>
  ({ file, motionLine, totalLines, interpState });

function run(readings: ReturnType<typeof reading>[]): number[] {
  let state = NO_PRINTED_LINE;
  return readings.map((r) => (state = nextPrintedLine(state, r)).line);
}

test("a 0 while running (an M-code, a wait) keeps the printed line", () => {
  assert.deepEqual(run([reading(100), reading(0, WAITING), reading(0), reading(140)]), [100, 100, 100, 140]);
});

test("a line of a sub-program (past the file's end) or a step back is ignored while running", () => {
  assert.deepEqual(run([reading(100), reading(5000), reading(40), reading(120)]), [100, 100, 100, 120]);
});

test("paused keeps it; a finished or stopped print stays where it got to", () => {
  assert.deepEqual(run([reading(500), reading(0, PAUSED), reading(600), reading(0, IDLE)]), [500, 500, 600, 600]);
});

test("a new run, another file or none starts over", () => {
  assert.deepEqual(run([reading(900), reading(0, IDLE), reading(0), reading(10)]), [900, 900, 0, 10]);
  assert.deepEqual(run([reading(900), reading(3, READING, "/nc/other.ngc")]), [900, 3]);
  assert.deepEqual(run([reading(900), reading(0, IDLE, "")]), [900, 0]);
});

test("the viewer paints with the printed line, not the raw motion_line", () => {
  const viewer = readFileSync(resolve(here, "../src/components/NgcCoordinateSystemViewer.vue"), "utf8");
  assert.match(viewer, /printed\.value = nextPrintedLine\(printed\.value, \{/);
  assert.match(viewer, /const motionLine = computed<number>\(\(\) => \(printed\.value\.line > 0 \? printed\.value\.line : -1\)\)/);
  assert.doesNotMatch(viewer, /watch\(\(\) => baseThreadProgress\.value\?\.motionLine/);
});
