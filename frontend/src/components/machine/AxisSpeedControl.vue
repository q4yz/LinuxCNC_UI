<script setup lang="ts">
// The Tuning card: speed multiplier and max speed, and — while a program
// runs or is paused — its live Z offset, flow and pressure advance.
import {storeToRefs} from "pinia";
import useMachineStore from "../../stores/machine";
import {useBaseThreadStore} from "../../stores/baseThread";
import {useConsoleStore} from "../../stores/console";
import {computed} from "vue";
import BaseRange from "../../ui/BaseRange.vue";
import BaseCard from "../../ui/BaseCard.vue";
import PrintTuningControls from "../print/PrintTuningControls.vue";
import {SystemState, useMachineStore as useStateFacadeStore} from "../../stores/stateFacade";
import {useSpeedUnit} from "../../settings/definitions/units";
import {SpeedUnit, formatSpeedValue, speedFromMmPerSec, speedSymbol, speedToMmPerSec} from "../../entities/common/Unit";

const store = useMachineStore()
const consoleStore = useConsoleStore()
const {  isMachineOn } = storeToRefs(store)
const { maxAxisVelocity, speedOverride } = storeToRefs(useBaseThreadStore())
const { systemState } = storeToRefs(useStateFacadeStore())
const isProgramActive = computed(() =>
    systemState.value === SystemState.RUNNING || systemState.value === SystemState.PAUSED)

// Max Speed is shown and set in the chosen speed unit (Settings →
// Machine → Speed unit); the backend takes whole mm/min.
const unit = useSpeedUnit()
const unitSymbol = computed(() => speedSymbol(unit.value))
const inMmPerMin = computed(() => unit.value === SpeedUnit.MM_PER_MIN)
// mm/s: 0.5 mm/s (30 mm/min) steps; mm/min: 10 mm/min.
const maxSpeedStep = computed(() => (inMmPerMin.value ? 10 : 0.5))
// What still counts as the backend echoing a request (it rounds to 0.1 mm/min).
const maxSpeedTolerance = computed(() => (inMmPerMin.value ? 1 : 1 / 60))

// Slider top = max of all axis velocity limits, the machine's own
// [AXIS_*] MAX_VELOCITY. ``null`` until known — the slider is disabled
// rather than sized from a guessed speed.
const maxSpeedLimit = computed<number | null>(() =>
    maxAxisVelocity.value === null ? null : roundToStep(speedFromMmPerSec(maxAxisVelocity.value, unit.value)))

// @intent:INT-0106 Machine cards show store state and send commands through facades
function roundToStep(value: number): number {
  const step = maxSpeedStep.value
  return Math.round(value / step) * step
}

// Both sliders show what LinuxCNC actually applies — the base-thread
// store's ``speedOverride`` (stat.feedrate / stat.max_velocity, 1 Hz).
// ``null`` until reported. BaseRange keeps a requested value on screen
// until this read-back echoes it, or reverts after its sync timeout.
const speedMultiplier = computed(() => speedOverride.value.feedOverridePercent) // %
const maxSpeed = computed(() => {  // in the chosen unit
  const mmPerSec = speedOverride.value.maxVelocity
  return mmPerSec === null ? null : speedFromMmPerSec(mmPerSec, unit.value)
})

// ``/axis/settings`` takes both values in one call, so a change re-sends
// the other one's *current backend* value. While that is unknown nothing
// can be sent without inventing it — refuse loudly instead.
// @intent:INT-0106 Machine cards show store state and send commands through facades
async function applyAxisSettings(multiplierPct: number | null, limit: number | null, changed: string) {
  // ``limit`` is in the chosen unit
  if (multiplierPct === null || limit === null) {
    const missing = multiplierPct === null ? 'Speed Multiplier' : 'Max Speed'
    consoleStore.warning(`${changed} not sent: ${missing} not reported by the backend yet — both are sent together`)
    return
  }
  // The endpoint takes whole mm/min; a read-back like 4199.4 would 422.
  await store.updateAxisSettings(multiplierPct / 100, Math.round(speedToMmPerSec(limit, unit.value) * 60))
}

// @intent:INT-0106 Machine cards show store state and send commands through facades
function handleSpeedMultiplierChange(value: number) {
  void applyAxisSettings(value, maxSpeed.value, 'Speed Multiplier')
}

// @intent:INT-0106 Machine cards show store state and send commands through facades
function handleMaxSpeedChange(value: number) {
  void applyAxisSettings(speedMultiplier.value, value, 'Max Speed')
}
</script>

<template>


  <BaseCard title="Tuning" icon="speed">
   <div class="space-y-3 p-4">
    <!-- Speed Multiplier (Feed Override) -->
    <div>
      <BaseRange
          :model-value="speedMultiplier"
          label="Speed Multiplier"
          :tolerance="0.5"
          @update:model-value="handleSpeedMultiplierChange"
          min="0"
          max="400"
          step="1"
          :disabled="!isMachineOn"
      >
        <template #header="{ value }">
          <div class="flex justify-between items-end mb-2">
            <label class="text-sm font-semibold text-gray-300 uppercase tracking-wider">Speed Multiplier</label>
            <span class="font-mono text-lg text-blue-400 font-bold">{{ value ?? '—' }}%</span>
          </div>
        </template>
      </BaseRange>
    </div>

    <!-- Max Speed (Absolute) -->
    <div>
      <BaseRange
          :model-value="maxSpeed"
          label="Max Speed"
          :tolerance="maxSpeedTolerance"
          @update:model-value="handleMaxSpeedChange"
          min="0"
          :max="maxSpeedLimit ?? undefined"
          :step="maxSpeedStep"
          :disabled="!isMachineOn || maxSpeedLimit === null"
      >
        <template #header="{ value }">
          <div class="flex justify-between items-end mb-2">
            <label class="text-sm font-semibold text-gray-300 uppercase tracking-wider">Max Speed</label>
            <span class="font-mono text-lg text-blue-400 font-bold">{{ value === null ? '—' : formatSpeedValue(value, unit) }} {{ unitSymbol }}</span>
          </div>
        </template>
      </BaseRange>
    </div>

    <!-- The running program's Z offset, flow, pressure advance -->
    <PrintTuningControls v-if="isProgramActive" />
   </div>
  </BaseCard>

</template>

<style scoped>

</style>
