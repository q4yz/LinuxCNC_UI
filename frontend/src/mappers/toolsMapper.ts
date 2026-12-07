import type {
  ExtruderCommand,
  ExtruderStateResponse,
  HeaterCommand,
  HeaterStateResponse,
  SpindleDigitalCommand,
  SpindleDigitalStateResponse,
} from "../../generated/api";
import {
  SpindleDigital as SpindleState,
  SpindleDigitalControlRequest,
  type SpindleDirection
} from "../entities/tools/SpindleDigital";
import {HeaterControlRequest, HeaterState} from "../entities/tools/Heater";
import {Extruder, ExtruderControlRequest} from "../entities/tools/Extruder";
import {SpindleAnalog as SpindleAnalogState} from "../entities/tools/SpindleAnalog";
import {ToolList, type ToolItem} from "../entities/tools/ToolList";

// Analog fallback if your backend ever adds an analog type
export interface AnalogSpindleWire {
  type: "spindle_analog";
  id: string;
  min_v?: number;
  max_v?: number;
  commanded_v?: number;
  is_enabled?: boolean;
}

export type AnyToolWire =
  | SpindleDigitalStateResponse
  | HeaterStateResponse
  | ExtruderStateResponse
  | AnalogSpindleWire;

const VALID_SPINDLE_DIRECTIONS: ReadonlySet<SpindleDirection> = new Set([
  "forward",
  "backward",
  "stop",
]);

/** Coerce any unrecognised/legacy ``state`` string (e.g. the old
 * "idle") to "stop" rather than let it leak into the UI verbatim. */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
function toSpindleDirection(state: unknown): SpindleDirection {
  return typeof state === "string" &&
    VALID_SPINDLE_DIRECTIONS.has(state as SpindleDirection)
    ? (state as SpindleDirection)
    : "stop";
}

// --- Mappers ---

/**
 * Dispatch a single wire row to the right entity using the strict `type` discriminator.
 */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toToolState(wire: unknown): ToolItem | null {
  if (!wire || typeof wire !== "object" || !("type" in wire)) return null;
  const w = wire as Record<string, unknown>;
  if (typeof w.id !== "string" || w.id.length === 0) return null;

  switch (w.type) {
    case "extruder":
      return toExtruderState(wire as ExtruderStateResponse);

    // "heated_bed" is a heater like any other extruder/bed heater —
    // same wire shape, same entity. It is a distinct backend tool
    // `type` (see `ToolType` in the backend's hardware.json models)
    // from the plain "heater" case, so it needs its own switch arm
    // or a real bed-heater tool silently disappears from the panel.
    case "heater":
    case "heated_bed":
      return toHeaterState(wire as HeaterStateResponse);

    case "spindle_digital":
      return toSpindleState(wire as SpindleDigitalStateResponse);

    case "spindle_analog":
      return toSpindleAnalogState(wire as AnalogSpindleWire);

    default:
      console.warn(`[toolsMapper] Unknown tool type received: ${String(w.type)}`);
      return null;
  }
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toToolList(
  dict: Record<string, AnyToolWire> | AnyToolWire[] | null | undefined,
): ToolList {
  // Accept either a record keyed by tool id (the base-thread
  // snapshot's normal shape) or a bare array (older call sites).
  if (!dict) {
    return new ToolList([]);
  }

  const tools: ToolItem[] = [];

  const items: AnyToolWire[] = Array.isArray(dict)
    ? dict
    : Object.values(dict);

  for (const wire of items) {
    const t = toToolState(wire);
    if (t) tools.push(t);
  }

  return new ToolList(tools);
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toSpindleState(wire: SpindleDigitalStateResponse): SpindleState {
  return new SpindleState({
    id: wire.id ?? "",
    direction: toSpindleDirection(wire.state),
    // Preserve ``null`` semantics: an unconnected / not-yet-streamed
    // pin must surface as ``null`` so the UI can disable the slider
    // and show ``--`` rather than substituting a default.
    actualRpm: wire.actual_rpm == null ? null : Number(wire.actual_rpm),
    isConnected: Boolean(wire.is_connected),
    errorCount: Number(wire.error_count) || 0,
    lastError: typeof wire.last_error === "string" ? wire.last_error : "",
    atSpeed: Boolean(wire.spindle_at_speed),
    minRpm: wire.min_rpm == null ? null : Number(wire.min_rpm),
    maxRpm: wire.max_rpm == null ? null : Number(wire.max_rpm),
    masterOverride: wire.master_override == null ? null : Number(wire.master_override),
    override: wire.override == null ? null : Number(wire.override),
    masterOverrideEnable: wire.master_override_enable == null ? null : Boolean(wire.master_override_enable),
  });
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toSpindleAnalogState(wire: AnalogSpindleWire): SpindleAnalogState {
  return new SpindleAnalogState({
    id: wire.id,
    minV: Number(wire.min_v) || 0,
    maxV: Number(wire.max_v) || 10,
    commandedV: Number(wire.commanded_v) || 0,
    isEnabled: Boolean(wire.is_enabled),
  });
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toExtruderState(wire: ExtruderStateResponse): Extruder {
  return new Extruder({
    id: wire.id ?? "",
    position: Number(wire.position) || 0,
    // A nested heater without its own ``id`` inherits the extruder's
    // — it's the same physical tool, and every headerless nested
    // heater falling back to a shared literal ("unknown_heater")
    // would collide across multiple extruders.
    heater: wire.heater
      ? toHeaterState(
          wire.heater.id ? wire.heater : { ...wire.heater, id: wire.id },
        )
      : null,
  });
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toHeaterState(wire: HeaterStateResponse): HeaterState {
  return new HeaterState({
    id: wire.id || "unknown_heater",
    actualCelsius: Number(wire.actual) || 0,
    targetCelsius: Number(wire.target) || 0,
    minTemp: Number.isFinite(Number(wire.min_temp)) ? Number(wire.min_temp) : 0,
    maxTemp: Number.isFinite(Number(wire.max_temp)) ? Number(wire.max_temp) : 300,
  });
}

// --- Command Factories ---

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toSpindleCommand(params: SpindleDigitalControlRequest): SpindleDigitalCommand {
  return {
    tool_id: params.toolId,
    action: params.action,
    speed: params.speed,
    master_override: params.masterOverride ?? 0,
    master_override_enable: params.masterOverrideEnable ?? false,
    override: params.override ?? 1.0,
  };
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toExtruderCommand(params: ExtruderControlRequest): ExtruderCommand {
  return {
    tool_id: params.toolId,
    action: params.action,
    distance: params.distance,
    speed: params.speed,
    heater_action: params.heaterAction ?? "noop",
    heater: params.heater ?? null,
  };
}

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toHeaterCommand(params: HeaterControlRequest): HeaterCommand {
  return { id: params.toolId, target: params.target };
}