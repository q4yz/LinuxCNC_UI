// Camera-based checks. Each has its own switch and is off by default.
import { CheckboxSetting } from "../types/CheckboxSetting";
import { SelectSetting } from "../types/SelectSetting";

/** Read by the machine backend's BedCheckService. */
export const bedCheckEnabled = new CheckboxSetting("Smart detection", "Empty-bed check before homing Z", "smart.bed_check", false, {
  order: 0,
  description:
    "Homes X and Y first, then the camera looks whether the bed is empty, and only then Z homes. If something " +
    "is on the bed, or the camera cannot tell, Z does not home. Set it up first: Calibration -> Empty-bed check.",
});

export const bedCheckSensitivity = new SelectSetting(
  "Smart detection",
  "Empty-bed check: sensitivity",
  "smart.bed_check_sensitivity",
  "normal",
  [
    { value: "low", label: "Low (fewer false alarms)" },
    { value: "normal", label: "Normal" },
    { value: "high", label: "High (faint objects)" },
  ],
  { order: 1, description: "How different a spot must look from the empty bed to count as an object." },
);

/** Read by the machine backend's SpaghettiService. */
export const spaghettiEnabled = new CheckboxSetting("Smart detection", "Spaghetti detection", "smart.spaghetti", false, {
  order: 10,
  description:
    "The camera watches every print and tells when it looks failed. Switching it on downloads the detector " +
    "(about 35 MB) to the machine. State and test: Calibration -> Spaghetti detection.",
});

export const spaghettiAction = new SelectSetting(
  "Smart detection",
  "Spaghetti detection: when a print looks failed",
  "smart.spaghetti_action",
  "warn",
  [
    { value: "warn", label: "Show a warning" },
    { value: "pause", label: "Pause the print and show a warning" },
  ],
  { order: 11, description: "A paused print keeps its heaters on and the nozzle where it is." },
);

export const spaghettiSensitivity = new SelectSetting(
  "Smart detection",
  "Spaghetti detection: sensitivity",
  "smart.spaghetti_sensitivity",
  "normal",
  [
    { value: "low", label: "Low (fewer false alarms)" },
    { value: "normal", label: "Normal" },
    { value: "high", label: "High (sees more, more false alarms)" },
  ],
  { order: 12, description: "How sure the detector must be, on three pictures in a row." },
);

/** The ids are the backend's (services/vision/detectors); a new detector gets its line here. */
export const spaghettiDetector = new SelectSetting(
  "Smart detection",
  "Spaghetti detection: detector",
  "smart.spaghetti_detector",
  "printguard_light",
  [{ value: "printguard_light", label: "PrintGuard Light (AGPL-3.0, runs on this machine)" }],
  { order: 13, description: "What looks at the pictures. They never leave the machine with PrintGuard Light." },
);
