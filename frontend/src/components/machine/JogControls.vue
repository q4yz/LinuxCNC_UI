<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ComponentPublicInstance } from 'vue'
import { storeToRefs } from 'pinia'
import { useMachineStore } from '../../stores/machine'
import { useConsoleStore } from '../../stores/console'
import { useBaseThreadStore } from '../../stores/baseThread'
import { SystemState, useMachineStore as useMachineFacade } from '../../stores/stateFacade'
import BaseRange from "../../ui/BaseRange.vue";
import {BaseButton} from "../../ui/index.ts";
import BaseCard from "../../ui/BaseCard.vue";
import { useSharedValue } from '../../composables/useSharedValue'
import { useSpeedUnit } from '../../settings/definitions/units'
import { formatSpeed, speedFromMmPerSec } from '../../entities/common/Unit'
import { fromSlider, speedMarks, SpeedScale, toSlider } from '../../helpers/speedScale'
import { jogSpeedScale } from '../../settings/definitions/machine'



const machineStore = useMachineStore()
const consoleStore = useConsoleStore()
const { defaultJogVelocity } = storeToRefs(machineStore)
const { maxAxisVelocity } = storeToRefs(useBaseThreadStore())
const { systemState } = storeToRefs(useMachineFacade())

// No jogging while a program runs.
const jogBlocked = computed(() => systemState.value === SystemState.RUNNING)

// Slider top = log10(max of all axis velocity limits, mm/s) — the
// machine's own [AXIS_*] MAX_VELOCITY, not a hard-coded speed. ``null``
// until the static axes arrive (and stays null for a machine config
// without axis limits).
const maxSliderPos = computed<number | null>(() =>
    maxAxisVelocity.value === null ? null : Math.log10(maxAxisVelocity.value))
// @intent:INT-0399 JogControls
const clampSlider = (pos: number, max: number) => Math.min(max, Math.max(-1, pos))

// Locally tracked axes that currently have an active continuous jog.
const activeJogAxes = ref(new Set<number>())

// Key ledger to ensure a window blur doesn't orphan a keyup event.
const keysHeldForJog = ref(new Set<string>())

// Slider position (log10 of mm/s). ``null`` until the backend's
// fastest axis limit is known. Starts at ``DEFAULT_JOG_VELOCITY``
// (stores/machine), capped to the fastest axis limit.
const sliderPos = ref<number | null>(null)
const sliderTouched = ref(false)
// Needs the axis limit to clamp to (a default above the fastest axis is
// capped); re-seeds when the stored default arrives, unless touched.
watch([defaultJogVelocity, maxSliderPos], ([velocity, max]) => {
  if (max === null) {
    sliderPos.value = null
    return
  }
  if (sliderPos.value !== null && sliderPos.value > max) sliderPos.value = max
  if (sliderTouched.value || !Number.isFinite(velocity) || velocity <= 0) return
  sliderPos.value = clampSlider(Math.log10(velocity), max)
}, { immediate: true })
const jogSpeed = computed<number | null>(() => (sliderPos.value === null ? null : Math.pow(10, sliderPos.value)))
// Shown in the chosen speed unit (Settings → Machine → Speed unit).
const speedUnit = useSpeedUnit()

// The slider itself: linear or logarithmic (Settings → Machine).
const MIN_SLIDER_SPEED = 10 ** 0.5 // mm/s
const scale = computed(() => jogSpeedScale.value ?? SpeedScale.LOG)
const maxSpeed = computed(() => (maxSliderPos.value === null ? null : Math.pow(10, maxSliderPos.value)))
const marks = computed(() => (maxSpeed.value === null ? [] : speedMarks(
    speedFromMmPerSec(MIN_SLIDER_SPEED, speedUnit.value),
    speedFromMmPerSec(maxSpeed.value, speedUnit.value),
    scale.value,
)))

// The jog speed every client shows (#128): sent as mm/s, so another
// client clamps it to its own axis limit. A received speed counts as
// touched — the stored default no longer re-seeds it.
const sharedJogSpeed = ref<number | null>(null)
const { publish: publishJogSpeed } = useSharedValue('jog.speed', sharedJogSpeed)
watch(sharedJogSpeed, (velocity) => {
  if (velocity === null || !(velocity > 0) || maxSliderPos.value === null) return
  if (jogSpeed.value !== null && Math.abs(jogSpeed.value - velocity) < 1e-9) return
  sliderTouched.value = true
  sliderPos.value = clampSlider(Math.log10(velocity), maxSliderPos.value)
})

