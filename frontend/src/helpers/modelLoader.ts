// Reads an STL, OBJ or 3MF file into plain geometries (mm, as drawn). The
// loaders are only fetched when a model is read.
import type { BufferGeometry, Mesh, Object3D } from "three";

export const MODEL_EXTENSIONS = [".stl", ".obj", ".3mf"] as const;

/** The model's surfaces; throws with a reason for the operator. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
export async function parseModel(fileName: string, data: ArrayBuffer): Promise<BufferGeometry[]> {
  const extension = fileName.slice(fileName.lastIndexOf(".")).toLowerCase();
  let geometries: BufferGeometry[];
  if (extension === ".stl") {
    const { STLLoader } = await import("three/addons/loaders/STLLoader.js");
    // many programs leave the normals in an STL empty (drawn black)
    geometries = [new STLLoader().parse(data).deleteAttribute("normal")];
  } else if (extension === ".obj") {
    const { OBJLoader } = await import("three/addons/loaders/OBJLoader.js");
    geometries = surfaces(new OBJLoader().parse(new TextDecoder().decode(data)));
  } else if (extension === ".3mf") {
    const { ThreeMFLoader } = await import("three/addons/loaders/3MFLoader.js");
    geometries = surfaces(new ThreeMFLoader().parse(data));
  } else {
    throw new Error(`A model must be one of ${MODEL_EXTENSIONS.join(", ")}.`);
  }
  const usable = geometries.filter((geometry) => (geometry.getAttribute("position")?.count ?? 0) >= 3);
  if (usable.length === 0) throw new Error("No surfaces found in the file.");
  for (const geometry of usable) {
    if (!geometry.getAttribute("normal")) geometry.computeVertexNormals();
  }
  return usable;
}

/** Every mesh under ``root``, placed as the file places it. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
function surfaces(root: Object3D): BufferGeometry[] {
  root.updateMatrixWorld(true);
  const found: BufferGeometry[] = [];
  root.traverse((object) => {
    const mesh = object as Mesh;
    if (mesh.isMesh) found.push(mesh.geometry.clone().applyMatrix4(mesh.matrixWorld));
  });
  return found;
}
