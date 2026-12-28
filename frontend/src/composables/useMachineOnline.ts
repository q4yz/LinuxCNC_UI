// Global machine-online heartbeat.

import { computed, ref, watch } from "vue";

import {
  machineLifecycleFacade,
  type MachineSessionState,
} from "../facades/machineLifecycleFacade";
import { describeErrorOr } from "../core/error-format";
import { machineStateFacade } from "../facades/machineStateFacade";
import { useConsoleStore } from "../stores/console";

// Normal heartbeat cadence.
const NORMAL_INTERVAL_MS = 3_000;

// Cadence while waiting for a ``wakeMachine()`` boot to land so the
// online flip is noticed within ~1 s of the ports binding.
const WAKE_INTERVAL_MS = 1_000;

// Probe timeout — a hung request must not stall the heartbeat.
const PROBE_TIMEOUT_MS = 2_000;

// Consecutive failures required to flip online → offline. From the
// boot (null) state ONE failure is enough (nothing is mounted, the
// offline card is the honest answer immediately).
const REQUIRED_FAILURES = 2;

// If a ``wakeMachine()`` boot has not produced a healthy machine
// service after this long, stop the spinner and warn.
const WAKE_GIVE_UP_MS = 30_000;

// LinuxCNC reported running but the machine backend unreachable this
// long → "unresponsive" (offer Stop). Shorter is a normal boot.
const UNRESPONSIVE_AFTER_MS = 20_000;

/** Why the machine UI is not available (``null`` while online / loading). */
export type OfflineReason =
  | "stopped"
  | "starting"
  | "connecting"
  | "stopping"
  | "external"
  | "waiting"
  | "unresponsive"
  | "system-offline";

// ─────────────────────────────────────────────────────────────────
// Global singleton state — created outside the function body so
// every component and the app shell share the same refs.
// ─────────────────────────────────────────────────────────────────
const isMachineOnline = ref<boolean | null>(null);
const isChecking = ref(false);
const isStarting = ref(false);
const isStopping = ref(false);

/** Last health body: backend answered, but is LinuxCNC readable / shutting down? */
const lastHealth = ref<{ linuxcncConnected: boolean; shuttingDown: boolean } | null>(null);
/** Session state from the system service (only refreshed while not online). */
const sessionState = ref<MachineSessionState | "unreachable" | null>(null);
/** Who runs the session (``external``: started outside this UI). */
const sessionOwner = ref<"ui" | "external" | null>(null);
/** INI of the running session, when the system service could read it. */
const runningIni = ref<string | null>(null);
/** Since when the session is "running" while the backend is unreachable. */
const runningUnreachableSince = ref<number | null>(null);
const now = ref(Date.now());

let heartbeatHandle: number | null = null;
let currentIntervalMs = NORMAL_INTERVAL_MS;
let consecutiveFailures = 0;
let wakeGiveUpAt = 0;

// @intent:INT-0432 Global machine-online heartbeat
function noteProbeFailure(): void {
  consecutiveFailures += 1;
  // Boot (null): first failure settles the loading state to
  // offline at once. Online: require the hysteresis count so a
  // single dropped probe does not flap the whole UI.
  if (
    isMachineOnline.value === null ||
    consecutiveFailures >= REQUIRED_FAILURES
  ) {
    isMachineOnline.value = false;
  }
}

// @intent:INT-0432 Global machine-online heartbeat
async function checkMachineOnline(): Promise<void> {
  if (isChecking.value) return;
  isChecking.value = true;
  try {
    const health = await machineStateFacade.health(PROBE_TIMEOUT_MS);
    if (health !== null) {
      lastHealth.value = health;
      if (health.linuxcncConnected && !health.shuttingDown) {
        consecutiveFailures = 0;
        isMachineOnline.value = true;
      } else {
        noteProbeFailure();
      }
    } else {
      // Any non-200 (e.g. 502 from the proxy) is a dead upstream.
      lastHealth.value = null;
      noteProbeFailure();
    }
  } catch {
    // Timeout or network error — same verdict as a 502.
    lastHealth.value = null;
    noteProbeFailure();
  } finally {
    isChecking.value = false;
  }
  if (isMachineOnline.value !== true) await refreshSessionState();
}

/** Ask the always-up system service what the LinuxCNC session is doing. */
// @intent:INT-0432 Global machine-online heartbeat
async function refreshSessionState(): Promise<void> {
  now.value = Date.now();
  try {
    const status = await machineLifecycleFacade.getStatus();
    sessionState.value = status.state ?? (status.running ? "running" : "stopped");
    sessionOwner.value = status.owner ?? null;
    runningIni.value = status.running_ini ?? null;
  } catch {
    sessionState.value = "unreachable";
    sessionOwner.value = null;
    runningIni.value = null;
  }
  const runningButUnreachable = sessionState.value === "running" && lastHealth.value === null;
  if (!runningButUnreachable) runningUnreachableSince.value = null;
  else runningUnreachableSince.value ??= Date.now();
}

