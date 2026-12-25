<script setup lang="ts">
// Editor for the machine's parts in the 3D viewer: upload a model, choose
// which of +X −X +Y −Y +Z −Z move it, place it, and try it in the preview.
// Edits show at once; the whole list is saved after each one.
import { computed, reactive, ref, watch } from "vue";
import MachineBodyPreview from "../../components/viewer/MachineBodyPreview.vue";
import { ModalButtonStyle, useConfirm } from "../../core/confirm";
import { describeErrorOr } from "../../core/error-format";
import { machineModelsFacade } from "../../facades/machineModelsFacade";
import type { ModelInfo } from "../../helpers/machineBody";
import {
  AXES, MAX_PARTS, motionText, newPart, normaliseParts, toggleDirection,
  type Axis, type MachinePart, type Vec3,
} from "../../helpers/machineParts";
import { MODEL_EXTENSIONS, parseModel } from "../../helpers/modelLoader";
import { useAuthStore } from "../../stores/authStore";
import { BaseButton, FileDropZone } from "../../ui";
import type { MachinePartsSetting } from "../types/MachinePartsSetting";

const props = defineProps<{ setting: MachinePartsSetting }>();
const auth = useAuthStore();
const editable = computed(() => auth.can("config.write"));

const parts = ref<MachinePart[]>(props.setting.value ?? []);
const models = ref<Record<string, ModelInfo>>({});
const uploading = ref("");
const errors = reactive<string[]>([]);
let saves = 0;

watch(() => props.setting.value, (stored) => {
  if (saves === 0) parts.value = stored ?? [];
});

const DIRECTIONS = AXES.flatMap((axis) => [
  { axis, direction: 1 as const, label: `+${axis.toUpperCase()}` },
  { axis, direction: -1 as const, label: `−${axis.toUpperCase()}` },
]);
const PLACE = [
  { field: "offset" as const, label: "Position (mm)", step: 1 },
  { field: "rotation" as const, label: "Rotation (°)", step: 90 },
];

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
async function save(next: MachinePart[]): Promise<boolean> {
  parts.value = normaliseParts(next);
  saves += 1;
  const result = await props.setting.save(parts.value);
  saves -= 1;
  // refused (reported by the setting): back to what is stored
  if (result.failed && saves === 0) parts.value = props.setting.value ?? [];
  return !result.failed;
}

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
function change(id: string, patch: Partial<MachinePart>): void {
  void save(parts.value.map((part) => (part.id === id ? { ...part, ...patch } : part)));
}

/** A number typed into a field; nothing usable puts the old one back. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
function onNumber(event: Event, current: number, apply: (value: number) => void): void {
  const input = event.target as HTMLInputElement;
  const value = input.value.trim() === "" ? Number.NaN : Number(input.value);
  if (Number.isFinite(value)) apply(value);
  else input.value = String(current);
}

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
function setPlace(part: MachinePart, field: "offset" | "rotation", index: number, value: number): void {
  const next: Vec3 = [...part[field]];
  next[index] = value;
  change(part.id, { [field]: next });
}

/** Only one part carries the print. */
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
function setCarrier(id: string, on: boolean): void {
  void save(parts.value.map((part) => ({ ...part, carriesPrint: on && part.id === id })));
}

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
async function upload(files: File[]): Promise<void> {
  errors.splice(0);
  for (const file of files) {
    if (parts.value.length >= MAX_PARTS) {
      errors.push(`At most ${MAX_PARTS} parts.`);
      break;
    }
    uploading.value = file.name;
    try {
      // read it here first: a broken file is not worth storing
      (await parseModel(file.name, await file.arrayBuffer())).forEach((geometry) => geometry.dispose());
      const stored = await machineModelsFacade.upload(file);
      const saved = await save([...parts.value, newPart(file.name, stored, parts.value)]);
      if (!saved) await machineModelsFacade.remove(stored).catch(() => undefined);
    } catch (err: unknown) {
      errors.push(`${file.name}: ${describeErrorOr(err, "The model could not be read.")}`);
    }
  }
  uploading.value = "";
}

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
function onRejected(files: File[]): void {
  errors.splice(0, errors.length, ...files.map((file) => `${file.name}: only ${MODEL_EXTENSIONS.join(", ")} models.`));
}

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
async function remove(part: MachinePart): Promise<void> {
  const ok = await useConfirm({
    title: "Remove part",
    question: `Remove ${part.name} and delete its model?`,
    confirmButtonText: "Remove",
    confirmButtonStyle: ModalButtonStyle.DANGER,
  });
  if (!ok || !(await save(parts.value.filter((other) => other.id !== part.id)))) return;
  // the part is gone either way; a file left over does no harm
  await machineModelsFacade.remove(part.file).catch(() => undefined);
}

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
function modelText(id: string): string {
  const model = models.value[id];
  if (!model) return "";
  if (model.state === "loading") return "loading…";
  if (model.state === "failed") return "The model could not be loaded";
  const largest = Math.max(...model.size);
  const size = model.size.map((mm) => mm.toFixed(largest < 10 ? 2 : 0)).join(" × ");
  // STL files carry no unit
  return largest < 5 ? `${size} mm — very small. Drawn in metres: scale 1000, in inches: 25.4` : `${size} mm`;
}

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
const pressed = (part: MachinePart, axis: Axis, direction: 1 | -1) => part.motion[axis] === direction;
</script>

