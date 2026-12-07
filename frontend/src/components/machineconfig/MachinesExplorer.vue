<script setup lang="ts">
// MachinesExplorer — browse the generated machine template sets under
// ``machine_config/machines/`` (``<machine>/configs/...``). Mirrors
// ProfilesExplorer (folders at every depth, drag-drop upload, every
// row action in the "⋮" menu: edit, download, copy, move, delete).
// Differences: files are templates and therefore editable, generation
// is started from the Profiles explorer, and root-level folders (the
// machines) can be started / set as the default machine.
import { computed, onMounted, ref } from "vue";
import { storeToRefs } from "pinia";
import { useMachineConfigStore } from "../../stores/machineconfigStore";
import { useDirectoryQuery } from "../../composables/useDirectoryQuery";
import { useConsoleStore } from "../../stores/console";
import type { FileEntry } from "../../entities/files";
import { formatFileDate, formatFileSize } from "../../helpers/fileFormat";
import { machineLifecycleFacade } from "../../facades/machineLifecycleFacade";
import { openInEditor, EDITOR_SOURCES } from "../../helpers/openInEditor";
import { ActionMenu, BaseButton, DragBin, FileDropZone, Icon } from "../../ui/index.ts";
import BaseCard from "../../ui/BaseCard.vue";
import { useEntryDragDrop } from "../../composables/useEntryDragDrop";
import type { ActionMenuItem } from "../../ui/ActionMenu.vue";
import { confirmDelete, downloadText, suggestCopyPath } from "./explorerActions";
import BaseInput from "../../ui/BaseInput.vue";

const emit = defineEmits(["edit"]);
const store = useMachineConfigStore();
const consoleStore = useConsoleStore();
const { machinesTree, isBusy } = storeToRefs(store);

// ─────────────────────────────────────────────────────────────────
// Machine lifecycle (system service, :8001)
//
// Root-level folders under ``machines/`` ARE the machines. Each one
// gets "Start" (persist as default + launch its
// config/machine.ini) and "Set main" (persist as default only) —
// see ``backend/system/routers/machine_lifecycle.py``.
// ─────────────────────────────────────────────────────────────────
const defaultMachine = ref<string | null>(null);
const startingPath = ref<string | null>(null);
const settingMainPath = ref<string | null>(null);

/** Root-level folders are machine folders. */
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function isMachineFolder(entry: FileEntry): boolean {
  return entry.kind === "folder" && !entry.parent;
}

