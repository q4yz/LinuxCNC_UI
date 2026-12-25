// The machine's own parts in the 3D viewer (frame, bed, beam, head): the
// shape of the setting ``viewer.machine_parts`` and the movement rule.
//
// A part moves by a sign per axis times the machine position:
// ``{ x: 0, y: 0, z: -1 }`` is a bed that goes down 100 mm at Z 100, all 0
// is the frame. No Three.js in here (helpers/machineBody.ts draws it).

export type Vec3 = [number, number, number];
export type Axis = "x" | "y" | "z";
/** With the axis, against it, or not moved by it. */
export type AxisSign = -1 | 0 | 1;
export type PartMotion = Record<Axis, AxisSign>;

export interface MachinePart {
  id: string;
  name: string;
  /** Stored model file (machineModelsFacade). */
  file: string;
  visible: boolean;
  motion: PartMotion;
  /** The print lies on this part (the bed): the toolpath moves with it. */
  carriesPrint: boolean;
  /** Where the model sits at X0 Y0 Z0 (mm). */
  offset: Vec3;
  /** Degrees about X, Y, Z. */
  rotation: Vec3;
  scale: number;
  color: string;
  /** 0.1 ... 1 */
  opacity: number;
}

export const AXES: readonly Axis[] = ["x", "y", "z"];
export const MAX_PARTS = 30;
const PART_COLORS = ["#94a3b8", "#38bdf8", "#f59e0b", "#a78bfa", "#34d399", "#f472b6"];
const HEX = /^#[0-9A-Fa-f]{6}$/;
const FILE = /^[0-9a-f]{32}\.(stl|obj|3mf)$/;

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
const finite = (raw: unknown, fallback: number): number =>
  typeof raw === "number" && Number.isFinite(raw) ? raw : fallback;

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
const vec3 = (raw: unknown): Vec3 => {
  const list: unknown[] = Array.isArray(raw) ? raw : [];
  return [finite(list[0], 0), finite(list[1], 0), finite(list[2], 0)];
};

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
const sign = (raw: unknown): AxisSign => (raw === 1 || raw === -1 ? raw : 0);

/** A stored list as parts: entries without a model are dropped, values out of
 * range fall back, and only the first part that carries the print does. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
export function normaliseParts(raw: unknown[]): MachinePart[] {
  const parts: MachinePart[] = [];
  let carried = false;
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const row = entry as Record<string, unknown>;
    if (typeof row.id !== "string" || !row.id || typeof row.file !== "string" || !FILE.test(row.file)) continue;
    if (parts.length >= MAX_PARTS || parts.some((p) => p.id === row.id)) continue;
    const motion = (row.motion && typeof row.motion === "object" ? row.motion : {}) as Record<string, unknown>;
    const scale = finite(row.scale, 1);
    const carriesPrint: boolean = row.carriesPrint === true && !carried;
    carried ||= carriesPrint;
    parts.push({
      id: row.id,
      name: typeof row.name === "string" && row.name.trim() ? row.name.trim().slice(0, 60) : "Part",
      file: row.file,
      visible: row.visible !== false,
      motion: { x: sign(motion.x), y: sign(motion.y), z: sign(motion.z) },
      carriesPrint,
      offset: vec3(row.offset),
      rotation: vec3(row.rotation),
      scale: scale > 0 ? scale : 1,
      color: typeof row.color === "string" && HEX.test(row.color) ? row.color : PART_COLORS[0],
      opacity: Math.min(1, Math.max(0.1, finite(row.opacity, 1))),
    });
  }
  return parts;
}

/** A new part for an uploaded model: static, where the model was drawn. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
export function newPart(fileName: string, file: string, existing: readonly MachinePart[]): MachinePart {
  return {
    id: file.split(".")[0],
    name: fileName.replace(/\.[^.]*$/, "").slice(0, 60) || "Part",
    file,
    visible: true,
    motion: { x: 0, y: 0, z: 0 },
    carriesPrint: false,
    offset: [0, 0, 0],
    rotation: [0, 0, 0],
    scale: 1,
    color: PART_COLORS[existing.length % PART_COLORS.length],
    opacity: 1,
  };
}

/** One of the six directions pressed: it applies, a second press takes it
 * off, and the opposite one goes. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
export function toggleDirection(motion: PartMotion, axis: Axis, direction: 1 | -1): PartMotion {
  return { ...motion, [axis]: motion[axis] === direction ? 0 : direction };
}

/** "Static", "+X +Y", "−Z". */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
export function motionText(motion: PartMotion): string {
  const moved = AXES.filter((axis) => motion[axis] !== 0);
  return moved.map((axis) => `${motion[axis] > 0 ? "+" : "−"}${axis.toUpperCase()}`).join(" ") || "Static";
}

/** How far the machine at ``position`` has moved the part. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
export function partDisplacement(motion: PartMotion, position: readonly number[]): Vec3 {
  const [x, y, z] = vec3(position);
  // + 0: no -0
  return [motion.x * x + 0, motion.y * y + 0, motion.z * z + 0];
}

/** How far the print has moved: with the part that carries it. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
export function printDisplacement(parts: readonly MachinePart[], position: readonly number[]): Vec3 {
  const carrier = parts.find((part) => part.carriesPrint);
  return carrier ? partDisplacement(carrier.motion, position) : [0, 0, 0];
}
