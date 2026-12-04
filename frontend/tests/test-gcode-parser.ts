// Behavioural tests for ``frontend/src/parsers/gcodeParser.ts``.
//
// The parser is a pure ``string -> ParsedSegment[]`` function with
// no DOM / Three.js / fetch dependencies, so we can drive it from
// the node:test runner just like the rest of ``frontend/tests``.
// The style mirrors ``test-macro-button.ts`` — one ``test(...)`` per
// behaviour, assertions via ``node:assert/strict``.
//
// What is locked down here:
//
//   * Comment stripping (semicolon + balanced / unbalanced parens).
//   * Modal motion (G1 / G2 / G3 stick across lines; G0 stays
//     non-modal).
//   * WCS tracking (G54..G59.3 → wcsIndex 1..9).
//   * G92 family (set per-axis / .1 clear / .2 suspend / .3 resume).
//   * G90 / G91 absolute / incremental.
//   * G2 / G3 arc interpolation in the active plane (G17 / G18 /
//     G19), with both I / J / K offsets and R-word.
//   * Helical arcs (out-of-plane axis interpolates linearly).
//   * G90.1 / G91.1 arc-centre mode.
//   * Source-line tracking.
//   * Permissive fall-through on garbage input.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import {
  parseGcodeToolpath,
  wcsNameForIndex,
} from "../src/parsers/gcodeParser";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "../..");
const examplePath = resolve(repoRoot, "nc_files/example.ngc");
const ng1001Path = resolve(repoRoot, "nc_files/1001.ngc");

const eps = 1e-6;
const closeTo = (a: number, b: number, tol = eps) =>
  Math.abs(a - b) <= tol;

// ---------------------------------------------------------------- //
// Comment stripping                                                  //
// ---------------------------------------------------------------- //

test("strips ; comments to end of line", () => {
  const segs = parseGcodeToolpath("G1 X10 ; trailing comment");
  assert.equal(segs.length, 1);
  assert.deepEqual(segs[0].to, [10, 0, 0]);
});

test("strips balanced ( ... ) comments", () => {
  const segs = parseGcodeToolpath("G1 X10 (this is a comment) Y5");
  assert.equal(segs.length, 1);
  assert.deepEqual(segs[0].to, [10, 5, 0]);
});

test("strips balanced nested ( ... ( ... ) ... ) parens", () => {
  // LinuxCNC's comment dialect is technically non-nesting, but
  // balanced parens are a degenerate case the parser accepts.
  const segs = parseGcodeToolpath("G1 X10 (outer (inner) tail)");
  assert.equal(segs.length, 1);
  assert.deepEqual(segs[0].to, [10, 0, 0]);
});

test("falls back gracefully when a comment opens but never closes", () => {
  // LinuxCNC's interpreter behaviour on unbalanced ``(`` is
  // implementation-defined; our parser keeps the line and applies
  // a best-effort non-greedy strip so the rest still tokenises.
  // The contract is "does not throw" and "produces at most one
  // segment per line that has parseable axis words".
  const segs = parseGcodeToolpath("G1 X10 (unclosed");
  assert.ok(segs.length <= 1);
  if (segs.length === 1) {
    assert.deepEqual(segs[0].to, [10, 0, 0]);
  }
});

// ---------------------------------------------------------------- //
// Defaults and empty input                                           //
// ---------------------------------------------------------------- //

test("empty input returns an empty array", () => {
  assert.deepEqual(parseGcodeToolpath(""), []);
});

test("garbage input returns an empty array without throwing", () => {
  // Mirrors the contents of ``nc_files/gg.gcode``.
  const segs = parseGcodeToolpath("ssteeshgghghhgdddddddddffffxvvvvddddssddkll11111");
  assert.deepEqual(segs, []);
});

test("a permissive G1 default applies before any modal motion", () => {
  // No G-code on the line, no prior modal motion: the parser still
  // emits a straight segment so a stray ``X10`` is visible in the
  // preview.
  const segs = parseGcodeToolpath("X10");
  assert.equal(segs.length, 1);
  assert.deepEqual(segs[0].from, [0, 0, 0]);
  assert.deepEqual(segs[0].to, [10, 0, 0]);
});

// ---------------------------------------------------------------- //
// Modal motion                                                       //
// ---------------------------------------------------------------- //

