// Partial mode: the 1 Hz poll asks for the base tier only once the static
// tier is cached, and merges the static fields in (what ?mode=all gave).
import { test } from "node:test";
import assert from "node:assert/strict";

import { mergeTiers } from "../src/facades/baseThreadFacade";
import { toSnapshot } from "../src/mappers/baseThreadMapper";

const STATIC = {
  sensors: { bed: { id: "bed", type: "heater", min_temp: 0, max_temp: 110 }, th: { id: "th" } },
  tools: { s: { id: "s", type: "spindle_digital", max_rpm: 24000 } },
  axis: { x: { id: "x", joint_numbers: [0], min_limit: 0, max_limit: 235 } },
  mcus: { mcu: { id: "mcu", connection: "spi" } },
};

test("the lean base tier (no ids, types, limits, heaters twice) becomes the full snapshot", () => {
  const fixed = {
    sensors: {
      extruder: { id: "extruder", type: "heater", min_temp: 0, max_temp: 280 },
      heater_bed: { id: "heater_bed", type: "heater", min_temp: 0, max_temp: 120 },
      host: { id: "host", type: "sensor" },
    },
    tools: {
      extruder: { id: "extruder", type: "extruder", heater: { id: "extruder", type: "heater", min_temp: 0, max_temp: 280 } },
      heater_bed: { id: "heater_bed", type: "heater", min_temp: 0, max_temp: 120 },
    },
    io: { fans: [{ id: "fan" }], outputs: [{ id: "light", pwm: true, scale: 1 }], inputs: [{ id: "door" }],
      analog_inputs: [{ id: "buffer" }] },
  };
  const live = {
    sensors: { extruder: { target: 210, actual: 205 }, heater_bed: { target: 60, actual: 59 }, host: { actual: 48 } },
    tools: { extruder: { position: 12.5 } },
    io: { fans: [{ id: "fan", value: 40 }], outputs: [{ id: "light", value: 0.5 }], inputs: [{ id: "door", value: true }],
      analog_inputs: [{ id: "buffer", value: 0.5 }] },
  };
  const merged = mergeTiers(fixed, live) as Record<string, any>;
  assert.deepEqual(merged.sensors.extruder, { id: "extruder", type: "heater", min_temp: 0, max_temp: 280, target: 210, actual: 205 });
  assert.deepEqual(merged.sensors.host, { id: "host", type: "sensor", actual: 48 });
  assert.deepEqual(merged.tools.extruder.heater, { id: "extruder", type: "heater", min_temp: 0, max_temp: 280, target: 210, actual: 205 },
    "the extruder's heater: its limits kept, its live values from sensors");
  assert.equal(merged.tools.extruder.position, 12.5);
  assert.deepEqual(merged.tools.heater_bed, { id: "heater_bed", type: "heater", min_temp: 0, max_temp: 120, target: 60, actual: 59 });
  assert.deepEqual(merged.io.analog_inputs, [{ id: "buffer", value: 0.5 }]);
  assert.deepEqual(merged.io.outputs, [{ id: "light", pwm: true, scale: 1, value: 0.5 }]);
  const snapshot = toSnapshot(merged);
  const heater = snapshot.toolList.extruders()[0].heater!;
  assert.deepEqual([heater.targetCelsius, heater.actualCelsius, heater.maxTemp], [210, 205, 280]);
  const bed = snapshot.toolList.heaters().find((h) => h.id === "heater_bed")!;
  assert.deepEqual([bed.targetCelsius, bed.maxTemp], [60, 120]);
});

test("the base tier's live values over the static tier's fields, per id", () => {
  const live = {
    timestamp: "t",
    sensors: { bed: { id: "bed", type: "heater", target: 60, actual: 58.5 } },
    tools: { s: { id: "s", type: "spindle_digital", rpm: 12000 } },
    print_tuning: { z_offset: 0.05, flow: 100, objects: [] },
    ams: { configured: true, connected: true },
  };
  const merged = mergeTiers(STATIC, live) as Record<string, any>;
  assert.deepEqual(merged.sensors.bed, { id: "bed", type: "heater", min_temp: 0, max_temp: 110, target: 60, actual: 58.5 });
  assert.deepEqual(merged.sensors.th, { id: "th" }, "a sensor only the static tier has stays");
  assert.equal(merged.tools.s.max_rpm, 24000);
  assert.equal(merged.tools.s.rpm, 12000);
  assert.equal(merged.axis, STATIC.axis);
  assert.equal(merged.mcus, STATIC.mcus);
  const snapshot = toSnapshot(merged);
  assert.equal(snapshot.printTuning?.z_offset, 0.05);
  assert.equal(snapshot.ams?.connected, true);
  assert.equal(toSnapshot({}).ams, null);
});

test("AMS and print tuning have no polls of their own any more", async () => {
  const { readFileSync } = await import("node:fs");
  const read = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
  for (const f of ["composables/useAms.ts", "composables/usePrintTuning.ts"]) {
    assert.doesNotMatch(read(f), /setInterval/, f);
  }
  assert.doesNotMatch(read("facades/amsFacade.ts"), /getAmsState/);
  const facade = read("facades/baseThreadFacade.ts");
  assert.match(facade, /getBaseThreadSnapshot\("base"\)/, "the poll asks for the base tier");
  assert.match(read("stores/baseThread.ts"), /baseThreadFacade\.resetStatic\(\)/, "re-fetched after the backend was down");
});
