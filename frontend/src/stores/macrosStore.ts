// Macros module Pinia store. Fronts ``macrosFacade`` (which wraps
// the OpenAPI-generated ``ModulesMacrosService``) with state +
// cached payload + convenience actions.
//
// The ``kind`` values share the same router, distinguished by the
// ``?kind=`` query parameter (the ``.macro`` format was removed):
//
//   ``"py"``    — ``<repo>/macros/<name>.py``: ``run(m)`` in its own
//                  process (the machine backend's PythonMacroService).
//   ``"ngc"``   — ``<repo>/macros/<name>.ngc`` (LinuxCNC native
//                  O-word subroutine). Dispatched via the same
//                  endpoint with ``?kind=ngc`` — the backend issues
//                  a single ``o<{name}> call`` MDI command.
//   ``"mcode"`` — ``<repo>/machine_config/m_codes/<name>`` (bare
//                  ``M<num>`` file in the canonical LinuxCNC
//                  ``USER_M_PATH`` range, M100..M199). No "Run"
//                  affordance — the interpreter dispatches these on
//                  ``M<num>`` MDI; the UI only manages the file.
//
// List storage is **per-kind**: each kind owns its own ``ref`` so
// that ``loadList(kind)`` never empties the others. The previous
// implementation funnelled every listing through a single ``macros``
// array; ``loadList('mcode')`` would clobber the macro / ngc rows
// that ``MacroPanel`` was rendering. Splitting the container fixes
// that race without resorting to merge-instead-of-replace logic.
//
// Every manual-write action (``saveMacro``, ``deleteMacro``,
// ``runMacro``, ``runMacroOfKind``) returns a ``Promise<CommandResult>``
// so the UI layer has a uniform response; failures are routed
// through ``reportCommandFailure``. Reads keep their legacy return
// shapes (``string|null`` for ``readMacro`` / ``ensureMacroContent``,
// array for ``loadList`` / ``loadAll``).
//
// ``useConsoleStore`` and ``useMachineStore`` are instantiated lazily
// inside each action to dodge the cross-store import cycle described
// in ``.agent/LESSONS_LEARNED.md`` § 2.4.

import { defineStore } from "pinia";
import { reactive, ref, shallowRef, type Ref } from "vue";
import type { MacroListResponse } from "../../generated/api/models/MacroListResponse";
import { FileEntry } from "../entities/files";
import { toFileEntry } from "../mappers/filesMapper";

import { macrosFacade } from "../facades/macrosFacade";
import { useConsoleStore } from "./console";
// The E-Stop guard lives on the state facade (which exposes
// ``isEstopActive``); the orchestrator store in ``stores/machine.ts``
// exposes ``isEstop`` instead. We follow the alias convention from
// ``stores/servoThread.ts`` so the guard reads from the surface
// the rest of the app agrees on.
import { useMachineStore as useFacadeStore } from "./stateFacade";
import {
  describeError as describeErrorShared,
  errorStatus,
  reportCommandFailure,
} from "../core/error-format";
import { CommandResult } from "../entities/common/CommandResult";
import { validateMacroKindName } from "../parsers/macrosParser";
import type { MacroContents, MacroEntry, MacroKind, MacroRunCounters } from "./macrosTypes";

// Canonical kind constants. Must agree with the backend's
// ``VALID_KINDS`` enum (``backend/routers/macros.py``).
//
// ``Object.freeze`` keeps the existing structural-test contract
// (``test-macros-registry.mjs`` regex matches ``Object.freeze``)
// while ``as const`` preserves the string-literal types so the
// derived ``MacroKind`` union stays accurate.
export const MACRO_KIND = Object.freeze({
  NGC: "ngc",
  MCODE: "mcode",
  /** A Python macro (``macros/<name>.py``, ``run(m)`` in its own process). */
  PY: "py",
} as const);

/** What a new ``.py`` macro starts with. */
export const PY_MACRO_TEMPLATE = `# A Python macro: run(m) runs in its own process; Stop and the E-stop end it.
#   m.mdi("G0 X10")          one MDI line, waits until done (machine ON)
#   m.hal.get(pin) / m.hal.set(pin, value)
#   m.heater("extruder", 210), m.temp("extruder"), m.state()
#   m.wait_until(lambda: ..., timeout=60), m.wait_pin(pin, True), m.sleep(1)
#   m.console("text"), print("text"), m.args (numbers it was started with)


def run(m):
    m.console("Hello from a Python macro")
`;

const STORE_ID = "macros";

