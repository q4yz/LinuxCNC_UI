// Servo-thread facade: the telemetry WebSocket (full state + deltas into the servo-thread store) and jog commands.
import { useServoThreadStore } from '../stores/servoThread';
import { useConsoleStore } from '../stores/console';
import { describeError } from '../core/error-format';
import { onTokenChange, withToken } from '../core/authToken';
import { emitBackendConsole } from '../core/backendConsole';
import { setSharedValueSender, useSharedValuesStore, type SharedValue } from '../stores/sharedValues';
import {ServoThreadState, WSEnvelope} from '../entities/servoThread/Telemetry'; // Adjust path if needed
import {
    formatLinuxCNCError,
    isLinuxCNCError,
    isLinuxCNCMessage,
    type LinuxCNCErrorPayload,
} from '../core/linuxcnc-errors';

const AXIS_NAMES: Record<number, string> = {
    0: 'X', 1: 'Y', 2: 'Z', 3: 'A', 4: 'B', 5: 'C', 6: 'U', 7: 'V', 8: 'W'
};

/**
 * Track which error keys have already been replayed to the
 * console so a reconnect after a transient drop does not spam
 * the operator with every history row again. Keyed by
 * ``kind|text|time`` — the trio is stable across a single
 * backend session and the bounded history never grows past a
 * few hundred rows.
 */
const replayedErrorKeys = new Set<string>();

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
function errorKey(error: LinuxCNCErrorPayload): string {
    return `${error.kind ?? '?'}|${error.text ?? ''}|${error.time ?? ''}`;
}

/**
 * Surface one error-channel entry. ``(MSG, ...)`` operator messages
 * (``severity: "info"``) become an info toast; everything else —
 * ``(ABORT, ...)``, NML faults, unknown kinds — stays an error.
 */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