// The jog speed is local UI state — nothing reads it back from the
// backend — so a slider change is confirmed by assigning it here
// (the "wire the optimistic value in" half of BaseRange's contract).
// @intent:INT-0399 JogControls
const setSliderPos = (value: number) => {
  if (maxSliderPos.value === null) return
  sliderTouched.value = true
  sliderPos.value = clampSlider(value, maxSliderPos.value)
  sharedJogSpeed.value = Math.pow(10, sliderPos.value)
  publishJogSpeed()
}

// +/- keys: scale from the current speed; nothing to scale while unsynced.
// @intent:INT-0399 JogControls
const nudgeSlider = (delta: number) => {
  if (sliderPos.value === null) {
    consoleStore.warning('Jog speed: not synced from the backend yet — +/- ignored')
    return
  }
  setSliderPos(sliderPos.value + delta)
}

const containerRef = ref<ComponentPublicInstance | null>(null)
const isActive = ref(false)

// The card is a component instance; the focusable element lives on ``$el``.
// @intent:INT-0399 JogControls
const focusEl = (): HTMLElement | null => {
  const inst = containerRef.value
  if (!inst) return null
  return (inst.$el as HTMLElement | undefined) ?? null
}

const KEY_BINDINGS: Record<string, { axis: number; direction: number }> = {
  // Standard Arrow Keys
  ArrowRight: { axis: 0, direction: 1 },
  ArrowLeft: { axis: 0, direction: -1 },
  ArrowUp: { axis: 1, direction: 1 },
  ArrowDown: { axis: 1, direction: -1 },
  PageUp: { axis: 2, direction: 1 },
  PageDown: { axis: 2, direction: -1 },

  // Numpad Keys (NumLock ON)
  Numpad6: { axis: 0, direction: 1 },   // Right
  Numpad4: { axis: 0, direction: -1 },  // Left
  Numpad8: { axis: 1, direction: 1 },   // Back (Up)
  Numpad2: { axis: 1, direction: -1 },  // Forward (Down)
  Numpad9: { axis: 2, direction: 1 },   // Z-Up
  Numpad3: { axis: 2, direction: -1 }   // Z-Down
}

// All keys that can cause a browser scroll. We aggressively preventDefault
// on these so the page doesn't jump around while jogging.
const SCROLL_KEYS = [
  'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight',
  'PageUp', 'PageDown', 'Space', 'Home', 'End',
  'Numpad8', 'Numpad2', 'Numpad4', 'Numpad6', 'Numpad9', 'Numpad3'
]

// @intent:INT-0399 JogControls
const isTypingInField = () => {
  const element = document.activeElement as HTMLElement | null
  return Boolean(
    element &&
      (element.tagName === 'INPUT' ||
        element.tagName === 'TEXTAREA' ||
        element.isContentEditable)
  )
}


// @intent:INT-0399 JogControls
const activate = () => {
  if (!isActive.value) {
    isActive.value = true
  }
}

// @intent:INT-0399 JogControls
const focusAndActivate = () => {
  focusEl()?.focus()
  activate()
}

// @intent:INT-0399 JogControls
const deactivate = () => {
  if (isActive.value) {
    isActive.value = false
    void stopAllJogging()
  }
}

// @intent:INT-0399 JogControls
const handleFocusOut = (event: FocusEvent) => {
  const el = focusEl()
  if (el && !el.contains(event.relatedTarget as Node | null)) {
    deactivate()
  }
}

// @intent:INT-0399 JogControls
const startJog = async (axis: number, direction: number) => {
  if (jogSpeed.value === null) {
    consoleStore.warning('Jog refused: jog speed not synced from the backend yet')
    return
  }
  const velocity = direction * jogSpeed.value
  activeJogAxes.value.add(axis)
  await machineStore.jogContinuous(axis, velocity)
}

// A jog button: the first press on an inactive card only highlights it
// (focus + Active), only a press on the active card jogs. ``disabled``
// alone is not enough: Chrome still fires pointerdown on a disabled button.
// @intent:INT-0399 JogControls
const pressJog = (axis: number, direction: number) => {
  if (!isActive.value) {
    focusAndActivate()
    return
  }
  if (jogBlocked.value) {
    consoleStore.warning('Jog refused: a program is running')
    return
  }
  void startJog(axis, direction)
}

