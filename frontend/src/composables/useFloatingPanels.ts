// Floating windows with a panel inside (a macro button of kind "component"
// opens one): any number, each dragged by its title bar, closed with its ×,
// brought to the front when clicked. ``FloatingPanelHost`` (App.vue)
// renders them. State lives in this browser tab only.
import { reactive } from "vue";

export interface FloatingPanel {
  /** Window id; one window per panel id (opening it again brings it up). */
  id: string;
  panel: string;
  title: string;
  x: number;
  y: number;
  z: number;
}

const state = reactive<{ windows: FloatingPanel[]; top: number }>({ windows: [], top: 100 });
const WIDTH = 520;

// @intent:INT-0091 Composables share one reactive state per concern across cards
export function useFloatingPanels() {
  // @intent:INT-0091 Composables share one reactive state per concern across cards
  function open(panel: string, title: string) {
    const existing = state.windows.find((w) => w.panel === panel);
    if (existing) {
      focus(existing.id);
      return;
    }
    const k = state.windows.length;
    const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
    state.windows.push({
      id: `float-${panel}`,
      panel,
      title,
      // centred near the top, each new one a little lower right
      x: Math.max(8, Math.round((vw - Math.min(WIDTH, vw - 16)) / 2) + k * 32),
      y: 80 + k * 32,
      z: ++state.top,
    });
  }

  // @intent:INT-0091 Composables share one reactive state per concern across cards
  function close(id: string) {
    const index = state.windows.findIndex((w) => w.id === id);
    if (index >= 0) state.windows.splice(index, 1);
  }

  // @intent:INT-0091 Composables share one reactive state per concern across cards
  function focus(id: string) {
    const win = state.windows.find((w) => w.id === id);
    if (win && win.z !== state.top) win.z = ++state.top;
  }

  // @intent:INT-0091 Composables share one reactive state per concern across cards
  function moveTo(id: string, x: number, y: number) {
    const win = state.windows.find((w) => w.id === id);
    if (!win) return;
    const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
    const vh = typeof window !== "undefined" ? window.innerHeight : 800;
    // fully on screen sideways (its × in the header's right end stays
    // reachable); the header never above the top or below the bottom
    const width = Math.min(WIDTH, vw - 16);
    win.x = Math.min(Math.max(x, 0), Math.max(0, vw - width));
    win.y = Math.min(Math.max(y, 0), vh - 48);
  }

  return { windows: state.windows, open, close, focus, moveTo, WIDTH };
}
