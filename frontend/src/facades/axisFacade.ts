// Axis facade. Home + axis-settings commands. Runtime data
// (positions, status) still flows through ``stores/machine.js`` —
// this facade owns the write surface only.

import { ModulesAxisService } from "../../generated/api/services/ModulesAxisService";
import { CommandResult } from "../entities";
import { describeError, errorStatus } from "../core/error-format";

// @intent:INT-0463 Axis facade. Home + axis-settings commands. Runtime data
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

// @intent:INT-0463 Axis facade. Home + axis-settings commands. Runtime data
async function home(axis: "x" | "y" | "z" | "all"): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesAxisService.homeAxis({ axis }),
    `home:${axis}`,
  );
}

// @intent:INT-0463 Axis facade. Home + axis-settings commands. Runtime data
async function updateSettings(
  multiplier: number,
  absoluteSpeedLimit: number,
): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesAxisService.axisSettings({
      multiplier,
      absolute_speed_limit: absoluteSpeedLimit,
    }),
    "axis-settings",
  );
}

export const axisFacade = Object.freeze({
  home,
  updateSettings,
});

export default axisFacade;