// @intent:INT-0399 JogControls
const stopJog = async (axis: number) => {
  if (!activeJogAxes.value.has(axis)) return
  activeJogAxes.value.delete(axis)
  await machineStore.jogStop(axis)
}

// @intent:INT-0399 JogControls
const stopAllJogging = async () => {
  const axes = Array.from(activeJogAxes.value)
  activeJogAxes.value.clear()
  keysHeldForJog.value.clear()
  for (const axis of axes) {
    await machineStore.jogStop(axis)
  }
}

// @intent:INT-0399 JogControls
const handleKeyDown = (event: KeyboardEvent) => {
  if (isTypingInField()) return

  // 1. Activate Panel via Numpad 5
  if (event.code === 'Numpad5') {
    event.preventDefault()
    focusEl()?.focus()
    activate()
    return
  }

  // If the panel isn't focused/active, ignore all other inputs
  if (!isActive.value) return

  // 2. Adjust Speed via +/- (Numpad or standard keys)
  if (event.code === 'NumpadAdd' || event.key === '+') {
    event.preventDefault()
    nudgeSlider(0.1)
    return
  }
  if (event.code === 'NumpadSubtract' || event.key === '-') {
    event.preventDefault()
    nudgeSlider(-0.1)
    return
  }

  // 3. Prevent page scrolling for navigation keys
  if (SCROLL_KEYS.includes(event.code)) {
    event.preventDefault()
  }

  if (event.repeat) return

  // 4. Dispatch the Jog Command
  const binding = KEY_BINDINGS[event.code]
  if (!binding) return
  if (jogBlocked.value) {
    event.preventDefault()
    consoleStore.warning('Jog refused: a program is running')
    return
  }

  event.preventDefault()
  keysHeldForJog.value.add(event.code)
  void startJog(binding.axis, binding.direction)
}

// @intent:INT-0399 JogControls
const handleKeyUp = (event: KeyboardEvent) => {
  if (!keysHeldForJog.value.has(event.code)) return
  keysHeldForJog.value.delete(event.code)

  const binding = KEY_BINDINGS[event.code]
  if (!binding) return

  event.preventDefault()
  void stopJog(binding.axis)
}

// @intent:INT-0399 JogControls
const handleWindowBlur = () => {
  deactivate()
}

// A program started while jogging: stop.
watch(jogBlocked, (blocked) => {
  if (blocked) void stopAllJogging()
})

onMounted(() => {
  window.addEventListener('keydown', handleKeyDown)
  window.addEventListener('keyup', handleKeyUp)
  window.addEventListener('blur', handleWindowBlur)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeyDown)
  window.removeEventListener('keyup', handleKeyUp)
  window.removeEventListener('blur', handleWindowBlur)
  isActive.value = false
  void stopAllJogging()
  keysHeldForJog.value.clear()
})
</script>

