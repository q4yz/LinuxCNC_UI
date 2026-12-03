// Speed display units (`src/entities/common/Unit.ts`): mm/s / mm/min.
// LinuxCNC works in mm/s; the Tuning and Jog cards show the chosen unit.

import { test } from "node:test";
import assert from "node:assert/strict";
import {
  SpeedUnit,
  formatSpeed,
  formatSpeedValue,
  speedFromMmPerSec,
  speedSymbol,
  speedToMmPerSec,
} from "../src/entities/common/Unit";

test("mm/s to the display unit and back", () => {
  assert.equal(speedFromMmPerSec(25, SpeedUnit.MM_PER_S), 25);
  assert.equal(speedFromMmPerSec(25, SpeedUnit.MM_PER_MIN), 1500);
  assert.equal(speedToMmPerSec(1500, SpeedUnit.MM_PER_MIN), 25);
  assert.equal(speedToMmPerSec(25, SpeedUnit.MM_PER_S), 25);
});

test("symbols", () => {
  assert.equal(speedSymbol(SpeedUnit.MM_PER_S), "mm/s");
  assert.equal(speedSymbol(SpeedUnit.MM_PER_MIN), "mm/min");
});

test("formatting", () => {
  assert.equal(formatSpeed(6.5, SpeedUnit.MM_PER_S), "6.50 mm/s");
  assert.equal(formatSpeed(66.66, SpeedUnit.MM_PER_S), "66.7 mm/s");
  assert.equal(formatSpeed(66.66, SpeedUnit.MM_PER_MIN), "4000 mm/min");
  assert.equal(formatSpeed(0.1, SpeedUnit.MM_PER_MIN), "6.0 mm/min");
  assert.equal(formatSpeedValue(4200, SpeedUnit.MM_PER_MIN), "4200");
});
