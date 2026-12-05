import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { CommandResult } from '../../src/entities/common/CommandResult';
import { ServoThreadState } from '../../src/entities/servoThread/Telemetry';

const storeMocks = vi.hoisted(() => ({
  servoThreadFacade: {
    send: vi.fn(),
    jogContinuous: vi.fn(),
    jogStop: vi.fn(),
  },
  axisFacade: {
    updateAxisSettings: vi.fn(),
  },
  machineStateFacade: {
    setState: vi.fn(),
    activateEstop: vi.fn(),
    setMode: vi.fn(),
    sendMdi: vi.fn(),
    setHomeAxis: vi.fn(),
  },
  mcuFacade: {
    resetMcus: vi.fn(),
  },
  progressFacade: {
    loadProgram: vi.fn(),
    runProgram: vi.fn(),
    pauseProgram: vi.fn(),
    resumeProgram: vi.fn(),
    pauseInspect: vi.fn(),
    stopProgram: vi.fn(),
    unloadProgram: vi.fn(),
  },
  baseThreadFacade: {
    fetchSnapshot: vi.fn(),
    fetchStatic: vi.fn(),
    resetStatic: vi.fn(),
  },
  checkMachineOnline: vi.fn(),
  macrosFacade: {
    list: vi.fn(),
    read: vi.fn(),
    write: vi.fn(),
    remove: vi.fn(),
    start: vi.fn(),
    stop: vi.fn(),
  },
}));

vi.mock('../../src/facades/servoThreadFacade', () => ({
  servoThreadFacade: storeMocks.servoThreadFacade,
  default: storeMocks.servoThreadFacade,
}));
vi.mock('../../src/facades/axisFacade', () => ({
  axisFacade: storeMocks.axisFacade,
  default: storeMocks.axisFacade,
}));
vi.mock('../../src/facades/machineStateFacade', () => ({
  machineStateFacade: storeMocks.machineStateFacade,
  default: storeMocks.machineStateFacade,
}));
vi.mock('../../src/facades/mcuFacade', () => ({
  mcuFacade: storeMocks.mcuFacade,
  default: storeMocks.mcuFacade,
}));
vi.mock('../../src/facades/progressFacade', () => ({
  progressFacade: storeMocks.progressFacade,
  default: storeMocks.progressFacade,
}));
vi.mock('../../src/facades/baseThreadFacade', () => ({
  baseThreadFacade: storeMocks.baseThreadFacade,
  default: storeMocks.baseThreadFacade,
}));
vi.mock('../../src/composables/useMachineOnline', () => ({
  useMachineOnline: () => ({ checkMachineOnline: storeMocks.checkMachineOnline }),
}));
vi.mock('../../src/facades/macrosFacade', () => ({
  macrosFacade: storeMocks.macrosFacade,
  default: storeMocks.macrosFacade,
}));

import { useMachineStore, DEFAULT_JOG_VELOCITY } from '../../src/stores/machine';
import { useServoThreadStore } from '../../src/stores/servoThread';
import {
  useBaseThreadStore,
  AxisState,
  McuState,
  ProgramProgress,
  ReadingSet,
  ToolList,
  SpeedOverride,
} from '../../src/stores/baseThread';
import { useMacrosStore, MACRO_KIND } from '../../src/stores/macrosStore';
import { useMachineStore as useFacadeStore, TASK_STATE } from '../../src/stores/stateFacade';

