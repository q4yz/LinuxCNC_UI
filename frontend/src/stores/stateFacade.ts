// State Facade store.
//
// Exposes raw LinuxCNC integers (``task_state``, ``interp_state``,
// ``estop``) plus a clean string-based ``systemState`` getter so
// the frontend never does integer math against the wire
// protocol. ``updateStatus`` is the single sanctioned entry point
// for telemetry — called by the servo-thread store on every
// ``full_state`` / ``delta`` update. See ``.agent/STATE.md`` § 6.
//
// The runtime split: the high-frequency 10 Hz WebSocket telemetry
// lives in ``stores/servoThread.js`` (the "servo thread"); the 1 Hz
// REST snapshot lives in ``stores/baseThread.js`` (the "base
// thread"). This facade is the consumer surface for both — any
// widget that just needs "what's the machine doing?" reads from
// here and never touches the transport details.

import { defineStore } from "pinia";

// Raw LinuxCNC integer constants. Mirrors
// ``hardware/linuxcnc_mock.py``. Frozen so a component cannot
// silently desynchronise from the backend.
export const TASK_STATE = Object.freeze({
  ESTOP: 1,
  ESTOP_RESET: 2,
  OFF: 3,
  ON: 4,
});

/** LinuxCNC task modes (``linuxcnc.MODE_*``). */
export const TASK_MODE = Object.freeze({
  MANUAL: 1,
  AUTO: 2,
  MDI: 3,
});

export const INTERP_STATE = Object.freeze({
  IDLE: 1,
  READING: 2,
  PAUSED: 3,
  WAITING: 4,
});

// Frontend state enum the UI uses instead of raw integers.
// ``Object.freeze`` keeps the table immutable at runtime.
export const SystemState = Object.freeze({
  OFFLINE: "Offline",
  UPDATING: "Updating",
  ESTOP: "Estop",
  POWER_OFF: "PowerOff",
  IDLE: "Idle",
  // A program is loaded into the interpreter (``stat.file`` set)
  // but the interpreter is still ``INTERP_IDLE``. Mirrors LinuxCNC's
  // implicit "loaded but not running" state — the operator has a
  // chance to verify the file before pressing Start.
  LOADED: "Loaded",
  RUNNING: "Running",
  // MDI / a UI routine (homing, Z tilt, bed mesh, macros) is moving the
  // machine — no program runs, so the program card stays as it is.
  BUSY: "Busy",
  PAUSED: "Paused",
  FAILURE: "Failure",
});

// Raw telemetry payload shape. ``task_state`` / ``interp_state`` are
// declared as ``number`` rather than the narrow ``1|2|3|4`` union so
// the ``systemState`` getter can write a single comparison chain
// without TypeScript flagging cross-branch equality checks as
// "unintentional" (``1`` and ``3`` would never overlap, etc.).
interface RawStatus {
  task_state: number;
  estop: number;
  task_mode: number;
  interp_state: number;
  file: string;
  current_line: number;
  total_lines: number;
  /** A print job runs: Start .. the program ended, homing / levelling included. */
  job_active?: boolean;
}

// Safe default payload for the initial render before the first
// telemetry frame arrives. ``ESTOP`` is the safest default: the UI
// must never claim the machine is idle or running when we have no
// data.
const DEFAULT_RAW_STATUS: RawStatus = Object.freeze({
  task_state: TASK_STATE.ESTOP,
  estop: 1,
  task_mode: 1,
  interp_state: INTERP_STATE.IDLE,
  file: "",
  current_line: 0,
  total_lines: 0,
});

// Sanity-check the constants at module load. A future refactor that
// renames or reorders them would silently disagree with the
// backend — this guard fails fast instead.
(function validateConstants() {
  const taskValues: number[] = Object.values(TASK_STATE);
  const expectedTask: number[] = [1, 2, 3, 4];
  if (
    taskValues.length !== expectedTask.length ||
    !expectedTask.every((v) => taskValues.includes(v))
  ) {
    // eslint-disable-next-line no-console
    console.warn(
      "[machineStore] TASK_STATE values drifted from the backend contract",
      TASK_STATE,
    );
  }
  const interpValues: number[] = Object.values(INTERP_STATE);
  const expectedInterp: number[] = [1, 2, 3, 4];
  if (
    interpValues.length !== expectedInterp.length ||
    !expectedInterp.every((v) => interpValues.includes(v))
  ) {
    // eslint-disable-next-line no-console
    console.warn(
      "[machineStore] INTERP_STATE values drifted from the backend contract",
      INTERP_STATE,
    );
  }
})();

// ---------------------------------------------------------------------- //
// Pinia store                                                            //
// ---------------------------------------------------------------------- //

