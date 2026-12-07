<script setup lang="ts">
// Dashboard macro panel. Lists every persisted macro with a "Run"
// button; "Run" parses the macro into blocks (via the JS port of
// ``backend/modules/macros/parser.py``) and dispatches each
// ``static`` block as one MDI command per non-blank line. ``python``
// blocks are surfaced to the console as warnings; the backend
// interpreter is not implemented yet.
//
// Three ``kind`` values share this panel; each row carries a kind
// tag so operators can tell the surface apart:
//
//   * ``ngc`` (LinuxCNC subroutines) and ``py`` (Python macros) — Run button.
//   * ``ngc`` (LinuxCNC native subroutine) — body size + Edit only.
//   * ``mcode`` (LinuxCNC custom M-code M100..M199) — listed in
//     the sibling ``McodePanel``; this panel filters them out so
//     they don't double-render across the dashboard.
//
// ``runMacro`` is sourced from the Pinia store so the E-Stop check
// and the per-block dispatch live in one place. Buttons stay
// disabled while the store is busy or the machine is in E-Stop.

import { computed, onMounted, ref } from "vue";
import type { Ref } from "vue";
import { storeToRefs } from "pinia";

import { useMacrosStore, MACRO_KIND } from "../../stores/macrosStore";
// E-Stop lives on the state facade (mirrors the
// ``useMachineStore as useFacadeStore`` alias convention from
// ``stores/servoThread.ts``); the orchestrator store in
// ``stores/machine.ts`` exposes ``isEstop`` instead.
import { useMachineStore as useFacadeStore } from "../../stores/stateFacade";
import type { MacroEntry, MacroKind, MacroLastRunResult, MacroRunCounters } from "../../stores/macrosTypes";
import { BaseButton, Icon } from "../../ui/index.ts";
import BaseCard from "../../ui/BaseCard.vue";
import { formatFileDate, formatFileSize } from "../../helpers/fileFormat";

const store = useMacrosStore();
const machine = useFacadeStore();

const { isBusy, ngcFiles, pyFiles } = storeToRefs(store);

// Per-row transient state — which macro the operator has just
// clicked and whether a dispatch is in flight. Reset when the user
// clicks again or the list refreshes.
const runningName: Ref<string> = ref("");
const lastResult: Ref<MacroLastRunResult | null> = ref(null);

// Dashboard joins the per-kind ``macro`` and ``ngc`` containers.
// M-codes live in their own ``McodePanel`` (separate ref) and are
// never joined here. ``storeToRefs`` keeps each container
// reactive independently so M-code listings never clobber the
// macro / ngc rows on mount-order changes.
const sorted = computed<MacroEntry[]>(() =>
  [...ngcFiles.value, ...pyFiles.value].sort((a, b) =>
    a.name.localeCompare(b.name),
  ),
);

