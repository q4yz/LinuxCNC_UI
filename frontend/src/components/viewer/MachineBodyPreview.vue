<script setup lang="ts">
// The machine's parts as the 3D viewer will show them, with a slider per
// axis: tries out what moves which part without moving the machine.
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { storeToRefs } from "pinia";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { machineModelsFacade } from "../../facades/machineModelsFacade";
import { MachineBody, bodyLights, type ModelInfo } from "../../helpers/machineBody";
import { AXES, type Axis, type MachinePart } from "../../helpers/machineParts";
import { useBaseThreadStore } from "../../stores/baseThread";
import { sceneColors } from "../../theme/theme";

const props = defineProps<{ parts: MachinePart[] }>();
/** Part id → its model's state and size, whenever one arrived or changed. */
const emit = defineEmits<{ (e: "models", info: Record<string, ModelInfo>): void }>();

const { axes } = storeToRefs(useBaseThreadStore());
const position = reactive<Record<Axis, number>>({ x: 0, y: 0, z: 0 });
/** The machine's own travel; a usual one while it is offline. */
const travel = computed(() => AXES.map((axis) => {
  const min = Number(axes.value?.[axis]?.minLimit);
  const max = Number(axes.value?.[axis]?.maxLimit);
  return Number.isFinite(min) && Number.isFinite(max) && max > min ? { axis, min, max } : { axis, min: 0, max: 250 };
}));

const container = ref<HTMLDivElement | null>(null);
let renderer: THREE.WebGLRenderer | null = null;
let controls: OrbitControls | null = null;
let body: MachineBody | null = null;
let resize: ResizeObserver | null = null;
let frame = 0;
let framedParts = -1;
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(45, 1, 1, 20000);
const work = new THREE.Group();
const nozzle = new THREE.Mesh(
  new THREE.ConeGeometry(5, 20, 16).rotateX(-Math.PI / 2).translate(0, 0, 10),
  new THREE.MeshBasicMaterial({ color: 0xef4444 }),
);

// @intent:INT-0419 The machine's parts as the 3D viewer will show them
function draw(): void {
  if (frame) return;
  frame = requestAnimationFrame(() => {
    frame = 0;
    renderer?.render(scene, camera);
  });
}

// @intent:INT-0419 The machine's parts as the 3D viewer will show them
function move(): void {
  if (!body) return;
  const at = [position.x, position.y, position.z];
  body.setPosition(at);
  const print = body.printOffset();
  work.position.set(...print);
  nozzle.position.set(at[0] + print[0], at[1] + print[1], at[2] + print[2]);
  draw();
}

/** The whole machine in the picture. */
// @intent:INT-0419 The machine's parts as the 3D viewer will show them
function fit(): void {
  const sphere = body?.bounds()?.getBoundingSphere(new THREE.Sphere()) ?? new THREE.Sphere(new THREE.Vector3(100, 0, -100), 150);
  controls?.target.copy(sphere.center);
  camera.position.set(1, 0.9, 1.3).setLength(Math.max(sphere.radius, 10) * 2.7).add(sphere.center);
  controls?.update();
  draw();
}

// @intent:INT-0419 The machine's parts as the 3D viewer will show them
function onChanged(loaded: boolean): void {
  draw();
  if (!body || !loaded) return;
  report();
  // a model was added: show all of it; an edit keeps the operator's view
  if (framedParts !== props.parts.length && body.settled()) {
    framedParts = props.parts.length;
    fit();
  }
}

// @intent:INT-0419 The machine's parts as the 3D viewer will show them
function report(): void {
  const info: Record<string, ModelInfo> = {};
  for (const part of props.parts) {
    const model = body?.info(part.id);
    if (model) info[part.id] = model;
  }
  emit("models", info);
}

onMounted(() => {
  if (!container.value) return;
  scene.background = new THREE.Color(sceneColors.value.background);
  const machine = new THREE.Group(); // Z up
  machine.rotation.x = -Math.PI / 2;
  const grid = new THREE.GridHelper(300, 30, 0x64748b, 0x334155).rotateX(Math.PI / 2).translateX(150).translateZ(-150);
  body = new MachineBody(machineModelsFacade.load, onChanged);
  work.add(new THREE.AxesHelper(50), grid);
  machine.add(work, nozzle, body.group);
  scene.add(machine, ...bodyLights());

  renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  container.value.appendChild(renderer.domElement);
  controls = new OrbitControls(camera, renderer.domElement);
  controls.addEventListener("change", draw);
  resize = new ResizeObserver(([entry]) => {
    const { width, height } = entry.contentRect;
    if (!width || !height) return;
    renderer?.setSize(width, height);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    draw();
  });
  resize.observe(container.value);

  body.setParts(props.parts);
  fit();
  move();
});

watch(() => props.parts, (parts) => {
  body?.setParts(parts);
  move();
  report();
}, { deep: true });
watch(position, move);
watch(sceneColors, (colors) => {
  scene.background = new THREE.Color(colors.background);
  draw();
});

onBeforeUnmount(() => {
  cancelAnimationFrame(frame);
  resize?.disconnect();
  controls?.dispose();
  body?.dispose();
  body = null;
  scene.traverse((object) => {
    const mesh = object as THREE.Mesh;
    mesh.geometry?.dispose();
    if (mesh.material instanceof THREE.Material) mesh.material.dispose();
  });
  renderer?.dispose();
  renderer = null;
});
</script>

<template>
  <div class="overflow-hidden rounded border border-gray-700" data-testid="machine-body-preview">
    <div ref="container" class="h-80 w-full"></div>
    <div class="flex flex-wrap items-center gap-x-6 gap-y-2 bg-gray-900/60 px-3 py-2 text-xs text-gray-300">
      <span title="Only moves this preview, not the machine">Try it:</span>
      <label v-for="axis in travel" :key="axis.axis" class="flex items-center gap-2">
        {{ axis.axis.toUpperCase() }}
        <input
          v-model.number="position[axis.axis]" type="range" :min="axis.min" :max="axis.max" step="1"
          class="w-28 accent-blue-500" :data-testid="`machine-body-try-${axis.axis}`"
        >
        <span class="w-10 text-right font-mono">{{ position[axis.axis] }}</span>
      </label>
      <button type="button" class="ml-auto underline hover:text-strong" @click="fit">Show all</button>
    </div>
  </div>
</template>
