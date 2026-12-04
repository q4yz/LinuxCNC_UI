import { describe, it, expect } from 'vitest';
import {
  parseGcodeToolpath,
  workMoves,
  wcsNameForIndex,
} from '../../src/parsers/gcodeParser';

const arcLength = (segs: ReturnType<typeof parseGcodeToolpath>): number =>
  segs.reduce(
    (sum, s) => sum + Math.hypot(s.to[0] - s.from[0], s.to[1] - s.from[1], s.to[2] - s.from[2]),
    0,
  );

describe('gcodeParser (Vitest runtime suite)', () => {
  it('handles empty, whitespace, and malformed input gracefully', () => {
    expect(parseGcodeToolpath('')).toEqual([]);
    expect(parseGcodeToolpath('   \n; comment only\n(another comment)\n')).toEqual([]);
    expect(parseGcodeToolpath('nonsense tokens !!!')).toEqual([]);
  });

  it('tracks WCS indices and wcsNameForIndex fallbacks', () => {
    const segs = parseGcodeToolpath('G54\nG1 X1\nG56\nX2\nG59.2\nX3');
    expect(segs.map((s) => s.wcsIndex)).toEqual([1, 3, 8]);
    expect(wcsNameForIndex(1)).toBe('G54');
    expect(wcsNameForIndex(8)).toBe('G59.2');
    expect(wcsNameForIndex(-1)).toBe('G54');
    expect(wcsNameForIndex(42)).toBe('G54');
  });

  it('parses R < 0 major arcs (> 180°) for both G2 and G3', () => {
    const h = Math.sqrt(75);
    const expectedLen = 10 * ((5 * Math.PI) / 3);

    const g3 = parseGcodeToolpath('G3 X10 Y0 R-10');
    expect(g3.length).toBeGreaterThan(10);
    expect(arcLength(g3)).toBeCloseTo(expectedLen, 0);
    expect(Math.min(...g3.map((s) => s.to[1]))).toBeLessThan(-18);
    for (const s of g3) {
      expect(Math.hypot(s.to[0] - 5, s.to[1] + h)).toBeCloseTo(10, 2);
    }

    const g2 = parseGcodeToolpath('G2 X10 Y0 R-10');
    expect(g2.length).toBeGreaterThan(10);
    expect(arcLength(g2)).toBeCloseTo(expectedLen, 0);
    expect(Math.max(...g2.map((s) => s.to[1]))).toBeGreaterThan(18);
    for (const s of g2) {
      expect(Math.hypot(s.to[0] - 5, s.to[1] - h)).toBeCloseTo(10, 2);
    }
  });

  it('renders exact 180° R-word semicircles as curved arcs for both R > 0 and R < 0', () => {
    for (const rWord of ['R5', 'R-5']) {
      const g2 = parseGcodeToolpath(`G2 X10 Y0 ${rWord}`);
      expect(g2.length).toBeGreaterThan(5);
      expect(Math.max(...g2.map((s) => s.to[1]))).toBeCloseTo(5, 1);
      expect(Math.min(...g2.map((s) => s.to[1]))).toBeGreaterThanOrEqual(-1e-6);

      const g3 = parseGcodeToolpath(`G3 X10 Y0 ${rWord}`);
      expect(g3.length).toBeGreaterThan(5);
      expect(Math.min(...g3.map((s) => s.to[1]))).toBeCloseTo(-5, 1);
      expect(Math.max(...g3.map((s) => s.to[1]))).toBeLessThanOrEqual(1e-6);
    }
  });

  it('respects right-handed G18 (XZ, Z×X=+Y) and G19 (YZ, Y×Z=+X) arc handedness', () => {
    const g18Cw = parseGcodeToolpath('G18\nG2 X10 Z-10 I10 K0');
    expect(g18Cw.length).toBeGreaterThan(1);
    for (const s of g18Cw) {
      expect(s.to[1]).toBeCloseTo(0, 6);
      expect(s.to[0]).toBeGreaterThanOrEqual(-1e-6);
      expect(s.to[0]).toBeLessThanOrEqual(10 + 1e-6);
      expect(s.to[2]).toBeGreaterThanOrEqual(-10 - 1e-6);
      expect(s.to[2]).toBeLessThanOrEqual(1e-6);
    }

    const g19Ccw = parseGcodeToolpath('G19\nG3 Y10 Z-10 J10 K0');
    expect(g19Ccw.length).toBeGreaterThan(1);
    for (const s of g19Ccw) {
      expect(s.to[0]).toBeCloseTo(0, 6);
      expect(Math.hypot(s.to[1] - 10, s.to[2])).toBeCloseTo(10, 2);
      expect(s.to[2]).toBeLessThanOrEqual(1e-6);
    }
  });

  it('interpolates helical arcs linearly on the out-of-plane axis', () => {
    const segs = parseGcodeToolpath('G3 X10 Y10 Z8 I10 J0');
    expect(segs.length).toBeGreaterThan(1);
    expect(segs[segs.length - 1].to[2]).toBeCloseTo(8, 6);
    for (let i = 1; i < segs.length; i++) {
      expect(segs[i].to[2]).toBeGreaterThanOrEqual(segs[i - 1].to[2] - 1e-9);
    }
  });

  it('classifies velocity-extrusion M67 E0 Q<ratio> arcs as printing and filters travels via workMoves', () => {
    const src = [
      'G1 X0 Y0 F9000',
      'M67 E0 Q0.04',
      'G2 X10 Y10 I10 J0 F3000',
      'M67 E0 Q0',
      'G1 X20 Y10 F9000',
    ].join('\n');
    const all = parseGcodeToolpath(src);
    const working = workMoves(all);
    expect(all.length).toBeGreaterThan(working.length);
    expect(working.every((s) => s.sourceLine === 3 && !s.travel)).toBe(true);
    expect(all.filter((s) => s.travel).map((s) => s.sourceLine)).toEqual([1, 5]);
  });
});
