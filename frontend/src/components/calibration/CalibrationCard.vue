<script setup lang="ts">
// One calibration on the Calibration tab: last tested, result, reminder
// (once), benefit, instructions, its parameters and Start. Bed mesh opens
// its details in a pop-up; Probe Z offset shows the paper-test buttons
// while its session runs.
import { computed, ref, watch } from "vue";
import type { CalibrationItem } from "../../facades/calibrationFacade";
import { CALIBRATIONS, REMINDER_PRESETS, addDays, relativeDate } from "../../config/calibrations";
import { BaseButton, Icon } from "../../ui";
import BaseCard from "../../ui/BaseCard.vue";
import CalibrationFigure from "./CalibrationFigure.vue";

const props = defineProps<{ item: CalibrationItem; busy?: boolean }>();
const emit = defineEmits<{
  start: [params: Record<string, number>];
  reminder: [date: string | null];
  clear: [];
  details: [];
  command: [line: string];
  submit: [values: Record<string, number>];
  liveZ: [delta: number | null];
  threshold: [value: number];
}>();

const text = computed(() => CALIBRATIONS[props.item.kind] ?? {
  title: props.item.id, benefit: "", steps: [], saves: "",
});
const title = computed(() => (props.item.label ? `${text.value.title}: ${props.item.label}` : text.value.title));
const showSteps = ref(false);
const editingReminder = ref(false);
const reminderDate = ref(props.item.remind_at ?? "");
watch(() => props.item.remind_at, (v) => (reminderDate.value = v ?? ""));

const params = ref<Record<string, number>>({});
watch(
  () => props.item.params,
  (list) => {
    for (const p of list ?? []) if (params.value[p.name] === undefined) params.value[p.name] = p.default;
  },
  { immediate: true },
);

// guided calibrations: what was measured on the test print
const measured = ref<Record<string, number | null>>({});
// optional inputs (the all-in-one print): measure what you want
// @intent:INT-0106 Machine cards show store state and send commands through facades
const isOptional = (p: unknown): boolean => !!(p as { optional?: boolean }).optional;
// @intent:INT-0106 Machine cards show store state and send commands through facades
const filled = (name: string): boolean => typeof measured.value[name] === "number" && !Number.isNaN(measured.value[name]);
const measuredComplete = computed(() => {
  const inputs = props.item.inputs ?? [];
  if (!inputs.every((p) => isOptional(p) || filled(p.name))) return false;
  if (props.item.kind !== "all_in_one") return true;
  return inputs.some((p) => filled(p.name)) || Math.abs(Number(props.item.values?.live_offset ?? 0)) >= 1e-4;
});
// @intent:INT-0106 Machine cards show store state and send commands through facades
function submitMeasured() {
  const values: Record<string, number> = {};
  for (const p of props.item.inputs ?? []) if (filled(p.name)) values[p.name] = Number(measured.value[p.name]);
  emit("submit", values);
}
// @intent:INT-0106 Machine cards show store state and send commands through facades
const inputLabel = (name: string): string => name.replace(/_/g, " ");

const liveOffset = computed(() => {
  const v = props.item.values?.live_offset;
  return typeof v === "number" ? `${v >= 0 ? "+" : ""}${v.toFixed(3)}` : "—";
});

// sensorless homing: the next threshold to try (the backend's halving)
const nextThreshold = ref<number>(Number(props.item.values?.suggestion ?? props.item.values?.loaded ?? 100));
watch(() => props.item.values?.suggestion, (v) => { if (typeof v === "number") nextThreshold.value = v; });

// the paper test: on its own card, or as a step of the temperature curve
// (then only there)
const curve = computed(() => props.item.kind === "probe_temp_curve");
const session = computed(() =>
  (props.item.kind === "probe_z_offset" && !!props.item.values?.session && !props.item.values?.in_curve) ||
  (curve.value && !!props.item.values?.session));
/** The paper test's buttons wait while the machine moves. */
const paperMoving = computed(() => (curve.value ? !!props.item.values?.moving : props.item.running));

