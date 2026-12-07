// Height shading of toolpath lines (the 3D viewer and the file preview):
// a line's colour is scaled by its height in the program, the lowest Z at
// HEIGHT_SHADE_MIN, the highest at full brightness, so layers and depth
// can be told apart instead of one flat colour. A flat program (a 2D CNC
// job) keeps the full colour.

export const HEIGHT_SHADE_MIN = 0.45;

/** The brightness factor (HEIGHT_SHADE_MIN .. 1) for height ``z``. */
// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
export function heightShade(z: number, zMin: number, zMax: number): number {
  const span = zMax - zMin;
  if (!(span > 1e-6) || !Number.isFinite(z)) return 1;
  const t = Math.min(1, Math.max(0, (z - zMin) / span));
  return HEIGHT_SHADE_MIN + (1 - HEIGHT_SHADE_MIN) * t;
}
