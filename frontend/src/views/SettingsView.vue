<script setup lang="ts">
// Settings view — generated from the central settings registry.
//
// Every setting defined in ``settings/definitions/*`` appears here,
// grouped into a compact set of tabs and rendered with its own editor
// (``setting.component``) — no hand-written panel per module. Settings
// are stored by the system service (``/api/v1/settings``), so this page
// works while the machine backend is offline; only editors that need
// machine data (the camera device list) gate themselves.
//
// The "3D Viewer" section inside Interface is the exception: those are
// per-browser display preferences (localStorage), deliberately not
// shared between clients.
//
// Only the active tab is mounted (``v-if``), so critical settings are
// read fresh only when their tab is opened.

import { computed, ref, watch } from "vue";
import { settingsRegistry } from "../settings";
import SettingRow from "../settings/components/SettingRow.vue";
import ViewerSettingsPanel from "../components/viewer/ViewerSettingsPanel.vue";
import UsersPanel from "../components/account/UsersPanel.vue";
import HelpTooltip from "../ui/HelpTooltip.vue";
import { useAuthStore } from "../stores/authStore";

const INTERFACE_TAB = "Interface";
// Accounts (#131): admins.
const USERS_TAB = "Users";
const auth = useAuthStore();

interface TabGroup {
  id: string;
  categories: string[];
  includeViewer?: boolean;
}

// Consolidate registry categories into fewer top-level tabs; any
// category not listed here still appears automatically as its own tab.
const TAB_GROUPS: TabGroup[] = [
  { id: "Machine", categories: ["Machine", "Temperature", "Probing", "Slicer"] },
  { id: INTERFACE_TAB, categories: ["3D machine model", "Page layout", "Macro Buttons"], includeViewer: true },
  { id: "Appearance", categories: ["Appearance"] },
  { id: "Camera", categories: ["Camera"] },
  { id: "Smart detection", categories: ["Smart detection"] },
  { id: "Assistant", categories: ["Assistant"] },
];

const groupedCategories = new Set(TAB_GROUPS.flatMap((g) => g.categories));
const { categories, fetched } = settingsRegistry;

const tabs = computed(() => {
  const available = Object.keys(categories.value);
  const grouped = TAB_GROUPS
    .filter((g) => g.includeViewer || g.categories.some((c) => (categories.value[c]?.length ?? 0) > 0))
    .map((g) => g.id);
  const extras = available
    .filter((c) => !groupedCategories.has(c))
    .sort((a, b) => a.localeCompare(b));
  return [...grouped, ...extras, ...(auth.authenticated && auth.can("users.manage") ? [USERS_TAB] : [])];
});

const activeTab = ref<string>("");
watch(
    tabs,
    (list) => {
      if (!list.includes(activeTab.value)) activeTab.value = list[0] ?? INTERFACE_TAB;
    },
    { immediate: true },
);

const activeGroup = computed(() => TAB_GROUPS.find((g) => g.id === activeTab.value) ?? null);
const showViewerSection = computed(() => activeGroup.value?.includeViewer === true);

const activeSections = computed(() => {
  const group = activeGroup.value;
  const names = group
    ? group.categories.filter((c) => (categories.value[c]?.length ?? 0) > 0)
    : (categories.value[activeTab.value]?.length ? [activeTab.value] : []);
  return names.map((name) => ({ name, settings: categories.value[name] ?? [] }));
});

const showSectionHeadings = computed(
  () => activeSections.value.length + (showViewerSection.value ? 1 : 0) > 1,
);

const activeClasses = "bg-blue-600 text-on-primary border-b-2 border-blue-400";
const inactiveClasses = "text-gray-400 hover:bg-gray-700/70 hover:text-gray-200 border-b-2 border-transparent";
</script>

<template>
  <div class="space-y-3">
    <header class="flex items-center justify-between gap-2">
      <div class="flex items-center gap-2">
        <h1 class="text-xl font-bold">Settings</h1>
        <HelpTooltip
            text="Machine settings are stored on the machine (/api/v1/settings) and shared by every browser."
            label="About settings storage"
        />
      </div>
      <button
          v-if="!fetched"
          type="button"
          class="text-xs text-amber-300 underline"
          title="Stored values could not be loaded — the settings below show their defaults"
          data-testid="settings-retry"
          @click="settingsRegistry.fetchAll()"
      >
        Showing defaults — retry loading
      </button>
    </header>

    <div class="rounded-lg border border-gray-700/70 bg-gray-800/80">
      <nav class="flex flex-wrap border-b border-gray-700" role="tablist">
        <button
            v-for="tab in tabs"
            :key="tab"
            type="button"
            role="tab"
            class="px-3.5 py-2 text-sm font-medium transition-colors"
            :class="activeTab === tab ? activeClasses : inactiveClasses"
            :aria-selected="activeTab === tab"
            :data-testid="`settings-tab-${tab}`"
            @click="activeTab = tab"
        >
          {{ tab }}
        </button>
      </nav>

      <div v-if="activeTab === USERS_TAB" class="px-4 py-3" role="tabpanel">
        <UsersPanel />
      </div>

      <div v-else :key="activeTab" class="px-4 py-3 space-y-5" role="tabpanel">
        <section v-if="showViewerSection">
          <div class="mb-1 flex items-center gap-1.5">
            <h2 class="text-[11px] font-semibold uppercase tracking-wider text-gray-400">3D Viewer</h2>
            <HelpTooltip
                text="Stored in this browser only (not shared with other clients)."
                label="About 3D Viewer settings"
            />
          </div>
          <ViewerSettingsPanel />
        </section>

        <section v-for="section in activeSections" :key="section.name">
          <h2
              v-if="showSectionHeadings"
              class="mb-1 text-[11px] font-semibold uppercase tracking-wider text-gray-400"
          >
            {{ section.name }}
          </h2>
          <div class="divide-y divide-gray-700/50">
            <SettingRow v-for="setting in section.settings" :key="setting.key" :setting="setting" />
          </div>
        </section>
      </div>
    </div>
  </div>
</template>
