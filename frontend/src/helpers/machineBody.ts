// Draws the machine's parts (helpers/machineParts.ts) in a Three.js scene
// and moves them with the machine. Used by the 3D viewer and the preview in
// the settings; both add ``group`` to their space in machine coordinates.
import * as THREE from "three";
import {
  partDisplacement, printDisplacement, type MachinePart, type Vec3,
} from "./machineParts";

export type ModelSource = (file: string) => Promise<THREE.BufferGeometry[]>;

interface Entry {
  file: string;
  /** Moved with the machine; its child is placed (offset, rotation, scale). */
  mover: THREE.Group;
  placed: THREE.Group;
  material: THREE.MeshLambertMaterial;
  state: ModelState;
}

export type ModelState = "loading" | "ready" | "failed";
export interface ModelInfo {
  state: ModelState;
  /** Placed and scaled, along the machine's X, Y, Z (mm). */
  size: Vec3;
}

export class MachineBody {
  readonly group = new THREE.Group();
  private readonly load: ModelSource;
  private readonly changed: (loaded: boolean) => void;
  private readonly entries = new Map<string, Entry>();
  private parts: readonly MachinePart[] = [];
  private position: readonly number[] = [0, 0, 0];

  /** ``changed``: draw again (``loaded``: a model arrived or failed). */
  constructor(load: ModelSource, changed: (loaded: boolean) => void) {
    this.load = load;
    this.changed = changed;
  }

  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  setParts(parts: readonly MachinePart[]): void {
    this.parts = parts;
    for (const [id, entry] of this.entries) {
      if (!parts.some((part) => part.id === id && part.file === entry.file)) this.drop(id, entry);
    }
    for (const part of parts) {
      const entry = this.entries.get(part.id) ?? (part.visible ? this.add(part) : undefined);
      if (!entry) continue;
      const radians = part.rotation.map(THREE.MathUtils.degToRad);
      entry.mover.visible = part.visible;
      entry.placed.position.set(...part.offset);
      // about the machine's X first, then Y, then Z
      entry.placed.rotation.set(radians[0], radians[1], radians[2], "ZYX");
      entry.placed.scale.setScalar(part.scale);
      entry.material.color.set(part.color);
      entry.material.opacity = part.opacity;
      entry.material.transparent = part.opacity < 1;
      entry.material.depthWrite = part.opacity >= 1;
      entry.material.needsUpdate = true;
    }
    this.move();
  }

  /** The machine is at ``position`` (mm). */
  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  setPosition(position: readonly number[]): void {
    this.position = position;
    this.move();
  }

  /** How far the print has moved with the part that carries it. */
  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  printOffset(): Vec3 {
    return printDisplacement(this.parts, this.position);
  }

  /** What became of a part's model; ``null`` while it was never shown. */
  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  info(id: string): ModelInfo | null {
    const entry = this.entries.get(id);
    if (!entry) return null;
    entry.placed.updateMatrix();
    const box = new THREE.Box3();
    for (const child of entry.placed.children) {
      const { geometry } = child as THREE.Mesh;
      if (!geometry.boundingBox) geometry.computeBoundingBox();
      if (geometry.boundingBox) box.union(geometry.boundingBox.clone().applyMatrix4(entry.placed.matrix));
    }
    const size = box.isEmpty() ? new THREE.Vector3() : box.getSize(new THREE.Vector3());
    return { state: entry.state, size: [size.x, size.y, size.z] };
  }

  /** Every model has arrived or failed. */
  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  settled(): boolean {
    return [...this.entries.values()].every((entry) => entry.state !== "loading");
  }

  /** The visible models' extent in the scene, ``null`` without any. */
  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  bounds(): THREE.Box3 | null {
    this.group.updateWorldMatrix(true, true);
    const box = new THREE.Box3();
    for (const entry of this.entries.values()) {
      if (entry.mover.visible) box.expandByObject(entry.mover);
    }
    return box.isEmpty() ? null : box;
  }

  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  dispose(): void {
    for (const [id, entry] of this.entries) this.drop(id, entry);
    this.group.removeFromParent();
  }

  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  private move(): void {
    for (const part of this.parts) {
      this.entries.get(part.id)?.mover.position.set(...partDisplacement(part.motion, this.position));
    }
    this.changed(false);
  }

  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  private add(part: MachinePart): Entry {
    const entry: Entry = {
      file: part.file,
      mover: new THREE.Group(),
      placed: new THREE.Group(),
      // both sides: exported models often have some faces inside out
      // drawn a little further back: the grid and the first layer lie right
      // on the bed and must win there
      material: new THREE.MeshLambertMaterial({
        side: THREE.DoubleSide, fog: false, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 4,
      }),
      state: "loading",
    };
    entry.mover.add(entry.placed);
    this.group.add(entry.mover);
    this.entries.set(part.id, entry);
    void this.fill(part, entry);
    return entry;
  }

  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  private async fill(part: MachinePart, entry: Entry): Promise<void> {
    try {
      const geometries = await this.load(part.file);
      if (this.entries.get(part.id) !== entry) {
        geometries.forEach((geometry) => geometry.dispose()); // removed meanwhile
        return;
      }
      for (const geometry of geometries) entry.placed.add(new THREE.Mesh(geometry, entry.material));
      entry.state = "ready";
    } catch (err: unknown) {
      entry.state = "failed";
      console.warn(`[MachineBody] ${part.name}: the model could not be loaded`, err);
    }
    this.changed(true);
  }

  // @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
  private drop(id: string, entry: Entry): void {
    for (const child of entry.placed.children) (child as THREE.Mesh).geometry.dispose();
    entry.material.dispose();
    entry.mover.removeFromParent();
    this.entries.delete(id);
  }
}

/** Light for the parts: the toolpath, grid and marker are drawn unlit. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
export function bodyLights(): THREE.Object3D[] {
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(1, 2, 1.5);
  return [new THREE.HemisphereLight(0xffffff, 0x64748b, 1.6), sun];
}
