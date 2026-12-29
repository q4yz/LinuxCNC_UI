// A speed slider's scale, linear or logarithmic, and the marks below it.
import { niceStep } from "../components/debug/scope/scopeMath";

export const SpeedScale = { LOG: "log", LINEAR: "linear" } as const;
export type SpeedScale = (typeof SpeedScale)[keyof typeof SpeedScale];

/** A mark at ``at`` (0 = left end, 1 = right end); small ones have no label. */
export interface SpeedMark {
  at: number;
  label: string;
}

/** The slider position of a speed. */
// @intent:INT-0568 Slider scale of a speed
export function toSlider(speed: number, scale: SpeedScale): number {
  return scale === SpeedScale.LINEAR ? speed : Math.log10(speed);
}

/** The speed at a slider position. */
// @intent:INT-0568 Slider scale of a speed
export function fromSlider(position: number, scale: SpeedScale): number {
  return scale === SpeedScale.LINEAR ? position : 10 ** position;
}

/**
 * The marks of a slider from ``min`` to ``max`` (both > 0): every 1-2-5 step
 * labelled. Logarithmic: 1, 2, 5, 10, 20 ... with small ones at 3, 4, 6 ... —
 * their uneven spacing shows the scale. Linear: even steps.
 */
// @intent:INT-0568 Slider scale of a speed
export function speedMarks(min: number, max: number, scale: SpeedScale): SpeedMark[] {
  if (!(min > 0) || !(max > min)) return [];
  const low = toSlider(min, scale);
  const span = toSlider(max, scale) - low;
  const marks: SpeedMark[] = [];
// @intent:INT-0568 Slider scale of a speed
  const add = (value: number, labelled: boolean): void => {
    if (value < min * (1 - 1e-9) || value > max * (1 + 1e-9)) return;
    marks.push({ at: (toSlider(value, scale) - low) / span, label: labelled ? String(value) : "" });
  };
  if (scale === SpeedScale.LINEAR) {
    const step = niceStep(max / 5);
    for (let n = 1; n * step <= max * 2; n++) {
      add(Number(((n - 0.5) * step).toPrecision(12)), false);
      add(Number((n * step).toPrecision(12)), true);
    }
    return marks;
  }
  for (let exp = Math.floor(low); exp <= Math.log10(max); exp++) {
    for (let digit = 1; digit < 10; digit++) {
      add(Number((digit * 10 ** exp).toPrecision(12)), [1, 2, 5].includes(digit));
    }
  }
  return marks;
}
