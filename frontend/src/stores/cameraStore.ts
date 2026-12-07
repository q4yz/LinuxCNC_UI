// Camera module Pinia store. Owns the device list, the per-camera
// preferences working copy, the active-camera pointer, and the
// diagnostic stream message.
//
// Persistence goes through the central UI settings
// (``settings/definitions/camera``):
//   * ``camera.preferences`` — the per-device map. The store keeps a
//     camelCase working copy (``cameraPreferences``) so typing a custom
//     name never fights a save echo; writes are **serialised** through
//     one promise chain so rapid keystrokes reach the server in order.
//   * ``camera.ip_camera_url`` — critical (the machine backend reads it),
//     so ``deleteIpCamera`` reads it fresh before deciding to clear it.
//   * On unmount the in-flight write is awaited via
//     ``awaitInFlightPreferenceWrite`` so the last keystroke survives
//     page navigation.

import { defineStore } from "pinia";
import { ref } from "vue";
import type { Ref } from "vue";

import { settingsRegistry } from "../settings/core/settingsRegistry";
import { cameraPreferences as cameraPreferencesSetting, ipCameraUrl } from "../settings/definitions/camera";
import {
  ROTATE_VALUES,
  defaultPreference,
  deserializePreferences,
  serializePreferences,
} from "./cameraPreferenceCodec";
import { cameraFacade } from "../facades/cameraFacade";
import { useConsoleStore } from "./console";
import type {
  CameraDevice,
  CameraPreference,
  CameraPreferenceMap,
  EditablePreferenceKey,
} from "./cameraTypes";

const STORE_ID = "camera";

// Field set the frontend lets operators touch. ``custom_name`` matches
// the backend snake_case schema; the local ref keeps it as
// ``customName`` for ergonomics in components and the inverse mapping
// happens inside ``serializePreferences`` / ``deserializePreferences``.
const EDITABLE_KEYS = new Set<EditablePreferenceKey>([
  "customName",
  "rotate",
  "mirror",
  "hidden",
]);

/**
 * Re-exported factory for ``CameraViewer``'s fallback preference
 * row — the viewer needs the same default literal the store uses
 * internally for ``ensurePreference`` and for first-paint rows
 * that have not yet been persisted.
 */
// @intent:INT-0090 Pinia stores own client state and front the facades
export function defaultPreferenceForActive(): CameraPreference {
  return defaultPreference();
}

