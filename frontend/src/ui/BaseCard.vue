<template>

  <div class="rounded-lg bg-gray-800 border border-gray-700" :style="cardStyle">



    <!-- The header shows when it has something: a title, or — in a floating
         window (windowChrome) — the window's × and drag. -->
    <div
        v-if="title || chrome"
        ref="header"
        class="bg-gray-700/50 px-4 py-3 border-b border-gray-600 flex items-center justify-between"
        :class="chrome ? 'cursor-move touch-none select-none' : ''"
        :data-window-header="chrome ? '' : undefined"
        @pointerdown="chrome?.startDrag($event)"
    >
      <h2 class="font-semibold text-gray-300 uppercase tracking-wider text-sm flex items-center gap-2">
        <Icon v-if="icon" :name="icon" />
        {{ title || chrome?.title }}
      </h2>


      <div class="flex items-center space-x-2">
        <slot name="header-actions" />
        <WindowCloseButton v-if="chrome" :chrome="chrome" />
      </div>
    </div>
    <div ref="body" class="flex-1 min-h-0">
      <slot v-if="ready" />
      <div v-else class="p-4 space-y-2 animate-pulse" aria-hidden="true" data-test="basecard-skeleton">
        <div class="h-3 w-2/3 rounded bg-gray-700"></div>
        <div class="h-3 w-1/2 rounded bg-gray-700"></div>
      </div>
    </div>


    <div v-if="footer || $slots['footer-actions']" class="bg-gray-700/30 px-4 py-3 flex justify-between text-sm text-gray-400">
      <span v-if="footer"> {{ footer }}</span>
      <div class="flex items-center space-x-2">
        <slot name="footer-actions" />
      </div>
    </div>
  </div>
</template>
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import Icon from './Icon.vue';
import WindowCloseButton from './WindowCloseButton.vue';
import { useWindowChrome } from '../composables/windowChrome';
import { MAX_ROW_PX, applyShift, estopBox, estopOverlap, scheduleEstopCheck, watchEstop } from './estopClearance';

const props = withDefaults(
  defineProps<{
    title?: string;
    // ``Icon`` name shown before the title (an SVG — not an emoji,
    // which Linux renders as a blank box without an emoji font).
    icon?: string;
    footer?: string;
    // Opt out of the staggered reveal below. Needed for a card whose
    // slot content is itself just a placeholder that something else
    // depends on existing synchronously right after mount — e.g. a
    // Teleport target div another component moves real content into
    // (see DashboardView.vue's "Toolpath" card). Staggering a card
    // like that defers something another part of the app assumes is
    // already there, and there's no actual heavy work in the slot to
    // spread out in the first place.
    stagger?: boolean;
    // Placeholder height (px) reserved for content-visibility's
    // off-screen skip, below. Card heights vary wildly across
    // consumers (a small settings row vs. the 600px toolpath viewer),
    // and ``contain-intrinsic-size`` needs *some* estimate to reserve
    // scroll space for a card the browser hasn't measured yet. A tall
    // card should pass its own estimate; the default suits most of
    // the smaller panels. ``auto`` remembers the real measured height
    // after the card is first shown, so a mismatched guess only ever
    // costs one layout jump the first time that card scrolls into
    // view — not a running cost.
    minHeight?: number;
  }>(),
  {
    title: '',
    footer: '',
    stagger: true,
    minHeight: 220,
  },
);

// content-visibility: auto lets the browser skip layout and paint
// entirely for a card that's scrolled out of view — on a GPU-less
// target, scrolling past a long stack of cards (the Dashboard) means
// less work competing for the same software rasterizer on every
// scroll frame. It only takes effect while a card is NOT currently
// visible: a fully on-screen card (including a modal — always
// visible when shown) renders exactly as before, so this carries no
// risk to anything (dropdowns, modals) that visually escapes its own
// card's box while shown.
const cardStyle = computed(() => ({
  contentVisibility: 'auto' as const,
  containIntrinsicSize: `auto ${props.minHeight}px`,
}));

// Every dashboard panel wraps itself in BaseCard, and several of
// them (the WebGL viewer, the ECharts temperature chart, the file
// lists) are expensive to actually construct. When they're all
// gated behind the same MachineGate ref, going online flips every
// one of those v-if branches in the same synchronous render pass —
// one long blocking task that stalls whatever click the operator
// just made. Staggering each card's own slot content by a small
// random delay turns that one long task into several short ones:
// each reveal runs as its own timer callback, so the browser gets a
// chance to paint between them instead of doing all the work in a
// single frame.
//
// A random draw (rather than a shared round-robin queue) needs no
// coordination between cards — no registry, no "is this a new burst
// or a stale queue" bookkeeping — at the cost of occasionally having
// two cards land in the same task. That's an acceptable trade: even
// a collision between two cards is still strictly better than every
// card mounting together, which is today's baseline. 15ms keeps the
// whole dashboard settled almost immediately.
// In a floating window the outermost card's header takes the window's ×
// and drag (windowChrome); nested cards and cards elsewhere get null.
const chrome = useWindowChrome();

const STAGGER_MAX_MS = 15;
const ready = ref(!props.stagger);
let revealTimer: ReturnType<typeof setTimeout> | null = null;

onMounted(() => {
  if (!props.stagger) return;
  revealTimer = setTimeout(() => {
    revealTimer = null;
    ready.value = true;
  }, Math.random() * STAGGER_MAX_MS);
});

onBeforeUnmount(() => {
  if (revealTimer !== null) clearTimeout(revealTimer);
});

// Whatever row of this card is under the fixed E-stop box right now (the
// top-right card, a card scrolled up beneath it, the first card of a
// single-column layout) moves its right-hand buttons left to clear it:
// the header, or a title-less card's first row (up to MAX_ROW_PX tall).
// Re-measured on scroll / resize (one shared listener, once per frame)
// and when the card changes size (layout, a kept-alive view shown again).
const header = ref<HTMLElement | null>(null);
const body = ref<HTMLElement | null>(null);
let shifted: HTMLElement | null = null;
let cardObserver: ResizeObserver | null = null;
let unwatch: (() => void) | null = null;

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function topRow(): HTMLElement | null {
  if (header.value) return header.value;
  const first = body.value?.firstElementChild as HTMLElement | null | undefined;
  return first && first.offsetHeight > 0 && first.offsetHeight <= MAX_ROW_PX ? first : null;
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function measureEstop(): void {
  const row = topRow();
  if (shifted && shifted !== row) {
    applyShift(shifted, 0);
    shifted = null;
  }
  if (!row) return;
  const estop = estopBox();
  // padding does not move the row's right edge: the measurement is stable
  const shift = estop && row.offsetParent !== null ? estopOverlap(row.getBoundingClientRect(), estop) : 0;
  applyShift(row, shift);
  shifted = shift > 0 ? row : null;
}

onMounted(() => {
  unwatch = watchEstop(measureEstop);
  const root = header.value?.parentElement ?? body.value?.parentElement;
  if (typeof ResizeObserver !== 'undefined' && root) {
    cardObserver = new ResizeObserver(scheduleEstopCheck);
    cardObserver.observe(root);
  }
  measureEstop();
});

onBeforeUnmount(() => {
  unwatch?.();
  cardObserver?.disconnect();
  if (shifted) applyShift(shifted, 0);
});
</script>
