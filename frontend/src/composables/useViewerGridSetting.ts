// Shared, per-browser setting controlling whether the 3D viewer's
// machine-limits grid is drawn.

import { ref } from "vue";

const STORAGE_KEY = "linuxcnc.viewerShowGrid";

// @intent:INT-0436 Shared, per-browser setting controlling whether the 3D viewer's
function readStored(): boolean {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    // Absent key (first run) defaults to shown; anything else must
    // be the literal "false" to turn it off.
    return raw === null ? true : raw !== "false";
  } catch {
    return true;
  }
}

const showGrid = ref<boolean>(readStored());

// @intent:INT-0436 Shared, per-browser setting controlling whether the 3D viewer's
function setShowGrid(next: boolean): void {
  showGrid.value = next;
  try {
    localStorage.setItem(STORAGE_KEY, String(next));
  } catch {
    // Best-effort — a private-browsing localStorage throw must not
    // break the viewer.
  }
}

// @intent:INT-0436 Shared, per-browser setting controlling whether the 3D viewer's
export function useViewerGridSetting() {
  return {
    showGrid,
    setShowGrid,
    toggleShowGrid: () => setShowGrid(!showGrid.value),
  };
}

export default useViewerGridSetting;
