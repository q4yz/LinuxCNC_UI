<script setup lang="ts">
import { ref, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Icon } from "../ui/index.ts";
import { useMachineOnline } from "../composables/useMachineOnline.ts";
import { useCalibrationDue } from "../composables/useCalibrationDue.ts";
import AccountMenu from "./account/AccountMenu.vue";
import { mayOpen, routePermission } from "../router/guards/permissionGuard";
import { useAuthStore } from "../stores/authStore";
import { watch } from "vue";

const route = useRoute()
const router = useRouter()

// ``activeId`` is the route's name (Vue Router owns the active view).
// The App shell renders the matching view for every sidebar name;
// built-in entries and per-domain entries are declared inline here
// (no registry — modules are hard dependencies in this build).
const activeId = computed(() => route.name || 'dashboard')
const { isMachineOnline, isStarting, wakeMachine } = useMachineOnline();

// 2. FIXED: Added .value because isMachineOnline is a reactive ref in the script block.
// If it is null (loading) or false (offline), !isMachineOnline.value will be true, disabling the item.
// @intent:INT-0101 The app shell holds the layout, E-stop, console, toasts and update overlay around the routed views
const isDisabled = (item: any) => item.activeMachineOnly && !isMachineOnline.value;


// @intent:INT-0101 The app shell holds the layout, E-stop, console, toasts and update overlay around the routed views
function navigate(view: string) {
  router.push({ name: view })
}

const builtinItems = [
  { id: 'dashboard', label: 'Dashboard', icon: 'dashboard', order: 1, activeMachineOnly: true },
  { id: 'jogging', label: 'Jogging', icon: 'jogging', order: 1, activeMachineOnly: true  },
  { id: 'running', label: 'Running', icon: 'running', order: 1, activeMachineOnly: true  },
  { id: 'calibration', label: 'Calibration', icon: 'calibration', order: 4, activeMachineOnly: false },
  { id: 'programs', label: 'Files', icon: 'programs', order: 2, activeMachineOnly: false },
  { id: 'camera', label: 'Camera', icon: 'camera', order: 3 , activeMachineOnly: true },
  { id: 'settings', label: 'Settings', icon: 'settings', order: 7, activeMachineOnly: false },
  { id: 'config', label: 'Config', icon: 'config', order: 5, activeMachineOnly: false },
  { id: 'debug', label: 'Debug', icon: 'debug', order: 6, activeMachineOnly: true  },
];

// a tab whose route needs a permission (Config, Debug: admins) is hidden
// from everyone else (router/guards/permissionGuard.ts)
const auth = useAuthStore();
// @intent:INT-0101 The app shell holds the layout, E-stop, console, toasts and update overlay around the routed views
const permissionOf = (id: string) => router.getRoutes().find((r) => r.name === id)?.meta?.permission as string | undefined;
const navItems = computed(() => {
  void auth.me; // re-evaluate when the login changes
  return [...builtinItems]
    .filter((item) => mayOpen(permissionOf(item.id)))
    .sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
});

// logged out (or demoted) while on such a tab: back to the Dashboard
watch(() => [auth.me, route.name], () => {
  if (auth.me !== null && !mayOpen(routePermission(route))) void router.replace({ name: 'dashboard' });
});

const isCollapsed = ref(false);

// reminders due on the Calibration tab
const { due: calibrationDue, startPolling } = useCalibrationDue();
startPolling();
</script>

<template>
  <aside
    class="bg-gray-800 border-r border-gray-700 flex flex-col transition-all duration-300 z-10 shrink-0"
    :class="isCollapsed ? 'w-16' : 'w-64'"
  >
    <!-- Header & Toggle -->
    <div class="p-4 border-b border-gray-700 flex items-center h-16 shrink-0" :class="isCollapsed ? 'justify-center' : 'justify-between'">
      <h1 v-if="!isCollapsed" class="text-xl font-bold tracking-wider text-blue-400 whitespace-nowrap overflow-hidden">LinuxCNC</h1>

      <button
        @click="isCollapsed = !isCollapsed"
        class="text-gray-400 hover:text-white transition-colors focus:outline-none"
      >
        <!-- Hamburger Icon -->
        <svg v-if="isCollapsed" class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 6h16M4 12h16M4 18h16"></path></svg>
        <!-- Chevron Left Icon -->
        <svg v-else class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7"></path></svg>
      </button>
    </div>

    <!-- Navigation Links. On a short screen (a 7" panel, a tablet with its
         keyboard up) the rows are packed tighter, so every tab fits without
         the list scrolling. -->
    <nav class="flex-1 py-4 space-y-2 overflow-y-auto overflow-x-hidden [@media(max-height:760px)]:py-2 [@media(max-height:760px)]:space-y-1">
      <button
        v-for="item in navItems"
        :key="item.id"
        :disabled="isDisabled(item)"
        @click="navigate(item.id)"
        class="w-full flex items-center px-4 py-3 [@media(max-height:760px)]:py-1.5 transition-colors outline-none border-r-4"
        :class="[
          isDisabled(item)
            ? 'text-gray-600 cursor-not-allowed opacity-40 bg-gray-800 border-transparent'
            : activeId === item.id
              ? 'bg-blue-600 text-white border-blue-400'
              : 'text-gray-400 hover:bg-gray-700 hover:text-gray-200 border-transparent',
          isCollapsed ? 'justify-center' : 'justify-start'
        ]"
        :title="isDisabled(item) ? 'Requires Machine to be ON' : (isCollapsed ? item.label : '')"
      >
        <!-- Render the shared Icon component -->
        <span class="relative">
          <Icon :name="item.icon" size="h-6 w-6" />
          <span
            v-if="item.id === 'calibration' && calibrationDue"
            class="absolute -right-2 -top-2 rounded-full bg-amber-600 px-1 text-[10px] font-bold leading-4 text-white"
            :title="`${calibrationDue} calibration reminder(s) due`"
            data-testid="sidebar-calibration-due"
          >{{ calibrationDue }}</span>
        </span>

        <!-- Render the label (hidden when sidebar is collapsed) -->
        <span v-if="!isCollapsed" class="ml-3 font-medium tracking-wide whitespace-nowrap">{{ item.label }}</span>
      </button>
    </nav>

    <!-- Who is logged in (#131): log in / out, the admin setup -->
    <AccountMenu :collapsed="isCollapsed" />
  </aside>
</template>