<script setup lang="ts">
// Dashboard M-code panel.

import { storeToRefs } from "pinia";

import { useMacrosStore, MACRO_KIND } from "../../stores/macrosStore";
import { BaseButton, Icon } from "../../ui/index.ts";
import BaseCard from "../../ui/BaseCard.vue";
import McodeList from "./McodeList.vue";

const store = useMacrosStore();
const { isBusy, mcodeFiles } = storeToRefs(store);

// @intent:INT-0407 Dashboard M-code panel
async function onRefresh(): Promise<void> {
  await store.loadList(MACRO_KIND.MCODE);
}
</script>

<template>
  <BaseCard title="M-Codes" icon="settings">
    <template #header-actions>
      <span class="text-xs text-gray-400 font-mono">
        {{ mcodeFiles.length }} M-code{{ mcodeFiles.length === 1 ? '' : 's' }}
      </span>
      <BaseButton
        variant="secondary"
        size="sm"
        :disabled="isBusy"
        @click="onRefresh"
      >
        <template #icon><Icon name="refresh" class="h-3.5 w-3.5" /></template>
        Refresh
      </BaseButton>
    </template>

    <McodeList>
      <template #empty>
        <p>No M-codes yet.</p>
        <p class="mt-1 text-xs text-gray-600">
          Add one in <span class="font-mono">Machine Config</span> →
          <span class="font-mono">Macros</span> → <span class="font-mono">M-codes</span>.
        </p>
      </template>
    </McodeList>
  </BaseCard>
</template>