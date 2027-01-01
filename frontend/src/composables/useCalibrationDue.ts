// The Calibration tab's badge: reminders due.
import { ref } from "vue";
import { calibrationFacade } from "../facades/calibrationFacade";

const due = ref(0);
let polling: ReturnType<typeof setInterval> | null = null;

// @intent:INT-0426 The Calibration tab's badge: reminders due
async function poll() {
  try {
    due.value = (await calibrationFacade.list()).due ?? 0;
  } catch {
    /* machine backend down: keep the last count */
  }
}

// @intent:INT-0426 The Calibration tab's badge: reminders due
export function useCalibrationDue() {
  return {
    due,
    setDue: (n: number) => (due.value = n),
    startPolling: (ms = 300_000) => {
      if (polling) return;
      poll();
      polling = setInterval(poll, ms);
    },
  };
}
