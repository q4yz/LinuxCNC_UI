// The machine's own parts in the 3D viewer: which axes move a part, how the
// print follows the bed, and reading the uploaded models.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  motionText, newPart, normaliseParts, partDisplacement, printDisplacement, toggleDirection, type MachinePart,
} from "../src/helpers/machineParts";
import { MachineBody } from "../src/helpers/machineBody";
import { parseModel } from "../src/helpers/modelLoader";

const file = (n: number, ext = "stl") => `${String(n).padStart(32, "0")}.${ext}`;
const part = (n: number, patch: Partial<MachinePart>): MachinePart => ({ ...newPart(`p${n}.stl`, file(n), []), ...patch });
const CUBE = `solid c
facet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 10 0 0\nvertex 10 20 5\nendloop\nendfacet
endsolid c\n`;
const bytes = (text: string) => new TextEncoder().encode(text).buffer as ArrayBuffer;

test("a part moves with, against or not at all, on several axes at once", () => {
  const at = [10, 20, 100];
  assert.deepEqual(partDisplacement({ x: 0, y: 0, z: 0 }, at), [0, 0, 0]);    // frame
  assert.deepEqual(partDisplacement({ x: 0, y: 0, z: -1 }, at), [0, 0, -100]); // CoreXY bed
  assert.deepEqual(partDisplacement({ x: 0, y: 0, z: 1 }, at), [0, 0, 100]);
  assert.deepEqual(partDisplacement({ x: 0, y: 1, z: 0 }, at), [0, 20, 0]);   // beam
  assert.deepEqual(partDisplacement({ x: 1, y: 1, z: 0 }, at), [10, 20, 0]);  // head
  assert.deepEqual(partDisplacement({ x: -1, y: -1, z: -1 }, [0, 0, 0]), [0, 0, 0]);
});

test("the six directions: opposite ones exclude each other, pressed twice is off", () => {
  let motion = toggleDirection({ x: 0, y: 0, z: 0 }, "z", 1);
  motion = toggleDirection(motion, "z", -1);
  motion = toggleDirection(motion, "x", 1);
  assert.deepEqual(motion, { x: 1, y: 0, z: -1 });
  assert.equal(motionText(motion), "+X −Z");
  assert.equal(motionText(toggleDirection(toggleDirection(motion, "x", 1), "z", -1)), "Static");
});

test("the print follows the bed, so the nozzle stays on it", () => {
  const bed = part(1, { motion: { x: 0, y: 0, z: -1 }, carriesPrint: true });
  const head = part(2, { motion: { x: 1, y: 1, z: 0 } });
  assert.deepEqual(printDisplacement([head, bed], [10, 20, 100]), [0, 0, -100]); // marker at 100 - 100 = 0: the head's height
  assert.deepEqual(printDisplacement([head], [10, 20, 100]), [0, 0, 0]);         // no bed: as before
});

test("stored lists are checked", () => {
  const ok = part(1, { carriesPrint: true });
  const list = normaliseParts([
    ok, { ...ok }, null, { id: "x", file: "../../etc/passwd" },
    { id: "b", file: file(2, "3mf"), carriesPrint: true, scale: -1, opacity: 9, motion: { x: 7, y: -1 }, offset: [1, "2"] },
  ]);
  assert.deepEqual(list.map((p) => p.id), [ok.id, "b"]);
  assert.deepEqual(list[0], ok);
  const { carriesPrint, scale, opacity, motion, offset } = list[1];
  assert.deepEqual({ carriesPrint, scale, opacity, motion, offset },
    { carriesPrint: false, scale: 1, opacity: 1, motion: { x: 0, y: -1, z: 0 }, offset: [1, 0, 0] });
});

test("STL and OBJ are read; an empty or other file says why not", async () => {
  const [stl] = await parseModel("A.STL", bytes(CUBE.replace("normal 0 0 1", "normal 0 0 0"))); // empty normals are common
  assert.ok(Math.hypot(...Array.from(stl.getAttribute("normal").array).slice(0, 3)) > 0.99);
  const obj = await parseModel("a.obj", bytes("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"));
  assert.equal(obj[0].getAttribute("normal").count, 3);
  await assert.rejects(parseModel("a.obj", bytes("# nothing\n")), /No surfaces/);
  await assert.rejects(parseModel("a.step", bytes("x")), /must be one of/);
});

test("the body: placed, scaled, turned and moved; a removed or failed model is dropped", async () => {
  let loaded = 0;
  const body = new MachineBody(async (name) => {
    if (name === file(9)) throw new Error("gone");
    return parseModel(name, bytes(CUBE));
  }, (done) => { if (done) loaded += 1; });
  const bed = part(1, { motion: { x: 0, y: 0, z: -1 }, offset: [100, 0, 0], rotation: [0, 0, 90], scale: 2, carriesPrint: true });
  const warn = console.warn;
  console.warn = () => undefined;
  body.setParts([bed, part(9, {})]);
  while (loaded < 2) await new Promise((r) => setTimeout(r, 5));
  console.warn = warn;
  assert.deepEqual(body.info(bed.id)?.size.map(Math.round), [40, 20, 10]); // 10 x 20 x 5, turned, twice the size
  assert.equal(body.info(file(9).split(".")[0])?.state, "failed");
  body.setPosition([5, 5, 100]);
  const box = body.bounds()!;
  assert.deepEqual([box.min.x, box.min.y, box.min.z, box.max.z].map(Math.round), [60, 0, -100, -90]);
  assert.deepEqual(body.printOffset(), [0, 0, -100]);
  body.setParts([{ ...bed, visible: false }]);
  assert.equal(body.bounds(), null);
  body.setParts([]);
  assert.equal(body.group.children.length, 0);
});

test("the viewer: grid, toolpath and origins ride with the print, the marker keeps its place on it", () => {
  const viewer = readFileSync(new URL("../src/components/NgcCoordinateSystemViewer.vue", import.meta.url), "utf-8");
  for (const item of ["axesHelper", "limitsGroup", "wcsMarkerGroup"]) assert.ok(viewer.includes(`workGroup.add(${item})`), item);
  assert.match(viewer, /workGroup\?\.add\(toolpathLine\)/);
  assert.match(viewer, /toolheadGroup\.position\.set\(x \+ dx, y \+ dy, z \+ dz\)/);
  assert.match(viewer, /if \(!machineBody \|\| !props\.active\) return/); // models only once on screen
});
