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
