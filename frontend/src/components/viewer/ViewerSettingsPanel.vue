<script setup lang="ts">
// 3D viewer display settings. Both controls here are purely
// client-side rendering preferences (persisted in this browser's
// localStorage, not a backend settings module — there's no "viewer"
// module on the backend) so they live in their own tab rather than
// alongside the backend-persisted Camera/Machine Config/Temperature
// settings.
//
// The render-quality toggle used to live as an overlay button inside
// the viewer itself, in the top-right corner — which sits directly
// under EStopHeader's fixed, always-on-top header, making the button
// unreachable to clicks. Moving it here sidesteps that stacking
// problem entirely instead of fighting z-index against a header that
// needs to stay on top for a much better reason (the operator must
// always be able to reach E-Stop).

import { useRenderQuality } from '../../composables/useRenderQuality'
import { useViewerGridSetting } from '../../composables/useViewerGridSetting'
import HelpTooltip from '../../ui/HelpTooltip.vue'

const { quality, setQuality } = useRenderQuality()
const { showGrid, setShowGrid } = useViewerGridSetting()

const QUALITY_HELP =
  "Controls the 3D toolpath viewer's WebGL renderer. High uses antialiasing, full pixel density, and full resolution. Low disables antialiasing, caps pixel density at 1x, and renders at half resolution (~1/4 pixel-fill cost for weaker displays). Antialiasing applies next time the viewer mounts; resolution applies immediately."
const GRID_HELP =
  "Reference grid drawn across the machine's travel envelope in the 3D toolpath viewer. Turning it off reduces per-frame work; the red boundary outline stays either way."
</script>

<template>
  <div class="divide-y divide-gray-700/50">
    <div class="flex flex-wrap items-center justify-between gap-3 py-2">
      <div class="flex items-center gap-1.5">
        <span class="text-sm font-medium text-gray-200">Render quality</span>
        <HelpTooltip :text="QUALITY_HELP" label="About render quality" />
      </div>
      <div class="flex items-center gap-1 rounded border border-gray-700 bg-gray-900 p-0.5 w-fit" role="radiogroup" aria-label="Render quality">
        <button
          type="button"
          role="radio"
          :aria-checked="quality === 'high'"
          class="px-2.5 py-1 text-xs font-medium rounded transition-colors"
          :class="quality === 'high' ? 'bg-blue-600 text-on-primary' : 'text-gray-400 hover:text-gray-200'"
          @click="setQuality('high')"
        >
          High
        </button>
        <button
          type="button"
          role="radio"
          :aria-checked="quality === 'low'"
          class="px-2.5 py-1 text-xs font-medium rounded transition-colors"
          :class="quality === 'low' ? 'bg-blue-600 text-on-primary' : 'text-gray-400 hover:text-gray-200'"
          @click="setQuality('low')"
        >
          Low
        </button>
      </div>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-3 py-2">
      <div class="flex items-center gap-1.5">
        <span class="text-sm font-medium text-gray-200">Machine limits grid</span>
        <HelpTooltip :text="GRID_HELP" label="About machine limits grid" />
      </div>
      <label class="flex cursor-pointer select-none items-center gap-2 text-sm text-gray-200">
        <input
          type="checkbox"
          :checked="showGrid"
          class="h-4 w-4 rounded border-gray-600 bg-gray-900 text-blue-500 focus:ring-blue-500"
          @change="setShowGrid(($event.target as HTMLInputElement).checked)"
        >
      </label>
    </div>
  </div>
</template>
