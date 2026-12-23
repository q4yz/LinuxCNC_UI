import type { AmsStateResponse, BedCheckHold, IoState, Led, PrintTuningState, SpaghettiHold } from "../../generated/api";
import { EMPTY_IO } from "../entities/baseThread/Snapshot";
import { Snapshot } from "../entities/baseThread/Snapshot";
import { toProgramProgress } from "./progressMapper";
import { toReadingSet } from "./temperatureMapper";
import { toToolList, type AnyToolWire } from "./toolsMapper";
import { AxisState } from "../entities/axis/AxisState";
import type { AxisStateResponse } from "../../generated/api/models/AxisStateResponse";
import { McuState } from "../entities/mcu/McuState";
import { SpeedOverride } from "../entities/axis/SpeedOverride";


// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toAxisState(wire: unknown): AxisState {
  if (!wire || typeof wire !== "object") return new AxisState()
  const w = wire as Record<string, unknown>
  return new AxisState({
    id: typeof w.id === "string" ? w.id : "",
    jointNumbers: Array.isArray(w.joint_numbers) ? (w.joint_numbers as number[]) : [],
    minLimit: Number(w.min_limit) || 0,
    maxLimit: Number(w.max_limit) || 0,
    // Left as-is (null/undefined/number) — AxisState keeps only a
    // positive number and treats everything else as unknown.
    maxVelocity: typeof w.max_velocity === "number" ? w.max_velocity : null,
    maxAcceleration: typeof w.max_acceleration === "number" ? w.max_acceleration : null,
  })
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toAxesMap(wire: unknown): Record<string, AxisState> {
  if (!wire || typeof wire !== "object") return {}
  const out: Record<string, AxisState> = {}
  for (const [, raw] of Object.entries(wire as Record<string, unknown>)) {
    if (!raw || typeof raw !== "object") continue
    const axis = toAxisState(raw as AxisStateResponse)
    if (!axis.id) continue
    out[axis.id] = axis
  }
  return out
}


// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toMcuState(wire: unknown): McuState {
  if (!wire || typeof wire !== "object") return new McuState()
  const w = wire as Record<string, unknown>
  return new McuState({
    id: typeof w.id === "string" ? w.id : "",
    connection: typeof w.connection === "string" ? w.connection : "",
    resettable: w.resettable === true,
  })
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toMcuMap(wire: unknown): Record<string, McuState> {
  if (!wire || typeof wire !== "object") return {}
  const out: Record<string, McuState> = {}
  for (const raw of Object.values(wire as Record<string, unknown>)) {
    const mcu = toMcuState(raw)
    if (!mcu.id) continue
    out[mcu.id] = mcu
  }
  return out
}


// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toSpeedOverride(wire: unknown): SpeedOverride {
  if (!wire || typeof wire !== "object") return new SpeedOverride()
  const w = wire as Record<string, unknown>
  return new SpeedOverride({
    feedOverride: typeof w.feed_override === "number" ? w.feed_override : null,
    maxVelocity: typeof w.max_velocity === "number" ? w.max_velocity : null,
  })
}


/** The snapshot's ``io`` block; missing lists become empty ones. */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toIoState(wire: unknown): IoState {
  if (!wire || typeof wire !== "object") return EMPTY_IO;
  const w = wire as Partial<IoState>;
  return {
    fans: Array.isArray(w.fans) ? w.fans : [],
    outputs: Array.isArray(w.outputs) ? w.outputs : [],
    inputs: Array.isArray(w.inputs) ? w.inputs : [],
    analog_inputs: Array.isArray(w.analog_inputs) ? w.analog_inputs : [],
  } as IoState;
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toSnapshot(wire: unknown): Snapshot {
  if (!wire || typeof wire !== "object") {
    return new Snapshot();
  }
  const w = wire as Record<string, unknown>

  return new Snapshot({
    progress: toProgramProgress(w.progress),
    readings: toReadingSet(w.sensors),
    toolList: toToolList(w.tools as Record<string, AnyToolWire> | AnyToolWire[] | null | undefined),
    axes: toAxesMap(w.axis),
    mcus: toMcuMap(w.mcus),
    speedOverride: toSpeedOverride(w.speed_override),
    io: toIoState(w.io),
    leds: Array.isArray(w.leds) ? (w.leds as Led[]) : [],
    printTuning: w.print_tuning && typeof w.print_tuning === "object" ? (w.print_tuning as PrintTuningState) : null,
    ams: w.ams && typeof w.ams === "object" ? (w.ams as AmsStateResponse) : null,
    bedCheck: w.bed_check && typeof w.bed_check === "object" ? (w.bed_check as BedCheckHold) : null,
    spaghetti: w.spaghetti && typeof w.spaghetti === "object" ? (w.spaghetti as SpaghettiHold) : null,
    timestamp: typeof w.timestamp === "string" ? w.timestamp : null,
  });
}