describe('stores/machine.ts (Pinia runtime)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('derives DRO, machineStateText, and isLoaded from servoThread telemetry', () => {
    const servo = useServoThreadStore();
    const machine = useMachineStore();

    servo.setFullState(
      new ServoThreadState({
        task_state: 4,
        estop: 0,
        interp_state: 1,
        file: 'widget.ngc',
        position: [12.3456, -4.5, 0.25, 0, 0, 0, 0, 0, 0],
        relative_position: [12.3456, -4.5, 0.25, 0, 0, 0, 0, 0, 0],
        g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
        g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
      }),
    );

    expect(machine.droX).toBe('12.346');
    expect(machine.droY).toBe('-4.500');
    expect(machine.droZ).toBe('0.250');
    expect(machine.isMachineOn).toBe(true);
    expect(machine.machineStateText).toBe('ON');
    expect(machine.isLoaded).toBe(true);
  });

  it('blocks togglePower when ESTOP is active and validates setPosition / loadProgram inputs', async () => {
    const servo = useServoThreadStore();
    const machine = useMachineStore();

    // Default state has estop=1, task_state=1 -> togglePower must refuse without calling facade
    const powerRes = await machine.togglePower();
    expect(powerRes.failed).toBe(true);
    expect(powerRes.failureReason).toContain('ESTOP');
    expect(storeMocks.machineStateFacade.setState).not.toHaveBeenCalled();

    // Clear ESTOP -> togglePower sends 'on'
    servo.setFullState(new ServoThreadState({ task_state: 3, estop: 0 }));
    storeMocks.machineStateFacade.setState.mockResolvedValue(CommandResult.success({ commandId: 'set-state:on' }));
    const onRes = await machine.togglePower();
    expect(onRes.ok).toBe(true);
    expect(storeMocks.machineStateFacade.setState).toHaveBeenCalledWith('on');

    // Invalid axis index rejected locally
    const badAxis = await machine.setPosition(99, 10);
    expect(badAxis.failed).toBe(true);
    expect(storeMocks.machineStateFacade.sendMdi).not.toHaveBeenCalled();

    // Valid axis index formats G10 L20 P0 X12.5
    storeMocks.machineStateFacade.sendMdi.mockResolvedValue(CommandResult.success({ commandId: 'mdi' }));
    const goodAxis = await machine.setPosition(0, 12.5);
    expect(goodAxis.ok).toBe(true);
    expect(storeMocks.machineStateFacade.sendMdi).toHaveBeenCalledWith('G10 L20 P0 X12.5');

    // Empty filename rejected locally
    const emptyLoad = await machine.loadProgram('');
    expect(emptyLoad.failed).toBe(true);
    expect(storeMocks.progressFacade.loadProgram).not.toHaveBeenCalled();

    // jogContinuous falls back to DEFAULT_JOG_VELOCITY on non-finite velocity
    machine.jogContinuous(0, Number.NaN);
    expect(storeMocks.servoThreadFacade.jogContinuous).toHaveBeenCalledWith(0, DEFAULT_JOG_VELOCITY, 250);
  });
});

describe('stores/baseThread.ts (Pinia runtime)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  const makeSnapshot = () => ({
    progress: new ProgramProgress({ currentLine: 25, motionLine: 25, totalLines: 100 }),
    readings: new ReadingSet([]),
    toolList: new ToolList([]),
    speedOverride: new SpeedOverride({ feedOverride: 1.0 }),
    io: { inputs: {}, outputs: {} },
    leds: [],
    timestamp: 123456,
  });

  it('refreshes snapshot, preserves static axes/mcus, and probes online state on failure', async () => {
    const store = useBaseThreadStore();

    storeMocks.baseThreadFacade.fetchStatic.mockResolvedValue({
      axes: {
        x: new AxisState({ maxVelocity: 300 }),
        y: new AxisState({ maxVelocity: 450 }),
      },
      mcus: {
        main: new McuState({ resettable: true }),
      },
    });
    storeMocks.baseThreadFacade.fetchSnapshot.mockResolvedValueOnce(makeSnapshot());

    vi.useFakeTimers();
    store.start();
    // Second start() is idempotent
    store.start();

    await vi.waitFor(() => {
      expect(store.connectionStatus).toBe('connected');
    });
    expect(store.maxAxisVelocity).toBe(450);
    expect(store.hasResettableMcu).toBe(true);
    expect(store.progressFraction).toBeCloseTo(25, 4);

    // Next poll fails -> sets status to error and calls checkMachineOnline()
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    storeMocks.baseThreadFacade.fetchSnapshot.mockRejectedValueOnce(new Error('timeout'));
    await vi.advanceTimersByTimeAsync(1000);
    expect(store.connectionStatus).toBe('error');
    expect(storeMocks.checkMachineOnline).toHaveBeenCalledTimes(1);
    errSpy.mockRestore();

    store.stop();
    expect(store.connectionStatus).toBe('disconnected');
    const callCountAfterStop = storeMocks.baseThreadFacade.fetchSnapshot.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3000);
    expect(storeMocks.baseThreadFacade.fetchSnapshot).toHaveBeenCalledTimes(callCountAfterStop);
  });
});

