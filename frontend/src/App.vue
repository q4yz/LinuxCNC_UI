<script setup lang="ts">
// App shell. Vue Router owns the active view; the sidebar uses
// ``router.push`` for navigation and ``useRoute().name`` for
// highlighting the active entry.
//
// Machine traffic gating: the machine backend (:8000) can be down
// while the system backend (:8001) keeps running (split-backend
// deployment). The ``useMachineOnline`` heartbeat probes
// ``/api/v1/health`` and this shell starts/stops ALL machine-side
// traffic on its verdict:
//
//   * offline → stop the 1 Hz snapshot poll and close the telemetry
//     WebSocket immediately (teardown is never debounced — every
//     second of extra traffic against a dead port is 502 spam).
//   * online  → wait CONNECT_SETTLE_MS before (re)connecting so the
//     freshly booted backend has fully bound its routes; probing
//     health can succeed a fraction of a second before the WS
//     endpoint accepts connections, and an instant ``connect()``
//     would kick off the reconnect backoff loop for nothing.

import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { useBaseThreadStore } from './stores/baseThread'
import { servoThreadFacade } from './facades/servoThreadFacade'
import { useMachineOnline } from './composables/useMachineOnline'
import AppSidebar from './components/AppSidebar.vue'
import ModalConfirmHost from './components/ModalConfirmHost.vue'
import FloatingPanelHost from './components/FloatingPanelHost.vue'
import ToastContainer from './components/ToastContainer.vue'
import UpdateOverlay from './components/UpdateOverlay.vue'
import BedCheckNotice from './components/vision/BedCheckNotice.vue'
import SpaghettiNotice from './components/vision/SpaghettiNotice.vue'
import { useSystemUpdateStore } from './stores/systemUpdate'
import EStopHeader from './components/EStopHeader.vue'
import MachineGate from './components/machine/MachineGate.vue'
import NgcCoordinateSystemViewer from './components/NgcCoordinateSystemViewer.vue'
import AgentPanel from './components/agent/AgentPanel.vue'

const baseThread = useBaseThreadStore()
const { isMachineOnline, startHeartbeat, stopHeartbeat } = useMachineOnline()

// ------------------------------------------------------------------- //
// Shared 3D toolpath viewer                                            //
// ------------------------------------------------------------------- //
//
// Lives only on JoggingView now — it used to also appear embedded in
// Dashboard's scrolling column, where a live WebGL canvas fighting
// the page's own scroll compositing (plus OrbitControls' non-passive
// wheel listener forcing main-thread scrolling over the canvas) was
// a structural mismatch no amount of render-loop tuning fully fixed.
// Still Teleported rather than mounted directly in JoggingView so a
// single WebGL context/Three.js scene survives route changes instead
// of being torn down and rebuilt — the instance just parks (hidden,
// RAF loop paused) when the operator is elsewhere. ``isToolpathViewActive``
// pauses the render loop while parked instead of rendering an
// invisible canvas.
//
// The target is set from a ``post``-flush watcher (not a plain
// computed) so it only flips *after* Vue has patched <router-view>
// for the new route — the destination slot ``<div>`` (rendered by
// the now-active/reactivated view) is guaranteed to already exist
// in the document by the time Teleport looks it up.
const route = useRoute()
const isToolpathViewActive = computed(() => route.name === 'jogging')
const toolpathTeleportTarget = ref('#toolpath-parking')

watch(
  () => route.name,
  () => {
    if (route.name === 'jogging') toolpathTeleportTarget.value = '#toolpath-slot-jogging'
    else toolpathTeleportTarget.value = '#toolpath-parking'
  },
  { immediate: true, flush: 'post' },
)

// Grace period between "health probe says online" and "hammer the
// backend with the WS + 1 Hz poll". 750 ms sits inside the
// 500–1000 ms window: enough for uvicorn to finish binding every
// route after the health route answers, short enough that the
// operator never notices.
const CONNECT_SETTLE_MS = 750

let connectTimer: number | null = null

// @intent:INT-0101 The app shell holds the layout, E-stop, console, toasts and update overlay around the routed views
function startMachineTraffic(): void {
  // Idempotent per design (poll handle guard, singleton socket
  // service) — safe to call repeatedly as online flaps.
  baseThread.start()
  servoThreadFacade.connect()
}

// @intent:INT-0101 The app shell holds the layout, E-stop, console, toasts and update overlay around the routed views
function stopMachineTraffic(): void {
  if (connectTimer !== null) {
    window.clearTimeout(connectTimer)
    connectTimer = null
  }
  baseThread.stop()
  servoThreadFacade.disconnect()
}

watch(isMachineOnline, (next) => {
  if (next === false) {
    stopMachineTraffic()
    return
  }
  if (next === true) {
    if (connectTimer !== null) window.clearTimeout(connectTimer)
    connectTimer = window.setTimeout(() => {
      connectTimer = null
      startMachineTraffic()
    }, CONNECT_SETTLE_MS)
  }
})

const systemUpdate = useSystemUpdateStore()

onMounted(() => {
  startHeartbeat()
  // Pick up a running update (reload / other browser) or announce a
  // just-finished one — the reload after "done" lands here.
  void systemUpdate.resume()
})

onUnmounted(() => {
  stopHeartbeat()
  stopMachineTraffic()
})
</script>

<template>
  <div class="flex flex-col h-screen overflow-hidden bg-gray-900 text-white font-sans">

    <!-- Global Emergency Stop header. -->
    <EStopHeader />

    <!-- Sidebar + main content row. -->
    <div class="flex flex-1 overflow-hidden">

      <!-- Sidebar Navigation -->

      <div class="w-16 shrink-0"></div>
      <AppSidebar class="absolute top-0 left-0 h-full z-40  transition-all" />

      <!-- Main Content Area -->
      <main class="flex-1 overflow-y-auto p-4 lg:p-8">
        <!-- The three heaviest views (WebGL viewer, ECharts, live
             camera/telemetry-bound widgets) are kept alive across
             navigation so switching between them toggles visibility
             instead of paying a full unmount+remount cost on every
             sidebar click. Every other view keeps its normal
             mount/unmount lifecycle (e.g. the file list refetching
             on each visit). -->
        <router-view v-slot="{ Component }">
          <keep-alive :include="['DashboardView', 'JoggingView', 'RunningView']">
            <component :is="Component" />
          </keep-alive>
        </router-view>
      </main>

    </div>

    <!-- Shared 3D toolpath viewer — a single instance, moved into
         JoggingView's slot via Teleport while that view is active
         (see script setup above). Parked (hidden, RAF loop paused) in
         index.html's #toolpath-parking div — which must live outside
         this component tree, see the comment there — everywhere else. -->
    <Teleport :to="toolpathTeleportTarget">
      <MachineGate label="Toolpath">
        <NgcCoordinateSystemViewer :active="isToolpathViewActive" />
      </MachineGate>
    </Teleport>

    <!-- Global Overlays -->
    <FloatingPanelHost />
    <AgentPanel />
    <BedCheckNotice />
    <SpaghettiNotice />
    <ModalConfirmHost />
    <UpdateOverlay />
    <ToastContainer />

  </div>
</template>