// ─────────────────────────────────────────────────────────────────
// Upload to board — config_<mcu>.txt / firmware.bin onto the Remora
// SPI board's SD card (remora-upload on the system service, over the
// link the machine's hardware.json declares). Only while LinuxCNC is
// stopped; the backend answers 409 otherwise.
// ─────────────────────────────────────────────────────────────────
const uploadingPath = ref<string | null>(null);

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function isBoardFile(entry: FileEntry): boolean {
  return entry.kind === "file" && (entry.name === "firmware.bin" || /^config_[A-Za-z0-9_.-]+\.txt$/.test(entry.name));
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function uploadToBoard(entry: FileEntry): Promise<void> {
  const firmware = entry.name === "firmware.bin";
  const question = firmware
    ? `Flash ${entry.path} onto the Remora board?\n\nThe board reboots and its SD bootloader flashes the new firmware (about 15 s). LinuxCNC must be stopped.`
    : `Upload ${entry.path} to the Remora board as config.txt?\n\nThe board reboots with the new configuration. LinuxCNC must be stopped.`;
  if (!window.confirm(question)) return;
  uploadingPath.value = entry.path;
  try {
    await store.uploadToBoard(entry.path);
  } finally {
    uploadingPath.value = null;
  }
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function refreshLifecycleStatus(): Promise<void> {
  try {
    const status = await machineLifecycleFacade.getStatus();
    defaultMachine.value = status.default_machine;
  } catch {
    // The explorer stays fully usable without lifecycle info —
    // the buttons surface errors when pressed.
  }
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function lifecycleError(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function startMachine(entry: FileEntry): Promise<void> {
  if (startingPath.value !== null) return;
  // The backend refuses (409) while any LinuxCNC session runs — its
  // reason (e.g. started from another process) is shown below.
  startingPath.value = entry.path;
  try {
    const status = await machineLifecycleFacade.startMachine(entry.name);
    defaultMachine.value = status.default_machine;
    consoleStore.success(
      `Machine ${entry.name} started (pid ${status.started_pid ?? "?"})`,
    );
  } catch (err: unknown) {
    const status = (err as { status?: unknown } | null)?.status;
    if (status === 409) {
      consoleStore.warning(`Cannot start ${entry.name}: ${lifecycleError(err)}`, { popup: true, lifetime: null });
    } else if (status === 404) {
      consoleStore.error(
        `Cannot start ${entry.name}: no machines/${entry.name}/config/machine.ini`,
      );
    } else {
      // Most likely a crash-on-launch (bad INI, realtime error, ...)
      // — open the console log so the operator sees why without
      // shell access.
      consoleStore.error(`Failed to start ${entry.name}: ${lifecycleError(err)}`);
      void openInEditor({
        source: EDITOR_SOURCES.MACHINE_LOG,
        name: "linuxcnc_console.log",
        readOnly: true,
      });
    }
  } finally {
    startingPath.value = null;
  }
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function selectAsMain(entry: FileEntry): Promise<void> {
  if (settingMainPath.value !== null) return;

  settingMainPath.value = entry.path;
  try {
    const status = await machineLifecycleFacade.setDefaultMachine(entry.name);
    defaultMachine.value = status.default_machine;
    consoleStore.success(`${entry.name} is now the default machine`);
  } catch (err: unknown) {
    const status = (err as { status?: unknown } | null)?.status;
    if (status === 404) {
      consoleStore.error(
        `Cannot select ${entry.name}: no machines/${entry.name}/config/machine.ini`,
      );
    } else {
      consoleStore.error(`Failed to set default: ${lifecycleError(err)}`);
    }
  } finally {
    settingMainPath.value = null;
  }
}

onMounted(() => {
  void refreshLifecycleStatus();
});

// Lives in the URL so opening a file and coming back keeps the folder.
const currentDirectory = useDirectoryQuery("machinesDir");
const createOpen = ref(false);
const newEntryKind = ref("file");
const newEntryName = ref("");
const entries = computed(() =>
  machinesTree.value.entries
    .filter((entry) => (entry.parent || "") === currentDirectory.value)
    .sort((a, b) => a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === "folder" ? -1 : 1),
);

const breadcrumbs = computed(() => currentDirectory.value.split("/").filter(Boolean));

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function joinPath(directory: string, name: string) {
  return [directory, name].filter(Boolean).join("/");
}
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function navigate(entry: FileEntry) {
  if (entry.kind === "folder") currentDirectory.value = entry.path;
  else editFile(entry);
}
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function goBack() {
  const parts = breadcrumbs.value.slice(0, -1);
  currentDirectory.value = parts.join("/");
}
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function goToCrumb(index: number) {
  currentDirectory.value = breadcrumbs.value.slice(0, index + 1).join("/");
}
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function editFile(entry: FileEntry) {
  if (entry.kind === "file") {
    const content = await store.readMachineContent(entry.path);
    if (content === null) return;
    emit("edit", entry.path, false, "machines", content);
  }
}
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function onCreate() {
  const name = newEntryName.value.trim();
  if (!name) return;
  const path = joinPath(currentDirectory.value, name);
  if (newEntryKind.value === "folder") await store.createMachineFolder(path);
  else await store.createMachineFile(path);
  newEntryName.value = "";
  createOpen.value = false;
}
// --- "⋮" menu ---------------------------------------------------------- //

const COMMON_ITEMS: ActionMenuItem[] = [
  { key: "copy", label: "Copy…", separated: true },
  { key: "move", label: "Move / rename…" },
  { key: "delete", label: "Delete", danger: true, separated: true },
];

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function menuItems(entry: FileEntry): ActionMenuItem[] {
  if (entry.isFolder) {
    const lifecycle: ActionMenuItem[] = isMachineFolder(entry)
      ? [
          { key: "start", label: "Start machine", disabled: startingPath.value !== null },
        ]
      : [];
    return [{ key: "open", label: "Open" }, ...lifecycle, ...COMMON_ITEMS];
  }
  return [
    { key: "edit", label: "Edit" },
    { key: "download", label: "Download" },
    ...COMMON_ITEMS,
  ];
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function onMenu(entry: FileEntry, key: string): Promise<void> {
  if (key === "open") navigate(entry);
  else if (key === "edit") await editFile(entry);
  else if (key === "start") await startMachine(entry);
  else if (key === "download") await downloadMachineFile(entry);
  else if (key === "copy") await copyEntry(entry);
  else if (key === "move") await moveEntry(entry);
  else if (key === "delete") await deleteEntry(entry);
}

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function copyEntry(entry: FileEntry) {
  const taken = new Set(machinesTree.value.entries.map((e) => e.path));
  const destination = window.prompt(`Copy ${entry.path} to`, suggestCopyPath(entry.path, taken))?.trim();
  if (destination && destination !== entry.path) await store.copyMachine(entry.path, destination);
}
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function moveEntry(entry: FileEntry) {
  const destination = window.prompt(`Move / rename ${entry.path} to`, entry.path)?.trim();
  if (destination && destination !== entry.path) await store.renameMachine(entry.path, destination);
}
// Drag & drop: onto a folder / breadcrumb moves, onto the bin deletes.
const drag = useEntryDragDrop({
  move: async (source, destination) => {
    if (defaultMachine.value && (source === defaultMachine.value || defaultMachine.value.startsWith(`${source}/`))) {
      consoleStore.error(`${source} holds the main machine — select another main machine before moving it.`);
      return;
    }
    await store.renameMachine(source, destination);
  },
  remove: async (path) => {
    const entry = machinesTree.value.entries.find((e) => e.path === path);
    if (entry) await deleteEntry(entry);
  },
});
const parentDirectory = computed(() => breadcrumbs.value.slice(0, -1).join("/"));

// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function deleteEntry(entry: FileEntry) {
  const isDefault = isMachineFolder(entry) && defaultMachine.value === entry.name;
  const { confirmed, recursive } = await confirmDelete(
    entry,
    machinesTree.value.entries,
    isDefault ? `${entry.name} is the default ("main") machine — Start machine will have nothing to start.` : "",
  );
  if (!confirmed) return;
  await store.deleteMachine(entry.path, recursive);
  if (isDefault) void refreshLifecycleStatus();
}
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function uploadFiles(files: File[]) {
  await store.uploadMachines(currentDirectory.value, files);
}
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
async function downloadMachineFile(entry: FileEntry) {
  const content = await store.readMachineContent(entry.path);
  if (content !== null) downloadText(entry.name, content);
}
</script>

<template>
  <FileDropZone
    v-slot="{ openPicker }"
    :target="currentDirectory || 'machines'"
    :disabled="isBusy"
    class="flex min-h-[360px] flex-col"
    @files="uploadFiles"
  >
  <BaseCard title="Machines" class="relative flex flex-1 flex-col overflow-hidden" :min-height="360">
    <template #header-actions>
      <span class="font-mono text-xs text-gray-400">{{ entries.length }} items</span>
      <BaseButton variant="primary" size="sm" :disabled="isBusy" data-test="machines-upload" @click="openPicker">
        <Icon name="upload" class="mr-1" /> Upload
      </BaseButton>
    </template>

    <div class="flex h-full min-h-0 flex-col">
    <nav class="flex min-h-11 items-center gap-2 border-b border-gray-700 px-3 py-2 text-sm">
      <span
        class="rounded"
        :class="drag.over.value === parentDirectory && drag.dragging.value && currentDirectory ? 'ring-2 ring-blue-400' : ''"
        @dragover="currentDirectory && drag.onDragOver(parentDirectory, $event)"
        @dragleave="drag.onDragLeave(parentDirectory)"
        @drop="drag.onDrop(parentDirectory, $event)"
      >
        <BaseButton variant="ghost" size="sm" :disabled="!currentDirectory" @click="goBack" title="Back (drop here: move up)" aria-label="Back">
          <template #icon><Icon name="chevronLeft" class="h-4 w-4" /></template>
        </BaseButton>
      </span>
      <button
        type="button"
        class="rounded px-1 font-mono text-blue-300 hover:text-blue-200"
        :class="drag.over.value === '' && drag.dragging.value ? 'ring-2 ring-blue-400 bg-blue-900/40' : ''"
        @click="currentDirectory = ''"
        @dragover="drag.onDragOver('', $event)"
        @dragleave="drag.onDragLeave('')"
        @drop="drag.onDrop('', $event)"
      >machines</button>
      <template v-for="(crumb, index) in breadcrumbs" :key="`${crumb}-${index}`">
        <span class="text-gray-600">/</span>
        <button
          type="button"
          class="truncate rounded px-1 font-mono text-gray-300 hover:text-white"
          :class="drag.over.value === breadcrumbs.slice(0, index + 1).join('/') && drag.dragging.value ? 'ring-2 ring-blue-400 bg-blue-900/40' : ''"
          @click="goToCrumb(index)"
          @dragover="drag.onDragOver(breadcrumbs.slice(0, index + 1).join('/'), $event)"
          @dragleave="drag.onDragLeave(breadcrumbs.slice(0, index + 1).join('/'))"
          @drop="drag.onDrop(breadcrumbs.slice(0, index + 1).join('/'), $event)"
        >{{ crumb }}</button>
      </template>
    </nav>

    <ul v-if="entries.length" class="flex-1 space-y-1 overflow-y-auto p-2 pb-20">
      <li v-for="entry in entries" :key="entry.path" class="relative">
        <div
          class="flex cursor-pointer items-center gap-2 rounded border px-2 py-2 transition-colors"
          :class="entry.kind === 'folder' ? 'border-transparent hover:bg-gray-700/40' : 'border-transparent hover:bg-gray-700/40'"
          :data-drop-target="entry.kind === 'folder' && drag.over.value === entry.path ? '' : undefined"
          :style="entry.kind === 'folder' && drag.over.value === entry.path ? 'outline: 2px solid rgb(96 165 250); background: rgb(30 58 138 / 0.5)' : undefined"
          draggable="true"
          @click="navigate(entry)"
          @dblclick="editFile(entry)"
          @dragstart="drag.onDragStart(entry.path, $event)"
          @dragend="drag.onDragEnd"
          @dragover="entry.kind === 'folder' && drag.onDragOver(entry.path, $event)"
          @dragleave="drag.onDragLeave(entry.path)"
          @drop="entry.kind === 'folder' && drag.onDrop(entry.path, $event)"
        >
          <Icon :name="entry.kind === 'folder' ? 'folder' : 'file'" class="text-gray-400" />
          <div class="min-w-0 flex-1">
            <div class="truncate font-mono text-sm text-gray-200" :title="entry.path">{{ entry.name }}</div>
            <div class="text-[11px] text-gray-500" data-test="file-entry-meta">
              <template v-if="entry.isFile">{{ formatFileSize(entry.sizeBytes) }} · </template>{{ formatFileDate(entry.modified) }}
            </div>
          </div>
          <!-- Root-level machine folders: the default ("main") badge or the
               "Set as default" button next to ⋮; Start lives in the menu. -->
          <template v-if="isMachineFolder(entry)">
            <span
              v-if="startingPath === entry.path"
              class="rounded border border-blue-600 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-widest text-blue-300"
            >starting…</span>
            <span
              v-if="defaultMachine === entry.name"
              class="rounded border border-amber-600 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-widest text-amber-300"
              title="Default machine — started by generic Start-machine buttons"
            >
              main
            </span>
            <BaseButton
              v-else
              variant="secondary"
              size="sm"
              :loading="settingMainPath === entry.path"
              :disabled="settingMainPath !== null"
              title="Make this the default machine (started by the generic Start-machine buttons)"
              :data-test="`machines-set-default-${entry.path}`"
              @click.stop="selectAsMain(entry)"
              @dblclick.stop
            >Set as default</BaseButton>
          </template>
          <BaseButton
            v-if="isBoardFile(entry)"
            variant="secondary"
            size="sm"
            :loading="uploadingPath === entry.path"
            :disabled="uploadingPath !== null"
            :title="entry.name === 'firmware.bin' ? 'Flash this firmware onto the Remora board' : 'Upload this config to the Remora board as config.txt'"
            :data-test="`machines-board-upload-${entry.path}`"
            @click.stop="uploadToBoard(entry)"
            @dblclick.stop
          >
            <Icon name="upload" class="mr-1" /> Upload to board
          </BaseButton>
          <span @click.stop @dblclick.stop>
            <ActionMenu :items="menuItems(entry)" :test-id="`machines-entry-${entry.path}`" @select="onMenu(entry, $event)" />
          </span>
        </div>
      </li>
    </ul>
    <div v-else class="flex-1 p-8 text-center text-sm text-gray-500">
      No machines yet. Generate one from a profile in the Profiles explorer, or drop files here.
    </div>

    <button type="button" class="sticky bottom-4 ml-auto mr-4 mb-4 h-12 w-12 rounded-full bg-blue-600 text-3xl text-white hover:bg-blue-500" title="Create file or folder" @click="createOpen = true">+</button>
    </div>

    <div v-if="createOpen" class="absolute inset-0 z-30 flex items-center justify-center bg-black/70 p-4" @click.self="createOpen = false">
      <form class="w-full max-w-sm space-y-4 rounded-lg border border-gray-600 bg-gray-800 p-4" @submit.prevent="onCreate">
        <h3 class="font-semibold text-gray-100">Create in {{ currentDirectory || 'machines' }}</h3>
        <div class="flex gap-4 text-sm">
          <label><input v-model="newEntryKind" type="radio" value="file" /> File</label>
          <label><input v-model="newEntryKind" type="radio" value="folder" /> Folder</label>
        </div>
        <BaseInput v-model="newEntryName" autofocus type="text" placeholder="Name" class="w-full font-mono" />
        <div class="flex justify-end gap-2">
          <BaseButton variant="secondary" @click="createOpen = false">Cancel</BaseButton>
          <BaseButton variant="primary" type="submit" :disabled="isBusy || !newEntryName.trim()">Create</BaseButton>
        </div>
      </form>
    </div>
  </BaseCard>
  <DragBin
    :visible="drag.dragging.value !== null"
    :active="drag.over.value === '__bin__'"
    @over="drag.onBinOver"
    @leave="drag.onDragLeave('__bin__')"
    @drop="drag.onBinDrop"
  />
  </FileDropZone>
</template>