test("G1 sticks across subsequent lines without re-stating the G-code", () => {
  const segs = parseGcodeToolpath("G1 X10\nX20");
  assert.equal(segs.length, 2);
  assert.deepEqual(segs[0].from, [0, 0, 0]);
  assert.deepEqual(segs[0].to,   [10, 0, 0]);
  assert.deepEqual(segs[1].from, [10, 0, 0]);
  assert.deepEqual(segs[1].to,   [20, 0, 0]);
});

test("G0 is non-modal: a later line without G-code uses the prior modal motion", () => {
  // G1 X10 sets modal to G1. G0 X0 emits a rapid segment but does
  // not change the modal group. The next X20 line therefore moves
  // as a G1, not another rapid.
  const segs = parseGcodeToolpath("G1 X10\nG0 X0\nX20");
  assert.equal(segs.length, 3);
  assert.deepEqual(segs[0].to, [10, 0, 0]);
  assert.deepEqual(segs[1].to, [0,  0, 0]);
  assert.deepEqual(segs[2].to, [20, 0, 0]);
});

test("G80 cancels modal motion", () => {
  // After G80, a line with only axis words and no G-code defaults
  // back to G1 (permissive).
  const segs = parseGcodeToolpath("G1 X5\nG80\nX10");
  assert.equal(segs.length, 2);
  assert.deepEqual(segs[0].to, [5,  0, 0]);
  assert.deepEqual(segs[1].to, [10, 0, 0]);
});

// ---------------------------------------------------------------- //
// WCS tracking                                                       //
// ---------------------------------------------------------------- //

test("WCS index 1..9 is captured per segment", () => {
  const segs = parseGcodeToolpath(
    "G54\nG1 X1\nG55\nX2\nG59.1\nX3\nG59.3\nX4",
  );
  // Skip the first segment for the G54 line because it's a "no
  // motion" line that updates WCS but has no axis words.
  assert.equal(segs.length, 4);
  assert.equal(segs[0].wcsIndex, 1);
  assert.equal(segs[1].wcsIndex, 2);
  assert.equal(segs[2].wcsIndex, 7);
  assert.equal(segs[3].wcsIndex, 9);
});

test("wcsNameForIndex falls back to G54 for out-of-range indices", () => {
  assert.equal(wcsNameForIndex(1), "G54");
  assert.equal(wcsNameForIndex(6), "G59");
  assert.equal(wcsNameForIndex(7), "G59.1");
  assert.equal(wcsNameForIndex(9), "G59.3");
  assert.equal(wcsNameForIndex(0),  "G54");
  assert.equal(wcsNameForIndex(99), "G54");
});

// ---------------------------------------------------------------- //
// G92 family                                                         //
// ---------------------------------------------------------------- //

test("G92 sets per-axis additive offsets and is captured on the next segment", () => {
  const segs = parseGcodeToolpath("G92 X5 Y6\nG1 X10");
  assert.equal(segs.length, 1);
  assert.deepEqual(segs[0].g92, [5, 6, 0]);
  assert.deepEqual(segs[0].from, [0, 0, 0]);
  assert.deepEqual(segs[0].to,   [10, 0, 0]);
});

test("G92 with omitted axes preserves the existing g92 value", () => {
  const segs = parseGcodeToolpath("G92 X5 Y6 Z7\nG92 Y99\nG1 X10");
  assert.equal(segs.length, 1);
  assert.deepEqual(segs[0].g92, [5, 99, 7]);
});

test("G92.1 zeros all additive offsets", () => {
  const segs = parseGcodeToolpath("G92 X1 Y2 Z3\nG92.1\nG1 X10");
  assert.equal(segs.length, 1);
  assert.deepEqual(segs[0].g92, [0, 0, 0]);
});

test("G92.2 suspends, G92.3 restores the snapshot", () => {
  const segs = parseGcodeToolpath(
    "G92 X5 Y6\nG92.2\nG1 X10\nG92.3\nG1 X20",
  );
  assert.equal(segs.length, 2);
  // While G92.2 is in effect, the G92 contribution is zero.
  assert.deepEqual(segs[0].g92, [0, 0, 0]);
  // After G92.3, the snapshot taken at suspend time is restored.
  assert.deepEqual(segs[1].g92, [5, 6, 0]);
});

test("G92 lines never produce a motion segment", () => {
  const segs = parseGcodeToolpath("G92 X5\nG1 X10");
  assert.equal(segs.length, 1);
  // The G92 line is not represented as a segment.
  assert.equal(segs[0].sourceLine, 2);
});

// ---------------------------------------------------------------- //
// G90 / G91 absolute / incremental                                   //
// ---------------------------------------------------------------- //

