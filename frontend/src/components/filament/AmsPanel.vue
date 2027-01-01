<script setup lang="ts">
// The filament unit card: an AMS ([ams], up to four slots).
import { computed, ref } from "vue";
import { storeToRefs } from "pinia";

import BaseButton from "../../ui/BaseButton.vue";
import BaseCard from "../../ui/BaseCard.vue";
import AmsMaterialEditor from "./AmsMaterialEditor.vue";
import type { AmsMaterial } from "../../facades/amsFacade";
import { useAms } from "../../composables/useAms";
import { useAuthStore } from "../../stores/authStore";
import { SystemState, useMachineStore } from "../../stores/stateFacade";

const ams = useAms();
const { state, busy } = ams;
const auth = useAuthStore();
const { systemState } = storeToRefs(useMachineStore());

const NO_SLOT = -1;
const UNKNOWN_SLOT = -2;

const configured = computed(() => state.value?.configured === true);
const SLOT_COUNT = computed(() => state.value?.slot_count ?? 4);
const connected = computed(() => state.value?.connected === true);
const changing = computed(() => state.value?.changing === true);
const current = computed(() => state.value?.current_slot ?? NO_SLOT);

/** The slots, also before the unit answered (placeholders). */
const slots = computed(() =>
  Array.from({ length: SLOT_COUNT.value }, (_, index) => {
    const slot = state.value?.slots?.find((s) => s.index === index);
    return {
      index,
      ready: slot?.status === "ready",
      status: slot?.status || "—",
      material: slot?.material ?? null,
    };
  }),
);

// A change moves the machine through MDI: only while it stands still.
const machineIdle = computed(() => ([SystemState.IDLE, SystemState.LOADED] as string[]).includes(systemState.value));
// FALSE in E-stop: the board refuses every move
const unitEnabled = computed(() => state.value?.enabled !== false);
const slotUnknown = computed(() => current.value === UNKNOWN_SLOT);
// While a change runs it is "unknown" by itself: do not ask for it then.
const moving = computed(() => ([SystemState.RUNNING, SystemState.BUSY, SystemState.PAUSED] as string[]).includes(systemState.value));
const askSlot = computed(() => slotUnknown.value && !moving.value);
const canChange = computed(() => unitEnabled.value && !slotUnknown.value &&
  connected.value && !changing.value && !busy.value && machineIdle.value && auth.can("machine.motion"));
const canUnit = computed(() => unitEnabled.value && connected.value && !changing.value && !busy.value && auth.can("heaters.control"));
const bufferText = computed(() => {
  const value = state.value?.buffer;
  if (value === null || value === undefined) return "";
  return typeof value === "boolean" ? (value ? "tension" : "slack") : value.toFixed(3);
});
const changeHint = computed(() => {
  if (!connected.value) return "The IO board that drives the AMS is not connected";
  if (!unitEnabled.value) return "E-stop: the unit does not move";
  if (changing.value) return "A tool change is running";
  if (!machineIdle.value) return "Only while the machine is on and idle (a print changes by itself)";
  if (slotUnknown.value) return "Say which slot is loaded first";
  if (!auth.can("machine.motion")) return "Log in to change filament";
  return "";
});

const currentText = computed(() => {
  if (current.value === NO_SLOT) return "none";
  if (current.value === UNKNOWN_SLOT) return "unknown";
  return `T${current.value}`;
});

// @intent:INT-0391 The filament unit card: an AMS ([ams], up to four slots)
function sensorClass(value: boolean | null | undefined): string {
  if (value === null || value === undefined) return "bg-gray-700 text-gray-400";
  return value ? "bg-green-700 text-green-100" : "bg-gray-700 text-gray-300";
}

// @intent:INT-0391 The filament unit card: an AMS ([ams], up to four slots)
function sensorText(value: boolean | null | undefined): string {
  if (value === null || value === undefined) return "?";
  return value ? "filament" : "empty";
}

// -- correcting the loaded slot after handling filament by hand -- //
const correction = ref<number>(NO_SLOT);
// @intent:INT-0391 The filament unit card: an AMS ([ams], up to four slots)
async function applyCorrection() {
  await ams.setCurrent(correction.value);
}

