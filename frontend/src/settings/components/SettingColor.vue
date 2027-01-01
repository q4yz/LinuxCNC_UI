<script setup lang="ts">
// Editor for a ColorSetting: preset swatches and the browser's colour field.
import type { ColorSetting } from "../types/ColorSetting";

const props = defineProps<{ setting: ColorSetting }>();

// ``change``, not ``input``: dragging in the colour field would save every step.
// @intent:INT-0575 Editor for a ColorSetting
async function onPick(event: Event) {
  const input = event.target as HTMLInputElement;
  await props.setting.save(input.value);
  input.value = props.setting.value ?? props.setting.defaultValue; // a failed save: back to the stored one
}
</script>

<template>
  <div class="flex flex-wrap items-center justify-end gap-2">
    <button
        v-for="preset in setting.presets"
        :key="preset.value"
        type="button"
        class="h-6 w-6 cursor-pointer rounded-full border border-gray-600 ring-offset-2 ring-offset-gray-800 disabled:cursor-not-allowed"
        :class="setting.value === preset.value ? 'ring-2 ring-strong' : ''"
        :style="{ backgroundColor: preset.value }"
        :title="preset.label"
        :aria-label="preset.label"
        :aria-pressed="setting.value === preset.value"
        :data-testid="`setting-${setting.key}-${preset.label.toLowerCase()}`"
        @click="setting.save(preset.value)"
    ></button>
    <input
        type="color"
        :value="setting.value"
        class="h-7 w-10 cursor-pointer rounded border border-gray-600 bg-gray-900"
        title="Any other colour"
        :aria-label="`${setting.label}: any other colour`"
        :data-testid="`setting-${setting.key}`"
        @change="onPick"
    >
  </div>
</template>