/**
 * Wrapper around :func:`core/error-format.js` ``describeError`` that
 * keeps the legacy "Unknown error" fallback for any falsy input so
 * existing ``useConsoleStore().error(...)`` calls don't regress to
 * empty strings. The shared helper handles the same envelope shapes
 * (``error.body.error.message`` for compile-time validation,
 * ``error.body.detail`` for plain FastAPI ``HTTPException``,
 * ``error.message`` for everything else) so a future envelope shape
 * change lives in one place.
 */
// @intent:INT-0090 Pinia stores own client state and front the facades
function describeError(error: unknown): string {
  return describeErrorShared(error) || "Unknown error";
}

/**
 * Normalise ``""`` → ``"\n"``. FastAPI rejects a zero-byte
 * ``text/plain`` body with ``422`` so an empty editor would
 * otherwise fail to save. Mirrors the same escape the macros
 * dashboard already uses for macro files.
 */
// @intent:INT-0090 Pinia stores own client state and front the facades
function normalizeEmpty(body: string): string {
  return body.length === 0 ? "\n" : body;
}

/**
 * Translate the generated client's ``MacroListResponse.macros`` (the
 * shared file record + ``macro_name`` / ``macro_kind``) into
 * ``MacroEntry`` rows of ``kind``.
 */
// @intent:INT-0090 Pinia stores own client state and front the facades
function normalizeListEntries(response: MacroListResponse | null | undefined, kind: MacroKind): MacroEntry[] {
  const rows = Array.isArray(response?.macros) ? response.macros : [];
  const entries: MacroEntry[] = [];
  for (const row of rows) {
    const file = toFileEntry(row);
    if (file && row.macro_name) entries.push({ name: row.macro_name, kind, file });
  }
  return entries;
}

/**
 * Builder for the legacy ``{ staticDispatched, pythonSkipped }``
 * counter shape historically returned by ``runMacro`` /
 * ``runMacroOfKind``. Encoded as JSON in ``CommandResult.message``
 * so existing dashboard widgets that read the counters keep their
 * input — newer code should branch on ``result.failed`` instead.
 */
// @intent:INT-0090 Pinia stores own client state and front the facades
function counterPayload(dispatched: number, skipped: number): string {
  const counters: MacroRunCounters = {
    staticDispatched: dispatched,
    pythonSkipped: skipped,
  };
  return JSON.stringify(counters);
}

// @intent:INT-0090 Pinia stores own client state and front the facades
function failureFromLegacy(reason: string, commandId: string): CommandResult {
  return CommandResult.failure(reason, {
    commandId,
    statusCode: null,
  });
}

// @intent:INT-0090 Pinia stores own client state and front the facades
function failureFromError(error: unknown, commandId: string): CommandResult {
  return CommandResult.failure(describeError(error), {
    commandId,
    statusCode: errorStatus(error),
  });
}