test("G90 absolute is the default", () => {
  const segs = parseGcodeToolpath("G1 X10\nX20");
  assert.equal(segs.length, 2);
  assert.deepEqual(segs[1].to, [20, 0, 0]);
});

test("G91 incremental adds to the previous position", () => {
  const segs = parseGcodeToolpath("G1 X10\nG91\nX5\nX5");
  assert.equal(segs.length, 3);
  assert.deepEqual(segs[0].to, [10, 0, 0]);
  assert.deepEqual(segs[1].to, [15, 0, 0]);
  assert.deepEqual(segs[2].to, [20, 0, 0]);
});

// ---------------------------------------------------------------- //
// Arc interpolation (G2 / G3)                                        //
// ---------------------------------------------------------------- //

test("G3 partial arc with I/J in G17 plane (default)", () => {
  // Start at (0, 0). Quarter-circle CCW arc with centre at (10, 0),
  // radius 10. End at (10, 10).
  const segs = parseGcodeToolpath("G3 X10 Y10 I10 J0");
  assert.ok(segs.length > 1, "an arc must emit multiple chords");
  // End point should match the requested end exactly.
  assert.ok(closeTo(segs[segs.length - 1].to[0], 10));
  assert.ok(closeTo(segs[segs.length - 1].to[1], 10));
  // Every chord except the last should stay on the radius-10 circle
  // around the centre (10, 0).
  for (const s of segs) {
    const dx = s.to[0] - 10;
    const dy = s.to[1] - 0;
    assert.ok(
      closeTo(Math.hypot(dx, dy), 10, 1e-3),
      `point (${s.to[0]}, ${s.to[1]}) should be on the arc circle`,
    );
  }
});

test("G2 full circle in G17 plane emits a closed loop of chords", () => {
  // Start at (0, 0). Centre at (0, 10), radius 10. No X/Y → end at
  // start. The parser should rasterise the full 360°.
  const segs = parseGcodeToolpath("G2 I0 J10");
  assert.ok(segs.length >= 10, "full circle must emit many segments");
  // First segment starts at (0, 0); last ends at (0, 0) (full
  // circle closure).
  assert.ok(closeTo(segs[0].from[0], 0));
  assert.ok(closeTo(segs[0].from[1], 0));
  assert.ok(closeTo(segs[segs.length - 1].to[0], 0, 1e-3));
  assert.ok(closeTo(segs[segs.length - 1].to[1], 0, 1e-3));
});

test("R-word arc in G17 plane picks the side that matches G2/G3", () => {
  // 60° CCW arc from (0, 0) to (10, 0) with radius 10. The chosen
  // centre is above the chord at (5, +√75); the 60° CCW minor arc
  // therefore passes on the opposite side of the chord (below it).
  const segs = parseGcodeToolpath("G3 X10 Y0 R10");
  assert.ok(segs.length > 1);
  const minY = segs.reduce((m, s) => Math.min(m, s.to[1]), Infinity);
  assert.ok(minY < 0, "G3 minor arc should dip below the chord");
});

test("R-word arc with invalid radius falls back to a straight segment", () => {
  // R = 1 but the chord is ~14.14 mm long. Invalid → straight.
  // The first G1 X0 Y0 line seeds a zero-length starting segment
  // from origin (see parser notes); the G3 line adds the fallback.
  const segs = parseGcodeToolpath("G1 X0 Y0\nG3 X10 Y10 R1");
  assert.equal(segs.length, 2);
  assert.deepEqual(segs[0].to, [0, 0, 0]);
  assert.deepEqual(segs[1].to, [10, 10, 0]);
});