<template>
  <FileDropZone target="the machine" :accept="MODEL_EXTENSIONS.join(',')" :disabled="!editable || !!uploading"
                @files="upload" @rejected="onRejected">
    <template #default="{ openPicker }">
      <div class="space-y-3">
        <div class="flex flex-wrap items-center gap-3">
          <BaseButton size="sm" :loading="!!uploading" data-testid="machine-part-upload" @click="openPicker">
            Upload model
          </BaseButton>
          <span class="text-xs text-gray-400">
            {{ uploading ? `Uploading ${uploading}…` : "STL, OBJ or 3MF, up to 50 MB. One file per moving part." }}
          </span>
        </div>
        <p v-for="message in errors" :key="message" class="text-xs text-red-300" role="alert">{{ message }}</p>

        <MachineBodyPreview v-if="parts.length" :parts="parts" @models="models = $event" />

        <div v-for="part in parts" :key="part.id" class="space-y-3 rounded border border-gray-700 bg-gray-900/40 p-3"
             data-testid="machine-part">
          <div class="flex flex-wrap items-center gap-2">
            <input type="color" :value="part.color" class="h-7 w-8 cursor-pointer rounded border border-gray-600 bg-gray-900"
                   :aria-label="`${part.name}: colour`"
                   @change="change(part.id, { color: ($event.target as HTMLInputElement).value })">
            <input type="text" :value="part.name" maxlength="60" :aria-label="`${part.name}: name`"
                   class="w-44 rounded border border-gray-600 bg-gray-900 px-2 py-1 text-sm text-gray-100"
                   @change="change(part.id, { name: ($event.target as HTMLInputElement).value })">
            <span class="text-xs" :class="models[part.id]?.state === 'failed' ? 'text-red-300' : 'text-gray-400'">
              {{ modelText(part.id) }}
            </span>
            <label class="ml-auto flex items-center gap-1.5 text-xs text-gray-300">
              <input type="checkbox" :checked="part.visible" class="accent-blue-500"
                     @change="change(part.id, { visible: ($event.target as HTMLInputElement).checked })">
              Show
            </label>
            <BaseButton size="sm" variant="ghost" data-testid="machine-part-remove" @click="remove(part)">Remove</BaseButton>
          </div>

          <div class="flex flex-wrap items-center gap-2" role="group" :aria-label="`${part.name}: moved by`">
            <span class="w-24 text-xs text-gray-400">Moved by</span>
            <button
              v-for="d in DIRECTIONS" :key="d.label" type="button"
              class="rounded border px-2.5 py-1 font-mono text-xs"
              :class="pressed(part, d.axis, d.direction)
                ? 'border-blue-500 bg-blue-600 text-white'
                : 'border-gray-600 bg-gray-800 text-gray-300 hover:bg-gray-700'"
              :aria-pressed="pressed(part, d.axis, d.direction)"
              :data-testid="`machine-part-move-${d.label}`"
              @click="change(part.id, { motion: toggleDirection(part.motion, d.axis, d.direction) })"
            >{{ d.label }}</button>
            <span class="text-xs text-gray-400" data-testid="machine-part-motion">{{ motionText(part.motion) }}</span>
          </div>

          <label class="flex items-start gap-2 text-xs text-gray-300">
            <input type="checkbox" :checked="part.carriesPrint" class="mt-0.5 accent-blue-500"
                   data-testid="machine-part-carries"
                   @change="setCarrier(part.id, ($event.target as HTMLInputElement).checked)">
            <span>The print lies on this part (the bed): the toolpath and the grid move with it</span>
          </label>

          <div class="flex flex-wrap gap-x-6 gap-y-2">
            <div v-for="place in PLACE" :key="place.field" class="flex items-center gap-1.5">
              <span class="w-24 text-xs text-gray-400">{{ place.label }}</span>
              <input
                v-for="(axis, index) in AXES" :key="axis" type="number" :step="place.step" :value="part[place.field][index]"
                :aria-label="`${part.name}: ${place.label} ${axis.toUpperCase()}`"
                class="w-20 rounded border border-gray-600 bg-gray-900 px-2 py-1 text-xs text-gray-100"
                @change="onNumber($event, part[place.field][index], (value) => setPlace(part, place.field, index, value))"
              >
            </div>
            <label class="flex items-center gap-1.5 text-xs text-gray-400">
              Scale
              <input type="number" min="0.001" step="any" :value="part.scale"
                     class="w-20 rounded border border-gray-600 bg-gray-900 px-2 py-1 text-gray-100"
                     @change="onNumber($event, part.scale, (scale) => change(part.id, { scale }))">
            </label>
            <label class="flex items-center gap-1.5 text-xs text-gray-400">
              Opacity
              <input type="range" min="0.1" max="1" step="0.05" :value="part.opacity" class="w-24 accent-blue-500"
                     @change="onNumber($event, part.opacity, (opacity) => change(part.id, { opacity }))">
            </label>
          </div>
        </div>
      </div>
    </template>
  </FileDropZone>
</template>
