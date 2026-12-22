<script setup lang="ts">
// The running print looks failed: the picture and what to do. Mounted once
// in App.vue; the 1 Hz snapshot says when. Stop and Resume stay where they
// always are.
import { computed, ref } from "vue";
import { storeToRefs } from "pinia";

import { BaseButton } from "../../ui/index.ts";
import { spaghettiFacade } from "../../facades/spaghettiFacade";
import { useAuthStore } from "../../stores/authStore";
import { useBaseThreadStore } from "../../stores/baseThread";
import { useConsoleStore } from "../../stores/console";
import { describeErrorOr } from "../../core/error-format";

const { spaghetti } = storeToRefs(useBaseThreadStore());
const auth = useAuthStore();
const consoleStore = useConsoleStore();

/** The detection already answered here: the next snapshot may still show it. */
const answered = ref<number | null>(null);
const hold = computed(() => (spaghetti.value && spaghetti.value.picture !== answered.value ? spaghetti.value : null));

// @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
async function answer(ignorePrint: boolean): Promise<void> {
  const picture = hold.value?.picture ?? null;
  try {
    // without the permission it only closes here
    if (auth.can("machine.motion")) await spaghettiFacade.dismiss(ignorePrint);
    answered.value = picture;
  } catch (error) {
    consoleStore.error(`Spaghetti detection: ${describeErrorOr(error)}`, { popup: true });
  }
}
</script>

<template>
  <div v-if="hold" class="fixed inset-0 z-40 flex items-center justify-center bg-black/70 p-2 sm:p-6" role="alertdialog"
       aria-label="Spaghetti detection" data-testid="spaghetti-notice">
    <section class="flex max-h-full w-full max-w-xl flex-col gap-3 overflow-y-auto rounded-lg border border-amber-600 bg-gray-900 p-4 text-sm text-gray-200">
      <h2 class="text-lg font-semibold text-amber-300">
        {{ hold.paused ? "Print paused: it looks failed" : "The print looks failed" }}
      </h2>
      <p>{{ hold.file }} — the detector is {{ Math.round(hold.score * 100) }} % sure.</p>
      <img :src="spaghettiFacade.pictureUrl(hold.picture)" alt="Camera picture of the print"
           class="block w-full rounded border border-gray-700" />
      <p class="text-gray-400">
        {{ hold.paused
          ? "The heaters are still on. Close this, then stop the print, or resume it if it is fine."
          : "The print goes on. Close this, then stop or pause it if it has failed." }}
      </p>
      <div class="flex flex-wrap gap-2">
        <BaseButton variant="primary" data-testid="spaghetti-ok" @click="answer(false)">Close</BaseButton>
        <BaseButton variant="secondary" :disabled="!auth.can('machine.motion')" data-testid="spaghetti-ignore"
                    @click="answer(true)">It is fine: stop watching this print</BaseButton>
      </div>
    </section>
  </div>
</template>