test("G18 (XZ plane) arc follows RS274/NGC right-handed Z×X=+Y basis", () => {
  // In G18, normal is +Y so right-handed basis is (a=Z, b=X).
  // From (0,0,0) around centre (10,0,0) via I=10 K=0:
  //   start - centre = (Z=0, X=-10) at -π/2 in (Z, X).
  //   G2 (CW, -90°) sweeps to (-10, 0) in (Z, X) -> X=10, Z=-10 (staying in X∈[0,10], Z∈[-10,0]).
  const cwSegs = parseGcodeToolpath("G18\nG2 X10 Z-10 I10 K0");
  assert.ok(cwSegs.length > 1, "G18 G2 must emit multiple chords");
  assert.ok(closeTo(cwSegs[cwSegs.length - 1].to[0], 10));
  assert.ok(closeTo(cwSegs[cwSegs.length - 1].to[2], -10));
  for (const s of cwSegs) {
    assert.ok(closeTo(s.to[1], 0), "Y stays 0 in G18");
    assert.ok(closeTo(Math.hypot(s.to[0] - 10, s.to[2]), 10, 1e-3));
    assert.ok(s.to[0] >= -1e-6 && s.to[0] <= 10 + 1e-6, `G18 G2 X=${s.to[0]} in [0,10]`);
    assert.ok(s.to[2] >= -10 - 1e-6 && s.to[2] <= 1e-6, `G18 G2 Z=${s.to[2]} in [-10,0]`);
  }

  //   G3 (CCW, +90°) sweeps to (+10, 0) in (Z, X) -> X=10, Z=+10 (staying in X∈[0,10], Z∈[0,10]).
  const ccwSegs = parseGcodeToolpath("G18\nG3 X10 Z10 I10 K0");
  assert.ok(ccwSegs.length > 1, "G18 G3 must emit multiple chords");
  assert.ok(closeTo(ccwSegs[ccwSegs.length - 1].to[0], 10));
  assert.ok(closeTo(ccwSegs[ccwSegs.length - 1].to[2], 10));
  for (const s of ccwSegs) {
    assert.ok(closeTo(s.to[1], 0), "Y stays 0 in G18");
    assert.ok(closeTo(Math.hypot(s.to[0] - 10, s.to[2]), 10, 1e-3));
    assert.ok(s.to[0] >= -1e-6 && s.to[0] <= 10 + 1e-6, `G18 G3 X=${s.to[0]} in [0,10]`);
    assert.ok(s.to[2] >= -1e-6 && s.to[2] <= 10 + 1e-6, `G18 G3 Z=${s.to[2]} in [0,10]`);
  }

  // Real Fusion 360 lead-in from nc_files/1001.ngc:26-27:
  // 90° CCW lead-in from (303.9, -0.4) to (303.3, -1.0) around (303.3, -0.4), R=0.6.
  const leadIn = parseGcodeToolpath(
    "G1 X303.9 Z-0.4\nG18 G3 X303.3 Z-1. I-0.6 K0.",
  ).filter((s) => s.sourceLine === 2);
  assert.ok(leadIn.length > 1);
  for (const s of leadIn) {
    assert.ok(closeTo(Math.hypot(s.to[0] - 303.3, s.to[2] - -0.4), 0.6, 1e-3));
    assert.ok(s.to[0] >= 303.3 - 1e-6 && s.to[0] <= 303.9 + 1e-6, "no 270° X loop");
    assert.ok(s.to[2] >= -1.0 - 1e-6 && s.to[2] <= -0.4 + 1e-6, "no 270° Z loop");
  }
});

test("helical G17 arc interpolates Z linearly from start to end", () => {
  // Start at (0, 0, 0). G3 X10 Y10 I10 J0 Z5. Arc sweeps in XY
  // from (0,0,0) to (10,10,5); Z interpolates 0 → 5 linearly.
  const segs = parseGcodeToolpath("G3 X10 Y10 Z5 I10 J0");
  assert.ok(segs.length > 1);
  // Z should monotonically grow along the chord list.
  let prev = -Infinity;
  for (const s of segs) {
    assert.ok(s.to[2] >= prev - eps, "Z must not regress");
    prev = s.to[2];
  }
  assert.ok(closeTo(segs[segs.length - 1].to[2], 5));
});

test("G90.1 absolute arc centre: I/J are absolute, not offset from start", () => {
  // Start at non-origin (20, 20) so G90.1 (centre at (10, 20), R=10)
  // differs materially from G91.1 (centre at (30, 40), R=√500).
  const segs = parseGcodeToolpath(
    "G1 X20 Y20\nG90.1\nG3 X10 Y30 I10 J20",
  ).filter((s) => s.sourceLine === 3);
  assert.ok(segs.length > 1);
  assert.ok(closeTo(segs[segs.length - 1].to[0], 10));
  assert.ok(closeTo(segs[segs.length - 1].to[1], 30));
  for (const s of segs) {
    assert.ok(
      closeTo(Math.hypot(s.to[0] - 10, s.to[1] - 20), 10, 1e-3),
      `point (${s.to[0]}, ${s.to[1]}) should lie on R=10 circle around absolute (10, 20)`,
    );
    assert.ok(s.to[0] >= 10 - 1e-6 && s.to[0] <= 20 + 1e-6);
    assert.ok(s.to[1] >= 20 - 1e-6 && s.to[1] <= 30 + 1e-6);
  }
});

