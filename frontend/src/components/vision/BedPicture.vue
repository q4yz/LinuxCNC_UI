<script setup lang="ts">
// A camera picture with the bed's outline and what was found drawn on it.
// Emits taps as parts of the picture (0 ... 1).
import type { BedArea, BedPoint } from "../../facades/bedCheckFacade";

defineProps<{ src: string; outline?: BedPoint[]; patch?: BedPoint[]; hidden?: BedArea | null; tappable?: boolean }>();
const emit = defineEmits<{ tap: [point: BedPoint] }>();

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
const path = (points: BedPoint[]): string => points.map((p) => `${p.x},${p.y}`).join(" ");

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
function onClick(event: MouseEvent): void {
  const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
  emit("tap", { x: (event.clientX - box.left) / box.width, y: (event.clientY - box.top) / box.height });
}
</script>

<template>
  <div class="relative w-full select-none overflow-hidden rounded border border-gray-700"
       :class="tappable ? 'cursor-crosshair' : ''" data-testid="bed-picture" @click="tappable && onClick($event)">
    <img :src="src" alt="Camera picture of the bed" class="block w-full" draggable="false" />
    <svg viewBox="0 0 1 1" preserveAspectRatio="none" class="pointer-events-none absolute inset-0 h-full w-full">
      <rect v-if="hidden" :x="hidden.x0" :y="hidden.y0" :width="hidden.x1 - hidden.x0" :height="hidden.y1 - hidden.y0"
            fill="rgb(156 163 175 / 0.35)" stroke="#9ca3af" stroke-width="2" vector-effect="non-scaling-stroke" />
      <polygon v-if="outline && outline.length > 1" :points="path(outline)" fill="none" stroke="#34d399" stroke-width="2"
               vector-effect="non-scaling-stroke" />
      <polygon v-if="patch?.length" :points="path(patch)" fill="rgb(239 68 68 / 0.25)" stroke="#ef4444" stroke-width="3"
               vector-effect="non-scaling-stroke" />
    </svg>
    <span v-for="(point, k) in tappable ? outline : []" :key="k"
          class="pointer-events-none absolute -ml-2 -mt-2 h-4 w-4 rounded-full border-2 border-emerald-300 bg-emerald-500/50"
          :style="{ left: `${point.x * 100}%`, top: `${point.y * 100}%` }" />
  </div>
</template>
