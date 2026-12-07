<script setup lang="ts">
// Compact circular "?" button that reveals an explanatory tooltip on hover,
// focus, or click/tap (touch-friendly). Teleported to <body> with fixed
// coordinates so parent containers never clip it, and kept at z-50 so it
// stays below toasts (z-[90]) and the E-stop overlay (z-[100]).
import { nextTick, onBeforeUnmount, ref } from "vue";

const props = withDefaults(
  defineProps<{
    text: string;
    label?: string;
  }>(),
  { label: "More info" },
);

const triggerRef = ref<HTMLButtonElement | null>(null);
const tooltipRef = ref<HTMLDivElement | null>(null);
const hovered = ref(false);
const pinned = ref(false);
const coords = ref({ top: 0, left: 0 });

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
const open = () => hovered.value || pinned.value;

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function updatePosition(): void {
  const el = triggerRef.value;
  if (!el || typeof window === "undefined") return;
  const rect = el.getBoundingClientRect();
  const tip = tooltipRef.value;
  const tipW = tip?.offsetWidth ?? 260;
  const tipH = tip?.offsetHeight ?? 48;
  const margin = 8;

  let left = rect.left + rect.width / 2 - tipW / 2;
  left = Math.max(margin, Math.min(left, window.innerWidth - tipW - margin));

  // Prefer above the trigger; flip below if there isn't enough room.
  let top = rect.top - tipH - 6;
  if (top < margin) {
    top = rect.bottom + 6;
  }

  coords.value = { top, left };
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function showHover(): void {
  hovered.value = true;
  void nextTick(updatePosition);
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function hideHover(): void {
  hovered.value = false;
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function togglePin(): void {
  pinned.value = !pinned.value;
  if (pinned.value) {
    void nextTick(updatePosition);
    window.addEventListener("pointerdown", onOutsidePointer, true);
    window.addEventListener("keydown", onKeyDown);
  } else {
    cleanupListeners();
  }
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function onOutsidePointer(event: PointerEvent): void {
  const target = event.target as Node | null;
  if (triggerRef.value?.contains(target) || tooltipRef.value?.contains(target)) return;
  pinned.value = false;
  hovered.value = false;
  cleanupListeners();
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function onKeyDown(event: KeyboardEvent): void {
  if (event.key === "Escape") {
    pinned.value = false;
    hovered.value = false;
    cleanupListeners();
  }
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function cleanupListeners(): void {
  if (typeof window === "undefined") return;
  window.removeEventListener("pointerdown", onOutsidePointer, true);
  window.removeEventListener("keydown", onKeyDown);
}

onBeforeUnmount(cleanupListeners);
</script>

<template>
  <span v-if="props.text" class="inline-flex items-center">
    <button
      ref="triggerRef"
      type="button"
      class="inline-flex h-4 w-4 shrink-0 cursor-help items-center justify-center rounded-full border border-gray-600 text-[10px] font-semibold leading-none text-gray-400 transition-colors hover:border-gray-400 hover:text-gray-100 focus:border-blue-400 focus:text-gray-100 focus:outline-none"
      :aria-label="props.label"
      :aria-expanded="open()"
      data-testid="help-tooltip-trigger"
      @mouseenter="showHover"
      @mouseleave="hideHover"
      @focus="showHover"
      @blur="hideHover"
      @click.stop="togglePin"
    >
      ?
    </button>
    <Teleport to="body">
      <div
        v-if="open()"
        ref="tooltipRef"
        role="tooltip"
        data-testid="help-tooltip-content"
        class="pointer-events-none fixed z-50 max-w-xs rounded-md border border-gray-600 bg-gray-900/95 px-2.5 py-1.5 text-xs leading-relaxed text-gray-200"
        :style="{ top: `${coords.top}px`, left: `${coords.left}px` }"
      >
        {{ props.text }}
      </div>
    </Teleport>
  </span>
</template>
