<script setup lang="ts">
// What is in one AMS slot: type, colour, brand, temperatures. The slicer
// reads it in its filament sync. Nothing on the machine changes.
import { computed, ref, watch } from "vue";

import BaseButton from "../../ui/BaseButton.vue";
import { FILAMENT_TYPES, filamentType } from "../../core/filamentTypes";
import type { AmsMaterial } from "../../facades/amsFacade";

const props = defineProps<{ slotIndex: number; material: AmsMaterial | null; busy: boolean }>();
const emit = defineEmits<{ save: [material: AmsMaterial]; clear: []; close: [] }>();

const type = ref("");
const color = ref("#FFFFFF");
const name = ref("");
const nozzle = ref<number | "">(0);
const bed = ref<number | "">(0);

// Filled when the editor opens for a slot, not on every snapshot: that
// would throw away what is being typed.
watch(() => props.slotIndex, () => {
  type.value = props.material?.material ?? "";
  color.value = props.material?.color ?? "#FFFFFF";
  name.value = props.material?.name ?? "";
  nozzle.value = props.material?.nozzle_temp ?? 0;
  bed.value = props.material?.bed_temp ?? 0;
}, { immediate: true });

const valid = computed(() => /^[A-Za-z0-9][A-Za-z0-9 +-]{0,31}$/.test(type.value.trim()));

// @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
function applyTypeDefaults(): void {
  const known = filamentType(type.value);
  if (!known) return;
  type.value = known.name;
  nozzle.value = known.nozzle;
  bed.value = known.bed;
}

// @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
function save(): void {
  if (!valid.value || props.busy) return;
  emit("save", {
    material: type.value.trim().toUpperCase(),
    color: color.value.toUpperCase(),
    name: name.value.trim(),
    nozzle_temp: Math.round(Number(nozzle.value) || 0),
    bed_temp: Math.round(Number(bed.value) || 0),
  });
}
</script>

<template>
  <form class="space-y-3 rounded border border-gray-600 bg-gray-900/70 p-3 text-xs text-gray-300"
        data-testid="ams-material-editor" @submit.prevent="save">
    <div class="font-medium text-gray-100">Filament in T{{ slotIndex }}</div>
    <div class="grid grid-cols-2 gap-2 sm:grid-cols-5">
      <label class="flex flex-col gap-1">Type
        <input v-model="type" list="ams-filament-types" maxlength="32" placeholder="PLA" autocomplete="off"
               class="min-w-0 rounded border border-gray-600 bg-gray-900 px-2 py-1" data-testid="ams-material-type"
               @change="applyTypeDefaults" />
        <datalist id="ams-filament-types">
          <option v-for="known in FILAMENT_TYPES" :key="known.name" :value="known.name" />
        </datalist>
      </label>
      <label class="flex flex-col gap-1">Colour
        <input v-model="color" type="color" class="h-7 w-full rounded border border-gray-600 bg-gray-900"
               data-testid="ams-material-color" />
      </label>
      <label class="flex flex-col gap-1">Brand / note
        <input v-model="name" maxlength="64" class="min-w-0 rounded border border-gray-600 bg-gray-900 px-2 py-1" />
      </label>
      <label class="flex flex-col gap-1">Nozzle °C
        <input v-model.number="nozzle" type="number" min="0" max="500"
               class="min-w-0 rounded border border-gray-600 bg-gray-900 px-2 py-1" />
      </label>
      <label class="flex flex-col gap-1">Bed °C
        <input v-model.number="bed" type="number" min="0" max="200"
               class="min-w-0 rounded border border-gray-600 bg-gray-900 px-2 py-1" />
      </label>
    </div>
    <p class="text-gray-400">For the slicer's filament sync; it heats nothing here. 0 °C: the slicer's own temperature.</p>
    <div class="flex flex-wrap gap-2">
      <BaseButton size="sm" variant="primary" type="submit" :disabled="busy || !valid" data-testid="ams-material-save"
                  @click.prevent="save">Save</BaseButton>
      <BaseButton v-if="material" size="sm" variant="secondary" type="button" :disabled="busy"
                  @click="emit('clear')">Clear</BaseButton>
      <BaseButton size="sm" variant="secondary" type="button" @click="emit('close')">Close</BaseButton>
    </div>
  </form>
</template>
