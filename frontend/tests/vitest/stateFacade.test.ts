import { describe, it, expect, beforeEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import {
  useMachineStore,
  TASK_STATE,
  TASK_MODE,
  INTERP_STATE,
  SystemState,
} from '../../src/stores/stateFacade';

describe('stateFacade (Pinia state machine)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('initializes as Offline with ESTOP active and 0% progress', () => {
    const store = useMachineStore();
    expect(store.connectionStatus).toBe('disconnected');
    expect(store.systemState).toBe(SystemState.OFFLINE);
    expect(store.isEstopActive).toBe(true);
    expect(store.printProgress).toBe(0);
  });

  it('enforces the full systemState priority chain', () => {
    const store = useMachineStore();

    // 1. Offline beats Updating and Estop
    store.updateStatus({
      connectionStatus: 'disconnected',
      isUpdating: true,
      status: { task_state: TASK_STATE.ESTOP, estop: 1 },
    });
    expect(store.systemState).toBe(SystemState.OFFLINE);

    // 2. Updating beats Estop when connected
    store.updateStatus({
      connectionStatus: 'connected',
      isUpdating: true,
      status: { task_state: TASK_STATE.ESTOP, estop: 1 },
    });
    expect(store.systemState).toBe(SystemState.UPDATING);

    // 3. Estop beats PowerOff/ON (via estop === 1 even if task_state === ON)
    store.updateStatus({
      connectionStatus: 'connected',
      isUpdating: false,
      status: { task_state: TASK_STATE.ON, estop: 1 },
    });
    expect(store.systemState).toBe(SystemState.ESTOP);

    // 4. Estop via task_state === ESTOP even if estop === 0
    store.updateStatus({
      connectionStatus: 'connected',
      status: { task_state: TASK_STATE.ESTOP, estop: 0 },
    });
    expect(store.systemState).toBe(SystemState.ESTOP);

    // 5. PowerOff for ESTOP_RESET and OFF
    store.updateStatus({
      connectionStatus: 'connected',
      status: { task_state: TASK_STATE.ESTOP_RESET, estop: 0 },
    });
    expect(store.systemState).toBe(SystemState.POWER_OFF);

    store.updateStatus({
      connectionStatus: 'connected',
      status: { task_state: TASK_STATE.OFF, estop: 0 },
    });
    expect(store.systemState).toBe(SystemState.POWER_OFF);

    // 6. Paused beats job_active === true
    store.updateStatus({
      connectionStatus: 'connected',
      status: {
        task_state: TASK_STATE.ON,
        estop: 0,
        interp_state: INTERP_STATE.PAUSED,
        job_active: true,
        task_mode: TASK_MODE.AUTO,
      },
    });
    expect(store.systemState).toBe(SystemState.PAUSED);

    // 7. job_active === true -> Running even in MDI + IDLE
    store.updateStatus({
      connectionStatus: 'connected',
      status: {
        task_state: TASK_STATE.ON,
        estop: 0,
        interp_state: INTERP_STATE.IDLE,
        job_active: true,
        task_mode: TASK_MODE.MDI,
      },
    });
    expect(store.systemState).toBe(SystemState.RUNNING);

    // 8. AUTO + READING/WAITING -> Running; MDI/MANUAL + READING/WAITING -> Busy
    for (const interp of [INTERP_STATE.READING, INTERP_STATE.WAITING]) {
      store.updateStatus({
        connectionStatus: 'connected',
        status: {
          task_state: TASK_STATE.ON,
          estop: 0,
          interp_state: interp,
          task_mode: TASK_MODE.AUTO,
          job_active: false,
        },
      });
      expect(store.systemState).toBe(SystemState.RUNNING);

      store.updateStatus({
        connectionStatus: 'connected',
        status: {
          task_state: TASK_STATE.ON,
          estop: 0,
          interp_state: interp,
          task_mode: TASK_MODE.MDI,
          job_active: false,
        },
      });
      expect(store.systemState).toBe(SystemState.BUSY);
    }

    // 9. Loaded when file is non-empty and interp is IDLE
    store.updateStatus({
      connectionStatus: 'connected',
      status: {
        task_state: TASK_STATE.ON,
        estop: 0,
        interp_state: INTERP_STATE.IDLE,
        file: 'part.ngc',
      },
    });
    expect(store.systemState).toBe(SystemState.LOADED);

    // 10. Idle when ON, no file, interp IDLE
    store.updateStatus({
      connectionStatus: 'connected',
      status: {
        task_state: TASK_STATE.ON,
        estop: 0,
        interp_state: INTERP_STATE.IDLE,
        file: '',
      },
    });
    expect(store.systemState).toBe(SystemState.IDLE);

    // 11. Failure for unknown task_state
    store.updateStatus({
      connectionStatus: 'connected',
      status: {
        task_state: 99,
        estop: 0,
      },
    });
    expect(store.systemState).toBe(SystemState.FAILURE);
  });

  it('clamps printProgress cleanly on edge and non-finite inputs', () => {
    const store = useMachineStore();

    store.updateStatus({ status: { current_line: 0, total_lines: 0 } });
    expect(store.printProgress).toBe(0);

    store.updateStatus({ status: { current_line: 10, total_lines: 0 } });
    expect(store.printProgress).toBe(0);

    store.updateStatus({ status: { current_line: -5, total_lines: 100 } });
    expect(store.printProgress).toBe(0);

    store.updateStatus({ status: { current_line: 25, total_lines: 100 } });
    expect(store.printProgress).toBe(25);

    store.updateStatus({ status: { current_line: 150, total_lines: 100 } });
    expect(store.printProgress).toBe(100);

    store.updateStatus({ status: { current_line: Number.NaN, total_lines: 100 } });
    expect(store.printProgress).toBe(0);

    store.updateStatus({ status: { current_line: 10, total_lines: Number.POSITIVE_INFINITY } });
    expect(store.printProgress).toBe(0);
  });

  it('isEstopActive reflects estop or task_state === ESTOP regardless of connectionStatus', () => {
    const store = useMachineStore();
    store.updateStatus({
      connectionStatus: 'disconnected',
      status: { task_state: TASK_STATE.ON, estop: 0 },
    });
    expect(store.isEstopActive).toBe(false);

    store.updateStatus({
      connectionStatus: 'disconnected',
      status: { task_state: TASK_STATE.ON, estop: 1 },
    });
    expect(store.isEstopActive).toBe(true);

    store.updateStatus({
      connectionStatus: 'connected',
      status: { task_state: TASK_STATE.ESTOP, estop: 0 },
    });
    expect(store.isEstopActive).toBe(true);
  });

  it('updateStatus replaces status from DEFAULT_RAW_STATUS and ignores null payloads', () => {
    const store = useMachineStore();
    store.updateStatus({
      connectionStatus: 'connected',
      status: { task_state: TASK_STATE.ON, estop: 0, file: 'benchy.ngc' },
    });
    expect(store.status.file).toBe('benchy.ngc');
    expect(store.isEstopActive).toBe(false);

    // Null/undefined payload is a no-op
    store.updateStatus(null);
    store.updateStatus(undefined);
    expect(store.status.file).toBe('benchy.ngc');

    // Omitted fields revert to DEFAULT_RAW_STATUS (file -> "", estop -> 1)
    store.updateStatus({ status: { task_state: TASK_STATE.ON } });
    expect(store.status.file).toBe('');
    expect(store.status.estop).toBe(1);
    expect(store.isEstopActive).toBe(true);
  });
});
