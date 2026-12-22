<script setup lang="ts">
// Homing stopped before Z because the bed is not empty (or the camera
// cannot tell): the picture and what to do. Mounted once in App.vue; the
// 1 Hz snapshot says when.
import { computed, ref, watch } from "vue";
import { storeToRefs } from "pinia";

import BedPicture from "./BedPicture.vue";
import { BaseButton } from "../../ui/index.ts";
import { bedCheckFacade, type BedCheckResult } from "../../facades/bedCheckFacade";
import { useAuthStore } from "../../stores/authStore";
import { useBaseThreadStore } from "../../stores/baseThread";
import { useConsoleStore } from "../../stores/console";
import { describeErrorOr } from "../../core/error-format";

const { bedCheck } = storeToRefs(useBaseThreadStore());
const auth = useAuthStore();
const consoleStore = useConsoleStore();

const last = ref<BedCheckResult | null>(null);
/** The refusal already answered here: the next snapshot may still show it. */
const answered = ref<number | null>(null);
const hold = computed(() => (bedCheck.value && bedCheck.value.picture !== answered.value ? bedCheck.value : null));

watch(() => hold.value?.picture, async (picture) => {
  last.value = null;
  if (picture === undefined) return;
  try {
    last.value = (await bedCheckFacade.state()).last ?? null;
  } catch {
    // the picture alone still tells
  }
}, { immediate: true });

// @intent:INT-0110 Z homes only over an empty bed: X and Y home first, then one camera picture decides
async function answer(skip: boolean): Promise<void> {
  const picture = hold.value?.picture ?? null;
  try {
    if (skip) {
      await bedCheckFacade.skipNext();
      consoleStore.warning("The next homing runs without the bed check. Home or start the print again.", { popup: true });
    } else if (auth.can("machine.motion")) {
      await bedCheckFacade.dismiss();
    }
    answered.value = picture;
  } catch (error) {
    consoleStore.error(`Bed check: ${describeErrorOr(error)}`, { popup: true });
  }
}
</script>

<template>
  <div v-if="hold" class="fixed inset-0 z-40 flex items-center justify-center bg-black/70 p-2 sm:p-6" role="alertdialog"
       aria-label="Bed check" data-testid="bed-check-notice">
    <section class="flex max-h-full w-full max-w-xl flex-col gap-3 overflow-y-auto rounded-lg border border-amber-600 bg-gray-900 p-4 text-sm text-gray-200">
      <h2 class="text-lg font-semibold text-amber-300">Z was not homed</h2>
      <p>Bed check: {{ hold.reason }}.</p>
      <BedPicture :src="bedCheckFacade.pictureUrl(hold.picture)" :outline="last?.outline" :patch="last?.patch" />
      <p class="text-gray-400">Clear the bed, then home or start the print again. If the bed is empty, let the next homing
        pass without the check.</p>
      <div class="flex flex-wrap gap-2">
        <BaseButton variant="primary" data-testid="bed-check-ok" @click="answer(false)">OK</BaseButton>
        <BaseButton variant="danger" :disabled="!auth.can('machine.motion')" data-testid="bed-check-skip"
                    @click="answer(true)">The bed is empty: allow the next homing</BaseButton>
      </div>
    </section>
  </div>
</template>