const offlineReason = computed<OfflineReason | null>(() => {
  if (isMachineOnline.value !== false) return null;
  const session = sessionState.value;
  if (isStopping.value || lastHealth.value?.shuttingDown || session === "stopping") return "stopping";
  if (isStarting.value || session === "starting") return "starting";
  if (lastHealth.value && !lastHealth.value.linuxcncConnected) return "connecting";
  // Started outside this UI: there is no machine backend to wait for.
  if (session === "running" && sessionOwner.value === "external") return "external";
  if (session === "running") {
    const since = runningUnreachableSince.value;
    return since !== null && now.value - since > UNRESPONSIVE_AFTER_MS ? "unresponsive" : "waiting";
  }
  if (session === "unreachable") return "system-offline";
  return "stopped";
});

// @intent:INT-0432 Global machine-online heartbeat
function armHeartbeat(intervalMs: number): void {
  currentIntervalMs = intervalMs;
  if (heartbeatHandle !== null) window.clearInterval(heartbeatHandle);
  heartbeatHandle = window.setInterval(() => {
    // Give-up guard: a wake that never lands must release the
    // Start button and restore the normal cadence.
    if (wakeGiveUpAt > 0 && Date.now() > wakeGiveUpAt) {
      wakeGiveUpAt = 0;
      isStarting.value = false;
      armHeartbeat(NORMAL_INTERVAL_MS);
      useConsoleStore().warning(
        "Machine did not come online within 30 s of the start request",
      );
      return;
    }
    void checkMachineOnline();
  }, currentIntervalMs);
}

// When a wake succeeds, release the Start button and relax the
// heartbeat back to the normal cadence. Module-scope watch on
// singleton state — lives for the app's lifetime by design.
watch(isMachineOnline, (next) => {
  if (next === true && isStarting.value) {
    isStarting.value = false;
    wakeGiveUpAt = 0;
    armHeartbeat(NORMAL_INTERVAL_MS);
    useConsoleStore().success("Machine is online");
  }
});

// @intent:INT-0432 Global machine-online heartbeat
export function useMachineOnline() {
  /**
   * Start the heartbeat: one immediate probe, then the periodic
   * cadence. Idempotent — the app shell may call it from every
   * mount without stacking intervals.
   */
  // @intent:INT-0432 Global machine-online heartbeat
  function startHeartbeat(): void {
    if (heartbeatHandle !== null) return;
    void checkMachineOnline();
    armHeartbeat(NORMAL_INTERVAL_MS);
  }

  // @intent:INT-0432 Global machine-online heartbeat
  function stopHeartbeat(): void {
    if (heartbeatHandle !== null) {
      window.clearInterval(heartbeatHandle);
      heartbeatHandle = null;
    }
  }

  /**
   * Operator pressed "Start machine" on the offline card. Delegates
   * the actual spawn to the always-up system service (:8001); a
   * 409 (already running) is fine — the machine service may just be
   * slow to bind. Any other failure releases the button and warns.
   */
  // @intent:INT-0432 Global machine-online heartbeat
  async function wakeMachine(): Promise<void> {
    if (isStarting.value) return;
    isStarting.value = true;
    wakeGiveUpAt = Date.now() + WAKE_GIVE_UP_MS;

    // Poll fast so the online flip lands within ~1 s of boot.
    armHeartbeat(WAKE_INTERVAL_MS);

    try {
      await machineLifecycleFacade.startMachine();
    } catch (err: unknown) {
      const status = (err as { status?: unknown } | null)?.status;
      // 409: LinuxCNC already runs (typically started from another
      // process with another INI) or another start/stop is in progress.
      // The system service's detail says which and what to do — show
      // it as a failure instead of silently waiting for a backend that
      // will never come.
      const reason =
        status === 409
          ? describeErrorOr(err, "LinuxCNC is already running.")
          : describeErrorOr(err, "see backend logs");
      console.error("[useMachineOnline] startMachine failed:", err);
      useConsoleStore().error(`Failed to start the machine: ${reason}`, {
        popup: true,
        title: "Start machine",
        lifetime: status === 409 ? null : undefined,
      });
      isStarting.value = false;
      wakeGiveUpAt = 0;
      armHeartbeat(NORMAL_INTERVAL_MS);
      void refreshSessionState();
      return;
    }

    // Fire one immediate probe so a fast boot is caught before the
    // next 1 Hz tick.
    void checkMachineOnline();
  }

  /**
   * Stop the LinuxCNC session through the system service — the way out
   * of "LinuxCNC runs but the machine backend does not respond".
   */
  // @intent:INT-0432 Global machine-online heartbeat
  async function stopMachine(): Promise<void> {
    if (isStopping.value) return;
    isStopping.value = true;
    try {
      await machineLifecycleFacade.stopMachine();
      useConsoleStore().info("LinuxCNC stopped");
    } catch (err: unknown) {
      useConsoleStore().error(
        `Failed to stop LinuxCNC: ${err instanceof Error ? err.message : String(err)}`,
        { popup: true, title: "Stop LinuxCNC", lifetime: null },
      );
    } finally {
      isStopping.value = false;
      void checkMachineOnline();
    }
  }

  return {
    isMachineOnline,
    isChecking,
    isStarting,
    isStopping,
    offlineReason,
    runningIni,
    checkMachineOnline,
    startHeartbeat,
    stopHeartbeat,
    wakeMachine,
    stopMachine,
  };
}

export default useMachineOnline;
