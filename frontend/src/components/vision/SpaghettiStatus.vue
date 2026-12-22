<script setup lang="ts">
// Spaghetti detection: what it does now, and a test with the camera's
// picture. Switched on, and set, in Settings -> Smart detection.
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

import { BaseButton } from "../../ui/index.ts";
import { spaghettiFacade, type SpaghettiState, type SpaghettiTest } from "../../facades/spaghettiFacade";
import { useAuthStore } from "../../stores/authStore";
import { describeErrorOr } from "../../core/error-format";

const auth = useAuthStore();
const state = ref<SpaghettiState | null>(null);
const result = ref<SpaghettiTest | null>(null);
const problem = ref("");
const testing = ref(false);
let timer: ReturnType<typeof setTimeout> | null = null;
let closed = false;

const LABELS: Record<SpaghettiState["status"], string> = {
  off: "Off", installing: "Downloading the detector", error: "Does not work", ready: "Ready, waits for a print",
  watching: "Watches the print",
};
const label = computed(() => {
  if (!state.value) return "";
  return state.value.ignored ? "Off for this print" : LABELS[state.value.status];
});
// @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
const percent = (score: number): string => `${Math.round(score * 100)} %`;

// @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
async function refresh(): Promise<void> {
  try {
    state.value = await spaghettiFacade.state();
  } catch (error) {
    problem.value = describeErrorOr(error);
  }
  if (!closed) timer = setTimeout(refresh, 3000);
}

// @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
async function test(): Promise<void> {
  testing.value = true;
  problem.value = "";
  result.value = null;
  try {
    result.value = await spaghettiFacade.test();
  } catch (error) {
    problem.value = describeErrorOr(error);
  } finally {
    testing.value = false;
  }
}

onMounted(refresh);
onBeforeUnmount(() => {
  closed = true;
  if (timer) clearTimeout(timer);
});
</script>

<template>
  <div class="flex flex-col gap-3 text-sm text-gray-200" data-testid="spaghetti-status">
    <h2 class="text-lg font-semibold">Spaghetti detection</h2>
    <template v-if="state">
      <p :class="state.status === 'error' ? 'text-red-300' : ''">
        {{ label }}<template v-if="state.reason">: {{ state.reason }}</template>
      </p>
      <p v-if="!state.enabled" class="text-gray-400">Switch it on in Settings → Smart detection.</p>
      <p v-if="state.score != null">Last picture of this print: {{ percent(state.score) }}, alarm from
        {{ percent(state.threshold) }} on three pictures in a row.</p>
      <div>
        <BaseButton variant="primary" :disabled="testing || !state.installed || !auth.can('calibration.manage')"
                    data-testid="spaghetti-test" @click="test">{{ testing ? "Looking…" : "Test now" }}</BaseButton>
      </div>
    </template>
    <p v-if="problem" class="text-red-300" role="alert">{{ problem }}</p>
    <template v-if="result">
      <p :class="result.failed ? 'text-amber-300' : 'text-emerald-300'">
        {{ result.failed ? "Looks failed" : "Looks fine" }}: {{ percent(result.score) }}
      </p>
      <img :src="spaghettiFacade.pictureUrl(result.picture)" alt="Camera picture"
           class="block w-full rounded border border-gray-700" />
    </template>
    <p v-if="state" class="text-xs text-gray-400">
      Detector: <a :href="state.detector.source" target="_blank" rel="noopener" class="underline">{{ state.detector.name }}</a>,
      licence {{ state.detector.license }}.
    </p>
  </div>
</template>