describe('stores/macrosStore.ts (Pinia runtime)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('isolates per-kind lists and caches macro content per kind:name', async () => {
    const store = useMacrosStore();

    storeMocks.macrosFacade.list
      .mockResolvedValueOnce({
        macros: [{ name: 'home.ngc', macro_name: 'home.ngc', path: 'home.ngc', size_bytes: 10 }],
      })
      .mockResolvedValueOnce({
        macros: [{ name: 'home.py', macro_name: 'home.py', path: 'home.py', size_bytes: 20 }],
      });

    await store.loadList(MACRO_KIND.NGC);
    await store.loadList(MACRO_KIND.PY);
    expect(store.ngcFiles.map((f) => f.name)).toEqual(['home.ngc']);
    expect(store.pyFiles.map((f) => f.name)).toEqual(['home.py']);
    expect(store.mcodeFiles).toEqual([]);

    storeMocks.macrosFacade.read.mockResolvedValueOnce('G28\n');
    const first = await store.ensureMacroContent(MACRO_KIND.NGC, 'home.ngc');
    const second = await store.ensureMacroContent(MACRO_KIND.NGC, 'home.ngc');
    expect(first).toBe('G28\n');
    expect(second).toBe('G28\n');
    expect(storeMocks.macrosFacade.read).toHaveBeenCalledTimes(1);
  });

  it('enforces E-Stop guard on NGC macros while allowing PY macros and rejecting MCODE runs', async () => {
    const store = useMacrosStore();
    const facade = useFacadeStore();

    // Machine starts in E-Stop by default
    expect(facade.isEstopActive).toBe(true);

    const ngcBlocked = await store.runMacroOfKind(MACRO_KIND.NGC, 'probe.ngc');
    expect(ngcBlocked.failed).toBe(true);
    expect(ngcBlocked.failureReason).toContain('E-Stop');
    expect(storeMocks.macrosFacade.start).not.toHaveBeenCalled();

    // Python macros ARE permitted during E-Stop
    storeMocks.macrosFacade.start.mockResolvedValueOnce(
      CommandResult.success({ commandId: 'start:py:diag.py', message: 'ok' }),
    );
    const pyAllowed = await store.runMacroOfKind(MACRO_KIND.PY, 'diag.py');
    expect(pyAllowed.ok).toBe(true);
    expect(storeMocks.macrosFacade.start).toHaveBeenCalledWith('diag.py', MACRO_KIND.PY, undefined);

    // Clear E-Stop: mcode still rejected, ngc succeeds
    facade.updateStatus({
      connectionStatus: 'connected',
      status: { task_state: TASK_STATE.ON, estop: 0 },
    });
    const mcodeBlocked = await store.runMacroOfKind(MACRO_KIND.MCODE, 'M101');
    expect(mcodeBlocked.failed).toBe(true);
    expect(mcodeBlocked.failureReason).toContain('mcode');

    storeMocks.macrosFacade.start.mockResolvedValueOnce(
      CommandResult.success({ commandId: 'start:ngc:probe.ngc', message: 'ok' }),
    );
    const ngcOk = await store.runMacroOfKind(MACRO_KIND.NGC, 'probe.ngc');
    expect(ngcOk.ok).toBe(true);
  });

  it('normalizes empty saveMacro body to newline and updates cache/list on save and delete', async () => {
    const store = useMacrosStore();
    storeMocks.macrosFacade.write.mockResolvedValue(CommandResult.success({ commandId: 'write:ngc:clean.ngc' }));
    storeMocks.macrosFacade.remove.mockResolvedValue(CommandResult.success({ commandId: 'delete:ngc:clean.ngc' }));

    const saved = await store.saveMacro(MACRO_KIND.NGC, 'clean.ngc', '');
    expect(saved.ok).toBe(true);
    expect(storeMocks.macrosFacade.write).toHaveBeenCalledWith('clean.ngc', '\n', MACRO_KIND.NGC);
    expect(store.ngcFiles.some((f) => f.name === 'clean.ngc')).toBe(true);

    const deleted = await store.deleteMacro(MACRO_KIND.NGC, 'clean.ngc');
    expect(deleted.ok).toBe(true);
    expect(store.ngcFiles.some((f) => f.name === 'clean.ngc')).toBe(false);
  });
});
