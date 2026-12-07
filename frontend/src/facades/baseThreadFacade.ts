// Base-thread facade: the 1 Hz snapshot (``GET /api/v1/base-thread/snapshot``)
// mapped into a typed ``Snapshot``.
//
// Partial mode: the static tier (limits, joint numbers, MCUs, heater
// min / max …) is fetched once (``fetchStatic``); after it the 1 Hz poll
// asks for the base tier only (``?mode=base``: the live values, no ids,
// types, limits or heaters twice) and the cached static fields are merged
// back in per sensor / tool / I/O row; a heater's live values come from
// ``sensors``. Until the static
// tier has arrived — or when it failed — the poll asks for everything.

import { BaseThreadService } from "../../generated/api/services/BaseThreadService";
import { Snapshot } from "../entities/baseThread/Snapshot";
import { toSnapshot } from "../mappers/baseThreadMapper";

type Wire = Record<string, unknown>;

/** The last static tier's raw payload, ``null`` until one arrived. */
let staticWire: Wire | null = null;

// @intent:INT-0002 Base-thread snapshot: static tier once, a lean base tier at 1 Hz merged into it
function isObject(value: unknown): value is Wire {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

/** ``live`` over ``fixed``, objects merged key by key (a nested heater
 * keeps its static limits under its live values); anything else: live. */
// @intent:INT-0002 Base-thread snapshot: static tier once, a lean base tier at 1 Hz merged into it
function deepMerge(fixed: unknown, live: unknown): unknown {
  if (live === undefined) return fixed;
  if (!isObject(fixed) || !isObject(live)) return live;
  const out: Wire = { ...fixed };
  for (const [key, value] of Object.entries(live)) out[key] = deepMerge(fixed[key], value);
  return out;
}

/** Keyed records (sensors, tools): every id of either tier, each the
 * static entry with the live one over it. */
// @intent:INT-0002 Base-thread snapshot: static tier once, a lean base tier at 1 Hz merged into it
function mergeById(fixed: unknown, live: unknown): unknown {
  if (!isObject(fixed)) return live;
  if (!isObject(live)) return fixed;
  const out: Wire = {};
  for (const [id, entry] of Object.entries(live)) out[id] = deepMerge(fixed[id], entry);
  for (const [id, entry] of Object.entries(fixed)) {
    if (!(id in out)) out[id] = entry;
  }
  return out;
}

/** A list of ``{id, ...}`` rows (the I/O card's): the live rows in their
 * order, each over the static row of the same id. */
// @intent:INT-0002 Base-thread snapshot: static tier once, a lean base tier at 1 Hz merged into it
function mergeRows(fixed: unknown, live: unknown): unknown {
  if (!Array.isArray(live)) return fixed;
  if (!Array.isArray(fixed)) return live;
  const byId = new Map(fixed.filter(isObject).map((row) => [row.id, row]));
  return live.map((row) => (isObject(row) ? deepMerge(byId.get(row.id), row) : row));
}

/** The base tier lists each heater's live values once, in ``sensors``: a
 * heater tool and an extruder's heater get them from there. */
// @intent:INT-0002 Base-thread snapshot: static tier once, a lean base tier at 1 Hz merged into it
function withHeaterReadings(tools: unknown, sensors: unknown): unknown {
  if (!isObject(tools) || !isObject(sensors)) return tools;
  const out: Wire = {};
  for (const [id, tool] of Object.entries(tools)) {
    if (!isObject(tool)) {
      out[id] = tool;
    } else if (tool.type === "heater") {
      out[id] = deepMerge(tool, sensors[id]);
    } else if (isObject(tool.heater)) {
      const heaterId = typeof tool.heater.id === "string" ? tool.heater.id : id;
      out[id] = { ...tool, heater: deepMerge(tool.heater, sensors[heaterId]) };
    } else {
      out[id] = tool;
    }
  }
  return out;
}

// @intent:INT-0002 Static tier once, the lean base tier merged into it
/** A base-tier payload with the static tier's fields in it — what
 * ``?mode=all`` returns, without asking for the static fields each second. */
export function mergeTiers(fixed: Wire, live: Wire): Wire {
  const sensors = mergeById(fixed.sensors, live.sensors);
  const io = isObject(fixed.io) && isObject(live.io)
    ? {
        fans: mergeRows(fixed.io.fans, live.io.fans),
        outputs: mergeRows(fixed.io.outputs, live.io.outputs),
        inputs: mergeRows(fixed.io.inputs, live.io.inputs),
      }
    : live.io;
  return {
    ...live,
    sensors,
    tools: withHeaterReadings(mergeById(fixed.tools, live.tools), sensors),
    axis: live.axis ?? fixed.axis,
    mcus: live.mcus ?? fixed.mcus,
    io,
  };
}

/**
 * The latest snapshot. A failure is logged and rethrown: the store owns
 * the error state rather than getting a half-built object.
 */
// @intent:INT-0002 Base-thread snapshot: static tier once, a lean base tier at 1 Hz merged into it
async function fetchSnapshot(): Promise<Snapshot> {
  try {
    const fixed = staticWire;
    if (fixed === null) return toSnapshot(await BaseThreadService.getBaseThreadSnapshot());
    const live = (await BaseThreadService.getBaseThreadSnapshot("base")) as unknown as Wire;
    return toSnapshot(mergeTiers(fixed, live));
  } catch (err: unknown) {
    console.error("[baseThreadFacade] Failed to fetch snapshot", err);
    throw err;
  }
}

/**
 * The STATIC tier only (``?mode=static``) — configuration baked into
 * ``hardware.json`` (axis travel limits, joint numbers, ...) that the
 * backend caches for the session. Every dynamic field comes back
 * null / omitted; ``toSnapshot`` defaults them. Kept for the 1 Hz
 * base-tier poll to merge into.
 */
// @intent:INT-0002 Base-thread snapshot: static tier once, a lean base tier at 1 Hz merged into it
async function fetchStatic(): Promise<Snapshot> {
  try {
    const wire = (await BaseThreadService.getBaseThreadSnapshot("static")) as unknown as Wire;
    staticWire = isObject(wire) ? wire : null;
    return toSnapshot(wire);
  } catch (err: unknown) {
    console.error("[baseThreadFacade] Failed to fetch static snapshot", err);
    throw err;
  }
}

/** Forget the static tier (the backend restarted: its config may have
 * changed) — the poll asks for everything until it is fetched again. */
// @intent:INT-0002 Base-thread snapshot: static tier once, a lean base tier at 1 Hz merged into it
function resetStatic(): void {
  staticWire = null;
}

export const baseThreadFacade = Object.freeze({ fetchSnapshot, fetchStatic, resetStatic });

export default baseThreadFacade;
