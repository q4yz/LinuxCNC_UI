<script setup lang="ts">
// The M-code files LinuxCNC runs: the defaults (read only) and the operator's own.

import { computed, onMounted } from "vue";
import { storeToRefs } from "pinia";

import { ModalButtonStyle, useConfirm } from "../../core/confirm";
import { formatFileDate, formatFileSize } from "../../helpers/fileFormat";
import { openInEditor } from "../../helpers/openInEditor";
import { mcodeBadge, mcodeLabel } from "../../parsers/macrosParser";
import { useMacrosStore, MACRO_KIND } from "../../stores/macrosStore";
import type { MacroEntry } from "../../stores/macrosTypes";
import { BaseButton } from "../../ui/index.ts";

const store = useMacrosStore();
const { mcodeFiles, isBusy } = storeToRefs(store);

const sorted = computed<MacroEntry[]>(() =>
  [...mcodeFiles.value].sort((a, b) => a.name.localeCompare(b.name)),
);

onMounted(() => store.loadList(MACRO_KIND.MCODE));

// @intent:INT-0567 M-code list
function open(row: MacroEntry): void {
  openInEditor({ source: "m_codes", name: row.name, readOnly: row.file.readOnly });
}

// @intent:INT-0567 M-code list
async function customize(row: MacroEntry): Promise<void> {
  const content = await store.readMacro(MACRO_KIND.MCODE, row.name);
  if (content === null) return;
  const result = await store.saveMacro(MACRO_KIND.MCODE, row.name, content);
  if (result.ok) openInEditor({ source: "m_codes", name: row.name });
}

// @intent:INT-0567 M-code list
async function remove(row: MacroEntry): Promise<void> {
  const action = row.hasDefault ? "Back to default" : "Delete";
  const confirmed = await useConfirm({
    title: `${action}: ${row.name}`,
    question: `Delete your own "${row.name}"? This cannot be undone.`
      + (row.hasDefault ? " The default is used again." : ""),
    confirmButtonText: action,
    confirmButtonStyle: ModalButtonStyle.DANGER,
    rejectButtonText: "Cancel",
  });
  if (confirmed) await store.deleteMacro(MACRO_KIND.MCODE, row.name);
}
</script>

<template>
  <div v-if="sorted.length === 0" class="text-center text-gray-500 text-sm">
    <slot name="empty">No M-codes yet.</slot>
  </div>

  <ul v-else class="space-y-2">
    <li
      v-for="row in sorted"
      :key="row.name"
      class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-lg border border-gray-700 bg-gray-900/60 p-3"
    >
      <div class="min-w-0">
        <div class="font-mono text-sm font-semibold text-gray-100 truncate flex items-center gap-2">
          <span class="truncate">{{ mcodeLabel(row.name) }}</span>
          <span class="text-[10px] px-1.5 py-0.5 rounded bg-yellow-700/40 text-yellow-200 uppercase tracking-wider">
            {{ mcodeBadge(row.name) }}
          </span>
          <span
            class="text-[10px] px-1.5 py-0.5 rounded uppercase tracking-wider"
            :class="row.file.readOnly ? 'bg-gray-700 text-gray-300' : 'bg-blue-700/40 text-blue-200'"
          >
            {{ row.file.readOnly ? "default" : "personal" }}
          </span>
        </div>
        <div class="text-xs text-gray-400">
          {{ formatFileSize(row.file.sizeBytes) }} · {{ formatFileDate(row.file.modified) }}
        </div>
      </div>
      <div class="flex items-center gap-3 shrink-0">
        <BaseButton
          :variant="row.file.readOnly ? 'secondary' : 'primary'"
          size="sm"
          :data-test="`mcodes-open-${row.name}`"
          @click="open(row)"
        >
          {{ row.file.readOnly ? "View" : "Edit" }}
        </BaseButton>
        <BaseButton
          v-if="row.file.readOnly"
          variant="primary"
          size="sm"
          :disabled="isBusy"
          :data-test="`mcodes-customize-${row.name}`"
          @click="customize(row)"
        >
          Customize
        </BaseButton>
        <BaseButton
          v-else
          variant="secondary"
          size="sm"
          :disabled="isBusy"
          :data-test="`mcodes-remove-${row.name}`"
          @click="remove(row)"
        >
          {{ row.hasDefault ? "Back to default" : "Delete" }}
        </BaseButton>
      </div>
    </li>
  </ul>
</template>