test("G91.1 incremental arc centre: I/J are offsets from start (default)", () => {
  // Same numbers as the G90.1 test above; behaviour matches because
  // start is at origin. We only assert that the default behaviour
  // produces an arc, not a straight segment.
  const segs = parseGcodeToolpath("G3 X10 Y0 I0 J10");
  assert.ok(segs.length > 1);
});

// ---------------------------------------------------------------- //
// Source-line tracking                                               //
// ---------------------------------------------------------------- //

test("sourceLine is 1-based and matches the file line", () => {
  const segs = parseGcodeToolpath("G1 X1\nG1 X2\nG1 X3");
  assert.equal(segs[0].sourceLine, 1);
  assert.equal(segs[1].sourceLine, 2);
  assert.equal(segs[2].sourceLine, 3);
});

test("arc chords share their source line", () => {
  const segs = parseGcodeToolpath("G3 X10 Y10 I10 J0");
  const first = segs[0].sourceLine;
  for (const s of segs) {
    assert.equal(s.sourceLine, first, "all chords of one arc share sourceLine");
  }
});

// ---------------------------------------------------------------- //
// Real-world NGC files                                               //
// ---------------------------------------------------------------- //

test("parses nc_files/example.ngc without throwing and emits straight segments", () => {
  // The repo ships a small XYZ movement test program. The parser
  // should not throw, and the segments should be straight (no arcs).
  const text = readFileSync(examplePath, "utf-8");
  const segs = parseGcodeToolpath(text);
  // No motion == no arcs. Every segment in this file is straight.
  // The opening ``G0 X0.0 Y0.0`` after the ``G0 Z10.0`` setup move
  // is genuinely zero-length in machine coords and that's correct,
  // so we only assert we got a sensible number of moves.
  assert.ok(segs.length >= 5, `expected >= 5 segments, got ${segs.length}`);
});

test("parses nc_files/1001.ngc (Fusion 360 face milling, lots of G2/G3)", () => {
  // The big test: a real Fusion 360 export with G2/G3 arcs in both
  // G17 and G18 planes. We assert only that parsing does not throw
  // and produces a non-trivial number of segments (more than the
  // source lines because of arc rasterisation).
  const text = readFileSync(ng1001Path, "utf-8");
  const lineCount = text.split(/\r?\n/).length;
  const segs = parseGcodeToolpath(text);
  assert.ok(segs.length > lineCount, "arcs should rasterise to many segments");
  // All segments must have a valid wcsIndex in 1..9.
  for (const s of segs) {
    assert.ok(s.wcsIndex >= 1 && s.wcsIndex <= 9);
  }
});
// ---------------------------------------------------------------- //
// Travel vs working moves (ParsedSegment.travel, workMoves)          //
// ---------------------------------------------------------------- //

import { workMoves } from "../src/parsers/gcodeParser";

const lineTravel = (src: string) => {
  const byLine = new Map<number, boolean>();
  for (const s of parseGcodeToolpath(src)) byLine.set(s.sourceLine, !!s.travel);
  return byLine;
};

test("velocity extrusion: moves with M67 E0 Q > 0 print, the rest travel", () => {
  const src = [
    "G92 A0",              // 1
    "M68 E0 Q0",           // 2
    "G1 Z0.2 F600",        // 3 travel
    "G1 X10 Y10 F9000",    // 4 travel
    "M67 E0 Q0.04",        // 5
    "G1 X20 Y10 F3000",    // 6 print
    "G2 X30 Y10 I5 J0",    // 7 print
    "M67 E0 Q0",           // 8
    "G1 A-0.8",            // 9 (extruder only, no segment)
    "G1 X50 Y50",          // 10 travel
    "M67 E0 Q-0.04",       // 11 a wipe
    "G1 X55 Y50",          // 12 travel
  ].join("\n");
  const t = lineTravel(src);
  assert.equal(t.get(3), true);
  assert.equal(t.get(4), true);
  assert.equal(t.get(6), false);
  assert.equal(t.get(7), false);
  assert.equal(t.get(10), true);
  assert.equal(t.get(12), true);
  assert.ok(!t.has(9));
});

