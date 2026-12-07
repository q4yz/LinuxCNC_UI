// The unit speeds are shown and entered in (display-only: LinuxCNC
// works in mm/s; a G-code F word stays mm/min whatever is chosen).
import { computed, type ComputedRef } from "vue";
import { SpeedUnit } from "../../entities/common/Unit";
import { SelectSetting } from "../types/SelectSetting";

export const speedUnit = new SelectSetting<SpeedUnit>(
  "Machine",
  "Speed unit",
  "units.speed",
  SpeedUnit.MM_PER_S,
  [
    { value: SpeedUnit.MM_PER_S, label: "mm/s" },
    { value: SpeedUnit.MM_PER_MIN, label: "mm/min" },
  ],
  {
    description:
      "The unit of the Tuning card's Max Speed and the Jog Controls' speed. Display-only: a G-code " +
      "F word is mm/min whatever is chosen.",
    order: 1,
  },
);

/** The chosen speed unit, reactive. */
// @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
export function useSpeedUnit(): ComputedRef<SpeedUnit> {
  return computed(() => speedUnit.value ?? SpeedUnit.MM_PER_S);
}
