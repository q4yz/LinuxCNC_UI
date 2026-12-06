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

const colorOf = (name: string) => drafts[name] ?? temperatureStore.colorFor(name);

function onInput(name: string, event: Event) {
  const hex = (event.target as HTMLInputElement | null)?.value;
  if (hex) drafts[name] = hex;
}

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
  <div class="w-full">
    <p v-if="sensorNames.length === 0" class="text-xs text-gray-500 italic">
      No sensors reported yet.
    </p>
    <ul v-else class="flex flex-wrap gap-x-4 gap-y-1.5">
      <li
          v-for="name in sensorNames"
          :key="name"
          class="flex items-center gap-2 py-0.5"
      >
        <span
            class="inline-block h-3 w-3 rounded-full border border-gray-600"
            :style="{ backgroundColor: colorOf(name) }"
        ></span>
        <span class="font-mono text-xs text-gray-200 uppercase">{{ name }}</span>
        <input
            type="color"
            :value="colorOf(name)"
            class="h-6 w-8 cursor-pointer rounded border border-gray-600 bg-gray-900"
            :aria-label="`${name} colour`"
            :data-testid="`setting-${setting.key}-${name}`"
            @input="(e) => onInput(name, e)"
            @change="(e) => onChange(name, e)"
        >
      </li>
    </ul>
  </div>
</template>
