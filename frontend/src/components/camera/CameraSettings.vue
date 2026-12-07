<script setup lang="ts">
// Camera display preferences (per detected device): custom name,
// rotation, mirror, hide-from-cycle, remove IP camera. Rendered as the
// editor of the ``camera.preferences`` UI setting; the IP camera URL
// has its own setting editor (``SettingIpCameraUrl``).
import { onMounted } from "vue";
import { storeToRefs } from "pinia";

import { ModalButtonStyle, useConfirm } from "../../core/confirm";
import { useCameraStore, defaultPreferenceForActive } from "../../stores/cameraStore";
import type { CameraDevice, EditablePreferenceKey } from "../../stores/cameraTypes";
import { BaseButton } from "../../ui/index.ts";
import BaseInput from "../../ui/BaseInput.vue";

const store = useCameraStore();
const {
  devices,
  cameraPreferences,
  isLoading: devicesLoading,
  error: devicesError,
  preferencesHydrated,
  streamMessage,
} = storeToRefs(store);

// @intent:INT-0106 Machine cards show store state and send commands through facades
function preferenceFor(id: string) {
  return cameraPreferences.value[id] ?? defaultPreferenceForActive();
}

// Canonical rotation angles rendered as the chip-row selector.
// Must match the backend ``ALLOWED_ROTATIONS`` frozenset and the
// frontend store's ``ROTATE_VALUES`` whitelist. Kept as a single
// ordered tuple so the chip row renders 0° → 90° → 180° → 270° in
// reading order and the validator, the buttons, and the on-disk
// schema stay in sync.
const ROTATE_OPTIONS: readonly number[] = [0, 90, 180, 270];

// @intent:INT-0106 Machine cards show store state and send commands through facades
function updateBooleanPreference(
  id: string,
  key: EditablePreferenceKey,
  event: Event,
): void {
  const target = event.target as HTMLInputElement;
  store.updatePreference(id, key, target.checked);
}

// @intent:INT-0106 Machine cards show store state and send commands through facades
function updateRotatePreference(id: string, value: number): void {
  store.updatePreference(id, "rotate", value);
}

/**
 * Confirm-and-delete an IP camera row. The store action clears the
 * ``ip_camera_url`` and drops the matching preference row in one
 * round-trip, so the persisted settings never orphan the removed
 * camera's custom name.
 */
// @intent:INT-0106 Machine cards show store state and send commands through facades
async function confirmRemove(device: CameraDevice | null | undefined): Promise<void> {
  if (!device || device.source !== "ip") return;
  const shouldRemove = await useConfirm({
    title: "Remove IP camera?",
    question: `Remove "${device.id}" from this machine? The custom name and preferences for this camera will be deleted.`,
    confirmButtonText: "Remove",
    confirmButtonStyle: ModalButtonStyle.DANGER,
    rejectButtonText: "Cancel",
  });
  if (!shouldRemove) return;
  await store.deleteIpCamera(device);
}

onMounted(() => {
  store.fetchDevices();
  store.refreshStreamMessage();
});
</script>

<template>
  <div class="space-y-2">
    <div class="flex items-center justify-end">
      <BaseButton
        variant="secondary"
        size="sm"
        :loading="devicesLoading"
        @click="store.fetchDevices()"
      >
        {{ devicesLoading ? "Refreshing..." : "Refresh Devices" }}
      </BaseButton>
    </div>

    <p v-if="devicesError" class="text-xs text-red-300" role="alert">
      {{ devicesError }}
    </p>

    <div
      v-if="!devicesLoading && devices.length === 0"
      class="py-3 text-center text-xs text-gray-500"
    >
      <p v-if="streamMessage" class="font-semibold text-amber-300">
        Camera unavailable: <span class="font-normal text-gray-300">{{ streamMessage }}</span>
      </p>
      <p v-else>
        No cameras detected.
      </p>
    </div>

    <div
      v-else-if="!preferencesHydrated"
      class="py-3 text-center text-xs text-gray-500"
      aria-busy="true"
    >
      Loading preferences…
    </div>

    <ul v-else class="divide-y divide-gray-700/50">
      <li
        v-for="(device, index) in devices"
        :key="device.id"
        class="py-2.5"
      >
        <div class="flex flex-col gap-2.5 lg:flex-row lg:items-center">
          <div class="min-w-0 flex-1">
            <div class="mb-1 flex flex-wrap items-center gap-1.5">
              <span class="truncate text-sm font-medium text-gray-100" :title="device.id">
                {{ device.name }}
              </span>
              <span class="rounded bg-gray-700/80 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-gray-300">
                {{ device.source }}
              </span>
            </div>
            <BaseInput
              :id="`camera-custom-name-${index}`"
              type="text"
              :model-value="preferenceFor(device.id).customName"
              placeholder="Custom name (optional)"
              class="w-full"
              @update:model-value="(v) => store.updatePreference(device.id, 'customName', String(v ?? ''))"
            />
          </div>

          <div class="flex flex-wrap items-center gap-3 lg:shrink-0">
            <!-- Rotation chip row. Four buttons (0° / 90° / 180° /
                 270°) render the canonical quarter-turn angles;
                 the active one uses the page's blue accent so the
                 current state is obvious at a glance. Each click
                 routes through ``updatePreference(id, 'rotate',
                 value)`` so the serialised write chain still
                 serialises rapid clicks in order. -->
            <div
              class="flex items-center gap-0.5 rounded border border-gray-700 bg-gray-900 p-0.5"
              role="radiogroup"
              :aria-label="`Rotate camera ${device.name}`"
            >
              <button
                v-for="angle in ROTATE_OPTIONS"
                :key="angle"
                type="button"
                role="radio"
                :aria-checked="preferenceFor(device.id).rotate === angle"
                :class="[
                  'rounded px-2 py-0.5 text-xs font-semibold transition-colors',
                  preferenceFor(device.id).rotate === angle
                    ? 'bg-blue-600 text-white'
                    : 'text-gray-300 hover:bg-gray-700',
                ]"
                @click="updateRotatePreference(device.id, angle)"
              >
                {{ angle }}°
              </button>
            </div>
            <label class="flex cursor-pointer select-none items-center gap-1.5 text-xs text-gray-200">
              <input
                type="checkbox"
                :checked="preferenceFor(device.id).mirror"
                class="h-4 w-4 rounded border-gray-600 bg-gray-900 text-blue-500 focus:ring-blue-500"
                @change="updateBooleanPreference(device.id, 'mirror', $event)"
              >
              Mirror
            </label>
            <label class="flex cursor-pointer select-none items-center gap-1.5 text-xs text-gray-200">
              <input
                type="checkbox"
                :checked="preferenceFor(device.id).hidden"
                class="h-4 w-4 rounded border-gray-600 bg-gray-900 text-blue-500 focus:ring-blue-500"
                @change="updateBooleanPreference(device.id, 'hidden', $event)"
              >
              Hide from cycle
            </label>
          </div>

          <!-- Remove button: only IP cameras are user-removable from
               this surface; USB cameras come and go with the host
               hardware. The action clears the URL and drops the
               preference row so the persisted settings stay clean. -->
          <div v-if="device.source === 'ip'" class="flex shrink-0">
            <BaseButton
              variant="danger"
              size="sm"
              :title="`Remove ${device.id}`"
              @click="confirmRemove(device)"
            >
              Remove
            </BaseButton>
          </div>
        </div>
      </li>
    </ul>
  </div>
</template>