onMounted(async () => {
  // Lazily load both halves of ``<repo>/macros/`` once the
  // panel is mounted — mirrors the rest of the dashboard's "fire
  // and forget" pattern.
  await Promise.all([
    store.loadList(MACRO_KIND.NGC),
    store.loadList(MACRO_KIND.PY),
  ]);
});

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function onRun(name: string, kind: MacroKind = MACRO_KIND.NGC): Promise<void> {
  runningName.value = name;
  try {
    const result = await store.runMacroOfKind(kind, name);
    if (result.ok) {
      // ``runMacro`` returns ``CommandResult.success({ message:
      // JSON.stringify(counter) })`` — parse the counters so the
      // legacy "X command(s) sent" line keeps its shape.
      const counters = parseCounterPayload(result.message);
      lastResult.value = { name, ...counters };
    } else {
      lastResult.value = null;
    }
  } finally {
    runningName.value = "";
  }
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function parseCounterPayload(raw: string | null | undefined): MacroRunCounters {
  if (!raw) return { staticDispatched: 0, pythonSkipped: 0 };
  try {
    const parsed = JSON.parse(raw) as Partial<MacroRunCounters>;
    return {
      staticDispatched: Number(parsed.staticDispatched) || 0,
      pythonSkipped: Number(parsed.pythonSkipped) || 0,
    };
  } catch (_) {
    return { staticDispatched: 0, pythonSkipped: 0 };
  }
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function onRefresh(): Promise<unknown> {
  return Promise.all([
    store.loadList(MACRO_KIND.NGC),
    store.loadList(MACRO_KIND.PY),
  ]);
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function formatResult(entry: MacroLastRunResult | null): string {
  if (!entry) return "";
  const pythonNote = entry.pythonSkipped
    ? `, ${entry.pythonSkipped} python block(s) skipped`
    : "";
  return `${entry.name}: ${entry.staticDispatched} command(s) sent${pythonNote}`;
}
</script>

<template>
  <BaseCard title="Macros &amp; NGC" icon="macro">
    <template #header-actions>
      <span class="text-xs text-gray-400 font-mono">
        {{ sorted.length }} file{{ sorted.length === 1 ? '' : 's' }}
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

    <div v-if="sorted.length === 0" class="text-center text-gray-500 text-sm">
      <p>No macros yet.</p>
      <p class="mt-1 text-xs text-gray-600">
        Add one in <span class="font-mono">Machine Config</span> → <span class="font-mono">Macros</span>.
      </p>
    </div>

    <ul v-else class="space-y-2">
      <li
        v-for="row in sorted"
        :key="`${row.kind}:${row.name}`"
        class="flex items-center justify-between gap-4 rounded-lg border border-gray-700 bg-gray-900/60 p-3"
        :data-kind="row.kind"
      >
        <div class="min-w-0">
          <div class="font-mono text-sm font-semibold text-gray-100 truncate flex items-center gap-2">
            <Icon name="macro" class="text-gray-400" /> {{ row.name }}
            <span
              class="text-[10px] px-1.5 py-0.5 rounded uppercase tracking-wider"
              :class="
                row.kind === 'py'
                  ? 'bg-amber-700/40 text-amber-200'
                  : 'bg-purple-700/40 text-purple-200'
              "
            >
              {{ row.kind }}
            </span>
          </div>
          <div class="text-xs text-gray-500">
            {{ formatFileSize(row.file.sizeBytes) }} · {{ formatFileDate(row.file.modified) }}
          </div>
        </div>
        <div class="flex items-center gap-3 shrink-0">
          <!-- .ngc: an ``o<name> call``; .py: its own process. -->
          <BaseButton
            v-if="row.kind === 'ngc' || row.kind === 'py'"
            variant="success"
            size="sm"
            :loading="runningName === row.name"
            :disabled="isBusy || (machine.isEstopActive && row.kind !== 'py')"
            :title="machine.isEstopActive && row.kind !== 'py' ? 'Cannot run while in E-Stop' : 'Run macro'"
            :data-test="`macro-run-${row.kind}-${row.name}`"
            @click="onRun(row.name, row.kind)"
          >
            <span v-if="runningName !== row.name">▶ Run</span>
            <span v-else>Running…</span>
          </BaseButton>
          <!-- a Python macro runs in its own process: Stop ends it at once -->
          <BaseButton
            v-if="row.kind === 'py'"
            variant="danger"
            size="sm"
            title="Stop the running Python macro (and its move)"
            :data-test="`macro-stop-${row.name}`"
            @click="store.stopMacro(row.name)"
          >
            ■ Stop
          </BaseButton>
          <span
            v-else
            class="text-[10px] text-gray-500 uppercase tracking-wider"
            title="NGC subroutines run via program_open, not MDI"
          >
            edit only
          </span>
        </div>
      </li>
    </ul>

    <div
      v-if="lastResult"
      class="mt-3 pt-2 border-t border-gray-700 text-[11px] text-gray-400 font-mono"
      data-test="macro-last-result"
    >
      {{ formatResult(lastResult) }}
    </div>
  </BaseCard>
</template>