// -- what is in a slot (the slicer syncs it) -- //
const editing = ref<number | null>(null);
// @intent:INT-0391 The filament unit card: an AMS ([ams], up to four slots)
async function storeMaterial(material: AmsMaterial | null) {
  const index = editing.value;
  if (index !== null && (await ams.setMaterial(index, material)) && editing.value === index) editing.value = null;
}

// -- manual feed / wind back (setup) -- //
const manualOpen = ref(false);
const manualSlot = ref(0);
const manualLength = ref(50);
const manualSpeed = ref(20);
</script>

<template>
  <BaseCard v-if="configured" title="AMS" data-testid="ams-panel">
    <template #header-actions>
      <span
        class="rounded px-2 py-0.5 text-xs"
        :class="connected ? 'bg-green-800 text-green-100' : 'bg-red-900 text-red-100'"
        :title="connected ? `${state?.model} ${state?.firmware}` : 'The IO board that drives the AMS does not answer: its USB cable, power and firmware'"
        data-testid="ams-link"
      >
        {{ connected ? (state?.status === "busy" ? state?.action || "busy" : "ready") : "IO board not connected" }}
      </span>
    </template>

    <div class="space-y-4 p-4 text-sm">
      <div v-if="connected && !unitEnabled" class="rounded border border-red-700 bg-red-950/50 px-3 py-2 text-red-100"
           data-testid="ams-gated">
        E-stop: the AMS is stopped and does not move until E-stop is reset.
      </div>
      <!-- the change in progress / the last error -->
      <div v-if="changing" class="rounded border border-blue-700 bg-blue-950/60 px-3 py-2 text-blue-100" data-testid="ams-changing">
        Tool change: {{ state?.step || "working" }} …
      </div>
      <div v-else-if="state?.last_error || askSlot" class="space-y-2 rounded border border-red-700 bg-red-950/50 px-3 py-2 text-red-100"
           role="alert" data-testid="ams-error">
        <p v-if="state?.last_error">{{ state.last_error }}</p>
        <p v-if="askSlot" data-testid="ams-unknown">
          A change was interrupted, so the loaded slot is unknown. Check the filament and say which slot is loaded first.
        </p>
        <div class="flex flex-wrap items-center gap-2 text-xs text-red-200">
          <span>{{ askSlot ? "Loaded now:" : "Filament handled by hand? Loaded now:" }}</span>
          <select v-model.number="correction" class="rounded border border-red-700 bg-gray-900 px-2 py-1"
                  data-testid="ams-correction">
            <option :value="-1">none</option>
            <option v-for="n in SLOT_COUNT" :key="n" :value="n - 1">T{{ n - 1 }}</option>
          </select>
          <BaseButton size="sm" variant="secondary" :disabled="busy || !auth.can('machine.tune')" @click="applyCorrection">
            Set
          </BaseButton>
        </div>
      </div>

      <!-- slots -->
      <div class="grid grid-cols-2 gap-2 sm:grid-cols-4" data-testid="ams-slots">
        <div
          v-for="slot in slots"
          :key="slot.index"
          class="flex flex-col gap-2 rounded border p-2"
          :class="current === slot.index ? 'border-blue-500 bg-blue-950/40' : 'border-gray-700 bg-gray-900/50'"
          :data-testid="`ams-slot-${slot.index}`"
        >
          <div class="flex items-center gap-2">
            <div class="min-w-0">
              <div class="font-medium text-gray-100">T{{ slot.index }}</div>
              <div class="truncate text-xs text-gray-400">{{ slot.ready ? "filament" : slot.status }}</div>
            </div>
          </div>
          <button
            type="button"
            class="flex min-w-0 items-center gap-2 rounded border border-gray-700 px-2 py-1 text-left text-xs hover:border-gray-500 disabled:opacity-60"
            :disabled="!auth.can('machine.tune')"
            :title="auth.can('machine.tune') ? `Set the filament in T${slot.index} (for the slicer)` : 'Log in to set the filament'"
            :data-testid="`ams-material-${slot.index}`"
            @click="editing = editing === slot.index ? null : slot.index"
          >
            <span class="h-4 w-4 shrink-0 rounded-full border border-gray-500"
                  :style="slot.material ? { backgroundColor: slot.material.color } : undefined" />
            <span class="min-w-0">
              <span class="block truncate text-gray-100">{{ slot.material?.material ?? "Set filament" }}</span>
              <span v-if="slot.material?.name" class="block truncate text-gray-400">{{ slot.material.name }}</span>
            </span>
          </button>
          <span v-if="current === slot.index" class="text-xs font-semibold text-blue-300">loaded</span>
          <BaseButton
            v-else
            size="sm"
            variant="primary"
            :disabled="!canChange || !slot.ready"
            :title="changeHint || (slot.ready ? `Load T${slot.index}` : 'No filament in this slot')"
            :data-testid="`ams-load-${slot.index}`"
            @click="ams.load(slot.index)"
          >
            Load
          </BaseButton>
        </div>
      </div>

      <AmsMaterialEditor
        v-if="editing !== null"
        :slot-index="editing"
        :material="slots[editing]?.material ?? null"
        :busy="busy"
        @save="storeMaterial"
        @clear="storeMaterial(null)"
        @close="editing = null"
      />

      <!-- loaded slot, sensors, unload -->
      <div class="flex flex-wrap items-center gap-2 text-xs text-gray-300">
        <span>Loaded: <b class="text-gray-100" data-testid="ams-current">{{ currentText }}</b></span>
        <span class="rounded px-2 py-0.5" :class="sensorClass(state?.toolhead_sensor)" data-testid="ams-toolhead-sensor">
          toolhead: {{ sensorText(state?.toolhead_sensor) }}
        </span>
        <span v-if="state?.hub_sensor !== null && state?.hub_sensor !== undefined"
              class="rounded px-2 py-0.5" :class="sensorClass(state?.hub_sensor)">
          hub: {{ sensorText(state?.hub_sensor) }}
        </span>
        <span v-if="bufferText || state?.following" class="rounded bg-gray-800 px-2 py-0.5"
              :title="state?.following ? 'The AMS motor follows the extruder' : 'Buffer sensor (calibrate buffer_neutral / buffer_tension from it)'"
              data-testid="ams-buffer">
          {{ [bufferText && `buffer: ${bufferText}`, state?.following && "following"].filter(Boolean).join(" · ") }}
        </span>
        <span class="flex-1" />
        <BaseButton
          size="sm"
          variant="secondary"
          :disabled="!canChange || current === NO_SLOT"
          :title="changeHint || 'Cut and wind the loaded filament back'"
          data-testid="ams-unload"
          @click="ams.unload()"
        >
          Unload
        </BaseButton>
      </div>

      <!-- manual feed / wind back -->
      <div class="border-t border-gray-700 pt-3 text-xs text-gray-300">
        <button type="button" class="text-gray-400 hover:text-gray-200" @click="manualOpen = !manualOpen">
          {{ manualOpen ? "▾" : "▸" }} Manual feed (setup)
        </button>
        <div v-if="manualOpen" class="mt-2 flex flex-wrap items-center gap-2" data-testid="ams-manual">
          <select v-model.number="manualSlot" class="rounded border border-gray-600 bg-gray-900 px-2 py-1" aria-label="Slot">
            <option v-for="n in SLOT_COUNT" :key="n" :value="n - 1">T{{ n - 1 }}</option>
          </select>
          <input v-model.number="manualLength" type="number" min="1" max="2000"
                 class="w-20 rounded border border-gray-600 bg-gray-900 px-2 py-1" aria-label="Length (mm)" />
          <span>mm at</span>
          <input v-model.number="manualSpeed" type="number" min="1" max="80"
                 class="w-16 rounded border border-gray-600 bg-gray-900 px-2 py-1" aria-label="Speed (mm/s)" />
          <span>mm/s</span>
          <BaseButton size="sm" variant="secondary" :disabled="!canUnit"
                      @click="ams.feed(manualSlot, manualLength, manualSpeed)">Feed</BaseButton>
          <BaseButton size="sm" variant="secondary" :disabled="!canUnit"
                      @click="ams.unwind(manualSlot, manualLength, manualSpeed)">Wind back</BaseButton>
        </div>
      </div>
    </div>
  </BaseCard>
</template>
