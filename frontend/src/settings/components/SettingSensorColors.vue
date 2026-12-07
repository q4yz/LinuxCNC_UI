<script setup lang="ts">
// Editor for the per-sensor colour map. One swatch row per sensor the
// dashboard currently reports. Saves on ``change`` (picker closed), not
// on every ``input`` tick, so dragging through the palette is one save.
// The colour being picked is a local draft until it is saved: the sensor
// list re-renders with every 1 Hz snapshot, and binding the stored colour
// alone set the open picker back to it each second.
import { computed, reactive } from "vue";
import { storeToRefs } from "pinia";
import { useTemperatureStore } from "../../stores/temperatureStore";
import type { SensorColorsSetting } from "../types/SensorColorsSetting";

const props = defineProps<{ setting: SensorColorsSetting }>();

const temperatureStore = useTemperatureStore();
const { sensors } = storeToRefs(temperatureStore);

const SENSOR_NAME = /^[a-z][a-z0-9_-]{0,40}$/;
const sensorNames = computed(() => Object.keys(sensors.value || {}).filter((n) => SENSOR_NAME.test(n)));

const drafts = reactive<Record<string, string>>({});

// @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
const colorOf = (name: string) => drafts[name] ?? temperatureStore.colorFor(name);

// @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
function onInput(name: string, event: Event) {
  const hex = (event.target as HTMLInputElement | null)?.value;
  if (hex) drafts[name] = hex;
}

// @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
async function onChange(name: string, event: Event) {
  const hex = (event.target as HTMLInputElement | null)?.value;
  if (!hex) return;
  drafts[name] = hex;
  try {
    await props.setting.setColor(name, hex);
  } finally {
    // saved (the stored colour is this one) or failed (back to the stored one)
    if (drafts[name] === hex) delete drafts[name];
  }
}
</script>

<template>
  <p v-if="sensorNames.length === 0" class="text-xs text-gray-500 italic">
    No sensors reported yet.
  </p>
  <!-- one sensor per line: its name, then its swatch in the value column -->
  <ul v-else class="grid grid-cols-[auto_auto] items-center gap-x-3 gap-y-1.5" data-testid="sensor-color-list">
    <li v-for="name in sensorNames" :key="name" class="contents">
      <span class="flex items-center justify-end gap-2">
        <span
            class="inline-block h-3 w-3 shrink-0 rounded-full border border-gray-600"
            :style="{ backgroundColor: colorOf(name) }"
        ></span>
        <span class="font-mono text-xs text-gray-200 uppercase">{{ name }}</span>
      </span>
      <input
          type="color"
          :value="colorOf(name)"
          class="h-6 w-8 cursor-pointer rounded border border-gray-600 bg-gray-900"
          :aria-label="`${name} colour`"
          :title="colorOf(name)"
          :data-testid="`setting-${setting.key}-${name}`"
          @input="(e) => onInput(name, e)"
          @change="(e) => onChange(name, e)"
      >
    </li>
  </ul>
</template>
