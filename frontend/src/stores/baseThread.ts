// Base-thread snapshot store.
//
// Mirrors the LinuxCNC runtime split: the 10 Hz `/ws/telemetry`
// stream is the "servo thread" (time-critical position / state /
// errors), and this store is the "base thread" — a single 1 Hz
// REST round-trip that bundles every slow stream the dashboard
// cares about.
//
// Lifecycle is owned by the app shell: ``App.vue`` starts/stops
// the poll (and the telemetry WebSocket) based on the global
// machine-online heartbeat in ``composables/useMachineOnline.ts``.
// When the machine backend is down there is deliberately NO poll
// running — no 1 Hz 502 spam, no hanging fetches, no local
// watchdog needed. The old pending-snapshot watchdog / "connection
// stuck" modal was removed in favour of that global gate.

import { defineStore } from "pinia";
import { ref, shallowRef, computed } from "vue";

import { baseThreadFacade } from "../facades/baseThreadFacade";
import { useConsoleStore } from "./console";
import { useMachineOnline } from "../composables/useMachineOnline";

// Entity imports for state typing and re-exporting
import { ReadingSet } from "../entities/temperature/ReadingSet";
import type { AmsStateResponse, BedCheckHold, IoState, Led, PrintTuningState, SpaghettiHold } from "../../generated/api";
import { EMPTY_IO } from "../entities/baseThread/Snapshot";
import { ToolList } from "../entities/tools/ToolList";
import { ProgramProgress } from "../entities/progress/ProgramProgress";
import { AxisState } from "../entities/axis/AxisState";
import { McuState } from "../entities/mcu/McuState";
import { SpeedOverride } from "../entities/axis/SpeedOverride";
import { HeaterReading } from "../entities/temperature/HeaterReading";
import { SensorReading } from "../entities/temperature/SensorReading";
import { SpindleDigital as SpindleState } from "../entities/tools/SpindleDigital";
import { Extruder } from "../entities/tools/Extruder";

// 1 Hz is the documented contract.
const POLL_INTERVAL_MS = 1_000;