// the probe temperature curve: start → probe → heat → probe → heat → probe → finished
const CURVE_STEPS = ["Start", "Probe (cold)", "Heat", "Probe", "Heat", "Probe", "Finished"];
const curveStep = computed(() => Number(props.item.values?.step ?? 0));
// @intent:INT-0106 Machine cards show store state and send commands through facades
const curveTemp = (k: number): string => {
  const temps = props.item.values?.temps as number[] | undefined;
  if (k === 1) return "";
  const t = temps?.[k < 4 ? 0 : 1];
  return typeof t === "number" ? ` ${t} °C` : "";
};
const soakLeft = computed(() => {
  const s = props.item.values?.soak_left;
  if (typeof s !== "number") return "";
  return `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;
});
// @intent:INT-0106 Machine cards show store state and send commands through facades
const fmtC = (v: unknown): string => (typeof v === "number" ? `${v.toFixed(1)} °C` : "—");
/** Paper test steps (mm): the nozzle starts at the probe's trigger height,
 *  a few mm above the bed — coarse to get close, fine for the paper. */
const PAPER_STEPS = [-1, -0.5, -0.1, -0.01, 0.01, 0.1, 0.5, 1];
// @intent:INT-0106 Machine cards show store state and send commands through facades
const fmtMm = (v: unknown, signed = false): string =>
  typeof v === "number" ? `${signed && v >= 0 ? "+" : ""}${v.toFixed(3)} mm` : "—";
const startLabel = computed(() => {
  const busyNow = props.item.running || session.value;
  if (props.item.kind === "sensorless") return busyNow ? "Homing…" : `Home ${props.item.label}`;
  if (curve.value) return busyNow ? "Running…" : "Start";
  if (busyNow) return props.item.guided ? "Printing…" : "Running…";
  return props.item.guided ? "Print test" : "Start";
});

/** A guided card with the measuring part: two columns side by side (the
 * page scrolls sideways anyway), so the card is not taller than a screen. */
const measuring = computed(() => Boolean(props.item.guided && props.item.available && props.item.kind !== "sensorless"));

const clearable = computed(() =>
  ["probe_z_offset", "pid", "input_shaper", "skew", "pressure_advance", "flow", "extruder_steps", "retraction",
   "sensorless", "probe_temp_curve"].includes(props.item.kind),
);
const status = computed(() => {
  if (!props.item.available) return { text: "not on this machine", cls: "bg-gray-700 text-gray-400" };
  if (props.item.running || session.value) return { text: "running", cls: "bg-blue-700/60 text-blue-100" };
  if (props.item.due) return { text: "due", cls: "bg-amber-600/70 text-amber-50" };
  return null;
});

const inUse = computed(() => {
  const v = props.item.values ?? {};
  // @intent:INT-0106 Machine cards show store state and send commands through facades
  const fmt = (x: unknown, d = 3) => (typeof x === "number" ? x.toFixed(d) : "—");
  switch (props.item.kind) {
    case "pid":
      return `Kp ${fmt(v.kp)}  Ki ${fmt(v.ki)}  Kd ${fmt(v.kd)}${v.calibrated ? " (calibrated)" : " (profile)"}`;
    case "probe_z_offset":
      return `z_offset ${fmt(v.z_offset)} mm`;
    case "probe_temp_curve":
      return v.curve ? String(v.curve) : `${(v.points as unknown[] | undefined)?.length ?? 0} point(s) — no curve`;
    case "skew":
      return `factor ${fmt(v.factor, 6)}`;
    case "pressure_advance":
      return `K ${fmt(v.advance, 4)}`;
    case "extruder_steps":
      return typeof v.scale === "number" ? `SCALE ${fmt(v.scale)} steps/mm` : "SCALE — (LinuxCNC not running)";
    case "flow":
      return `flow ${fmt(v.flow, 1)} %`;
    case "retraction":
      return typeof v.length === "number" ? `retract ${fmt(v.length, 2)} mm at ${fmt(v.speed, 0)} mm/s` : "no firmware retraction";
    case "sensorless":
      return `threshold ${v.loaded ?? "—"} in the driver${v.saved != null && v.saved !== v.loaded ? `, ${v.saved} after a restart` : ""}`;
    case "first_layer":
      return `live Z ${liveOffset.value} mm → ${v.target === "probe" ? "probe z_offset" : "Z home"}`;
    case "input_shaper":
      return `X ${v.type_x ?? "—"} ${fmt(v.freq_x, 1)} Hz, Y ${v.type_y ?? "—"} ${fmt(v.freq_y, 1)} Hz`;
    default:
      return "";
  }
});

// @intent:INT-0106 Machine cards show store state and send commands through facades
function setPreset(days: number) {
  emit("reminder", addDays(days));
  editingReminder.value = false;
}
// @intent:INT-0106 Machine cards show store state and send commands through facades
function saveReminder() {
  emit("reminder", reminderDate.value || null);
  editingReminder.value = false;
}
</script>

<template>
  <!-- BaseCard: its header moves its right side clear of the STOP box -->
  <BaseCard
    :title="title"
    :stagger="false"
    class="flex max-w-[calc(100vw-6rem)] shrink-0 snap-start flex-col"
    :class="[measuring ? 'w-[42rem]' : 'w-80', item.due && item.available ? 'ring-1 ring-amber-500/70' : '']"
    :data-testid="`calibration-card-${item.id}`"
  >
    <template #header-actions>
      <span v-if="status" class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase" :class="status.cls">
        {{ status.text }}
      </span>
    </template>

    <div class="h-full p-4 text-sm [@media(max-height:760px)]:p-3" :class="measuring ? 'grid gap-4 md:grid-cols-2' : 'flex'">
    <div class="flex min-w-0 flex-1 flex-col gap-3 [@media(max-height:760px)]:gap-2">
      <dl class="grid grid-cols-[6.5rem_1fr] gap-x-2 gap-y-1">
        <dt class="text-gray-500">Last tested</dt>
        <dd class="text-gray-200" :title="item.last_tested ?? ''" data-testid="calibration-last">
          {{ relativeDate(item.last_tested) }}
        </dd>
        <dt class="text-gray-500">Result</dt>
        <dd class="break-words font-mono text-xs text-gray-200" data-testid="calibration-result">
          {{ item.result || "—" }}
        </dd>
        <template v-if="inUse">
          <dt class="text-gray-500">In use</dt>
          <dd class="font-mono text-xs text-gray-300">{{ inUse }}</dd>
        </template>
        <dt class="text-gray-500">Reminder</dt>
        <dd class="text-gray-200">
          <button
            v-if="!editingReminder"
            type="button"
            class="text-left underline decoration-dotted underline-offset-2 hover:text-white"
            :class="item.due ? 'text-amber-300' : ''"
            data-testid="calibration-reminder"
            @click="editingReminder = true"
          >{{ item.remind_at ? `${item.remind_at}${item.due ? " (due)" : ""}` : "none — set" }}</button>
          <div v-else class="space-y-1">
            <input
              v-model="reminderDate"
              type="date"
              class="w-full rounded border border-gray-600 bg-gray-900 px-2 py-1 text-xs text-gray-200"
              data-testid="calibration-reminder-date"
            />
            <div class="flex flex-wrap gap-1">
              <button
                v-for="preset in REMINDER_PRESETS"
                :key="preset.days"
                type="button"
                class="rounded bg-gray-700 px-1.5 py-0.5 text-[11px] text-gray-200 hover:bg-gray-600"
                @click="setPreset(preset.days)"
              >{{ preset.label }}</button>
            </div>
            <div class="flex gap-1">
              <BaseButton size="sm" variant="primary" @click="saveReminder">Save</BaseButton>
              <BaseButton v-if="item.remind_at" size="sm" variant="ghost" @click="emit('reminder', null); editingReminder = false">Remove</BaseButton>
              <BaseButton size="sm" variant="ghost" @click="editingReminder = false">Cancel</BaseButton>
            </div>
          </div>
        </dd>
      </dl>

      <p class="text-gray-400">{{ text.benefit }}</p>

      <div>
        <button
          type="button"
          class="flex items-center gap-1 text-xs font-semibold uppercase tracking-wider text-gray-400 hover:text-gray-200"
          @click="showSteps = !showSteps"
        >
          <Icon name="chevronDown" class="h-3 w-3 transition-transform" :class="showSteps ? '' : '-rotate-90'" />
          Instructions
        </button>
        <ol v-if="showSteps" class="mt-2 list-decimal space-y-1 pl-5 text-xs text-gray-300" data-testid="calibration-steps">
          <li v-for="(step, k) in text.steps" :key="k">{{ step }}</li>
        </ol>
        <p v-if="showSteps && text.saves" class="mt-2 text-xs text-gray-500">Saved: {{ text.saves }}</p>
      </div>

      <p v-if="!item.available" class="rounded bg-gray-900/60 p-2 text-xs text-gray-400">{{ item.reason }}</p>

      <section
        v-if="curve && item.available && (item.values?.active || curveStep === 6)"
        class="space-y-2 rounded border border-gray-700 bg-gray-900/40 p-2"
        data-testid="calibration-curve-steps"
      >
        <ol class="space-y-0.5 text-xs">
          <li v-for="(label, k) in CURVE_STEPS" :key="k" class="flex items-center gap-2"
              :class="k === curveStep ? 'font-semibold text-blue-200' : k < curveStep ? 'text-gray-400' : 'text-gray-600'"
              :data-testid="`calibration-curve-step-${k}`">
            <span class="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px]"
                  :class="k === curveStep ? 'bg-blue-600 text-white' : k < curveStep ? 'bg-gray-600 text-gray-200' : 'bg-gray-800'">
              {{ k < curveStep ? "✓" : k + 1 }}</span>
            {{ label }}{{ k >= 2 && k <= 5 ? curveTemp(k) : "" }}
          </li>
        </ol>
        <p v-if="curveStep === 2 || curveStep === 4" class="text-xs text-gray-300" data-testid="calibration-curve-heat">
          <template v-if="item.values?.heating">Heating the bed: {{ fmtC(item.values?.bed_temp) }} → {{ fmtC(item.values?.target) }}</template>
          <template v-else>Bed at {{ fmtC(item.values?.bed_temp) }} — the probe warms up, {{ soakLeft }} left</template>
        </p>
        <p v-if="curveStep === 6" class="font-mono text-xs text-gray-200" data-testid="calibration-curve-result">
          {{ item.values?.curve ?? item.result }}
        </p>
        <div v-if="item.values?.active" class="flex flex-wrap gap-2">
          <BaseButton v-if="[1, 3, 5].includes(curveStep) && !item.values?.session && !item.values?.moving && !item.values?.probing"
                      size="sm" variant="primary" :disabled="busy" data-testid="calibration-curve-probe"
                      title="Back to the start X / Y and probe: then the paper test"
                      @click="emit('submit', { probe: 1 })">Probe</BaseButton>
          <BaseButton v-if="(curveStep === 2 || curveStep === 4) && !item.values?.heating" size="sm" variant="secondary"
                      :disabled="busy" data-testid="calibration-curve-skip" @click="emit('submit', { skip: 1 })">Skip wait</BaseButton>
          <BaseButton size="sm" variant="danger" :disabled="busy" data-testid="calibration-curve-abort"
                      title="End it, the bed off (the points taken stay)"
                      @click="emit('submit', { abort: 1 })">Abort curve</BaseButton>
        </div>
      </section>

      <div v-if="session" class="space-y-2 rounded border border-blue-700/60 bg-blue-900/20 p-2" data-testid="calibration-paper-test">
        <p class="text-xs text-blue-100">
          The probe measured the bed; the nozzle is now over that spot<template v-if="item.values?.x_offset || item.values?.y_offset">
          (moved by the probe offset X {{ item.values?.x_offset }} / Y {{ item.values?.y_offset }} mm)</template>
          at the probe's trigger height. Lower it until a sheet of paper just drags:
        </p>
        <dl class="grid grid-cols-3 gap-1 text-center font-mono text-xs" data-testid="calibration-paper-values">
          <div><dt class="font-sans text-[10px] uppercase text-gray-400">Probe trigger</dt><dd class="text-gray-200">{{ fmtMm(item.values?.trigger_z) }}</dd></div>
          <div><dt class="font-sans text-[10px] uppercase text-gray-400">Nozzle Z</dt><dd class="text-gray-200">{{ fmtMm(item.values?.nozzle_z) }}</dd></div>
          <div><dt class="font-sans text-[10px] uppercase text-gray-400">z_offset</dt><dd class="font-bold text-blue-300">{{ fmtMm(item.values?.offset_now) }}</dd></div>
        </dl>
        <div class="grid grid-cols-4 gap-1">
          <BaseButton v-for="dz in PAPER_STEPS" :key="dz" size="sm" :variant="dz < 0 ? 'primary' : 'secondary'"
                      :disabled="busy || paperMoving"
                      :title="`Nozzle ${dz < 0 ? 'down' : 'up'} ${Math.abs(dz)} mm`"
                      :data-testid="`calibration-testz-${dz}`"
                      @click="emit('command', `TESTZ Z=${dz}`)">{{ dz > 0 ? "+" : "" }}{{ dz }}</BaseButton>
        </div>
        <div class="flex gap-2">
          <BaseButton size="sm" variant="success" :disabled="busy || paperMoving" data-testid="calibration-accept"
                      @click="emit('command', 'ACCEPT')">Accept {{ fmtMm(item.values?.offset_now) }}</BaseButton>
          <BaseButton size="sm" variant="danger" :disabled="busy" @click="emit('command', 'ABORT')">Abort</BaseButton>
        </div>
      </div>

      <div class="mt-auto space-y-2">
        <h3 v-if="item.guided && item.params?.length" class="text-xs font-semibold uppercase tracking-wider text-gray-400">
          Test print
        </h3>
        <div class="grid grid-cols-2 gap-x-3 gap-y-1.5">
        <label v-for="p in item.params" :key="p.name" class="flex min-w-0 flex-col gap-0.5 text-xs text-gray-400">
          <span class="truncate capitalize">{{ inputLabel(p.name) }}</span>
          <span class="flex items-center gap-1">
            <input
              v-model.number="params[p.name]"
              type="number"
              step="any"
              :min="p.minimum ?? undefined"
              :max="p.maximum ?? undefined"
              class="w-full min-w-0 rounded border border-gray-600 bg-gray-900 px-2 py-1 text-right font-mono text-gray-200"
              :data-testid="`calibration-param-${item.id}-${p.name}`"
            />
            <span class="w-8 shrink-0">{{ p.unit }}</span>
          </span>
        </label>
        </div>
        <div class="flex flex-wrap gap-2">
          <BaseButton
            variant="primary"
            size="sm"
            :disabled="busy || !item.available || item.running || session"
            :data-testid="`calibration-start-${item.id}`"
            @click="emit('start', { ...params })"
          >{{ startLabel }}</BaseButton>
          <BaseButton
            v-if="item.kind === 'bed_mesh'"
            variant="secondary"
            size="sm"
            data-testid="calibration-details-bed_mesh"
            @click="emit('details')"
          ><Icon name="mesh" class="mr-1" /> Details</BaseButton>
          <BaseButton
            v-if="clearable && item.available"
            variant="ghost"
            size="sm"
            :disabled="busy || item.running"
            title="Remove the saved values: back to the profile's"
            @click="emit('clear')"
          >Clear</BaseButton>
        </div>
      </div>

      <section
        v-if="item.kind === 'sensorless' && item.available"
        class="space-y-2 rounded border border-gray-700 bg-gray-900/40 p-2"
        :data-testid="`calibration-sensorless-${item.id}`"
      >
        <h3 class="text-xs font-semibold uppercase tracking-wider text-gray-400">After homing {{ item.label }}</h3>
        <div class="grid grid-cols-3 gap-1">
          <BaseButton size="sm" variant="secondary" :disabled="busy || item.running" title="Too sensitive: lower"
                      @click="emit('submit', { verdict: -1 })">Stopped early</BaseButton>
          <BaseButton size="sm" variant="secondary" :disabled="busy || item.running" title="Not sensitive enough: raise"
                      @click="emit('submit', { verdict: 1 })">Ground at end</BaseButton>
          <BaseButton size="sm" variant="success" :disabled="busy || item.running" @click="emit('submit', { verdict: 0 })">Good</BaseButton>
        </div>
        <p class="text-xs text-gray-500">Range {{ item.values?.low }} … {{ item.values?.high }}</p>
        <label class="flex items-center justify-between gap-2 text-xs text-gray-400">
          <span>Next threshold</span>
          <input
            v-model.number="nextThreshold"
            type="number"
            min="1"
            max="255"
            class="w-20 rounded border border-gray-600 bg-gray-900 px-2 py-1 text-right font-mono text-gray-200"
            :data-testid="`calibration-threshold-${item.id}`"
          />
        </label>
        <BaseButton size="sm" variant="primary" :disabled="busy || item.running || !(nextThreshold >= 1 && nextThreshold <= 255)"
                    :data-testid="`calibration-threshold-save-${item.id}`" @click="emit('threshold', nextThreshold)">
          Save &amp; restart LinuxCNC
        </BaseButton>
      </section>

    </div>

      <section
        v-if="measuring"
        class="space-y-2 self-start rounded border border-gray-700 bg-gray-900/40 p-2"
        :data-testid="`calibration-measure-${item.id}`"
      >
        <h3 class="text-xs font-semibold uppercase tracking-wider text-gray-400">Measure the test print</h3>
        <CalibrationFigure :figure="item.figure ?? ''" class="mx-auto" />
        <label v-for="p in item.inputs" :key="p.name" class="flex items-center justify-between gap-2 text-xs text-gray-400">
          <span class="uppercase">{{ inputLabel(p.name) }}</span>
          <span class="flex items-center gap-1">
            <input
              v-model.number="measured[p.name]"
              type="number"
              step="0.01"
              :min="p.minimum ?? undefined"
              :max="p.maximum ?? undefined"
              :placeholder="isOptional(p) ? 'optional' : String(p.default)"
              class="w-24 rounded border border-gray-600 bg-gray-900 px-2 py-1 text-right font-mono text-gray-200"
              :data-testid="`calibration-input-${item.id}-${p.name}`"
            />
            <span class="w-6">{{ p.unit }}</span>
          </span>
        </label>
        <div v-if="item.kind === 'first_layer' || item.kind === 'all_in_one'" class="space-y-1" data-testid="calibration-live-z">
          <p class="text-xs text-gray-400">Live Z offset (+ = nozzle up): <span class="font-mono text-gray-200" data-testid="calibration-live-z-value">{{ liveOffset }} mm</span></p>
          <div class="grid grid-cols-5 gap-1">
            <BaseButton v-for="dz in [-0.05, -0.01, 0.01, 0.05]" :key="dz" size="sm" variant="secondary" :disabled="busy"
                        @click="emit('liveZ', dz)">{{ dz > 0 ? "+" : "" }}{{ dz }}</BaseButton>
            <BaseButton size="sm" variant="ghost" :disabled="busy" title="Back to 0" @click="emit('liveZ', null)">0</BaseButton>
          </div>
        </div>
        <BaseButton
          variant="success"
          size="sm"
          :disabled="busy || !measuredComplete || ((item.kind === 'first_layer' || item.kind === 'all_in_one') && item.running)"
          :data-testid="`calibration-submit-${item.id}`"
          @click="submitMeasured"
        >{{ item.inputs?.length ? "Calculate & save" : "Save live offset" }}</BaseButton>
      </section>
    </div>
  </BaseCard>
</template>
