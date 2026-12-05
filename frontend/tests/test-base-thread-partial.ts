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

test("the base tier's live values over the static tier's fields, per id", () => {
  const live = {
    timestamp: "t",
    sensors: { bed: { id: "bed", type: "heater", target: 60, actual: 58.5 } },
    tools: { s: { id: "s", type: "spindle_digital", rpm: 12000 } },
    print_tuning: { z_offset: 0.05, flow: 100, objects: [] },
    ace: { configured: true, connected: true },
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
  assert.equal(snapshot.ace?.connected, true);
  assert.equal(toSnapshot({}).ace, null);
});

test("ACE and print tuning have no polls of their own any more", async () => {
  const { readFileSync } = await import("node:fs");
  const read = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
  for (const f of ["composables/useAce.ts", "composables/usePrintTuning.ts"]) {
    assert.doesNotMatch(read(f), /setInterval/, f);
  }
  assert.doesNotMatch(read("facades/aceFacade.ts"), /getAceState/);
  const facade = read("facades/baseThreadFacade.ts");
  assert.match(facade, /getBaseThreadSnapshot\("base"\)/, "the poll asks for the base tier");
  assert.match(read("stores/baseThread.ts"), /baseThreadFacade\.resetStatic\(\)/, "re-fetched after the backend was down");
});
