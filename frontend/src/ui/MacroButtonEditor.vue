<script setup lang="ts">
// Settings-pane editor for the per-module "custom macro buttons"
// config.
//
// Renders one row per ``slot`` declared by the host (e.g. DRO X /
// Y / Z, Camera viewer button). Each row exposes:
//
//   * an enable toggle,
//   * a name input (the button's label),
//   * a free-text icon input — the host renderer (``MacroButton``)
//     treats a known ``<Icon>`` name as an SVG glyph and any other
//     string (emoji, plain text) as a literal,
//   * a kind picker (``ngc`` / ``py``; ``mcode`` is excluded —
//     see the comment in ``MacroButton.vue``),
//   * a macro dropdown sourced from the OpenAPI-generated client
//     ``ModulesMacrosService.listMacros`` (one fetch per kind on
//     mount). The editor does NOT go through the macros Pinia
//     store — that coupling used to leave the dropdown empty when
//     the editor mounted in a settings tab before the macros
//     store had been touched.
//
// The editor uses ``v-model`` against a ``MacroButtonDescriptor[]``.
// Persistence is the host's job (the host's ``@update:model-value``
// handler saves the ``machine.macro_buttons`` setting). The editor
// keeps a local draft and emits on input ``change`` events (not
// per keystroke) so a settings tab with five slots does not fire
// five writes per field edit.
//
// Slots the host declares but the operator has not configured yet
// are still rendered as rows — an empty row is the discoverable
// affordance. The editor keeps the row even when ``enabled`` is
// false so the operator can revisit a configuration without
// re-typing the slot id.

import { computed, onMounted, ref, watch } from "vue";
import type { PropType } from "vue";

import { macrosFacade } from "../facades/macrosFacade";
import { macroButtonProblems } from "./macroButtonTypes";
import type { MacroButtonDescriptor, MacroButtonProblems, MacroButtonSlotDef } from "./macroButtonTypes";
import { PANELS } from "../layout/pagePanels";
import useBaseThreadStore from "../stores/baseThread";
import { outputTargets } from "./outputTargets";

// One editable row. Mirrors ``emptyDescriptor`` below; ``macroKind``
// is a closed union so the kind picker cannot produce junk state.
interface MacroButtonRow {
  slot: string;
  enabled: boolean;
  name: string;
  icon: string;
  macroKind: Kind;
  macroName: string;
}

type Kind = "ngc" | "py" | "component" | "output";
const KINDS: { value: Kind; label: string }[] = [
  { value: "ngc", label: "ngc" },
  { value: "py", label: "Python" },
  { value: "component", label: "UI component" },
  { value: "output", label: "Output pin" },
];
// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
const asKind = (raw: unknown): Kind =>
  (raw === "py" || raw === "component" || raw === "output" ? raw : "ngc");
// kind "output": the machine's outputs from its live state (the I/O and LED
// cards' data) — empty while the machine backend is not running
const baseThread = useBaseThreadStore();
const outputOptions = computed(() =>
  outputTargets(baseThread.io, baseThread.leds).map((t) => ({ value: t.value, label: t.label })));
// kind "component": any panel the pages can show, opened in a window
const componentOptions = PANELS.map((p) => ({ value: p.id, label: p.label }));

const props = defineProps({
  // Two-way bound list of descriptors. The host persists it (the
  // ``machine.macro_buttons`` UI setting); the editor mutates a
  // working copy and emits on commit.
  modelValue: {
    type: Array as PropType<MacroButtonDescriptor[]>,
    required: true,
    default: () => [],
  },
  // Slot descriptors the host exposes. Each row in the editor
  // corresponds to one entry. ``id`` must be unique per host.
  slots: {
    type: Array as PropType<MacroButtonSlotDef[]>,
    required: true,
    default: () => [],
    validator: (v: unknown) =>
      Array.isArray(v) &&
      v.every(
        (s) =>
          s !== null &&
          typeof s === "object" &&
          typeof (s as MacroButtonSlotDef).id === "string",
      ),
  },
  // Helper-text shown above the table. Default keeps the
  // feature discoverable without forcing the host to write
  // marketing copy.
  description: {
    type: String,
    default:
      "Add a custom button to this surface. An enabled button needs a label and an action before it is shown.",
  },
});

const emit = defineEmits(["update:modelValue"]);

// Local working copy — the parent keeps the canonical
// ``modelValue``, this editor mutates a copy and emits on commit.
const draft = ref<MacroButtonRow[]>(normaliseDraft(props.modelValue, props.slots));

// Track which rows have unsaved local edits so we can suppress the
// v-model echo. Avoids the "type one character → persist → fetch
// back → re-mount input → focus loss" loop.
const dirty = ref(new Set<string>());

