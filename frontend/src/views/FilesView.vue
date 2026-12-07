<script setup lang="ts">
// The Files page: a switch at the top between the G-code / NGC programs
// (``FileManager``), the prints' timelapses and the print statistics.
// The tab rides in the URL (``?tab=timelapse``) so a reload or a link
// keeps it.
//
// ``edit`` events are forwarded as-is to the parent (``App.vue``) so the
// full-screen ``ConfigEditor`` receives the same mode tag. Keeping
// the forwarding in the view (not in ``FileManager``) preserves
// the layout-vs-display boundary and lets the file list be reused
// in other layouts.
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import FileManager from '../components/FileManager.vue';
import TimelapsePanel from '../components/files/TimelapsePanel.vue';
import PrintStatistics from '../components/files/PrintStatistics.vue';
import { Icon } from '../ui';

const emit = defineEmits(['edit']);

// ``...args`` keeps the four-argument inner-emit signature so
// ``mode="profile"`` survives the trip up to App.vue.
// @intent:INT-0102 Views compose panels for one page and keep page-level state only
function handleEdit(...args: unknown[]) {
  emit('edit', ...args);
}

const TABS = [
  { id: 'programs', label: 'G-code / NGC', icon: 'programs' },
  { id: 'timelapse', label: 'Timelapse', icon: 'film' },
  { id: 'statistics', label: 'Statistics', icon: 'chart' },
] as const;
type TabId = (typeof TABS)[number]['id'];

const route = useRoute();
const router = useRouter();

const tab = computed<TabId>(() => {
  const wanted = route.query.tab;
  return TABS.find((t) => t.id === wanted)?.id ?? 'programs';
});

// @intent:INT-0102 Views compose panels for one page and keep page-level state only
function select(id: TabId) {
  if (id === tab.value) return;
  void router.replace({ query: { ...route.query, tab: id === 'programs' ? undefined : id } });
}
</script>

<template>
  <div class="h-full w-full flex flex-col gap-3">
    <div role="tablist" aria-label="Files" class="flex shrink-0 flex-wrap gap-1 self-start rounded-lg bg-gray-800/70 p-1">
      <button
          v-for="t in TABS"
          :key="t.id"
          type="button"
          role="tab"
          :aria-selected="tab === t.id"
          :data-test="`files-tab-${t.id}`"
          class="flex items-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium transition-colors"
          :class="tab === t.id ? 'bg-blue-600 text-white' : 'text-gray-300 hover:bg-gray-700 hover:text-white'"
          @click="select(t.id)"
      >
        <Icon :name="t.icon" />
        {{ t.label }}
      </button>
    </div>

    <FileManager v-if="tab === 'programs'" @edit="handleEdit" class="mb-4" />
    <TimelapsePanel v-else-if="tab === 'timelapse'" class="mb-4" />
    <PrintStatistics v-else class="mb-4" />
  </div>
</template>
