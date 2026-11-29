<script setup lang="ts">
// Dashboard: the panels and their places come from the page layout
// setting (Settings -> Page layout -> Dashboard); ``PageLayout`` renders
// them. Machine-level panels mount inside ``<MachineGate>`` (only while
// the machine backend (:8000) is reachable); the console stays ungated —
// it also carries system-side rows and the offline explanation itself.

import PageLayout from "../layout/PageLayout.vue";
import { dashboardLayout } from "../settings/definitions/layout";

defineOptions({ name: 'DashboardView' })

</script>

<template>
  <div class="h-full overflow-y-auto pr-2">
    <PageLayout :setting="dashboardLayout" />
  </div>
</template>
