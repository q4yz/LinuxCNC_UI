// The assistant's action cards: one short sentence, no JSON.
//
// Run with: ``node --test frontend/tests/test-agent-describe-action.ts``

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const { describeAction } = await import(pathToFileURL(resolve(here, "../src/agent/describeAction.ts")).href);

const act = (method: string, path: string, args: Record<string, unknown> = {}, summary = "") =>
  describeAction({ method, path, arguments: args, summary });

test("homing reads as a sentence", () => {
  assert.equal(act("POST", "/api/v1/modules/axis/home", { body: { axis: "all" } }), "Home all axes");
  assert.equal(act("POST", "/api/v1/modules/axis/home", { body: { axis: "z" } }), "Home the Z axis");
});

test("common machine actions", () => {
  assert.equal(act("POST", "/api/v1/modules/machine_state/mdi", { body: { command: "G28" } }), "Run the G-code: G28");
  assert.equal(act("POST", "/api/v1/modules/machine_state/state", { body: { state: "estop_reset" } }), "Reset the E-stop");
  assert.equal(act("POST", "/api/v1/modules/tools/tools/extruder/target", { tool_id: "extruder", body: { id: "extruder", target: 210 } }), "Heat the extruder to 210 °C");
  assert.equal(act("POST", "/api/v1/modules/tools/tools/heater_bed/target", { body: { target: 0 } }), "Switch the heater bed heater off");
  assert.equal(act("POST", "/api/v1/modules/program/run", { line_number: 0 }), "Start the loaded program");
  assert.equal(act("POST", "/api/v1/modules/program/load", { body: { filename: "part.ngc" } }), "Load the program part.ngc");
  assert.equal(act("PUT", "/api/v1/print-tuning", { body: { z_adjust: -0.05 } }), "Set the Z offset by -0.05 mm");
  assert.equal(act("PUT", "/api/v1/modules/io/part_fan", { pin_id: "part_fan", body: { value: 50 } }), "Set part fan to 50");
  assert.equal(act("POST", "/api/v1/mcode", { body: { code: "m106", p: 255, p_given: true } }), "Run M106 P255");
});

test("an action without a rule: its summary and the arguments in words", () => {
  assert.equal(
    act("PUT", "/api/v1/calibration/pid/reminder", { calibration_id: "pid", body: { days: 30 } }, "Set or remove a calibration's reminder"),
    "Set or remove a calibration's reminder (calibration id pid, days 30)",
  );
  assert.equal(act("POST", "/api/v1/modules/program/pause_inspect"), "Pause the program and park the head for inspection");
});

test("the card shows the sentence, the request only under Details", () => {
  const card = readFileSync(resolve(here, "../src/components/agent/AgentConfirmationCard.vue"), "utf8");
  assert.match(card, /describeAction\(props\.confirmation\)/);
  assert.match(card, /v-if="showDetails"/);
  assert.doesNotMatch(card, /\{\{ confirmation\.summary \}\}/);
});