export const useBaseThreadStore = defineStore("baseThread", () => {
  // ─────────────────────────────────────────────────────────────────
  // STATE
  // ─────────────────────────────────────────────────────────────────

  // Typed entity surface (shallowRef is massive for performance here,
  // as it prevents deep proxying of class instances every 1 Hz)
  const progress = shallowRef<ProgramProgress>(new ProgramProgress());
  const readings = shallowRef<ReadingSet>(new ReadingSet());
  const toolList = shallowRef<ToolList>(new ToolList([]));
  const axes = shallowRef<Record<string, AxisState>>({});
  // Static like ``axes`` — loaded once by fetchStaticAxes() below.
  const mcus = shallowRef<Record<string, McuState>>({});
  // Live feed override (100 %) + absolute speed cap, as LinuxCNC applies
  // them — refreshed by the 1 Hz poll. All-null until the first snapshot.
  const speedOverride = shallowRef<SpeedOverride>(new SpeedOverride());
  // The I/O card (fans, pins, LEDs): part of the 1 Hz snapshot (no polls of their own).
  const io = shallowRef<IoState>(EMPTY_IO);
  const leds = shallowRef<Led[]>([]);
  // Print tuning and the AMS: part of the 1 Hz snapshot as well.
  const printTuning = shallowRef<PrintTuningState | null>(null);
  const ams = shallowRef<AmsStateResponse | null>(null);
  // The empty-bed check refused to home Z (BedCheckNotice).
  const bedCheck = shallowRef<BedCheckHold | null>(null);
  // The running print looks failed (SpaghettiNotice).
  const spaghetti = shallowRef<SpaghettiHold | null>(null);

  // Legacy wire shape (kept for migration window)
  const sensors = ref<Record<string, any>>({});
  const tools = ref<Record<string, any>[]>([]);

  const timestamp = ref<string | null>(null);

  type ConnectionStatus = "disconnected" | "connecting" | "connected" | "error";
  const connectionStatus = ref<ConnectionStatus>("disconnected");

  // Non-reactive internals. This fixes the old gotcha: since it's a local
  // variable and not in a `state: () => ({})` block, Vue won't wrap it in a proxy.
  let pollHandle: ReturnType<typeof setInterval> | null = null;
  let snapshotInFlight = false;

  // `axes` is entirely static — every field the backend's own
  // AxisMapper exposes (id, jointNumbers, minLimit, maxLimit) is
  // baked into hardware.json at machine-config compile time and
  // cached by the backend's AxisService singleton for the life of
  // the machine session. Fetched once via the STATIC response tier
  // and never touched again by the 1 Hz `refresh()` below, so its
  // reference — and therefore every computed/watch downstream of it
  // (NgcCoordinateSystemViewer's axis-limit grid rebuild chief among
  // them) — stops changing after this one assignment instead of
  // getting a new (but identically-valued) object every single tick.
  let staticAxesLoaded = false;
  let staticAxesLoadPromise: Promise<void> | null = null;

  // ─────────────────────────────────────────────────────────────────
  // GETTERS
  // ─────────────────────────────────────────────────────────────────

  /** Convenience getter for components that only need the bar fraction. */
  /**
   * Fastest axis velocity limit in mm/s — the max(all axis vel) every
   * speed slider is sized from. ``null`` until the static axes have
   * arrived, or when no axis carries a limit (machine config predates
   * them): never a guessed default.
   */
  const maxAxisVelocity = computed<number | null>(() => {
    const limits = Object.values(axes.value)
      .map((axis) => axis.maxVelocity)
      .filter((v): v is number => v !== null);
    return limits.length ? Math.max(...limits) : null;
  });

  /** True when at least one MCU can be reset from the UI (Remora + ``board_reset_pin``). */
  const hasResettableMcu = computed(() => Object.values(mcus.value).some((m) => m.resettable));

  const progressFraction = computed(() => {
    const fraction = progress.value.fraction;
    if (!Number.isFinite(fraction)) return 0;
    return fraction;
  });

  // ─────────────────────────────────────────────────────────────────
  // ACTIONS
  // ─────────────────────────────────────────────────────────────────

  /**
   * Pull the latest snapshot from the backend and write every
   * field into the store. Best-effort: a failed tick leaves the
   * previous values intact so the operator keeps seeing the last
   * known state.
   */
  /** A set's own response (``PUT /io``, ``PUT /leds``): shown at once,
   * without waiting for the next snapshot. */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  function applyIo(state: IoState): void {
    io.value = state;
  }

  // @intent:INT-0090 Pinia stores own client state and front the facades
  function applyLeds(list: Led[]): void {
    leds.value = list;
  }

  // @intent:INT-0090 Pinia stores own client state and front the facades
  function applyPrintTuning(state: PrintTuningState): void {
    printTuning.value = state;
  }

  // @intent:INT-0090 Pinia stores own client state and front the facades
  function applyAms(state: AmsStateResponse): void {
    ams.value = state.configured ? state : null;
  }

  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function refresh(): Promise<void> {
    // A hidden tab asks nothing, and a slow answer (a busy board) is
    // never stacked with the next tick: one snapshot in flight at most.
    if (snapshotInFlight || (typeof document !== "undefined" && document.hidden)) return;
    snapshotInFlight = true;
    try {
      // The baseThreadFacade handles all data extraction and mappers now
      const snapshot = await baseThreadFacade.fetchSnapshot();

      // Entity Surface. ``axes`` is deliberately NOT reassigned here
      // — it's wholly static data, sourced once by fetchStaticAxes()
      // below, not by this 1 Hz poll. See the comment by
      // `staticAxesLoaded` above.
      progress.value = snapshot.progress;
      readings.value = snapshot.readings;
      toolList.value = snapshot.toolList;
      speedOverride.value = snapshot.speedOverride;
      io.value = snapshot.io;
      leds.value = snapshot.leds;
      printTuning.value = snapshot.printTuning;
      ams.value = snapshot.ams;
      bedCheck.value = snapshot.bedCheck;
      spaghetti.value = snapshot.spaghetti;

      timestamp.value = snapshot.timestamp;
      connectionStatus.value = "connected";
    } catch (err: unknown) {
      // Loud logging — silent swallows have masked two regressions already.
      console.error("[baseThread] refresh failed:", err);
      connectionStatus.value = "error";
      // Don't wait for the next 3 s heartbeat tick: probe now, so a
      // backend that just died gates the UI (and stops this poll) fast.
      void useMachineOnline().checkMachineOnline();
    } finally {
      snapshotInFlight = false;
    }
  }

  /**
   * Fetch the STATIC response tier exactly once per session and use
   * it as the sole, permanent source for ``axes``. Idempotent (a
   * shared in-flight promise, same pattern as
   * `stores/machine.ts`'s `refreshSettings()`) so re-entering while
   * a fetch is already running never fires a second request.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function fetchStaticAxes(): Promise<void> {
    if (staticAxesLoaded) return;
    if (staticAxesLoadPromise) return staticAxesLoadPromise;
    staticAxesLoadPromise = (async () => {
      try {
        const snapshot = await baseThreadFacade.fetchStatic();
        axes.value = snapshot.axes;
        mcus.value = snapshot.mcus;
        if (maxAxisVelocity.value === null) {
          useConsoleStore().warning(
            "Axis limits: no axis reports max_velocity — speed sliders stay unsynced " +
              "(regenerate the machine config to add axis limits to hardware.json)",
          );
        } else {
          useConsoleStore().debug(`Axis limits: max axis velocity ${maxAxisVelocity.value} mm/s`);
        }
      } catch (err: unknown) {
        console.error("[baseThread] fetchStaticAxes failed:", err);
      } finally {
        staticAxesLoaded = true;
      }
    })();
    return staticAxesLoadPromise;
  }

  /**
   * Arm the 1 Hz snapshot poll. Fires immediately so the operator
   * sees populated data on the first frame after the machine comes
   * online, then settles into the 1 Hz cadence.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  function armPoll(): void {
    if (pollHandle) return;
    connectionStatus.value = "connecting";

    void refresh();
    void fetchStaticAxes();

    pollHandle = setInterval(() => {
      void refresh();
    }, POLL_INTERVAL_MS);
  }

  /**
   * Start the 1 Hz polling loop. Idempotent: re-entering while
   * running is a no-op, so hot-reloads and double-mounts do not
   * stack intervals.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  function start(): void {
    armPoll();
  }

  /**
   * Stop the polling loop. Safe to call when the loop is not
   * running; safe to call twice. Called by ``App.vue`` the moment
   * the machine-online heartbeat reports the backend down so the
   * dashboard stops generating failing requests.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  function stop(): void {
    if (pollHandle) {
      clearInterval(pollHandle);
      pollHandle = null;
    }
    // the backend is down: it may come back with another config, so the
    // static tier is fetched again (and the poll asks for everything until then)
    staticAxesLoaded = false;
    staticAxesLoadPromise = null;
    baseThreadFacade.resetStatic();
    connectionStatus.value = "disconnected";
  }

  // ─────────────────────────────────────────────────────────────────
  // PUBLIC API
  // ─────────────────────────────────────────────────────────────────
  return {
    // State
    progress,
    readings,
    toolList,
    axes,
    mcus,
    speedOverride,
    io,
    leds,
    printTuning,
    ams,
    bedCheck,
    spaghetti,
    sensors,
    tools,
    timestamp,
    connectionStatus,
    // Getters
    progressFraction,
    hasResettableMcu,
    maxAxisVelocity,
    // Actions
    refresh,
    applyIo,
    applyLeds,
    applyPrintTuning,
    applyAms,
    start,
    stop,
  };
});

export default useBaseThreadStore;

export {
  AxisState,
  SpeedOverride,
  McuState,
  HeaterReading,
  SensorReading,
  ReadingSet,
  SpindleState as SpindleDigital, // Exported as SpindleDigital to not break legacy imports
  Extruder,
  ToolList,
  ProgramProgress,
};