<template>
  <BaseCard
      ref="containerRef"
      tabindex="0"
      @focusin="activate"
      @focusout="handleFocusOut"
      class="outline-none transition-all duration-200"
      :class="isActive ? '!border-blue-400 ring-2 ring-blue-400/30' : ''"
      title = "Jog Controls"
  >
    <!-- Custom Header mapped to Active State -->

    <template #header-actions :class="isActive ? 'bg-blue-900/40' : 'bg-gray-700/50'">
      <span v-if="isActive" class="ml-3 px-2 py-0.5 rounded text-[10px] bg-blue-500/20 text-blue-300 border border-blue-500/30">Active</span>
    </template>


    <!-- Speed Slider -->
    <div class="px-4 pt-4">
      <div class="flex justify-between items-end mb-2">
        <label class="block text-sm font-medium text-gray-300">
          Jog Speed: <span class="font-mono text-blue-300">{{ jogSpeed === null ? '—' : formatSpeed(jogSpeed, speedUnit) }}</span>
        </label>
        <span class="text-[10px] text-gray-500">Use +/- to scale</span>
      </div>
      <BaseRange
          :key="scale"
          :model-value="jogSpeed === null ? null : toSlider(jogSpeed, scale)"
          label="Jog Speed"
          @update:model-value="(position) => setSliderPos(Math.log10(fromSlider(position, scale)))"
          :min="toSlider(MIN_SLIDER_SPEED, scale)"
          :max="maxSpeed === null ? undefined : toSlider(maxSpeed, scale)"
          :disabled="maxSpeed === null"
          step="any"
          tabindex="-1"
      />
      <!-- BaseRange's margin and half a thumb: a mark is where the thumb's middle stops -->
      <div class="relative mx-4 -mt-1 h-5" aria-hidden="true" data-test="jog-speed-marks">
        <div
            v-for="mark in marks"
            :key="mark.at"
            class="absolute flex -translate-x-1/2 flex-col items-center"
            :style="{ left: `${mark.at * 100}%` }"
        >
          <div class="w-px" :class="mark.label ? 'h-2 bg-gray-400' : 'h-1 bg-gray-600'"></div>
          <span class="font-mono text-[9px] leading-tight text-gray-400">{{ mark.label }}</span>
        </div>
      </div>
    </div>

    <!-- Jog Direction Buttons -->
    <div class="p-3 grid grid-cols-3 gap-3 text-center">
      <div class="col-start-2">
        <BaseButton
            variant="secondary"
            size="lg"
            class="w-full text-lg select-none active:bg-blue-600 active:border-blue-600 active:text-on-primary touch-none"
            :disabled="jogBlocked"
            :class="isActive ? '' : 'opacity-50'"
            @pointerdown.prevent="pressJog(1, 1)"
            @pointerup="stopJog(1)"
            @pointercancel="stopJog(1)"
            @contextmenu.prevent
        >
          Y+
        </BaseButton>
      </div>

      <div class="col-start-3">
        <BaseButton
            variant="secondary"
            size="lg"
            class="w-full text-lg select-none active:bg-blue-600 active:border-blue-600 active:text-on-primary touch-none"
            :disabled="jogBlocked"
            :class="isActive ? '' : 'opacity-50'"
            @pointerdown.prevent="pressJog(2, 1)"
            @pointerup="stopJog(2)"
            @pointercancel="stopJog(2)"
            @contextmenu.prevent
        >
          Z+
        </BaseButton>
      </div>

      <div class="col-start-1">
        <BaseButton
            variant="secondary"
            size="lg"
            class="w-full text-lg select-none active:bg-blue-600 active:border-blue-600 active:text-on-primary touch-none"
            :disabled="jogBlocked"
            :class="isActive ? '' : 'opacity-50'"
            @pointerdown.prevent="pressJog(0, -1)"
            @pointerup="stopJog(0)"
            @pointercancel="stopJog(0)"
            @contextmenu.prevent
        >
          X-
        </BaseButton>
      </div>

      <!-- Center Numpad Indicator -->
      <div
          class="col-start-2 flex flex-col items-center justify-center text-[10px] text-gray-500 font-bold uppercase tracking-widest cursor-pointer"
          @click="focusAndActivate"
      >
        <div class="h-4 w-4 rounded-full transition-colors duration-200 mb-1" :class="isActive ? 'bg-blue-500' : 'bg-gray-600'"></div>
        Numpad 5
      </div>

      <div class="col-start-3">
        <BaseButton
            variant="secondary"
            size="lg"
            class="w-full text-lg select-none active:bg-blue-600 active:border-blue-600 active:text-on-primary touch-none"
            :disabled="jogBlocked"
            :class="isActive ? '' : 'opacity-50'"
            @pointerdown.prevent="pressJog(0, 1)"
            @pointerup="stopJog(0)"
            @pointercancel="stopJog(0)"
            @contextmenu.prevent
        >
          X+
        </BaseButton>
      </div>

      <div class="col-start-2">
        <BaseButton
            variant="secondary"
            size="lg"
            class="w-full text-lg select-none active:bg-blue-600 active:border-blue-600 active:text-on-primary touch-none"
            :disabled="jogBlocked"
            :class="isActive ? '' : 'opacity-50'"
            @pointerdown.prevent="pressJog(1, -1)"
            @pointerup="stopJog(1)"
            @pointercancel="stopJog(1)"
            @contextmenu.prevent
        >
          Y-
        </BaseButton>
      </div>

      <div class="col-start-3">
        <BaseButton
            variant="secondary"
            size="lg"
            class="w-full text-lg select-none active:bg-blue-600 active:border-blue-600 active:text-on-primary touch-none"
            :disabled="jogBlocked"
            :class="isActive ? '' : 'opacity-50'"
            @pointerdown.prevent="pressJog(2, -1)"
            @pointerup="stopJog(2)"
            @pointercancel="stopJog(2)"
            @contextmenu.prevent
        >
          Z-
        </BaseButton>
      </div>
    </div>
  </BaseCard>
</template>