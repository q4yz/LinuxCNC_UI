<script setup lang="ts">
// Extruder card — heat + motion in one surface. The top half is
// the shared ``HeaterControls`` block (Actual / Target / Set Temp);
// the bottom half is the motion block (Speed input + Retract /
// Extrude + logarithmic distance slider). The motion block owns
// ``EXTRUDER_DISTANCE_OPTIONS`` and the ``distanceFor`` clamp that
// used to live in the panel itself — they were extracted here when
// the per-type markup was split into focused cards.
//
// Local ``setSpeed`` / ``distanceIndex`` ref pattern — see
// SpindleCard.vue for the rationale (the base-thread snapshot
// replaces ``props.tool`` every 1 s, so binding ``v-model`` to
// ``props.tool.set_speed`` would wipe the typed value within a
// second).

import { ref, watch } from "vue";

import type { Extruder } from "../../entities/tools/Extruder";
import { useToolStore } from "../../stores/toolsStore";
import HeaterControls from "./HeaterControls.vue";
import { BaseButton } from "../../ui/index.ts";
import BaseInput from "../../ui/BaseInput.vue";
import { useSharedValue } from "../../composables/useSharedValue";

const props = defineProps<{ tool: Extruder }>();

const toolStore = useToolStore();

// Logarithmic millimetre values for the extruder distance slider.
// Index 0 = 0.1 mm, index 4 = 100 mm.
const EXTRUDER_DISTANCE_OPTIONS = Object.freeze([0.1, 1, 10, 50, 100]);

// Local working state — seeded from the snapshot on first arrival
// and re-seeded when the operator switches chips. ``distanceIndex
// = 2`` (10 mm) is the historical default the dashboard used
// before the per-card extraction.
const setSpeed = ref(0);
const distanceIndex = ref(2);

// @intent:INT-0106 Machine cards show store state and send commands through facades
function seedFromTool() {
  setSpeed.value = 300;
  distanceIndex.value = 2;
}
seedFromTool();
watch(() => props.tool?.id, seedFromTool);

// Speed and distance are the same on every client (#128): a change is
// sent on commit, another client's change is taken over.
const { publish: publishSpeed } = useSharedValue(() => `extruder.${props.tool.id}.speed`, setSpeed, {
  accept: (v) => (typeof v === "number" && v > 0 ? v : undefined),
});
const { publish: publishDistance } = useSharedValue(() => `extruder.${props.tool.id}.distance`, distanceIndex, {
  accept: (v) => (Number.isInteger(v) && (v as number) >= 0 && (v as number) < EXTRUDER_DISTANCE_OPTIONS.length
    ? (v as number) : undefined),
});

// @intent:INT-0106 Machine cards show store state and send commands through facades
function distanceFor() {
  return EXTRUDER_DISTANCE_OPTIONS[distanceIndex.value];
}

// @intent:INT-0106 Machine cards show store state and send commands through facades
function handleExtruder(action: "extrude" | "retract") {
  toolStore.sendExtruderCommand(
    props.tool.id,
    action,
    distanceFor(),
    setSpeed.value,
  );
}
</script>

<template>
  <div class="space-y-6">
    <HeaterControls :tool-id="tool.id" :heater="tool.heater" />

    <div class="border-t border-gray-700 pt-4 flex gap-4 flex-wrap items-end">
      <div class="flex-1 min-w-[140px]">
        <label class="block text-xs text-gray-400 mb-1">
          Speed (mm/min)
        </label>
        <BaseInput
          v-model.number="setSpeed"
          type="number"
          class="w-full"
          @change="publishSpeed()"
        />
      </div>
      <div class="flex items-end gap-2">
        <BaseButton variant="secondary" @click="handleExtruder('retract')">
          <template #icon><span class="mr-1">&uarr;</span></template>
          Retract
        </BaseButton>
        <BaseButton variant="primary" @click="handleExtruder('extrude')">
          <template #icon><span class="mr-1">&darr;</span></template>
          Extrude
        </BaseButton>
      </div>
    </div>

    <div class="bg-gray-900 p-3 rounded border border-gray-700">
      <div class="flex justify-between text-xs text-gray-400 mb-2">
        <span>Distance (mm)</span>
        <span class="font-mono text-blue-400 font-bold">
          {{ distanceFor() }} mm
        </span>
      </div>
      <input
        v-model.number="distanceIndex"
        type="range"
        min="0"
        :max="EXTRUDER_DISTANCE_OPTIONS.length - 1"
        step="1"
        class="w-full accent-blue-500"
        @change="publishDistance()"
      >
      <div class="flex justify-between text-xs text-gray-500 mt-2 font-mono px-1">
        <span v-for="val in EXTRUDER_DISTANCE_OPTIONS" :key="val">
          {{ val }}
        </span>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Hide native number input spinners so the speed input matches the
   dashboard's other controls. ``:deep()`` reaches the input inside
   the shared ``BaseInput`` primitive. */
:deep(input[type="number"]::-webkit-inner-spin-button),
:deep(input[type="number"]::-webkit-outer-spin-button) {
  -webkit-appearance: none;
  margin: 0;
}
:deep(input[type="number"]) {
  -moz-appearance: textfield;
}
</style>