// Machine lifecycle facade — LinuxCNC session control via the
// always-up system service (:8001).

import { SystemMachineLifecycleService } from "../../generated/api/services/SystemMachineLifecycleService";
import { describeError, errorStatus } from "../core/error-format";

/** Session state reported by the system service. */
export type MachineSessionState = "stopped" | "starting" | "running" | "stopping";

export interface MachineStatus {
  /** Absent on a system service older than the state field. */
  state?: MachineSessionState;
  running: boolean;
  /**
   * ``ui``: the session runs one of this UI's machine INIs (and so its
   * machine backend); ``external``: LinuxCNC started elsewhere with
   * another INI — this UI cannot talk to it. ``null`` when stopped.
   */
  owner?: "ui" | "external" | null;
  /** INI the running session was started with, if readable. */
  running_ini?: string | null;
  pids: number[];
  /** Deprecated alias of ``default_machine`` (generated-model compat). */
  machine_name: string | null;
  default_machine: string | null;
  ini_path: string | null;
  ini_exists: boolean;
  started_pid?: number | null;
}

export interface MachineConsoleLog {
  path: string;
  exists: boolean;
  log: string;
}

/**
 * The call's result; a failure becomes ``Error(detail)`` with ``status``
 * (the HTTP status, 0 when the system service did not answer) so callers
 * can special-case 404 / 409 and show the backend's reason.
 */
// @intent:INT-0467 Machine lifecycle facade
async function lifecycle<T>(call: () => Promise<unknown>): Promise<T> {
  try {
    return (await call()) as T;
  } catch (err: unknown) {
    const status = errorStatus(err);
    const message = status === null
      ? `Machine lifecycle request failed: ${err instanceof Error ? err.message : String(err)}`
      : describeError(err);
    throw Object.assign(new Error(message), { status: status ?? 0 });
  }
}

export const machineLifecycleFacade = {
  getStatus: (): Promise<MachineStatus> =>
    lifecycle(() => SystemMachineLifecycleService.getMachineSessionStatus()),

  startMachine: (machine?: string): Promise<MachineStatus> =>
    lifecycle(() => SystemMachineLifecycleService.startMachineSession(machine ? { machine } : {})),

  setDefaultMachine: (machine: string): Promise<MachineStatus> =>
    lifecycle(() => SystemMachineLifecycleService.setDefaultMachine({ machine })),

  stopMachine: (): Promise<MachineStatus> =>
    lifecycle(() => SystemMachineLifecycleService.stopMachineSession()),

  getConsoleLog: (lines = 200): Promise<MachineConsoleLog> =>
    lifecycle(() => SystemMachineLifecycleService.getMachineConsoleLog(lines)),
};

export default machineLifecycleFacade;