export const useCameraStore = defineStore(STORE_ID, () => {
  const devices: Ref<CameraDevice[]> = ref([]);
  const activeCameraId: Ref<string> = ref("");
  const cameraPreferences: Ref<CameraPreferenceMap> = ref({});
  const preferencesHydrated: Ref<boolean> = ref(false);
  const isLoading: Ref<boolean> = ref(false);
  const error: Ref<string> = ref("");
  /**
   * Operator-facing diagnostic from ``GET /status``. Empty when the
   * stream is healthy; carries a single-line English hint when the
   * backend cannot serve the stream (``ustreamer`` not installed,
   * device unplugged, platform unsupported, etc.). The CameraViewer
   * renders this verbatim so an operator on a misconfigured host sees
   * a "this is a dependency problem" message rather than a silent
   * broken image.
   */
  const streamMessage: Ref<string> = ref("");
  // The last diagnostic string that was forwarded to the console
  // store. The store only emits a new console row when the message
  // changes, so a periodic refresh does not spam the operator console.
  let lastReportedStreamMessage = "";
  // Single-flight guard for ``probeStreamFailure`` — a stream-error
  // burst (multiple ``<img>`` failures during one Switch Camera
  // round) must not stack concurrent diagnostic requests, each of
  // which opens the upstream once. On HTTP/1.1 those stacked
  // requests eat into the browser's 6-connection budget.
  let probeInFlight = false;

  // Serialised PUT chain — every write chains off the previous one
  // so rapid keystrokes never overlap on the wire and the server
  // receives them in the order the operator typed them. Replaces
  // the earlier 400 ms debounce + ``inflightWrite`` pair.
  let currentWrite: Promise<unknown> = Promise.resolve();

  /**
   * Persist a snapshot of the preferences map (``camera.preferences``),
   * queued on the serialised write chain. Rejects when the save fails
   * (the setting has already reported it).
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  function writePreferences(snapshot: CameraPreferenceMap): Promise<unknown> {
    const wire = serializePreferences(snapshot);
    const next = currentWrite
      .catch(() => undefined)
      .then(async () => {
        const result = await cameraPreferencesSetting.save(wire);
        if (result.failed) throw new Error(result.failureReason || "Saving camera preferences failed");
      });
    currentWrite = next.catch(() => undefined);
    return next;
  }

  /**
   * Await any in-flight preference write so a navigation away does
   * not lose the most recent keystroke. Thin wrapper over the shared
   * ``currentWrite`` chain.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function awaitInFlightPreferenceWrite(): Promise<void> {
    try {
      await currentWrite;
    } catch (_) {
      // Errors are already logged inside ``writePreferences``.
    }
  }

  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function fetchDevices(): Promise<boolean> {
    isLoading.value = true;
    error.value = "";

    try {
      const payload = (await cameraFacade.listDevices()) as { devices?: unknown };
      if (!Array.isArray(payload?.devices)) {
        throw new Error("Camera device response did not contain a devices list");
      }

      devices.value = payload.devices
        .filter(
          (device): device is { id: unknown; name?: unknown; source?: unknown } =>
            !!device &&
            typeof device === "object" &&
            typeof (device as { id: unknown }).id === "string" &&
            Boolean((device as { id: unknown }).id),
        )
        .map<CameraDevice>((device) => {
          const id = device.id as string;
          const name =
            typeof device.name === "string" && device.name ? device.name : id;
          const source: CameraDevice["source"] =
            device.source === "usb" || device.source === "ip"
              ? device.source
              : "unknown";
          return { id, name, source };
        });

      // ``hydratePreferences`` runs in the background; the device list
      // is independent from the preferences so we surface the cameras
      // immediately instead of blocking on the settings round-trip.
      void hydratePreferences();

      // Refresh the diagnostic message in parallel so the viewer
      // surfaces dependency problems without waiting on a stream
      // error.
      void refreshStreamMessage();

      if (!devices.value.some((device) => device.id === activeCameraId.value)) {
        activeCameraId.value = devices.value[0]?.id ?? "";
      }
      return true;
    } catch (requestError: unknown) {
      error.value =
        requestError instanceof Error
          ? requestError.message
          : "Unable to load camera devices";
      return false;
    } finally {
      isLoading.value = false;
    }
  }

  /**
   * Populate the ``cameraPreferences`` working copy from the
   * ``camera.preferences`` setting. Called from ``fetchDevices``;
   * idempotent. Waits for the one global settings fetch (memoized).
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function hydratePreferences(): Promise<void> {
    try {
      await settingsRegistry.fetchAll();
      cameraPreferences.value = deserializePreferences(cameraPreferencesSetting.value);
      preferencesHydrated.value = true;
      // Fold orphaned preference keys back into the device list as
      // ``historical`` rows so the operator can keep editing their
      // custom names / orientation / hide flags for cameras that
      // are no longer the configured ``ip_camera_url``.
      mergeStoredCamerasIntoDevices();
    } catch (requestError: unknown) {
      // eslint-disable-next-line no-console
      console.error("[camera] failed to load preferences:", requestError);
      preferencesHydrated.value = true; // unblock the UI even on failure
    }
  }

  /**
   * Refresh ``streamMessage`` from ``GET /status``. Idempotent; safe
   * to call from the viewer's ``onerror`` handler and from the device
   * refresh path. Emits a single console-store row per distinct
   * diagnostic value so a periodic refresh does not spam the operator
   * console.
   *
   * Returns the new ``message`` (empty when healthy).
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function refreshStreamMessage(): Promise<string> {
    try {
      const payload = (await cameraFacade.status()) as { message?: unknown };
      const message = typeof payload?.message === "string" ? payload.message : "";
      streamMessage.value = message;
      if (message && message !== lastReportedStreamMessage) {
        lastReportedStreamMessage = message;
        // Lazy import — see ``.agent/context/LESSONS_LEARNED.md`` § 2.4.
        useConsoleStore().error(`[camera] ${message}`);
      } else if (!message) {
        // Reset the dedup tracker once the supervisor reports healthy
        // so a future recurrence of the same message is logged again.
        lastReportedStreamMessage = "";
      }
      return message;
    } catch (requestError: unknown) {
      // Network failure is itself a useful diagnostic; surface a
      // single message and let the user click "Re-check" to retry.
      const message =
        requestError instanceof Error
          ? requestError.message
          : "Unable to reach the camera supervisor.";
      streamMessage.value = message;
      if (message !== lastReportedStreamMessage) {
        lastReportedStreamMessage = message;
        useConsoleStore().error(`[camera] ${message}`);
      }
      return message;
    }
  }

  /**
   * Probe the active camera stream and surface the exact reason it
   * is unavailable (unreachable / credentials rejected / login page /
   * dependency missing). Calls the same upstream attempt as ``/stream``
   * but returns a JSON verdict the ``<img>`` element cannot read.
   *
   * Used by the camera viewer's ``onerror`` handler. Falls back to
   * :func:`refreshStreamMessage` (which also surfaces USB-cam
   * dependency messages) when the probe can't run because no camera
   * is selected. Single-flight: a burst of ``<img>`` errors resolves
   * to at most one concurrent diagnostic request.
   *
   * Returns the diagnostic message (empty when healthy).
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function probeStreamFailure(): Promise<string> {
    if (probeInFlight) {
      return streamMessage.value;
    }
    probeInFlight = true;
    try {
      const id = activeCameraId.value || "";
      let message = "";
      try {
        // The generated client encodes ``id`` as a real query
        // parameter (see ``core/request.ts``'s ``getQueryString`` /
        // ``isDefined``) — unlike a naive hand-rolled request with a
        // non-existent ``params`` option, which would silently drop
        // it, always probing the default device instead of the
        // selected one.
        const payload = (await cameraFacade.diagnose(id || undefined)) as {
          ok?: unknown;
          message?: unknown;
        };
        message = payload?.ok === false && typeof payload?.message === "string"
          ? payload.message
          : "";
      } catch (requestError: unknown) {
        message =
          requestError instanceof Error
            ? requestError.message
            : "Unable to reach the camera diagnostic endpoint.";
      }

      if (!message) {
        // Empty verdict: either the probe reports healthy (transient
        // network blip — <img> will retry) or no camera is selected.
        // Fall back to the supervisor's status message so a missing-
        // device / dependency-missing condition still surfaces.
        await refreshStreamMessage();
        return streamMessage.value;
      }

      streamMessage.value = message;
      if (message !== lastReportedStreamMessage) {
        lastReportedStreamMessage = message;
        useConsoleStore().error(`[camera] ${message}`);
      }
      return message;
    } finally {
      probeInFlight = false;
    }
  }

  /**
   * Add a synthetic entry for every preference key that is not
   * already present in ``devices.value``.
   *
   * The ``/devices`` endpoint enumerates only the *current*
   * ``ip_camera_url`` plus USB cameras. Whenever the operator
   * changes the URL, the previous key stays in ``settings.json``
   * (the operator's custom name persists) but disappears from the
   * live enumeration. Folding the orphaned keys back into
   * ``devices.value`` keeps the settings panel usable — the
   * operator can keep editing custom names, set rotation /
   * mirror / hide flags, or remove the orphan entirely.
   *
   * Every stored camera — including orphaned IP URLs from prior
   * sessions — is cycleable. If the upstream is unreachable when
   * the operator picks one, the supervisor's diagnostic panel
   * surfaces the reason (same as for any other reachable-but-broken
   * upstream).
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  function mergeStoredCamerasIntoDevices(): void {
    const known = new Set(devices.value.map((d) => d.id));
    const additions: CameraDevice[] = [];
    for (const [id, pref] of Object.entries(cameraPreferences.value || {})) {
      if (id && !known.has(id) && pref) {
        additions.push({
          id,
          name: id,
          source: "ip",
        });
      }
    }
    if (additions.length > 0) {
      devices.value = [...devices.value, ...additions];
    }
  }

  /**
   * Visible cameras only — the helper used by ``cycleCamera`` and by
   * the Watcher in ``CameraViewer`` that auto-steps past a hidden
   * active camera.
   *
   * Operators can cycle through every stored camera (USB + active
   * IP cam + stored IP URLs from prior sessions). ``hidden`` is the
   * only filter — operators who don't want a camera in their cycle
   * opt out via the "Hide from cycle" checkbox in the settings
   * panel. The previous offline-style filter on stored IP cams
   * was removed so a user can view any camera they have
   * configured.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  function visibleDevices(): CameraDevice[] {
    return devices.value.filter(
      (device) => cameraPreferences.value[device.id]?.hidden !== true,
    );
  }

  // @intent:INT-0090 Pinia stores own client state and front the facades
  function cycleCamera(): void {
    const visible = visibleDevices();
    if (visible.length === 0) {
      activeCameraId.value = "";
      return;
    }

    const currentIndex = visible.findIndex(
      (device) => device.id === activeCameraId.value,
    );
    const nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % visible.length;
    activeCameraId.value = visible[nextIndex].id;
  }

  /**
   * Seed a default preference row for ``id`` if one does not already
   * exist and persist the resulting map.
   *
   * Saving an IP camera URL through the Settings panel only writes
   * ``ip_camera_url`` — without a matching ``preferences`` row the
   * operator cannot rename / orient / hide the camera until they
   * first toggle a checkbox. ``ensurePreference`` closes that gap
   * so the URL is immediately editable and removable from the
   * settings panel.
   *
   * The action is idempotent: a row that already exists is left
   * untouched (custom name and orientation settings the operator
   * may have set on a previous session survive a URL re-save).
   * Empty / falsy ids are skipped so clearing the URL field does
   * not seed an empty key.
   *
   * The write is queued on the shared serialised chain so it never
   * overlaps with an in-flight ``updatePreference`` keystroke.
   *
   * Returns ``true`` when a row was seeded, ``false`` when the call
   * was a no-op (row already present or ``id`` was empty).
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function ensurePreference(id: string): Promise<boolean> {
    if (!id || typeof id !== "string") return false;
    if (cameraPreferences.value[id]) return false;

    cameraPreferences.value = {
      ...cameraPreferences.value,
      [id]: defaultPreference(),
    };

    try {
      await writePreferences(cameraPreferences.value);
    } catch (writeError: unknown) {
      // eslint-disable-next-line no-console
      console.error("[camera] failed to persist seeded preference:", writeError);
      throw writeError;
    }
    return true;
  }

  /**
   * Update one field of one camera's preferences. The in-memory ref
   * changes synchronously so the UI does not wait for the network;
   * the backend write fires immediately and is serialised through the
   * shared ``writePreferences`` chain so two rapid keystrokes never
   * overlap on the wire.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  function updatePreference(
    id: string,
    key: EditablePreferenceKey,
    value: string | boolean | number,
  ): void {
    if (!id || !EDITABLE_KEYS.has(key)) return;
    if (
      (key === "mirror" || key === "hidden") &&
      typeof value !== "boolean"
    ) {
      return;
    }
    if (key === "customName" && typeof value !== "string") return;
    if (
      key === "rotate" &&
      (typeof value !== "number" ||
        !Number.isFinite(value) ||
        !ROTATE_VALUES.has(value))
    ) {
      return;
    }

    const current = cameraPreferences.value[id] ?? defaultPreference();
    const next: CameraPreference = { ...defaultPreference(), ...current, [key]: value };
    cameraPreferences.value = {
      ...cameraPreferences.value,
      [id]: next,
    };

    writePreferences(cameraPreferences.value).catch((writeError: unknown) => {
      // eslint-disable-next-line no-console
      console.error("[camera] failed to persist preferences:", writeError);
    });
  }

  /**
   * Remove an IP camera entry and drop its preference row in one
   * round-trip so the persisted ``preferences`` map never orphans
   * the removed camera's custom name.
   *
   * The store refuses non-IP callers and returns ``false`` rather
   * than touching the URL — USB cameras must not be removable from
   * this surface.
   *
   * The deleted device may be the currently-configured IP camera
   * URL (live row) or a stored preference for an old URL. The
   * action reads the active URL before deciding whether to clear
   * it, so removing a non-active row is URL-safe.
   *
   * Returns ``true`` when the row was removed, ``false`` when the
   * caller asked to delete a non-IP device.
   */
  // @intent:INT-0090 Pinia stores own client state and front the facades
  async function deleteIpCamera(device: CameraDevice | null | undefined): Promise<boolean> {
    if (!device || device.source !== "ip") {
      // eslint-disable-next-line no-console
      console.warn("[camera] deleteIpCamera called on non-IP device:", device);
      return false;
    }
    try {
      const next = { ...cameraPreferences.value };
      delete next[device.id];
      cameraPreferences.value = next;
      await writePreferences(next);
      // The URL is critical (the machine backend reads it): read it
      // fresh, and clear it only when it is the camera being removed —
      // removing an old, inactive row must not drop the live stream.
      if (!(await ipCameraUrl.load())) throw new Error("Could not read the IP camera URL");
      if (ipCameraUrl.value === device.id) {
        const cleared = await ipCameraUrl.save("");
        if (cleared.failed) throw new Error(cleared.failureReason || "Clearing the IP camera URL failed");
      }
      // Re-fetch so /devices drops the IP row. ``fetchDevices`` also
      // steps the active camera off the removed device id and
      // re-runs ``mergeStoredCamerasIntoDevices`` (via
      // ``hydratePreferences``) so any synthetic row that no longer
      // has a preference disappears on the next render.
      await fetchDevices();
      return true;
    } catch (requestError: unknown) {
      // eslint-disable-next-line no-console
      console.error("[camera] failed to delete IP camera:", requestError);
      error.value =
        requestError instanceof Error
          ? requestError.message
          : "Unable to delete IP camera";
      return false;
    }
  }

  return {
    devices,
    activeCameraId,
    cameraPreferences,
    preferencesHydrated,
    isLoading,
    error,
    streamMessage,
    visibleDevices,
    fetchDevices,
    hydratePreferences,
    cycleCamera,
    updatePreference,
    ensurePreference,
    deleteIpCamera,
    awaitInFlightPreferenceWrite,
    refreshStreamMessage,
    probeStreamFailure,
  };
});

export default useCameraStore;