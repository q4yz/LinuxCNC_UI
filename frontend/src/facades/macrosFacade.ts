// Macros facade.

import { ModulesMacrosService } from "../../generated/api/index";
import { CommandResult } from "../entities/common/CommandResult";
import { describeError, errorStatus } from "../core/error-format";
import type { MacroListResponse } from "../../generated/api/models/MacroListResponse";
import type { MacroKind } from "../stores/macrosTypes";

// @intent:INT-0470 Macros facade
async function _commandResultFrom(
  promise: Promise<unknown>,
  commandId: string,
): Promise<CommandResult> {
  try {
    await promise;
    return CommandResult.success({ commandId });
  } catch (err: unknown) {
    return CommandResult.failure(describeError(err), {
      commandId,
      statusCode: errorStatus(err),
    });
  }
}

// @intent:INT-0470 Macros facade
async function list(kind: MacroKind): Promise<MacroListResponse> {
  return ModulesMacrosService.listMacros(kind);
}

/**
 * Unwrap the generated client's loose ``any`` response from
 * ``readMacro``. The wire returns the macro body as ``text/plain``,
 * which the codegen types as ``any``; we narrow to ``string``.
 */
// @intent:INT-0470 Macros facade
function unwrapReadResponse(value: unknown): string {
  if (typeof value === "string") return value;
  if (value == null) return "";
  return String(value);
}

// @intent:INT-0470 Macros facade
async function read(name: string, kind: MacroKind): Promise<string> {
  return unwrapReadResponse(await ModulesMacrosService.readMacro(name, kind));
}

// @intent:INT-0470 Macros facade
async function write(
  name: string,
  content: string,
  kind: MacroKind,
): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMacrosService.writeMacro(name, content, kind),
    `write:${kind}:${name}`,
  );
}

// @intent:INT-0470 Macros facade
async function remove(
  name: string,
  kind: MacroKind,
): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMacrosService.deleteMacro(name, kind),
    `delete:${kind}:${name}`,
  );
}

/**
 * Dispatch the macro via the unified ``startMacro`` endpoint
 * (``POST /api/v1/modules/macros/{name}/start?kind=macro|ngc``).
 * ``.mcode`` is rejected by the endpoint with 400 — the store
 * surfaces that via ``reportCommandFailure``. ``args`` become the
 * positional parameters (``#1``, ``#2``, ...) of an ``.ngc``
 * subroutine call; the backend rejects them for any other kind.
 */
// @intent:INT-0470 Macros facade
async function start(
  name: string,
  kind: MacroKind,
  args?: number[],
): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMacrosService.startMacro(name, kind, args && args.length ? args : undefined),
    `start:${kind}:${name}`,
  );
}

/** Stop the running Python macro (``POST /api/v1/modules/macros/{name}/stop``). */
// @intent:INT-0470 Macros facade
async function stop(name: string): Promise<CommandResult> {
  return _commandResultFrom(ModulesMacrosService.stopMacro(name), `stop:${name}`);
}

/** A macro's text through the JSON content endpoint (the editor's). */
// @intent:INT-0470 Macros facade
async function readContent(name: string, kind: MacroKind): Promise<string> {
  return (await ModulesMacrosService.readMacroContent(name, kind))?.content ?? "";
}

// @intent:INT-0470 Macros facade
async function writeContent(name: string, content: string, kind: MacroKind): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMacrosService.writeMacroContent(name, { content }, kind),
    `write-content:${kind}:${name}`,
  );
}

export const macrosFacade = Object.freeze({
  list,
  read,
  readContent,
  write,
  writeContent,
  remove,
  start,
  stop,
});

export default macrosFacade;