// Macro dropdown source — fetched through ``macrosFacade.list`` rather
// than the macros module's Pinia store. Bypassing the store keeps the
// editor decoupled from the macros module's lifecycle (the store
// is constructed lazily on first use of the macros store, so a  
// settings tab that mounts before any dashboard panel can mount
// before the store has been touched).
//
// ``mcode`` is intentionally excluded: an operator who needs an
// M-code call wraps it in an ``.ngc`` / ``.py`` macro.
const ngcEntries = ref<string[]>([]);
const pyEntries = ref<string[]>([]);
const macroLoadError = ref("");

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
async function loadMacroOptions() {
  macroLoadError.value = "";
  try {
    const [ngcResp, pyResp] = await Promise.all([
      macrosFacade.list("ngc"),
      macrosFacade.list("py"),
    ]);
    pyEntries.value = Array.isArray(pyResp?.macros)
      ? pyResp.macros.map((row) => row?.macro_name).filter((n): n is string => Boolean(n))
      : [];
    // Each ``MacroListItem`` is the shared file DTO: ``name`` is the
    // file name (``probe.ngc``), ``macro_name`` the bare name the run
    // endpoint and ``o<name> call`` expect (``probe``). Store the latter.
    ngcEntries.value = Array.isArray(ngcResp?.macros)
      ? ngcResp.macros
          .map((row) => row?.macro_name)
          .filter((n): n is string => Boolean(n))
      : [];
  } catch (requestError) {
    ngcEntries.value = [];
    pyEntries.value = [];
    macroLoadError.value =
      requestError instanceof Error
        ? requestError.message
        : "Failed to load macro list";
  }
}

// One per kind, alphabetically sorted. The template picks the
// list matching the row's ``macroKind`` so an ``.ngc`` row never
// shows ``.py`` files (and vice versa).
const macroOptionsByKind = computed(() => ({
  ngc: [...ngcEntries.value].sort((a, b) => a.localeCompare(b)),
  py: [...pyEntries.value].sort((a, b) => a.localeCompare(b)),
}));

// When the parent replaces the array (e.g. another tab mutated
// the persisted payload), rebase the draft. We only overwrite rows
// that are not in the local dirty set so an in-flight edit is not
// stomped.
watch(
  () => props.modelValue,
  (next) => {
    for (const row of draft.value) {
      const incoming = Array.isArray(next)
        ? next.find((n) => n.slot === row.slot)
        : null;
      if (!incoming) continue;
      if (dirty.value.has(row.slot)) {
        // an edited row keeps its local value until the stored one is it:
        // the save of an EARLIER edit can arrive after a later one (fields
        // changed quickly) and must not put the older value back
        if (sameRow(row, incoming)) dirty.value.delete(row.slot);
        continue;
      }
      Object.assign(row, incoming);
    }
    // Any slot the host newly declared should be appended.
    for (const slot of props.slots) {
      if (!draft.value.find((r) => r.slot === slot.id)) {
        draft.value.push(emptyDescriptor(slot.id));
      }
    }
  },
  { deep: true },
);

watch(
  () => props.slots,
  (next) => {
    for (const slot of next) {
      if (!draft.value.find((r) => r.slot === slot.id)) {
        draft.value.push(emptyDescriptor(slot.id));
      }
    }
  },
  { deep: true },
);

onMounted(() => {
  loadMacroOptions();
});

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function emptyDescriptor(slot: string): MacroButtonRow {
  return {
    slot,
    enabled: false,
    name: "",
    icon: "",
    macroKind: "ngc",
    macroName: "",
  };
}

/** ``"probe.ngc"`` → ``"probe"`` for kind ``ngc``; other names unchanged. */
// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function stripExtension(name: string, kind: string): string {
  const suffix = `.${kind}`;
  return name.endsWith(suffix) ? name.slice(0, -suffix.length) : name;
}

/**
 * Seed the working draft from the parent payload, plus a fresh
 * empty row for any slot the host declared that the parent has
 * not yet configured.
 */
// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function normaliseDraft(
  payload: MacroButtonDescriptor[],
  slots: MacroButtonSlotDef[],
): MacroButtonRow[] {
  const rows: MacroButtonDescriptor[] =
    Array.isArray(payload) ? [...payload] : [];
  for (const slot of slots) {
    if (!rows.find((r) => r.slot === slot.id)) {
      rows.push(emptyDescriptor(slot.id));
    }
  }
  // Ensure every required field exists.
  return rows.map((r) => {
    const macroKind = asKind(r.macroKind);
    return {
      slot: r.slot,
      enabled: !!r.enabled,
      name: typeof r.name === "string" ? r.name : "",
      icon: typeof r.icon === "string" ? r.icon : "",
      macroKind,
      // Rows saved with the file name (``probe.ngc``) select the bare name.
      macroName: typeof r.macroName === "string" ? stripExtension(r.macroName, macroKind) : "",
    };
  });
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function markDirty(slot: string) {
  dirty.value = new Set([...dirty.value, slot]);
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function commitRow(row: MacroButtonRow) {
  // stays dirty until the stored value comes back equal (see the watch)
  markDirty(row.slot);
  emit("update:modelValue", draft.value.map((r) => ({ ...r })));
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function sameRow(row: MacroButtonRow, stored: MacroButtonDescriptor): boolean {
  return (["enabled", "name", "icon", "macroKind", "macroName"] as const).every(
    (key) => (row[key] ?? "") === (stored[key] ?? ""),
  );
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function onToggleEnabled(row: MacroButtonRow) {
  markDirty(row.slot);
  commitRow(row);
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function onChangeName(row: MacroButtonRow) {
  markDirty(row.slot);
  commitRow(row);
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function onChangeIcon(row: MacroButtonRow) {
  markDirty(row.slot);
  commitRow(row);
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function onChangeKind(row: MacroButtonRow) {
  markDirty(row.slot);
  // Switching kind invalidates the macroName so the dropdown
  // does not silently keep a now-orphaned selection.
  row.macroName = "";
  commitRow(row);
}

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function onChangeMacro(row: MacroButtonRow) {
  markDirty(row.slot);
  // ``<select>`` with a v-model emits per change; we treat
  // ``change`` here as the commit boundary.
  commitRow(row);
}

// An enabled row without a label or an action is flagged red and not
// shown on its surface (#126); a disabled row is not flagged.
const NO_PROBLEMS: MacroButtonProblems = { missingLabel: false, missingAction: false };
// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function problemsFor(slot: MacroButtonSlotDef): MacroButtonProblems {
  const row = descriptorFor(slot);
  return row?.enabled ? macroButtonProblems(row) : NO_PROBLEMS;
}
const INVALID = "border-red-500 bg-red-950/40";
const VALID = "border-gray-600 bg-gray-900";

// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function descriptorFor(slot: MacroButtonSlotDef): MacroButtonRow | undefined {
  return draft.value.find((r) => r.slot === slot.id);
}

// Macro dropdown options scoped to the row's macroKind so a
// ``.ngc`` row never silently lands a ``.py`` selection. The
// keep-the-label-prefix decision: the dropdown is short enough
// that an inline ``kind`` qualifier saves the operator a second
// read against the kind picker.
// @intent:INT-0103 Base UI primitives give every form the same look and optimistic backend sync
function optionsFor(row: MacroButtonRow | null | undefined): { value: string; label: string }[] {
  if (row?.macroKind === "component") return componentOptions;
  if (row?.macroKind === "output") {
    // keep a stored target the live state does not list (machine offline)
    const listed = outputOptions.value;
    const stored = row.macroName;
    return stored && !listed.some((o) => o.value === stored)
      ? [...listed, { value: stored, label: `${stored} (not listed now)` }]
      : listed;
  }
  const kind = row?.macroKind === "py" ? "py" : "ngc";
  return macroOptionsByKind.value[kind].map((name) => ({ value: name, label: name }));
}
</script>

<template>
  <div class="space-y-2">
    <p v-if="description" class="text-xs text-gray-400">{{ description }}</p>

    <p
      v-if="macroLoadError"
      class="text-xs text-amber-300"
      role="alert"
    >
      {{ macroLoadError }} — the macro dropdown will be empty until the next refresh.
    </p>

    <div
      class="overflow-x-auto"
      data-test="macro-button-editor"
    >
      <table class="w-full text-sm text-gray-200">
        <thead class="border-b border-gray-700 text-left text-[11px] uppercase tracking-wider text-gray-400">
          <tr>
            <th class="px-2 py-1.5">Slot</th>
            <th class="px-2 py-1.5">Enable</th>
            <th class="px-2 py-1.5">Name</th>
            <th class="px-2 py-1.5">Icon</th>
            <th class="px-2 py-1.5">Kind</th>
            <th class="px-2 py-1.5">Macro / component / output</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="slot in slots"
            :key="slot.id"
            class="border-t border-gray-700/50"
            :data-test="`macro-button-row-${slot.id}`"
          >
            <td class="px-2 py-1.5 align-middle font-mono text-xs text-gray-400">
              {{ slot.label || slot.id }}
              <p
                v-if="problemsFor(slot).missingLabel || problemsFor(slot).missingAction"
                class="mt-0.5 font-sans text-[11px] text-red-400"
                role="alert"
                :data-test="`macro-button-problem-${slot.id}`"
              >
                Hidden: needs {{ [problemsFor(slot).missingLabel ? 'a label' : '', problemsFor(slot).missingAction ? 'an action' : ''].filter(Boolean).join(' and ') }}
              </p>
            </td>
            <td class="px-2 py-1.5 align-middle">
              <input
                type="checkbox"
                class="h-4 w-4 rounded border-gray-600 bg-gray-900 text-blue-500 focus:ring-blue-500"
                :checked="descriptorFor(slot)?.enabled ?? false"
                :data-test="`macro-button-enable-${slot.id}`"
                @change="
                  (event) => {
                    const row = descriptorFor(slot);
                    if (!row) return;
                    row.enabled = (event.target as HTMLInputElement).checked;
                    onToggleEnabled(row);
                  }
                "
              />
            </td>
            <td class="px-2 py-1.5 align-middle">
              <input
                type="text"
                :value="descriptorFor(slot)?.name ?? ''"
                placeholder="Button label"
                :aria-invalid="problemsFor(slot).missingLabel"
                :class="problemsFor(slot).missingLabel ? INVALID : VALID"
                class="w-full min-w-[8rem] rounded border px-2 py-1 text-xs text-gray-100 placeholder:text-gray-600 focus:border-blue-500 focus:outline-none"
                :data-test="`macro-button-name-${slot.id}`"
                @input="
                  (event) => {
                    // the typed text lives in the draft at once: a redraw of the
                    // table (another row saved) must not reset the field
                    const row = descriptorFor(slot);
                    if (!row) return;
                    row.name = (event.target as HTMLInputElement).value;
                    markDirty(row.slot);
                  }
                "
                @change="
                  (event) => {
                    const row = descriptorFor(slot);
                    if (!row) return;
                    row.name = (event.target as HTMLInputElement).value;
                    onChangeName(row);
                  }
                "
              />
            </td>
            <td class="px-2 py-1.5 align-middle">
              <input
                type="text"
                :value="descriptorFor(slot)?.icon ?? ''"
                placeholder="icon name or text"
                class="w-28 rounded border border-gray-600 bg-gray-900 px-2 py-1 text-xs text-gray-100 placeholder:text-gray-600 focus:border-blue-500 focus:outline-none"
                :data-test="`macro-button-icon-${slot.id}`"
                @input="
                  (event) => {
                    const row = descriptorFor(slot);
                    if (!row) return;
                    row.icon = (event.target as HTMLInputElement).value;
                    markDirty(row.slot);
                  }
                "
                @change="
                  (event) => {
                    const row = descriptorFor(slot);
                    if (!row) return;
                    row.icon = (event.target as HTMLInputElement).value;
                    onChangeIcon(row);
                  }
                "
              />
            </td>
            <td class="px-2 py-1.5 align-middle">
              <select
                :value="descriptorFor(slot)?.macroKind ?? 'ngc'"
                class="rounded border border-gray-600 bg-gray-900 px-2 py-1 text-xs text-gray-100 focus:border-blue-500 focus:outline-none"
                :data-test="`macro-button-kind-${slot.id}`"
                @change="
                  (event) => {
                    const row = descriptorFor(slot);
                    if (!row) return;
                    row.macroKind = asKind((event.target as HTMLSelectElement).value);
                    onChangeKind(row);
                  }
                "
              >
                <option v-for="kind in KINDS" :key="kind.value" :value="kind.value">{{ kind.label }}</option>
              </select>
            </td>
            <td class="px-2 py-1.5 align-middle">
              <select
                :value="descriptorFor(slot)?.macroName ?? ''"
                :aria-invalid="problemsFor(slot).missingAction"
                :class="problemsFor(slot).missingAction ? INVALID : VALID"
                class="w-full min-w-[10rem] rounded border px-2 py-1 text-xs text-gray-100 focus:border-blue-500 focus:outline-none"
                :data-test="`macro-button-macro-${slot.id}`"
                @change="
                  (event) => {
                    const row = descriptorFor(slot);
                    if (!row) return;
                    row.macroName = (event.target as HTMLSelectElement).value;
                    onChangeMacro(row);
                  }
                "
              >
                <option value="">{{ descriptorFor(slot)?.macroKind === 'output' && !outputOptions.length
                  ? '— no outputs (is the machine running?) —' : '— none —' }}</option>
                <option
                  v-for="option in optionsFor(descriptorFor(slot))"
                  :key="option.value"
                  :value="option.value"
                >
                  {{ option.label }}
                </option>
              </select>
            </td>
          </tr>
          <tr v-if="slots.length === 0">
            <td
              colspan="6"
              class="px-3 py-4 text-center text-xs text-gray-500"
            >
              This surface does not expose any custom button slots.
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>