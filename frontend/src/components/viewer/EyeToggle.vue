<script setup lang="ts">
// @intent-file:INT-0571 Eye button: shown or hidden
// Shows / hides one thing in the 3D view: an open eye = shown.
import { Icon } from "../../ui";

defineProps<{ label: string }>();
const shown = defineModel<boolean>({ required: true });
</script>

<template>
  <button
    type="button" tabindex="-1" :aria-pressed="shown" :title="`${shown ? 'Hide' : 'Show'}: ${label}`"
    class="flex items-center gap-2 rounded-lg border border-gray-700 bg-gray-900/80 px-2.5 py-1 text-xs backdrop-blur select-none hover:bg-gray-700 focus:outline-none"
    :class="shown ? 'text-gray-200' : 'text-gray-500'"
    @click="shown = !shown"
  >
    <Icon :name="shown ? 'eye' : 'eyeOff'" />
    {{ label }}
  </button>
</template>
