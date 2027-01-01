<script setup lang="ts">
// Machine Config → M-codes sub-panel.

import { ref, watch } from "vue";
import type { Ref } from "vue";
import { storeToRefs } from "pinia";

import { useMacrosStore, MACRO_KIND } from "../../stores/macrosStore";
import { validateMacroKindName, MCODE_NAME_REGEX } from "../../parsers/macrosParser";
import { BaseButton } from "../../ui/index.ts";
import BaseCard from "../../ui/BaseCard.vue";
import BaseInput from "../../ui/BaseInput.vue";
import McodeList from "./McodeList.vue";

const store = useMacrosStore();
const { mcodeFiles, isBusy } = storeToRefs(store);

const createOpen: Ref<boolean> = ref(false);
const createName: Ref<string> = ref("");
const createError: Ref<string> = ref("");

// @intent:INT-0406 Machine Config → M-codes sub-panel
function startCreate(): void {
  createName.value = "";
  createError.value = "";
  createOpen.value = true;
}

// @intent:INT-0406 Machine Config → M-codes sub-panel
async function commitCreate(): Promise<void> {
  createError.value = "";
  const name = createName.value.trim();
  try {
    validateMacroKindName(MACRO_KIND.MCODE, name);
    if (!MCODE_NAME_REGEX.test(name)) throw new Error("A new M-code is named M100..M199.");
  } catch (error: unknown) {
    createError.value = error instanceof Error ? error.message : String(error);
    return;
  }
  if (mcodeFiles.value.some((row) => row.name === name)) {
    createError.value = `M-code "${name}" already exists.`;
    return;
  }
  // Seed with a newline so the initial PUT succeeds. The dialog
  // closes; the operator then clicks Edit (or opens the URL
  // ``/config/<name>`` directly) to reach the universal editor.
  const result = await store.saveMacro(MACRO_KIND.MCODE, name, "\n");
  if (result.ok) {
    createOpen.value = false;
    await store.loadList(MACRO_KIND.MCODE);
  } else if (store.lastError) {
    createError.value = store.lastError;
  }
}

watch(() => store.lastError, (value) => {
  if (value && createOpen.value) createError.value = value;
});
</script>

<template>
  <BaseCard title="M-Codes" icon="settings">
    <template #header-actions>
      <span class="text-xs text-gray-400 font-mono">
        {{ mcodeFiles.length }} M-code{{ mcodeFiles.length === 1 ? '' : 's' }}
      </span>
      <BaseButton
        variant="primary"
        size="sm"
        :disabled="isBusy"
        @click="startCreate"
        data-test="mcodes-create"
      >
        + New M-code
      </BaseButton>
    </template>

    <McodeList>
      <template #empty>
        No M-codes yet. Use <span class="font-mono">+ New M-code</span>
        to create one (M100..M199).
      </template>
    </McodeList>

    <!-- Create modal: a single name field. The regex is shown next
         to the input so an operator sees the constraint without
         having to read the source. -->
    <div
      v-if="createOpen"
      class="fixed inset-0 z-40 flex items-center justify-center bg-black/70 p-4"
      @click.self="createOpen = false"
    >
      <form
        class="w-full max-w-md space-y-4 rounded-lg border border-gray-600 bg-gray-800 p-5"
        @submit.prevent="commitCreate"
      >
        <h3 class="text-lg font-semibold text-gray-100">New M-code</h3>
        <div>
          <label class="block text-xs uppercase tracking-wider text-gray-400 mb-1">
            Name
          </label>
          <BaseInput
            v-model="createName"
            type="text"
            autofocus
            placeholder="e.g. M101"
            class="w-full font-mono"
            data-test="mcodes-create-name"
          />
          <p class="mt-1 text-[11px] text-gray-500">
            <code v-if="MCODE_NAME_REGEX">{{ MCODE_NAME_REGEX }}</code>
            — M100..M199.
          </p>
        </div>
        <p
          v-if="createError"
          class="text-xs text-red-400 font-mono"
          data-test="mcodes-create-error"
        >
          {{ createError }}
        </p>
        <div class="flex justify-end gap-2">
          <BaseButton variant="secondary" @click="createOpen = false">
            Cancel
          </BaseButton>
          <BaseButton
            variant="primary"
            type="submit"
            :disabled="isBusy || !createName.trim()"
            data-test="mcodes-create-submit"
          >
            Create
          </BaseButton>
        </div>
      </form>
    </div>
  </BaseCard>
</template>