test("A on the move: printing when A grows, travel otherwise", () => {
  const src = "G92 A0\nG1 X10 Y0\nG1 X20 Y0 A0.4\nG1 A0\nG1 X30 Y0\nG1 A0.4\nG3 X40 Y0 R5 A0.9\n";
  const t = lineTravel(src);
  assert.deepEqual([t.get(2), t.get(3), t.get(5), t.get(7)], [true, false, true, false]);
});

test("a slicer's E (relative and absolute) marks printing moves", () => {
  const rel = lineTravel("M83\nG1 X10 Y0\nG1 X20 Y0 E0.4\nG1 E-0.8\nG1 X30 Y0\n");
  assert.deepEqual([rel.get(2), rel.get(3), rel.get(5)], [true, false, true]);
  const abs = lineTravel("M82\nG92 E0\nG1 X10 Y0 E0.4\nG1 X20 Y0 E0.4\nG1 X30 Y0 E0.8\n");
  assert.deepEqual([abs.get(3), abs.get(4), abs.get(5)], [false, true, false]);
});

test("a CNC program (no extrusion): only G0 is travel", () => {
  const t = lineTravel("G0 X10 Y0\nG1 X20 Y0 F300\nG2 X30 Y0 R5\nG0 Z5\n");
  assert.deepEqual([t.get(1), t.get(2), t.get(3), t.get(4)], [true, false, false, true]);
  assert.equal(workMoves(parseGcodeToolpath("G0 X10\nG1 X20\n")).length, 1);
});

test("an excluded object's skip branch is not drawn and does not move A", () => {
  const src = [
    "G92 A0",
    "o<exclude_1> if [#<_hal[webgui.exclude-object-0]> GT 0]",
    "G92 A5",
    "o<exclude_1> else",
    "G1 X0 Y0",
    "G1 X10 Y0 A1",
    "o<exclude_1> endif",
  ].join("\n");
  const segs = parseGcodeToolpath(src);
  assert.equal(segs.filter((s) => !s.travel).length, 1);
  assert.equal(segs.find((s) => s.sourceLine === 6)?.travel, false);
});

test("small arcs stay round: chords stray at most 0.01 mm", () => {
  const segs = parseGcodeToolpath("G1 X0 Y0\nG2 X2 Y0 I1 J0\n").filter((s) => s.sourceLine === 2);
  const r = 1;
  for (const s of segs) {
    const mx = (s.from[0] + s.to[0]) / 2, my = (s.from[1] + s.to[1]) / 2;
    const sag = r - Math.hypot(mx - 1, my);
    assert.ok(sag <= 0.0101, `sagitta ${sag}`);
  }
  assert.ok(segs.every((s) => s.to[1] >= -1e-9), "G2 from left to right with the centre between: over the top");
});

test("R < 0 selects the major arc (> 180°) for both G2 and G3", () => {
  const h = Math.sqrt(75); // sqrt(10^2 - 5^2)
  const expectedMajorLen = 10 * (5 * Math.PI / 3); // 300° of R=10 ≈ 52.36 mm

  // G3 X10 Y0 R-10 from (0,0): 300° CCW major arc around (5, -√75).
  const g3 = parseGcodeToolpath("G3 X10 Y0 R-10");
  assert.ok(g3.length > 10, "major arc must emit many chords");
  const g3Len = g3.reduce((sum, s) => sum + Math.hypot(s.to[0] - s.from[0], s.to[1] - s.from[1]), 0);
  assert.ok(Math.abs(g3Len - expectedMajorLen) < 0.2, `G3 R-10 arc length ${g3Len} ≈ ${expectedMajorLen}`);
  const g3MinY = g3.reduce((m, s) => Math.min(m, s.to[1]), Infinity);
  assert.ok(g3MinY < -18, `G3 R-10 major arc should dip below -18, got ${g3MinY}`);
  for (const s of g3) {
    assert.ok(closeTo(Math.hypot(s.to[0] - 5, s.to[1] + h), 10, 1e-3));
  }

  // G2 X10 Y0 R-10 from (0,0): 300° CW major arc around (5, +√75).
  const g2 = parseGcodeToolpath("G2 X10 Y0 R-10");
  assert.ok(g2.length > 10, "major arc must emit many chords");
  const g2Len = g2.reduce((sum, s) => sum + Math.hypot(s.to[0] - s.from[0], s.to[1] - s.from[1]), 0);
  assert.ok(Math.abs(g2Len - expectedMajorLen) < 0.2, `G2 R-10 arc length ${g2Len} ≈ ${expectedMajorLen}`);
  const g2MaxY = g2.reduce((m, s) => Math.max(m, s.to[1]), -Infinity);
  assert.ok(g2MaxY > 18, `G2 R-10 major arc should rise above +18, got ${g2MaxY}`);
  for (const s of g2) {
    assert.ok(closeTo(Math.hypot(s.to[0] - 5, s.to[1] - h), 10, 1e-3));
  }
});

