<script setup lang="ts">
// The Files page's Timelapse tab (``TimelapseService``): the last three
// prints' timelapses on top (newest first; a new print drops the oldest),
// below them the saved ones, a player, and the switch that records every
// print (machine-wide setting ``timelapse.enabled``, on by default).
//
// The player shows the MP4 when the machine rendered one (ffmpeg
// installed), else it steps through the frames itself.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { timelapseFacade, type Timelapse } from '../../facades/timelapseFacade'
import { describeErrorOr } from '../../core/error-format'
import { ModalButtonStyle, useConfirm } from '../../core/confirm'
import { useAuthStore } from '../../stores/authStore'
import { BaseButton, Icon } from '../../ui'
import BaseCard from '../../ui/BaseCard.vue'

const items = ref<Timelapse[]>([])
const recentLimit = ref(3)
const enabled = ref(true)
const ffmpeg = ref(true)
const loading = ref(true)
const error = ref('')
const saving = ref(false)
const auth = useAuthStore()
const canToggle = computed(() => auth.can('settings.write'))
const canDelete = computed(() => auth.can('files.write'))

let poll: ReturnType<typeof setInterval> | null = null

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function load(): Promise<void> {
  try {
    const listing = await timelapseFacade.list()
    items.value = listing.timelapses
    recentLimit.value = listing.recent_limit ?? 3
    enabled.value = listing.enabled
    ffmpeg.value = listing.ffmpeg
    error.value = ''
  } catch (err) {
    error.value = describeErrorOr(err, 'The machine is not reachable.')
  } finally {
    loading.value = false
  }
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function toggle(): Promise<void> {
  saving.value = true
  const want = !enabled.value
  const { result } = await timelapseFacade.setEnabled(want)
  saving.value = false
  if (result.ok) enabled.value = want
  else error.value = result.failureReason || 'The setting was not saved.'
}

// newest first, as the backend lists them
const recent = computed(() => items.value.filter((i) => !i.saved).slice(0, recentLimit.value))
const saved = computed(() => items.value.filter((i) => i.saved))
// the empty places of the "last prints" row
const emptySlots = computed(() => Math.max(0, recentLimit.value - recent.value.length))

const MODE_LABEL: Record<string, string> = {
  slicer: "slicer's frames",
  layer: 'one frame per layer',
  interval: 'a frame every 30 s',
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function modeLabel(mode: string | undefined): string {
  return MODE_LABEL[mode ?? 'layer'] ?? mode ?? ''
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function save(item: Timelapse): Promise<void> {
  try {
    await timelapseFacade.save(item.id)
    await load()
  } catch (err) {
    error.value = describeErrorOr(err, 'Saving failed.')
  }
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function remove(item: Timelapse): Promise<void> {
  const ok = await useConfirm({
    title: 'Delete timelapse',
    question: `Delete the timelapse of ${item.file} (${item.frames} frames)? This cannot be undone.`,
    confirmButtonText: 'Delete',
    confirmButtonStyle: ModalButtonStyle.DANGER,
  })
  if (!ok) return
  try {
    await timelapseFacade.remove(item.id)
    if (open.value?.id === item.id) close()
    await load()
  } catch (err) {
    error.value = describeErrorOr(err, 'Delete failed.')
  }
}

// -- the player ------------------------------------------------------------ //

const open = ref<Timelapse | null>(null)
const frame = ref(1)
const playing = ref(false)
const fps = ref(15)
let timer: ReturnType<typeof setInterval> | null = null

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function stopPlayback(): void {
  playing.value = false
  if (timer) clearInterval(timer)
  timer = null
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function play(): void {
  const item = open.value
  if (!item || item.frames < 2) return
  if (frame.value >= item.frames) frame.value = 1
  playing.value = true
  timer = setInterval(() => {
    if (!open.value) return stopPlayback()
    if (frame.value >= open.value.frames) return stopPlayback()
    frame.value += 1
  }, 1000 / fps.value)
}

watch(fps, () => { if (playing.value) { stopPlayback(); play() } })

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function show(item: Timelapse): void {
  open.value = item
  frame.value = item.frames
  stopPlayback()
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function close(): void {
  stopPlayback()
  open.value = null
}

const frameSrc = computed(() => (open.value ? timelapseFacade.frameUrl(open.value.id, frame.value) : ''))

// Preload the next frames so playback does not flicker.
watch(frame, (n) => {
  const item = open.value
  if (!item || !playing.value) return
  for (let k = 1; k <= 3 && n + k <= item.frames; k++) new Image().src = timelapseFacade.frameUrl(item.id, n + k)
})

// -- formatting ------------------------------------------------------------ //

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function when(t: number): string {
  return new Date(t * 1000).toLocaleString()
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function duration(item: Timelapse): string {
  if (!item.ended_at) return 'recording…'
  const s = Math.max(0, Math.round(item.ended_at - item.started_at))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return h ? `${h} h ${m} min` : `${m} min`
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function frameTransform(item: Timelapse): string {
  const rotate = item.rotate ?? 0
  const mirror = Boolean(item.mirror)
  if (!rotate && !mirror) return 'none'
  const parts: string[] = []
  if (rotate) parts.push(`rotate(${rotate}deg)`)
  // a quarter turn of the 16:9 box is taller than the box: shrink it to fit
  if (rotate % 180) parts.push('scale(0.5625)')
  if (mirror) parts.push('scaleX(-1)')
  return parts.join(' ')
}

onMounted(async () => {
  await load()
  // a print that starts, adds frames or ends shows up without a reload
  poll = setInterval(() => { void load() }, 10000)
})

onBeforeUnmount(() => {
  stopPlayback()
  if (poll) clearInterval(poll)
})
</script>

<template>
  <BaseCard title="Timelapse" icon="film" class="relative flex min-h-0 flex-1 flex-col overflow-hidden">
    <template #header-actions>
      <label class="flex items-center gap-2 text-sm text-gray-300" data-test="timelapse-enabled">
        <input
            type="checkbox"
            class="h-4 w-4 accent-blue-500"
            :checked="enabled"
            :disabled="saving || !canToggle"
            @change="toggle"
        >
        Record every print
      </label>
    </template>

    <div class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4">
      <p class="text-sm text-gray-400">
        Every print is recorded with the default camera: at the slicer's timelapse frames when the file
        has them, else one frame per layer (the head is not moved), else one every 30 s.
        <span v-if="!ffmpeg" class="text-amber-300">
          ffmpeg is not installed on the machine: timelapses play here frame by frame, without a video
          to download (<code>sudo apt install ffmpeg</code>).
        </span>
      </p>

      <p v-if="error" class="rounded bg-red-900/40 px-3 py-2 text-sm text-red-200">{{ error }}</p>
      <p v-if="loading" class="text-sm text-gray-400">Loading…</p>

      <!-- The last prints, newest first -->
      <section v-else data-test="timelapse-recent">
        <h3 class="mb-2 text-xs font-semibold uppercase tracking-wider text-gray-400">
          Last {{ recentLimit }} prints
          <span class="ml-1 font-normal normal-case tracking-normal text-gray-500">
            — a new print drops the oldest; <em>Save</em> keeps one
          </span>
        </h3>
        <ul class="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <li
              v-for="item in recent"
              :key="item.id"
              class="overflow-hidden rounded-md bg-gray-900/60 ring-1 ring-gray-700"
              :data-test="`timelapse-${item.id}`"
          >
            <button type="button" class="relative block w-full overflow-hidden bg-black" :aria-label="`Play ${item.file}`" @click="show(item)">
              <img
                  v-if="item.frames"
                  :src="timelapseFacade.frameUrl(item.id, item.frames)"
                  :alt="`Last frame of ${item.file}`"
                  loading="lazy"
                  class="aspect-video w-full bg-black object-contain"
                  :style="{ transform: frameTransform(item) }"
              >
              <div v-else class="flex aspect-video w-full items-center justify-center bg-black text-xs text-gray-500">
                waiting for the first frame…
              </div>
              <span v-if="item.recording" class="absolute left-2 top-2 rounded bg-red-600/90 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                ● REC
              </span>
            </button>
            <div class="flex items-start justify-between gap-2 px-3 py-2">
              <div class="min-w-0">
                <div class="truncate font-mono text-sm text-gray-100" :title="item.file">{{ item.file }}</div>
                <div class="text-xs text-gray-400">
                  {{ when(item.started_at) }} · {{ duration(item) }} · {{ item.frames }} frames
                </div>
                <div class="text-xs text-gray-500">{{ modeLabel(item.mode) }}</div>
              </div>
              <div class="flex shrink-0 gap-1">
                <button
                    v-if="canDelete"
                    type="button"
                    class="rounded p-1 text-gray-400 hover:bg-gray-700 hover:text-green-300"
                    :aria-label="`Save the timelapse of ${item.file}`"
                    title="Save: keep it"
                    data-test="timelapse-save"
                    @click="save(item)"
                ><Icon name="save" /></button>
                <a
                    v-if="item.video"
                    :href="timelapseFacade.videoUrl(item.id)"
                    download
                    class="rounded p-1 text-gray-400 hover:bg-gray-700 hover:text-white"
                    :aria-label="`Download the video of ${item.file}`"
                ><Icon name="download" /></a>
                <button
                    v-if="canDelete && !item.recording"
                    type="button"
                    class="rounded p-1 text-gray-400 hover:bg-gray-700 hover:text-red-300"
                    :aria-label="`Delete the timelapse of ${item.file}`"
                    @click="remove(item)"
                ><Icon name="trash" /></button>
              </div>
            </div>
          </li>
          <li
              v-for="n in emptySlots"
              :key="`empty-${n}`"
              class="flex aspect-video items-center justify-center rounded-md border border-dashed border-gray-700 text-xs text-gray-500"
          >
            {{ enabled ? 'the next print' : 'not recording' }}
          </li>
        </ul>
      </section>

      <hr class="border-gray-700">

      <!-- Saved: every kept timelapse -->
      <section v-if="!loading" data-test="timelapse-saved">
        <h3 class="mb-2 text-xs font-semibold uppercase tracking-wider text-gray-400">Saved ({{ saved.length }})</h3>
        <p v-if="!saved.length" class="text-sm text-gray-500">
          Nothing saved yet. <em>Save</em> on one of the last prints keeps it here.
        </p>
        <ul v-else class="divide-y divide-gray-800">
          <li
              v-for="item in saved"
              :key="item.id"
              class="flex items-center gap-3 py-2"
              :data-test="`timelapse-${item.id}`"
          >
            <button type="button" class="shrink-0 overflow-hidden rounded bg-black" :aria-label="`Play ${item.file}`" @click="show(item)">
              <img
                  v-if="item.frames"
                  :src="timelapseFacade.frameUrl(item.id, item.frames)"
                  :alt="`Last frame of ${item.file}`"
                  loading="lazy"
                  class="aspect-video w-28 rounded bg-black object-contain"
                  :style="{ transform: frameTransform(item) }"
              >
            </button>
            <div class="min-w-0 flex-1">
              <div class="truncate font-mono text-sm text-gray-100" :title="item.file">{{ item.file }}</div>
              <div class="text-xs text-gray-400">
                {{ when(item.started_at) }} · {{ duration(item) }} · {{ item.frames }} frames ·
                {{ modeLabel(item.mode) }}
              </div>
            </div>
            <div class="flex shrink-0 gap-1">
              <button
                  type="button"
                  class="rounded p-1 text-gray-400 hover:bg-gray-700 hover:text-white"
                  :aria-label="`Play ${item.file}`"
                  @click="show(item)"
              ><Icon name="play" /></button>
              <a
                  v-if="item.video"
                  :href="timelapseFacade.videoUrl(item.id)"
                  download
                  class="rounded p-1 text-gray-400 hover:bg-gray-700 hover:text-white"
                  :aria-label="`Download the video of ${item.file}`"
              ><Icon name="download" /></a>
              <button
                  v-if="canDelete"
                  type="button"
                  class="rounded p-1 text-gray-400 hover:bg-gray-700 hover:text-red-300"
                  :aria-label="`Delete the timelapse of ${item.file}`"
                  @click="remove(item)"
              ><Icon name="trash" /></button>
            </div>
          </li>
        </ul>
      </section>
    </div>

    <!-- The player -->
    <Teleport to="body">
      <div
          v-if="open"
          class="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4"
          data-test="timelapse-player"
          @click.self="close"
      >
        <div class="flex max-h-full w-full max-w-4xl flex-col gap-3 rounded-lg bg-gray-900 p-4 ring-1 ring-gray-700">
          <div class="flex items-center justify-between gap-2">
            <h3 class="truncate font-mono text-sm font-semibold text-gray-100">{{ open.file }}</h3>
            <button class="text-gray-400 hover:text-gray-200" aria-label="Close" @click="close"><Icon name="close" /></button>
          </div>

          <video
              v-if="open.video"
              :src="timelapseFacade.videoUrl(open.id)"
              controls
              autoplay
              class="max-h-[70vh] w-full bg-black"
          />
          <template v-else>
            <div v-if="open.frames > 0" class="mx-auto w-full max-w-[calc(70vh*16/9)] overflow-hidden bg-black">
              <img :src="frameSrc" :alt="`Frame ${frame}`" class="aspect-video w-full bg-black object-contain" :style="{ transform: frameTransform(open) }">
            </div>
            <div v-else class="flex aspect-video w-full items-center justify-center bg-black text-sm text-gray-500">
              Waiting for the first frame…
            </div>
            <div class="flex flex-wrap items-center gap-3">
              <BaseButton variant="secondary" size="sm" :disabled="open.frames < 2" @click="playing ? stopPlayback() : play()">
                <Icon :name="playing ? 'pause' : 'play'" class="mr-1" /> {{ playing ? 'Pause' : 'Play' }}
              </BaseButton>
              <input
                  v-model.number="frame"
                  type="range"
                  min="1"
                  :max="open.frames"
                  class="min-w-40 flex-1 accent-blue-500"
                  aria-label="Frame"
                  @input="stopPlayback"
              >
              <span class="w-24 text-right font-mono text-xs text-gray-400">{{ frame }} / {{ open.frames }}</span>
              <label class="flex items-center gap-1 text-xs text-gray-400">
                <select v-model.number="fps" class="rounded bg-gray-800 px-1 py-0.5 text-gray-200" aria-label="Speed">
                  <option :value="5">5</option>
                  <option :value="15">15</option>
                  <option :value="30">30</option>
                </select>
                frames/s
              </label>
            </div>
          </template>
        </div>
      </div>
    </Teleport>
  </BaseCard>
</template>