function surfaceLinuxCNCEntry(
    consoleStore: ReturnType<typeof useConsoleStore>,
    payload: LinuxCNCErrorPayload,
): void {
    const message = formatLinuxCNCError(payload);
    // ``popup: true`` so the toast layer fires — the operator
    // does not have to be looking at the console pane when an
    // ESTOP / soft-limit fires, or a probe cycle reports a result.
    if (isLinuxCNCMessage(payload)) {
        consoleStore.info(message, { popup: true });
    } else {
        consoleStore.error(message, { popup: true });
    }
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
function emitLinuxCNCError(
    consoleStore: ReturnType<typeof useConsoleStore>,
    payload: unknown,
    fallback: string,
): void {
    if (!isLinuxCNCError(payload)) {
        consoleStore.error(fallback);
        return;
    }
    surfaceLinuxCNCEntry(consoleStore, payload);
}

export class ServoThreadFacade {
    private ws: WebSocket | null = null;
    private reconnectTimer: number | null = null;

    // Set by ``disconnect()`` and cleared by ``connect()``. While
    // true, ``onclose`` must NOT schedule a reconnect — the app
    // shell closes the socket deliberately when the machine-online
    // heartbeat reports the backend down (see
    // ``composables/useMachineOnline.ts`` + ``App.vue``), and an
    // auto-reconnect loop against a dead port would recreate the
    // exact reconnect spam the gating is meant to eliminate.
    private manualClose = false;

    // Track active keep-alive timers for continuous jogging
    private jogIntervals: Record<number, number> = {};

    // @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
    connect() {
        const store = useServoThreadStore();
        const consoleStore = useConsoleStore();

        this.manualClose = false;
        store.setConnectionStatus('connecting');
        this.ws = new WebSocket(withToken(`${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}/ws/telemetry`));

        this.ws.onopen = () => {
            store.setConnectionStatus('connected');
            consoleStore.success('Telemetry connected');
            // Reset the replay ledger on every fresh socket —
            // the bounded history is about to land via
            // ``full_state`` and we want each row surfaced once.
            replayedErrorKeys.clear();
        };

        this.ws.onmessage = (event) => {
            // Stamp liveness FIRST — before any parsing. Every frame
            // (delta, full_state, error or the ~1 Hz backend
            // heartbeat) proves the transport is delivering; the
            // base-thread freeze watchdog reads this timestamp.
            store.noteWsMessage();

            try {
                const envelope = WSEnvelope.fromTelemetryJSON(event.data);

                switch (envelope.type) {
                    case 'full_state':
                        // Routes through the store so the new
                        // ``ServoThreadState`` instance is wrapped by
                        // Vue's reactive ``Proxy`` and every
                        // dependent computed in ``stores/machine.ts``
                        // re-evaluates on the next tick.
                        store.setFullState(new ServoThreadState(envelope.data));
                        // Replay bounded error history through the
                        // console so the operator sees the backlog
                        // after a reload / reconnect — without this
                        // the operator would have to wait for a
                        // *new* error to surface anything at all.
                        this.replayErrorHistory(envelope.data);
                        break;
                    case 'delta':
                        // Go through the store's own ``applyDelta``
                        // — calling ``store.status.patch(...)``
                        // directly bypasses Pinia's reactive surface
                        // for class-instance refs and silently drops
                        // the update. ``applyDelta`` calls
                        // ``status.value.patch(delta)`` which goes
                        // through the Vue ``set`` trap.
                        store.applyDelta(envelope.data);
                        // ``delta`` payloads only contain fields
                        // that changed, so a freshly-arrived
                        // ``errors`` array belongs here too. We
                        // still go through the replay ledger so we
                        // never double-log a row that landed in
                        // ``full_state``.
                        this.replayErrorHistory(envelope.data);
                        break;
                    case 'error':
                        // The error envelope's ``data`` shape is
                        // ``{kind, text, time}``. The store does
                        // not bother mirroring ``error`` envelopes
                        // into ``status.errors`` — the bounded
                        // history already arrived via ``full_state``
                        // — so we only have to fan out to the
                        // console.
                        emitLinuxCNCError(
                            consoleStore,
                            envelope.data,
                            "Unknown telemetry error payload",
                        );
                        break;
                    case 'console':
                        // The backend's own messages (homing routine,
                        // Z_TILT_ADJUST, BED_MESH_CALIBRATE, PROBE_ACCURACY,
                        // macros): measurements under debug, results info.
                        emitBackendConsole(consoleStore, envelope.data);
                        break;
                    case 'ui_values':
                        // every shared UI value (sliders all clients show
                        // the same, #128), sent once on connect
                        useSharedValuesStore().replaceAll(
                            (envelope.data ?? {}) as unknown as Record<string, SharedValue>);
                        break;
                    case 'ui_value': {
                        // one client moved a shared slider: every client follows
                        const { key, value } = envelope.data as unknown as { key: string; value: SharedValue };
                        if (typeof key === 'string') useSharedValuesStore().apply(key, value);
                        break;
                    }
                    case 'denied':
                        // a command this login may not send (#131): e.g. a
                        // viewer jogging
                        consoleStore.warning(
                            `Not allowed: ${(envelope.data as unknown as { message?: string })?.message ?? ''} — log in`,
                            { popup: true });
                        break;
                    case 'heartbeat':
                        // Liveness-only frame (~1 Hz from the
                        // backend's telemetry loop). The timestamp
                        // was already stamped above; nothing to
                        // apply to state. Without this case every
                        // heartbeat would hit ``default`` and spam
                        // the console.
                        break;
                    default:
                        console.warn('Unknown telemetry type:', envelope.type);
                }
            } catch (err) {
                console.error('Failed to parse telemetry message', err);
            }
        };

        this.ws.onclose = () => {
            store.setConnectionStatus('disconnected');
            consoleStore.warning('Telemetry disconnected');

            // Clear all active jog timers if the connection drops!
            this.clearAllJogIntervals();

            // A deliberate close (machine went offline) must not
            // arm the reconnect loop — ``App.vue`` reconnects when
            // the machine-online heartbeat says the backend is back.
            if (this.manualClose) return;

            this.scheduleReconnect();
        };
    }

    // @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
    send(payload: object) {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            this.ws.send(JSON.stringify(payload));
        } else {
            console.warn("Cannot send message, WebSocket is not open", payload);
        }
    }

    /** Close an open socket so it reconnects with the current token. */
    // @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
    reconnectWithNewToken() {
        if (this.ws && !this.manualClose) this.ws.close();
    }

    /** Send a shared UI value to every client (the backend relays it, #128). */
    // @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
    publishSharedValue(key: string, value: SharedValue) {
        this.send({ type: 'ui_value', key, value });
    }

    // --- Jogging Methods ---

    // @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
    jogContinuous(axis: number, jogVelocity: number, intervalMs: number = 250) {
        const consoleStore = useConsoleStore();
        const axisName = AXIS_NAMES[axis] || `Axis ${axis}`;

        try {
            consoleStore.debug(`Jogging ${axisName} axis continuously...`);

            // Start the jog over WS so the backend's watchdog registers it
            this.send({
                type: "jog_axis",
                velocities: { [axis]: jogVelocity },
                distance: 0,
            });

            // Clear any existing timer for this axis to prevent duplicates
            if (this.jogIntervals[axis]) {
                window.clearInterval(this.jogIntervals[axis]);
            }

            // Keep-alive cadence
            this.jogIntervals[axis] = window.setInterval(() => {
                this.send({ type: "jog_keepalive", axes: [axis] });
            }, intervalMs);

        } catch (err: unknown) {
            consoleStore.error(`Failed to start continuous jog: ${describeError(err)}`);
            console.error("Failed to start continuous jog", err);
        }
    }

    // @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
    jogStop(axis: number) {
        const consoleStore = useConsoleStore();
        const axisName = AXIS_NAMES[axis] || `Axis ${axis}`;

        try {
            // Clear the keep-alive interval first so a slow WS message
            // doesn't fire after the stop has been issued.
            if (this.jogIntervals[axis]) {
                window.clearInterval(this.jogIntervals[axis]);
                delete this.jogIntervals[axis];
            }

            // Prefer the WebSocket — the stop takes effect on the next tick
            this.send({ type: "jog_stop", axes: [axis] });
            consoleStore.debug(`${axisName} Jog stopped`);

        } catch (err: unknown) {
            consoleStore.error(`Failed to stop jog: ${describeError(err)}`);
            console.error("Failed to stop jog", err);
        }
    }

    // @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
    private clearAllJogIntervals() {
        for (const axis in this.jogIntervals) {
            window.clearInterval(this.jogIntervals[axis]);
            delete this.jogIntervals[axis];
        }
    }

    // @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
    private scheduleReconnect() {
        if (this.reconnectTimer) return;
        this.reconnectTimer = window.setTimeout(() => {
            this.reconnectTimer = null;
            this.connect();
        }, 2000);
    }

    /**
     * Surface every error in ``payload.errors`` through the
     * console exactly once. Idempotent across reconnects: the
     * ``replayedErrorKeys`` ledger is cleared on every fresh
     * ``ws.onopen`` so the bounded history re-hydrates after
     * a reconnect without spamming duplicate rows for the
     * errors that were already replayed in the previous
     * session.
     */
    private replayErrorHistory(
        payload: { errors?: unknown } | null | undefined,
    ): void {
        if (!payload || !Array.isArray(payload.errors) || payload.errors.length === 0) {
            return;
        }
        const consoleStore = useConsoleStore();
        for (const raw of payload.errors) {
            if (!isLinuxCNCError(raw)) continue;
            const key = errorKey(raw);
            if (replayedErrorKeys.has(key)) continue;
            replayedErrorKeys.add(key);
            // Replay pops up too, so the operator sees the backlog
            // on reload without having to expand the console panel.
            surfaceLinuxCNCEntry(consoleStore, raw);
        }
    }

    // @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
    disconnect() {
        this.manualClose = true;
        if (this.reconnectTimer) window.clearTimeout(this.reconnectTimer);
        this.clearAllJogIntervals();
        if (this.ws) this.ws.close();
    }
}

export const servoThreadFacade = new ServoThreadFacade();
// A login or logout changes what this socket may send: reconnect with the
// new token (the close handler reconnects unless it was closed on purpose).
onTokenChange(() => servoThreadFacade.reconnectWithNewToken());
// shared UI values (#128) go out over this socket
setSharedValueSender((key, value) => servoThreadFacade.publishSharedValue(key, value));

export default servoThreadFacade;