test("exact 180° R-word semicircles emit curved arcs (not straight chords) for G2 and G3", () => {
  for (const rStr of ["R5", "R-5"]) {
    // G2 CW semicircle from (0,0) to (10,0) around (5,0): passes through (5, +5).
    const g2 = parseGcodeToolpath(`G2 X10 Y0 ${rStr}`);
    assert.ok(g2.length > 5, `G2 ${rStr} 180° must emit multiple chords, got ${g2.length}`);
    const g2MaxY = g2.reduce((m, s) => Math.max(m, s.to[1]), -Infinity);
    const g2MinY = g2.reduce((m, s) => Math.min(m, s.to[1]), Infinity);
    assert.ok(closeTo(g2MaxY, 5, 0.05), `G2 ${rStr} apex near +5, got ${g2MaxY}`);
    assert.ok(g2MinY >= -1e-6, `G2 ${rStr} stays in Y >= 0`);
    for (const s of g2) {
      assert.ok(closeTo(Math.hypot(s.to[0] - 5, s.to[1]), 5, 1e-3));
    }

    // G3 CCW semicircle from (0,0) to (10,0) around (5,0): passes through (5, -5).
    const g3 = parseGcodeToolpath(`G3 X10 Y0 ${rStr}`);
    assert.ok(g3.length > 5, `G3 ${rStr} 180° must emit multiple chords, got ${g3.length}`);
    const g3MinY = g3.reduce((m, s) => Math.min(m, s.to[1]), Infinity);
    const g3MaxY = g3.reduce((m, s) => Math.max(m, s.to[1]), -Infinity);
    assert.ok(closeTo(g3MinY, -5, 0.05), `G3 ${rStr} apex near -5, got ${g3MinY}`);
    assert.ok(g3MaxY <= 1e-6, `G3 ${rStr} stays in Y <= 0`);
    for (const s of g3) {
      assert.ok(closeTo(Math.hypot(s.to[0] - 5, s.to[1]), 5, 1e-3));
    }
  }
});

test("G19 (YZ plane) CW and CCW arcs use J/K offsets and keep X constant", () => {
  // G19 basis is (a=Y, b=Z), normal +X.
  // From (0,0,0) around (0,10,0) via J=10 K=0:
  //   G2 (CW) to (0,10,10) stays in Y∈[0,10], Z∈[0,10].
  const cw = parseGcodeToolpath("G19\nG2 Y10 Z10 J10 K0");
  assert.ok(cw.length > 1);
  assert.ok(closeTo(cw[cw.length - 1].to[1], 10));
  assert.ok(closeTo(cw[cw.length - 1].to[2], 10));
  for (const s of cw) {
    assert.ok(closeTo(s.to[0], 0), "X stays 0 in G19");
    assert.ok(closeTo(Math.hypot(s.to[1] - 10, s.to[2]), 10, 1e-3));
    assert.ok(s.to[1] >= -1e-6 && s.to[1] <= 10 + 1e-6);
    assert.ok(s.to[2] >= -1e-6 && s.to[2] <= 10 + 1e-6);
  }

  //   G3 (CCW) to (0,10,-10) stays in Y∈[0,10], Z∈[-10,0].
  const ccw = parseGcodeToolpath("G19\nG3 Y10 Z-10 J10 K0");
  assert.ok(ccw.length > 1);
  assert.ok(closeTo(ccw[ccw.length - 1].to[1], 10));
  assert.ok(closeTo(ccw[ccw.length - 1].to[2], -10));
  for (const s of ccw) {
    assert.ok(closeTo(s.to[0], 0), "X stays 0 in G19");
    assert.ok(closeTo(Math.hypot(s.to[1] - 10, s.to[2]), 10, 1e-3));
    assert.ok(s.to[1] >= -1e-6 && s.to[1] <= 10 + 1e-6);
    assert.ok(s.to[2] >= -10 - 1e-6 && s.to[2] <= 1e-6);
  }
});

