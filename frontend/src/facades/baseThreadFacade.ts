// Base-thread facade: the 1 Hz snapshot (``GET /api/v1/base-thread/snapshot``)
// mapped into a typed ``Snapshot``.
//
// Partial mode: the static tier (limits, joint numbers, MCUs, heater
// min / max …) is fetched once (``fetchStatic``); after it the 1 Hz poll
// asks for the base tier only (``?mode=base``: the live values) and the
// cached static fields are merged in per sensor / tool. Until the static
// tier has arrived — or when it failed — the poll asks for everything.

import { BaseThreadService } from "../../generated/api/services/BaseThreadService";
import { Snapshot } from "../entities/baseThread/Snapshot";
import { toSnapshot } from "../mappers/baseThreadMapper";

type Wire = Record<string, unknown>;

/** The last static tier's raw payload, ``null`` until one arrived. */
let staticWire: Wire | null = null;

function isObject(value: unknown): value is Wire {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

/** ``live``'s entries, each over the static entry of the same id; ids
 * only the static tier has are kept (their live values: absent). */
function mergeById(fixed: unknown, live: unknown): unknown {
  if (!isObject(fixed)) return live;
  if (!isObject(live)) return fixed;
  const out: Wire = {};
  for (const [id, entry] of Object.entries(live)) {
    const base = fixed[id];
    out[id] = isObject(base) && isObject(entry) ? { ...base, ...entry } : entry;
  }
  for (const [id, entry] of Object.entries(fixed)) {
    if (!(id in out)) out[id] = entry;
  }
  return out;
}

/** A base-tier payload with the static tier's fields in it — what
 * ``?mode=all`` returns, without asking for the static fields each second. */
export function mergeTiers(fixed: Wire, live: Wire): Wire {
  return {
    ...live,
    sensors: mergeById(fixed.sensors, live.sensors),
    tools: mergeById(fixed.tools, live.tools),
    axis: live.axis ?? fixed.axis,
    mcus: live.mcus ?? fixed.mcus,
  };
}

/**
 * The latest snapshot. A failure is logged and rethrown: the store owns
 * the error state rather than getting a half-built object.
 */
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
function resetStatic(): void {
  staticWire = null;
}

export const baseThreadFacade = Object.freeze({ fetchSnapshot, fetchStatic, resetStatic });

export default baseThreadFacade;
