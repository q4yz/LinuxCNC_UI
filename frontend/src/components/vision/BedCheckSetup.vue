<script setup lang="ts">
// Setting up the empty-bed check: pictures of the empty bed with its four
// corners marked, one per bed height, and a test. Nothing here needs the
// check to be switched on.
import { computed, onMounted, ref } from "vue";

import BedPicture from "./BedPicture.vue";
import { BaseButton } from "../../ui/index.ts";
import { bedCheckFacade, type BedArea, type BedCheckResult, type BedCheckState, type BedPoint } from "../../facades/bedCheckFacade";
import { useAuthStore } from "../../stores/authStore";
import { useConsoleStore } from "../../stores/console";
import { describeErrorOr } from "../../core/error-format";

const auth = useAuthStore();
const consoleStore = useConsoleStore();

const state = ref<BedCheckState | null>(null);
const busy = ref("");
/** Marking a new picture (its number), or looking at a test's result. */
const marking = ref<number | null>(null);
const tested = ref<BedCheckResult | null>(null);
const corners = ref<BedPoint[]>([]);
const areaMode = ref(false);
const areaStart = ref<BedPoint | null>(null);
const hidden = ref<BedArea | null>(null);

const manage = computed(() => !busy.value && auth.can("calibration.manage"));

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
async function run<T>(what: string, call: () => Promise<T>): Promise<T | undefined> {
  busy.value = what;
  try {
    return await call();
  } catch (error) {
    consoleStore.error(`Bed check, ${what}: ${describeErrorOr(error)}`, { popup: true });
    return undefined;
  } finally {
    busy.value = "";
  }
}

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
function forget(): void {
  marking.value = null;
  tested.value = null;
  corners.value = [];
  hidden.value = null;
  areaMode.value = false;
  areaStart.value = null;
}

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
async function takePicture(): Promise<void> {
  const picture = await run("taking a picture", bedCheckFacade.takePicture);
  if (picture === undefined) return;
  forget();
  marking.value = picture;
}

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
function onTap(point: BedPoint): void {
  if (areaMode.value) {
    const start = areaStart.value;
    if (!start) {
      areaStart.value = point;
      return;
    }
    hidden.value = {
      x0: Math.min(start.x, point.x), y0: Math.min(start.y, point.y),
      x1: Math.max(start.x, point.x), y1: Math.max(start.y, point.y),
    };
    areaMode.value = false;
    areaStart.value = null;
  } else if (corners.value.length < 4) {
    corners.value = [...corners.value, point];
  }
}

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
async function save(): Promise<void> {
  const next = await run("saving", () => bedCheckFacade.addReference(corners.value, hidden.value));
  if (!next) return;
  state.value = next;
  forget();
}

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
async function remove(id: number): Promise<void> {
  state.value = (await run("deleting", () => bedCheckFacade.deleteReference(id))) ?? state.value;
}

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
async function test(): Promise<void> {
  const result = await run("testing", bedCheckFacade.test);
  if (!result) return;
  forget();
  tested.value = result;
}

const hint = computed(() => {
  if (areaMode.value) return areaStart.value ? "Tap the opposite corner of the area to ignore." : "Tap one corner of the area to ignore.";
  if (corners.value.length < 4) return `Tap the four corners of the bed (${corners.value.length} of 4).`;
  return "Save, or undo to mark a corner again.";
});

onMounted(async () => {
  state.value = (await run("loading", bedCheckFacade.state)) ?? null;
});
</script>

<template>
  <div class="space-y-4 text-sm text-gray-300" data-testid="bed-check-setup">
    <div>
      <h2 class="text-lg font-semibold text-gray-100">Empty-bed check</h2>
      <p class="text-gray-400">Homing goes X, Y, then the camera looks at the bed, then Z.
        <b v-if="state" :class="state.enabled ? 'text-emerald-300' : 'text-amber-300'">
          {{ state.enabled ? "Switched on." : "Switched off (Settings → Smart detection)." }}</b></p>
    </div>
    <ol class="list-decimal space-y-1 pl-5 text-gray-400">
      <li>Empty the bed, switch on the light you print with, and home X and Y.</li>
      <li>Take a picture and tap the bed's four corners.</li>
      <li>If the bed moves in Z: jog it low and high and do the same at both ends. One picture is enough otherwise.</li>
      <li>Test it, empty and with something on the bed.</li>
    </ol>
    <div class="flex flex-wrap items-center gap-2">
      <BaseButton size="sm" variant="secondary" :disabled="!!busy || !auth.can('machine.motion')"
                  @click="run('homing X and Y', bedCheckFacade.homeXy)">Home X and Y</BaseButton>
      <BaseButton size="sm" variant="primary" :disabled="!manage" data-testid="bed-check-take" @click="takePicture">Take picture</BaseButton>
      <BaseButton size="sm" variant="secondary" :disabled="!manage || !state?.references?.length" data-testid="bed-check-test"
                  @click="test">Test now</BaseButton>
      <span v-if="busy" class="text-gray-400">{{ busy }} …</span>
    </div>

    <div v-if="marking !== null" class="space-y-2">
      <p class="text-gray-100" data-testid="bed-check-hint">{{ hint }}</p>
      <BedPicture :src="bedCheckFacade.pictureUrl(marking)" :outline="corners" :hidden="hidden" tappable @tap="onTap" />
      <div class="flex flex-wrap gap-2">
        <BaseButton size="sm" variant="primary" :disabled="!manage || corners.length !== 4" data-testid="bed-check-save"
                    @click="save">Save as empty bed</BaseButton>
        <BaseButton size="sm" variant="secondary" :disabled="!corners.length" @click="corners = corners.slice(0, -1)">Undo corner</BaseButton>
        <BaseButton size="sm" variant="secondary" title="Where the head hides the bed" @click="areaMode = !areaMode; areaStart = null">
          {{ hidden ? "Change ignored area" : "Ignore an area" }}</BaseButton>
        <BaseButton size="sm" variant="secondary" @click="forget">Cancel</BaseButton>
      </div>
    </div>

    <div v-else-if="tested" class="space-y-2">
      <p data-testid="bed-check-result" :class="tested.clear ? 'text-emerald-300' : 'text-amber-300'">
        {{ tested.clear === null || tested.clear === undefined ? "Cannot tell: " : "" }}{{ tested.reason }}<template
          v-if="tested.clear === false"> ({{ tested.size_percent }} % of the bed)</template>.</p>
      <BedPicture :src="bedCheckFacade.pictureUrl(tested.picture ?? 0)" :outline="tested.outline" :patch="tested.patch" />
    </div>

    <div v-if="state?.references?.length" class="space-y-2">
      <h3 class="font-medium text-gray-100">Pictures of the empty bed</h3>
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <div v-for="reference in state.references" :key="reference.id" class="space-y-1">
          <BedPicture :src="bedCheckFacade.referenceUrl(reference.id)" :outline="reference.corners" :hidden="reference.hidden" />
          <BaseButton size="sm" variant="secondary" :disabled="!manage" @click="remove(reference.id)">Delete</BaseButton>
        </div>
      </div>
    </div>
  </div>
</template>