test("G91 incremental mode G2/G3 arcs offset target from current position", () => {
  // Start at (10,10), G91 incremental target (+10,+10) -> (20,20),
  // incremental centre I=0 J=10 -> (10,20), R=10, 90° CCW quarter-circle.
  const segs = parseGcodeToolpath("G1 X10 Y10\nG91\nG3 X10 Y10 I0 J10").filter(
    (s) => s.sourceLine === 3,
  );
  assert.ok(segs.length > 1);
  assert.ok(closeTo(segs[0].from[0], 10));
  assert.ok(closeTo(segs[0].from[1], 10));
  assert.ok(closeTo(segs[segs.length - 1].to[0], 20));
  assert.ok(closeTo(segs[segs.length - 1].to[1], 20));
  for (const s of segs) {
    assert.ok(closeTo(Math.hypot(s.to[0] - 10, s.to[1] - 20), 10, 1e-3));
    assert.ok(s.to[0] >= 10 - 1e-6 && s.to[0] <= 20 + 1e-6);
    assert.ok(s.to[1] >= 10 - 1e-6 && s.to[1] <= 20 + 1e-6);
  }
});

test("modal G2/G3 stickiness continues arcing on subsequent coordinate lines", () => {
  // Line 2: G2 CW quarter-circle (0,0) -> (10,10) around (10,0).
  // Line 3: omits G2, stays modal G2 CW quarter-circle (10,10) -> (20,0) around (10,0).
  const all = parseGcodeToolpath("G1 X0 Y0\nG2 X10 Y10 I10 J0\nX20 Y0 I0 J-10");
  const arc2 = all.filter((s) => s.sourceLine === 3);
  assert.ok(arc2.length > 1, "second line without G2 must remain a modal G2 arc");
  assert.ok(closeTo(arc2[0].from[0], 10));
  assert.ok(closeTo(arc2[0].from[1], 10));
  assert.ok(closeTo(arc2[arc2.length - 1].to[0], 20));
  assert.ok(closeTo(arc2[arc2.length - 1].to[1], 0));
  for (const s of arc2) {
    assert.ok(closeTo(Math.hypot(s.to[0] - 10, s.to[1]), 10, 1e-3));
    assert.ok(s.to[1] >= -1e-6, "modal G2 second quarter stays in Y >= 0");
  }
});

test("path_merge.py velocity-extrusion G2/G3 arcs maintain radius, sagitta, and travel flags", () => {
  const src = [
    "G1 X0 Y0 F9000",                                                    // 1 travel
    "M67 E0 Q0.039812  ; [velocity extrusion: mm filament per mm]",      // 2
    "G2 X10.00000 Y10.00000 I10.00000 J0.00000 F3000",                   // 3 print CW around (10,0)
    "G3 X20.00000 Y20.00000 I0.00000 J10.00000",                         // 4 print CCW around (10,20)
    "M67 E0 Q0  ; [velocity extrusion: no extrusion]",                   // 5
    "G1 X30 Y20 F9000",                                                  // 6 travel
  ].join("\n");
  const all = parseGcodeToolpath(src);
  const travel1 = all.filter((s) => s.sourceLine === 1);
  const arc1 = all.filter((s) => s.sourceLine === 3);
  const arc2 = all.filter((s) => s.sourceLine === 4);
  const travel2 = all.filter((s) => s.sourceLine === 6);

  assert.equal(travel1.length, 1);
  assert.equal(travel1[0].travel, true);
  assert.equal(travel2.length, 1);
  assert.equal(travel2[0].travel, true);

  assert.ok(arc1.length > 5);
  for (const s of arc1) {
    assert.equal(s.travel, false, "M67 E0 Q>0 G2 chord must be printing");
    assert.ok(closeTo(Math.hypot(s.to[0] - 10, s.to[1]), 10, 1e-3));
    const mx = (s.from[0] + s.to[0]) / 2;
    const my = (s.from[1] + s.to[1]) / 2;
    const sag = 10 - Math.hypot(mx - 10, my);
    assert.ok(sag <= 0.0101, `arc1 sagitta ${sag} <= 0.0101`);
  }

  assert.ok(arc2.length > 5);
  for (const s of arc2) {
    assert.equal(s.travel, false, "M67 E0 Q>0 G3 chord must be printing");
    assert.ok(closeTo(Math.hypot(s.to[0] - 10, s.to[1] - 20), 10, 1e-3));
    const mx = (s.from[0] + s.to[0]) / 2;
    const my = (s.from[1] + s.to[1]) / 2;
    const sag = 10 - Math.hypot(mx - 10, my - 20);
    assert.ok(sag <= 0.0101, `arc2 sagitta ${sag} <= 0.0101`);
  }
});
