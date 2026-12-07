<script setup lang="ts">
// The Files page's Statistics tab: the totals over every recorded print
// and the history, newest first (``JobHistory``, machine backend).
import { computed, onMounted, ref } from 'vue'
import { jobsFacade, type JobRecord, type JobTotals } from '../../facades/jobsFacade'
import { describeErrorOr } from '../../core/error-format'
import { ModalButtonStyle, useConfirm } from '../../core/confirm'
import { useAuthStore } from '../../stores/authStore'
import { BaseButton, Icon } from '../../ui'
import BaseCard from '../../ui/BaseCard.vue'
import { formatDuration, formatFilament } from '../../helpers/printStats'

const totals = ref<JobTotals | null>(null)
const jobs = ref<JobRecord[]>([])
const loading = ref(true)
const error = ref('')
const auth = useAuthStore()
const canDelete = computed(() => auth.can('files.write'))

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function load(): Promise<void> {
  loading.value = true
  try {
    const response = await jobsFacade.history()
    totals.value = response.totals
    jobs.value = response.jobs
    error.value = ''
  } catch (err) {
    error.value = describeErrorOr(err, 'The machine is not reachable.')
  } finally {
    loading.value = false
  }
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function remove(job: JobRecord): Promise<void> {
  try {
    await jobsFacade.remove(job.id)
    await load()
  } catch (err) {
    error.value = describeErrorOr(err, 'Delete failed.')
  }
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function clearAll(): Promise<void> {
  const ok = await useConfirm({
    title: 'Clear the statistics',
    question: 'Remove every recorded print from the statistics? This cannot be undone.',
    confirmButtonText: 'Clear',
    confirmButtonStyle: ModalButtonStyle.DANGER,
  })
  if (!ok) return
  try {
    await jobsFacade.clear()
    await load()
  } catch (err) {
    error.value = describeErrorOr(err, 'Clearing failed.')
  }
}

// -- formatting ------------------------------------------------------------ //

const RESULT_STYLE: Record<string, { label: string; cls: string }> = {
  completed: { label: 'Completed', cls: 'bg-green-900/50 text-green-300' },
  cancelled: { label: 'Cancelled', cls: 'bg-gray-700 text-gray-300' },
  aborted: { label: 'Aborted', cls: 'bg-amber-900/50 text-amber-300' },
  failed: { label: 'Failed', cls: 'bg-red-900/50 text-red-300' },
}

const successRate = computed(() => {
  const t = totals.value
  if (!t || !t.jobs) return '–'
  return `${Math.round(((t.by_result.completed ?? 0) / t.jobs) * 100)} %`
})

const tiles = computed(() => {
  const t = totals.value
  if (!t) return []
  return [
    { label: 'Prints', value: String(t.jobs) },
    { label: 'Completed', value: `${t.by_result.completed ?? 0} (${successRate.value})` },
    { label: 'Print time', value: formatDuration(t.print_time_s) },
    { label: 'Filament', value: formatFilament(t.filament_mm) },
    { label: 'Longest print', value: t.longest_s ? formatDuration(t.longest_s) : '–' },
    {
      label: 'Cancelled / aborted / failed',
      value: `${t.by_result.cancelled ?? 0} / ${t.by_result.aborted ?? 0} / ${t.by_result.failed ?? 0}`,
    },
  ]
})

onMounted(load)
</script>

<template>
  <BaseCard title="Statistics" icon="chart" class="relative flex min-h-0 flex-1 flex-col overflow-hidden">
    <template #header-actions>
      <BaseButton variant="secondary" size="sm" :loading="loading" @click="load">
        <Icon name="refresh" class="mr-1" /> Refresh
      </BaseButton>
      <BaseButton v-if="canDelete && jobs.length" variant="danger" size="sm" class="ml-2" @click="clearAll">
        Clear
      </BaseButton>
    </template>

    <div class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4">
      <p v-if="error" class="rounded bg-red-900/40 px-3 py-2 text-sm text-red-200">{{ error }}</p>

      <dl v-if="tiles.length" class="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6" data-test="stats-totals">
        <div v-for="tile in tiles" :key="tile.label" class="rounded-md bg-gray-900/60 px-3 py-2 ring-1 ring-gray-700">
          <dt class="text-xs text-gray-400">{{ tile.label }}</dt>
          <dd class="mt-1 text-lg font-semibold tabular-nums text-gray-100">{{ tile.value }}</dd>
        </div>
      </dl>

      <p v-if="!loading && !jobs.length && !error" class="text-sm text-gray-400" data-test="stats-empty">
        No prints recorded yet. Every print started from here is counted once it ends.
      </p>

      <div v-if="jobs.length" class="overflow-x-auto">
        <table class="w-full text-left text-sm" data-test="stats-history">
          <thead class="text-xs uppercase text-gray-400">
            <tr class="border-b border-gray-700">
              <th class="py-2 px-2">File</th>
              <th class="py-2 px-2">Started</th>
              <th class="py-2 px-2">Duration</th>
              <th class="py-2 px-2">Result</th>
              <th class="py-2 px-2 text-right">Filament</th>
              <th v-if="canDelete" class="py-2 px-2"><span class="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="job in jobs" :key="job.id" class="border-b border-gray-800 hover:bg-gray-800/50">
              <td class="max-w-xs truncate py-2 px-2 font-mono text-gray-100" :title="job.file">{{ job.file }}</td>
              <td class="whitespace-nowrap py-2 px-2 text-gray-300">{{ new Date(job.started_at * 1000).toLocaleString() }}</td>
              <td class="whitespace-nowrap py-2 px-2 tabular-nums text-gray-300">{{ formatDuration(job.duration_s) }}</td>
              <td class="py-2 px-2">
                <span class="rounded px-2 py-0.5 text-xs" :class="RESULT_STYLE[job.result]?.cls">
                  {{ RESULT_STYLE[job.result]?.label ?? job.result }}
                </span>
                <span v-if="job.result !== 'completed'" class="ml-1 text-xs text-gray-500">
                  {{ Math.round(job.progress * 100) }} %
                </span>
              </td>
              <td class="whitespace-nowrap py-2 px-2 text-right tabular-nums text-gray-300">{{ formatFilament(job.filament_mm) }}</td>
              <td v-if="canDelete" class="py-2 px-2 text-right">
                <button
                    type="button"
                    class="rounded p-1 text-gray-500 hover:bg-gray-700 hover:text-red-300"
                    :aria-label="`Remove ${job.file} from the statistics`"
                    @click="remove(job)"
                ><Icon name="trash" /></button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </BaseCard>
</template>
