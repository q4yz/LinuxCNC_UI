import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { ServoThreadFacade } from '../../src/facades/servoThreadFacade';
import { useServoThreadStore } from '../../src/stores/servoThread';
import { useMachineStore as useFacadeStore, SystemState } from '../../src/stores/stateFacade';
import { useConsoleStore } from '../../src/stores/console';
import { useToastStore } from '../../src/core/toast';
import { useSharedValuesStore } from '../../src/stores/sharedValues';

class MockWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static instances: MockWebSocket[] = [];

  url: string;
  readyState: number = MockWebSocket.CONNECTING;
  sent: string[] = [];
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(): void {
    if (this.readyState === MockWebSocket.CLOSED) return;
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({} as CloseEvent);
  }

  emitOpen(): void {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.({} as Event);
  }

  emitMessage(payload: unknown): void {
    const data = typeof payload === 'string' ? payload : JSON.stringify(payload);
    this.onmessage?.({ data } as MessageEvent);
  }

  emitUnexpectedClose(): void {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({} as CloseEvent);
  }
}

describe('servoThreadFacade (WebSocket + Pinia runtime)', () => {
  let facade: ServoThreadFacade;

  beforeEach(() => {
    setActivePinia(createPinia());
    MockWebSocket.instances = [];
    vi.stubGlobal('WebSocket', MockWebSocket);
    facade = new ServoThreadFacade();
  });

  afterEach(() => {
    facade.disconnect();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('connects, transitions status, and respects manualClose on disconnect vs unexpected close', () => {
    vi.useFakeTimers();
    const servoStore = useServoThreadStore();

    facade.connect();
    expect(servoStore.connectionStatus).toBe('connecting');
    expect(MockWebSocket.instances).toHaveLength(1);
    const ws1 = MockWebSocket.instances[0];
    expect(ws1.url).toContain('/ws/telemetry');

    ws1.emitOpen();
    expect(servoStore.connectionStatus).toBe('connected');

    // Unexpected close schedules a reconnect after 2000ms
    ws1.emitUnexpectedClose();
    expect(servoStore.connectionStatus).toBe('disconnected');
    vi.advanceTimersByTime(1999);
    expect(MockWebSocket.instances).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(MockWebSocket.instances).toHaveLength(2);

    const ws2 = MockWebSocket.instances[1];
    ws2.emitOpen();
    expect(servoStore.connectionStatus).toBe('connected');

    // Manual disconnect sets manualClose = true and must NOT reconnect
    facade.disconnect();
    expect(servoStore.connectionStatus).toBe('disconnected');
    vi.advanceTimersByTime(10_000);
    expect(MockWebSocket.instances).toHaveLength(2);
  });

  it('dispatches full_state and delta envelopes and mirrors into stateFacade', () => {
    const servoStore = useServoThreadStore();
    const facadeStore = useFacadeStore();

    facade.connect();
    const ws = MockWebSocket.instances[0];
    ws.emitOpen();

    ws.emitMessage({
      type: 'full_state',
      data: {
        task_state: 4,
        estop: 0,
        task_mode: 2,
        interp_state: 1,
        file: 'bracket.ngc',
        current_line: 10,
        total_lines: 100,
        position: [12.5, 3.0, 1.0, 0, 0, 0, 0, 0, 0],
      },
    });

    expect(servoStore.lastMessageAt).toBeGreaterThan(0);
    expect(facadeStore.systemState).toBe(SystemState.LOADED);
    expect(facadeStore.printProgress).toBe(10);

    // Apply delta transitioning to RUNNING with updated line count
    ws.emitMessage({
      type: 'delta',
      data: {
        interp_state: 2,
        current_line: 50,
      },
    });

    expect(facadeStore.systemState).toBe(SystemState.RUNNING);
    expect(facadeStore.printProgress).toBe(50);
  });

  it('deduplicates replayed error history across full_state and delta, and clears on reconnect', async () => {
    const consoleStore = useConsoleStore();
    const toastStore = useToastStore();

    facade.connect();
    const ws1 = MockWebSocket.instances[0];
    ws1.emitOpen();

    const errEntry = {
      kind: 11,
      text: 'Joint 0 following error',
      time: '12:00:00',
      severity: 'error',
    };

    ws1.emitMessage({
      type: 'full_state',
      data: { task_state: 1, estop: 1, errors: [errEntry] },
    });

    // Same error repeated in a delta must be deduplicated
    ws1.emitMessage({
      type: 'delta',
      data: { errors: [errEntry] },
    });

    await vi.waitFor(() => {
      expect(toastStore.toasts.length).toBe(1);
    });
    const errorLogs = consoleStore.messages.filter((l) => l.text.includes('Joint 0 following error'));
    expect(errorLogs).toHaveLength(1);
    expect(toastStore.toasts[0].type).toBe('error');

    // Reconnect clears replayedErrorKeys so the same error can be surfaced again once
    facade.disconnect();
    facade.connect();
    const ws2 = MockWebSocket.instances[1];
    ws2.emitOpen();

    ws2.emitMessage({
      type: 'full_state',
      data: { task_state: 1, estop: 1, errors: [errEntry] },
    });

    await vi.waitFor(() => {
      expect(toastStore.toasts.length).toBe(2);
    });
  });

  it('routes surfaceLinuxCNCEntry to info toast for severity="info" and error toast otherwise', async () => {
    const toastStore = useToastStore();

    facade.connect();
    const ws = MockWebSocket.instances[0];
    ws.emitOpen();

    ws.emitMessage({
      type: 'error',
      data: { kind: 12, text: 'Probe triggered cleanly', severity: 'info' },
    });

    ws.emitMessage({
      type: 'error',
      data: { kind: 11, text: 'Limit switch hit', severity: 'error' },
    });

    await vi.waitFor(() => {
      expect(toastStore.toasts.length).toBe(2);
    });

    const infoToast = toastStore.toasts.find((t) => t.body.includes('Probe triggered cleanly'));
    const errToast = toastStore.toasts.find((t) => t.body.includes('Limit switch hit'));
    expect(infoToast?.type).toBe('info');
    expect(errToast?.type).toBe('error');
  });

  it('updates sharedValues on ui_values and ui_value envelopes and sends jog keepalives', () => {
    vi.useFakeTimers();
    const shared = useSharedValuesStore();

    facade.connect();
    const ws = MockWebSocket.instances[0];
    ws.emitOpen();

    ws.emitMessage({ type: 'ui_values', data: { feed_scale: 100 } });
    expect(shared.values.feed_scale).toBe(100);

    ws.emitMessage({ type: 'ui_value', data: { key: 'feed_scale', value: 120 } });
    expect(shared.values.feed_scale).toBe(120);

    facade.jogContinuous(0, 300, 250);
    expect(JSON.parse(ws.sent[0])).toEqual({ type: 'jog_axis', velocities: { '0': 300 }, distance: 0 });

    vi.advanceTimersByTime(500);
    expect(ws.sent.filter((m) => JSON.parse(m).type === 'jog_keepalive')).toHaveLength(2);

    facade.jogStop(0);
    expect(JSON.parse(ws.sent[ws.sent.length - 1])).toEqual({ type: 'jog_stop', axes: [0] });

    const countAfterStop = ws.sent.length;
    vi.advanceTimersByTime(1000);
    expect(ws.sent.length).toBe(countAfterStop);
  });
});