export const useMacrosStore = defineStore(STORE_ID, () => {
  // --- reactive state ------------------------------------------ //

  /**
   * Per-kind listing refs. Each ``loadList(kind)`` writes into the
   * matching container only; the others stay populated. Mounting
   * order no longer matters — ``McodePanel`` mounting after
   * ``MacroPanel`` no longer empties the macro / ngc listings
   * (the original bug).
   *
   * Dashboard panels subscribe via ``storeToRefs(store)`` and
   * pick the right ref (or join ``ngcFiles`` + ``pyFiles``) directly.
   */
  // Shallow: rows are replaced as a whole, and a deep ref would
  // unwrap the ``FileEntry`` class's private fields.
  const ngcFiles: Ref<MacroEntry[]> = shallowRef([]);
  const mcodeFiles: Ref<MacroEntry[]> = shallowRef([]);
  const pyFiles: Ref<MacroEntry[]> = shallowRef([]);

  /**
   * Cache of fetched payloads. Keyed by ``<kind>:<name>`` so the
   * dashboard's "Run" path on ``macro`` rows doesn't collide with
   * the editor opening the same name under a different kind.
   */
  const contents: MacroContents = reactive({});

  /** UI flag — true while a list mutation / delete / save is in flight. */
  const isBusy: Ref<boolean> = ref(false);

  /** Last error surfaced by an action (or ``null``). */
  const lastError: Ref<string | null> = ref(null);

  /** Map of kind → listing ref. Localised so ``loadList(kind)``
   *  can dispatch via a single table lookup.
   */
  const listRefs: Record<MacroKind, Ref<MacroEntry[]>> = {
    ngc: ngcFiles,
    mcode: mcodeFiles,
    py: pyFiles,
  };

  // @intent:INT-0090 Pinia stores own client state and front the facades
  function listRefFor(kind: MacroKind): Ref<MacroEntry[]> {
    const target = listRefs[kind];
    if (!target) {
      throw new Error(
        `macros store: unknown kind ${JSON.stringify(kind)}`,
      );
    }
    return target;
  }

  // --- list / read (no CommandResult — these are reads) -------- //

  /**
   * Fetch the listing for a single ``kind``. Writes into the
   * matching per-kind container only — calling this repeatedly
   * with different kinds never empties the others.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function loadList(kind: MacroKind = MACRO_KIND.NGC): Promise<MacroEntry[]> {
    const target = listRefFor(kind);
    try {
      const response = await macrosFacade.list(kind);
      // Every row is tagged with its kind so the dashboard panels can
      // join the macro + ngc refs without losing the source.
      target.value = normalizeListEntries(response, kind);
      return target.value;
    } catch (error: unknown) {
      lastError.value = describeError(error);
      useConsoleStore().error(
        `Failed to list macros (${kind}): ${lastError.value}`,
      );
      return [];
    }
  }

  /**
   * Reload all three listings concurrently. The per-kind
   * containers stay isolated so this is safe even with mount /
   * unmount races on the dashboard.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function loadAll(): Promise<MacroEntry[]> {
    await Promise.all([
      loadList(MACRO_KIND.NGC),
      loadList(MACRO_KIND.MCODE),
      loadList(MACRO_KIND.PY),
    ]);
    return [
      ...ngcFiles.value,
      ...mcodeFiles.value,
      ...pyFiles.value,
    ];
  }

  /** Cache key for the contents map. */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  function cacheKey(kind: MacroKind, name: string): string {
    return `${kind}:${name}`;
  }

  /**
   * Fetch a macro's raw payload, cache it, and return the string.
   * ``null`` is returned when the fetch failed.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function readMacro(kind: MacroKind, name: string): Promise<string | null> {
    validateMacroKindName(kind, name);
    try {
      const text = await macrosFacade.read(name, kind);
      const payload =
        typeof text === "string" ? text : text == null ? "" : String(text);
      contents[cacheKey(kind, name)] = payload;
      return payload;
    } catch (error: unknown) {
      lastError.value = describeError(error);
      useConsoleStore().error(
        `Failed to read macro '${name}' (${kind}): ${lastError.value}`,
      );
      return null;
    }
  }

  /**
   * Cached lookup; falls back to a network fetch on miss. The
   * ``(kind, name)`` pair is the cache key so the same macro name
   * under different kinds does not collide.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function ensureMacroContent(kind: MacroKind, name: string): Promise<string | null> {
    const cached = contents[cacheKey(kind, name)];
    if (typeof cached === "string") return cached;
    return readMacro(kind, name);
  }

  // --- write / run (CommandResult surface) -------------------- //

  /**
   * Persist ``body`` to ``<kind>:<name>`` (creating or overwriting).
   * Refreshes the matching per-kind listing in place — the other
   * two listings stay warm. ``loadList`` would be a heavier
   * round-trip; the row we just wrote is already known.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function saveMacro(kind: MacroKind, name: string, body: string): Promise<CommandResult> {
    validateMacroKindName(kind, name);
    const safeBody = normalizeEmpty(body);
    isBusy.value = true;
    const result = await macrosFacade.write(name, safeBody, kind);
    if (result.failed) {
      lastError.value = describeError(result.failureReason);
      reportCommandFailure(`save macro ${kind}:${name}`, result);
    } else {
      contents[cacheKey(kind, name)] = safeBody;
      useConsoleStore().success(
        `Saved macro '${name}' (${kind}, ${safeBody.length} bytes).`,
      );
      const target = listRefFor(kind);
      const idx = target.value.findIndex((entry) => entry.name === name);
      const previous = idx === -1 ? null : target.value[idx].file;
      const fileName = kind === MACRO_KIND.MCODE ? name : `${name}.${kind}`;
      const row: MacroEntry = {
        name,
        kind,
        file: new FileEntry({
          name: previous?.name ?? fileName,
          path: previous?.path ?? fileName,
          sizeBytes: new Blob([safeBody]).size,
          modified: new Date().toISOString(),
        }),
      };
      // Replace the array (the list refs are shallow).
      target.value = idx === -1
        ? [...target.value, row]
        : target.value.map((entry, i) => (i === idx ? row : entry));
    }
    isBusy.value = false;
    return result;
  }

  /**
   * Remove a macro from disk and drop its cached content. The
   * matching per-kind listing is patched in place; the other two
   * listings stay warm.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function deleteMacro(kind: MacroKind, name: string): Promise<CommandResult> {
    validateMacroKindName(kind, name);
    isBusy.value = true;
    const result = await macrosFacade.remove(name, kind);
    if (result.failed) {
      lastError.value = describeError(result.failureReason);
      reportCommandFailure(`delete macro ${kind}:${name}`, result);
    } else {
      delete contents[cacheKey(kind, name)];
      useConsoleStore().success(`Deleted macro '${name}' (${kind}).`);
      const target = listRefFor(kind);
      target.value = target.value.filter((entry) => entry.name !== name);
    }
    isBusy.value = false;
    return result;
  }

  // --- execute ------------------------------------------------- //

  /** "Run" an ``.ngc`` macro (``runMacroOfKind``). */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function runMacro(name: string): Promise<CommandResult> {
    return runMacroOfKind(MACRO_KIND.NGC, name);
  }

  /**
   * Single-dispatch runner. ``.ngc`` and ``.py`` route through
   * the same backend endpoint:
   *
   *   * ``POST /api/v1/modules/macros/{name}/start?kind=py`` — the
   *     Python macro in its own process.
   *   * ``POST /api/v1/modules/macros/{name}/start?kind=ngc`` —
   *     the backend issues a single ``o<{name}> call`` MDI command
   *     so the controller switches to MDI mode and runs the NGC
   *     subroutine.
   *   * ``.mcode`` is rejected by the endpoint with a 400 — call
   *     the M-code from an ``.ngc`` or ``.py`` macro instead.
   *
   * E-Stop is guarded up front so the operator sees a friendly
   * console error before the backend has to send one. The
   * backend additionally guards against an E-Stop flipping
   * mid-dispatch.
   *
   * The success branch carries the historical counter shape
   * ``{staticDispatched: number, pythonSkipped: number}`` as a
   * JSON string on ``result.message`` so existing dashboard widgets
   * that read ``lastResult.value.staticDispatched`` keep their
   * input. New code should branch on ``result.failed``.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function runMacroOfKind(
    kind: MacroKind,
    name: string,
    args?: number[],
  ): Promise<CommandResult> {
    validateMacroKindName(kind, name);
    const consoleStore = useConsoleStore();

    const machine = useFacadeStore();
    // a Python macro may run in E-stop (pins, waiting); its m.mdi() refuses
    if (machine.isEstopActive && kind !== MACRO_KIND.PY) {
      const result = failureFromLegacy(
        "Cannot run macros while the machine is in E-Stop.",
        `start:${kind}:${name}`,
      );
      reportCommandFailure(`run macro ${kind}:${name}`, result);
      return result;
    }

    if (kind === MACRO_KIND.MCODE) {
      const result = failureFromLegacy(
        `Running ${kind} files from the UI is not supported — call it from an .ngc or .py macro.`,
        `start:${kind}:${name}`,
      );
      reportCommandFailure(`run macro ${kind}:${name}`, result);
      return result;
    }

    isBusy.value = true;
    consoleStore.info(
      `Dispatching ${kind} macro '${name}' via the backend start endpoint.`,
    );
    const result = await macrosFacade.start(name, kind, args);
    if (result.failed) {
      lastError.value = describeError(result.failureReason);
      reportCommandFailure(`run macro ${kind}:${name}`, result);
      isBusy.value = false;
      return result;
    }
    consoleStore.success(`Macro '${name}' (${kind}) dispatched.`);
    const success = CommandResult.success({
      commandId: `start:${kind}:${name}`,
      message: counterPayload(1, 0),
    });
    isBusy.value = false;
    return success;
  }

  /** Stop the running Python macro (and a move it started). */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function stopMacro(name: string): Promise<CommandResult> {
    const result = await macrosFacade.stop(name);
    if (result.failed) {
      reportCommandFailure(`stop macro ${name}`, result);
    } else {
      useConsoleStore().warning(`Macro '${name}' stopped.`);
    }
    return result;
  }

  // --- public surface ------------------------------------------ //

  return {
    MACRO_KIND,
    ngcFiles,
    mcodeFiles,
    pyFiles,
    stopMacro,
    contents,
    isBusy,
    lastError,
    loadList,
    loadAll,
    readMacro,
    ensureMacroContent,
    saveMacro,
    deleteMacro,
    runMacro,
    runMacroOfKind,
  };
});

export default useMacrosStore;