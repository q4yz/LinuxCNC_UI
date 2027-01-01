<script setup lang="ts">
// The active work coordinate system (G54 ... G59.3), shown and switched.
import { storeToRefs } from 'pinia'
import { WORK_COORDINATE_SYSTEMS } from '../../config/gcodes'
import { useMachineStore } from '../../stores/machine'
import BaseSelect from '../../ui/BaseSelect.vue'

const store = useMachineStore()
const { isMachineOn, status } = storeToRefs(store)

// The select shows the backend's ``g5x_index`` (telemetry) and only
// *requests* a change; BaseSelect keeps the requested WCS on screen
// until telemetry echoes it back, or reverts after its sync timeout.
// @intent:INT-0569 Active work coordinate system dropdown
function select(index: string | number): void {
  const system = WORK_COORDINATE_SYSTEMS.find((s) => s.index === Number(index))
  if (system) void store.setCoordinateSystem(system.name)
}
</script>

<template>
  <BaseSelect
      :model-value="status.g5xIndex"
      label="Work Coordinate System"
      title="Work Coordinate System"
      class="text-xs"
      :disabled="!isMachineOn"
      data-test="wcs-select"
      @update:model-value="select"
  >
    <option v-for="system in WORK_COORDINATE_SYSTEMS" :key="system.index" :value="system.index">
      {{ system.name }}
    </option>
  </BaseSelect>
</template>