export const useMachineStore = defineStore("machineStore", {
  state: () => ({
    // 'disconnected' | 'connecting' | 'connected' — mirrors the
    // machine module's WebSocket lifecycle so the facade can short-
    // circuit to ``Offline`` when no telemetry is flowing.
    connectionStatus: "disconnected",
    // Whether the backend is in the middle of a configuration update
    // (``status: "updating"``). The widget hides progress during an
    // update so the operator does not panic over a frozen bar.
    isUpdating: false,
    // Raw telemetry payload. ``systemState`` is for state-based UI;
    // advanced / diagnostic panels can read the integers here.
    status: { ...DEFAULT_RAW_STATUS } as RawStatus,
  }),

  getters: {
    /**
     * String-based machine state facade. Components that only need
     * "what is the machine doing right now?" should always go
     * through this getter. Priority (highest wins):
     * Offline → Updating → Estop → PowerOff → Paused → Running
     * → Idle → Failure.
     */
    // @intent:INT-0090 Pinia stores own client state and front the facades
    systemState(state) {
      if (state.connectionStatus !== "connected") return SystemState.OFFLINE;
      if (state.isUpdating) return SystemState.UPDATING;

      const raw = state.status;

      if (raw.task_state === TASK_STATE.ESTOP || raw.estop === 1) {
        return SystemState.ESTOP;
      }

      if (
        raw.task_state === TASK_STATE.ESTOP_RESET ||
        raw.task_state === TASK_STATE.OFF
      ) {
        return SystemState.POWER_OFF;
      }

      if (raw.task_state === TASK_STATE.ON) {
        if (raw.interp_state === INTERP_STATE.PAUSED) {
          return SystemState.PAUSED;
        }
        // A print job: Running from Start until the program has ended —
        // its homing and levelling (MDI, short idle gaps) included, so the
        // state does not hop Busy -> Idle -> Running (backend JobTracker).
        if (raw.job_active) {
          return SystemState.RUNNING;
        }
        if (
          raw.interp_state === INTERP_STATE.READING ||
          raw.interp_state === INTERP_STATE.WAITING
        ) {
          // A program runs in AUTO mode only; MDI lines (sent one by
          // one by the routines) briefly run the interpreter too.
          return raw.task_mode === TASK_MODE.AUTO ? SystemState.RUNNING : SystemState.BUSY;
        }
        // Loaded but not yet running: the interpreter is idle
        // while a file is selected. This is the canonical LinuxCNC
        // "loaded" state — the dashboard renders the new "Loaded"
        // branch with a dedicated Start button.
        if (raw.file && raw.interp_state === INTERP_STATE.IDLE) {
          return SystemState.LOADED;
        }
        return SystemState.IDLE;
      }

      return SystemState.FAILURE;
    },

    /**
     * Print progress as a 0–100 percentage. Returns 0 when the
     * backend has not reported ``total_lines`` for the current
     * program, when ``total_lines`` is 0, or when ``current_line``
     * is negative (a stale frame). The value is clamped at 100 so a
     * "near end" run cannot display >100%.
     */
    // @intent:INT-0090 Pinia stores own client state and front the facades
    printProgress(state) {
      const total = Number(state.status.total_lines);
      const current = Number(state.status.current_line);
      if (!Number.isFinite(total) || total <= 0) return 0;
      if (!Number.isFinite(current) || current < 0) return 0;
      return Math.min(100, (current / total) * 100);
    },

    /**
     * Explicit boolean for safety-critical UI blocks. Kept as a
     * separate getter so a guard clause can short-circuit without
     * a string compare against ``SystemState.ESTOP``.
     */
    // @intent:INT-0090 Pinia stores own client state and front the facades
    isEstopActive(state) {
      return (
        state.status.estop === 1 ||
        state.status.task_state === TASK_STATE.ESTOP
      );
    },
  },

  actions: {
    /**
     * Receive a fresh payload from the transport layer. The shape
     * mirrors what the backend's WebSocket stream emits; this action
     * is the only sanctioned way to mutate the raw state so the
     * facade never goes out of sync with the module store.
     *
     * @param {{ connectionStatus?: string, isUpdating?: boolean, status?: object }} newPayload
     */
    updateStatus(newPayload: {
      connectionStatus?: string;
      isUpdating?: boolean;
      status?: Partial<RawStatus>;
    }): void {
      if (!newPayload || typeof newPayload !== "object") return;
      if (typeof newPayload.connectionStatus === "string") {
        this.connectionStatus = newPayload.connectionStatus;
      }
      if (typeof newPayload.isUpdating === "boolean") {
        this.isUpdating = newPayload.isUpdating;
      }
      if (newPayload.status && typeof newPayload.status === "object") {
        // Replace rather than merge so a stale key does not linger
        // between full-state updates.
        this.status = { ...DEFAULT_RAW_STATUS, ...newPayload.status };
      }
    },
  },
});

export default useMachineStore;