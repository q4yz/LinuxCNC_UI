// The Calibration tab: a card per calibration (sideways scroll), last
// tested / result / reminder / benefit / instructions / Start, the bed
// mesh's details in a pop-up, the due badge in the sidebar.
//
// Run with: ``node --test frontend/tests/test-calibration-ui.ts``

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { addDays, relativeDate, CALIBRATIONS } from "../src/config/calibrations";

const src = resolve(dirname(fileURLToPath(import.meta.url)), "../src");
const read = (rel: string) => readFileSync(resolve(src, rel), "utf-8");

test("routed and in the sidebar, with the due badge", () => {
  assert.match(read("router/index.ts"), /path: '\/calibration', name: 'calibration', component: CalibrationView/);
  const sidebar = read("components/AppSidebar.vue");
  assert.match(sidebar, /id: 'calibration', label: 'Calibration', icon: 'calibration'/);
  assert.match(sidebar, /data-testid="sidebar-calibration-due"/);
  assert.match(read("ui/Icon.vue"), /calibration: \{/);
});

test("the cards scroll sideways and snap", () => {
  const view = read("views/CalibrationView.vue");
  assert.match(view, /class="flex snap-x snap-mandatory items-stretch gap-4 overflow-x-auto pb-4 /);
  const card = read("components/calibration/CalibrationCard.vue");
  assert.match(card, /max-w-\[calc\(100vw-6rem\)\] shrink-0 snap-start/);
  // not taller than a screen: a guided card is wider, its measuring part a second column
  assert.match(card, /measuring \? 'w-\[42rem\]' : 'w-80'/);
  assert.match(card, /measuring \? 'grid gap-4 md:grid-cols-2' : 'flex'/);
  assert.match(view, /el\.scrollBy\(\{ left: direction \* \(\(card\?\.offsetWidth \?\? 320\) \+ 16\)/);
});

test("each card: last tested, result, reminder, benefit, instructions, Start", () => {
  const card = read("components/calibration/CalibrationCard.vue");
  for (const id of ["calibration-last", "calibration-result", "calibration-reminder", "calibration-steps"]) {
    assert.match(card, new RegExp(`data-testid="${id}"`), id);
  }
  assert.match(card, /\{\{ text\.benefit \}\}/);
  assert.match(card, /:data-testid="`calibration-start-\$\{item\.id\}`"/);
  assert.match(card, /emit\("reminder", addDays\(preset\.days\)\)|emit\("reminder", addDays\(days\)\)/);
});

test("the bed mesh opens its details in a pop-up", () => {
  const view = read("views/CalibrationView.vue");
  assert.match(view, /@details="meshOpen = true"/);
  assert.match(view, /v-if="meshOpen"[\s\S]*data-testid="calibration-bed-mesh-dialog"[\s\S]*<BedMeshView \/>/);
  assert.match(read("components/calibration/CalibrationCard.vue"), /v-if="item\.kind === 'bed_mesh'"[\s\S]*@click="emit\('details'\)"/);
});

test("the probe Z offset card runs the paper test", () => {
  const card = read("components/calibration/CalibrationCard.vue");
  assert.match(card, /data-testid="calibration-paper-test"/);
  assert.match(card, /emit\('command', `TESTZ Z=\$\{dz\}`\)/);
  // coarse steps too (the nozzle starts mm above the bed), and the live z_offset
  assert.match(card, /const PAPER_STEPS = \[-1, -0\.5, -0\.1, -0\.01, 0\.01, 0\.1, 0\.5, 1\];/);
  assert.match(card, /data-testid="calibration-paper-values"/);
  assert.match(card, /Accept \{\{ fmtMm\(item\.values\?\.offset_now\) \}\}/);
  assert.match(card, /emit\('command', 'ACCEPT'\)/);
});

test("the facade talks to /api/v1/calibration", () => {
  const facade = read("facades/calibrationFacade.ts");
  for (const call of ["getCalibrations", "startCalibration", "setCalibrationReminder", "clearCalibration"]) {
    assert.match(facade, new RegExp(`CalibrationService\\.${call}`), call);
  }
});

test("texts for every backend kind", () => {
  for (const kind of ["bed_mesh", "z_tilt", "probe_accuracy", "probe_z_offset", "pid", "input_shaper"]) {
    assert.ok(CALIBRATIONS[kind]?.title && CALIBRATIONS[kind].benefit && CALIBRATIONS[kind].steps.length, kind);
  }
});

test("dates", () => {
  assert.equal(addDays(7, new Date(2026, 10, 17)), "2026-11-24");
  const now = new Date(2026, 10, 17, 12);
  assert.equal(relativeDate(null, now), "never");
  assert.equal(relativeDate("2026-11-17T08:00:00", now), "today");
  assert.equal(relativeDate("2026-11-16T08:00:00", now), "yesterday");
  assert.equal(relativeDate("2026-11-14T08:00:00", now), "3 days ago");
});

test("guided calibrations: print a test, then measure it", () => {
  const card = read("components/calibration/CalibrationCard.vue");
  assert.match(card, /const measuring = computed\(\(\) => Boolean\(props\.item\.guided && props\.item\.available && props\.item\.kind !== "sensorless"\)\)/);
  assert.match(card, /v-if="measuring"[\s\S]*:data-testid="`calibration-measure-\$\{item\.id\}`"/);
  assert.match(card, /<CalibrationFigure :figure="item\.figure \?\? ''"/);
  assert.match(card, /:data-testid="`calibration-input-\$\{item\.id\}-\$\{p\.name\}`"/);
  assert.match(card, /:disabled="busy \|\| !measuredComplete \|\| \(\(item\.kind === 'first_layer' \|\| item\.kind === 'all_in_one'\) && item\.running\)"/,
    "all measurements before saving; the first layer once printed");
  assert.match(card, /item\.guided \? "Print test" : "Start"/);
  const view = read("views/CalibrationView.vue");
  assert.match(view, /if \(item\.guided\) \{[\s\S]*useConfirm\(/, "a test print asks first");
  assert.match(view, /calibrationFacade\.submit\(item\.id, values\)/);
  assert.match(read("facades/calibrationFacade.ts"), /CalibrationService\.submitCalibrationResult\(id, \{ values \}\)/);
  const figure = read("components/calibration/CalibrationFigure.vue");
  assert.match(figure, /data-testid="calibration-figure-skew"/);
  assert.match(figure, /data-testid="calibration-figure-pressure_advance"/);
  for (const kind of ["skew", "pressure_advance"]) assert.ok(CALIBRATIONS[kind]?.steps.length, kind);
});

test("extruder steps, flow and first layer cards", () => {
  for (const kind of ["extruder_steps", "flow", "first_layer"]) {
    assert.ok(CALIBRATIONS[kind]?.steps.length, kind);
    assert.match(read("components/calibration/CalibrationFigure.vue"), new RegExp(`data-testid="calibration-figure-${kind}"`));
  }
  const card = read("components/calibration/CalibrationCard.vue");
  assert.match(card, /v-if="item\.kind === 'first_layer' \|\| item\.kind === 'all_in_one'"[\s\S]*data-testid="calibration-live-z"/);
  assert.match(card, /emit\('liveZ', dz\)/);
  assert.match(card, /item\.inputs\?\.length \? "Calculate & save" : "Save live offset"/);
  const view = read("views/CalibrationView.vue");
  assert.match(view, /printTuningFacade\.setZ\(0\) : printTuningFacade\.adjustZ\(delta\)/);
});

test("retraction and sensorless homing cards", () => {
  for (const kind of ["retraction", "sensorless"]) assert.ok(CALIBRATIONS[kind]?.steps.length, kind);
  assert.match(read("components/calibration/CalibrationFigure.vue"), /data-testid="calibration-figure-retraction"/);
  const card = read("components/calibration/CalibrationCard.vue");
  assert.match(card, /v-if="item\.kind === 'sensorless' && item\.available"/);
  for (const verdict of ["-1", "1", "0"]) assert.match(card, new RegExp(`emit\\('submit', \\{ verdict: ${verdict} \\}\\)`));
  assert.match(card, /emit\('threshold', nextThreshold\)/);
  assert.match(card, /`Home \$\{props\.item\.label\}`/);
  const view = read("views/CalibrationView.vue");
  assert.match(view, /calibrationFacade\.submit\(item\.id, \{ threshold: value \}\)[\s\S]*machineLifecycleFacade\.stopMachine\(\)[\s\S]*machineLifecycleFacade\.startMachine\(\)/,
    "the threshold reaches the driver at the next LinuxCNC start");
});

test("probe temperature curve: start, probe, heat, probe, heat, probe, finished", () => {
  assert.ok(CALIBRATIONS.probe_temp_curve?.steps.length);
  const card = read("components/calibration/CalibrationCard.vue");
  assert.match(card, /const CURVE_STEPS = \["Start", "Probe \(cold\)", "Heat", "Probe", "Heat", "Probe", "Finished"\]/);
  assert.match(card, /data-testid="calibration-curve-steps"/);
  for (const action of ["probe", "skip", "abort"]) assert.match(card, new RegExp(`emit\\('submit', \\{ ${action}: 1 \\}\\)`));
  assert.match(card, /\(curve\.value && !!props\.item\.values\?\.session\)/, "the paper test inside the curve card");
  assert.match(card, /!props\.item\.values\?\.in_curve/, "and not twice on the Probe Z offset card");
});

test("all-in-one print: optional measurements, the live Z, its figure", () => {
  assert.ok(CALIBRATIONS.all_in_one?.steps.length);
  const card = read("components/calibration/CalibrationCard.vue");
  assert.match(card, /isOptional\(p\) \|\| filled\(p\.name\)/, "optional inputs may stay empty");
  assert.match(card, /if \(filled\(p\.name\)\) values\[p\.name\]/, "only what was measured is sent");
  assert.match(card, /item\.kind === 'first_layer' \|\| item\.kind === 'all_in_one'" class="space-y-1" data-testid="calibration-live-z"/);
  assert.match(read("components/calibration/CalibrationFigure.vue"), /data-testid="calibration-figure-all_in_one"/);
});
