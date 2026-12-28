// Drag & drop for the explorers (G-code files, Machines, Profiles): drag a
// row onto a folder (or a breadcrumb / "up" — out of the open folder) to
// move it, onto the bin (``DragBin``) to delete it.

import { ref } from "vue";
import { ENTRY_DRAG_TYPE, dropDestination } from "../components/machineconfig/entryDrag";

export interface EntryDragOptions {
  move: (source: string, destination: string) => Promise<void> | void;
  remove: (path: string) => Promise<void> | void;
}

// @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
export function useEntryDragDrop(options: EntryDragOptions) {
  /** The path being dragged, ``null`` when no drag runs. */
  const dragging = ref<string | null>(null);
  /** The folder (or "__bin__") under the pointer. */
  const over = ref<string | null>(null);

  // @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
  function onDragStart(path: string, event: DragEvent) {
    dragging.value = path;
    event.dataTransfer?.setData(ENTRY_DRAG_TYPE, path);
    event.dataTransfer?.setData("text/plain", path);
    if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
  }

  // @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
  function onDragEnd() {
    dragging.value = null;
    over.value = null;
  }

  // @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
  function isEntryDrag(event: DragEvent): boolean {
    return Array.from(event.dataTransfer?.types ?? []).includes(ENTRY_DRAG_TYPE);
  }

  /** ``targetDir``: a folder path, "" for the root. */
  // @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
  function canDrop(targetDir: string): boolean {
    return dragging.value !== null && dropDestination(dragging.value, targetDir) !== null;
  }

  // @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
  function onDragOver(targetDir: string, event: DragEvent) {
    if (!isEntryDrag(event) || !canDrop(targetDir)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    over.value = targetDir;
  }

  // @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
  function onDragLeave(targetDir: string) {
    if (over.value === targetDir) over.value = null;
  }

  // @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
  async function onDrop(targetDir: string, event: DragEvent) {
    if (!isEntryDrag(event)) return;
    event.preventDefault();
    const source = event.dataTransfer?.getData(ENTRY_DRAG_TYPE) || dragging.value;
    onDragEnd();
    if (!source) return;
    const destination = dropDestination(source, targetDir);
    if (destination) await options.move(source, destination);
  }

  // @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
  function onBinOver(event: DragEvent) {
    if (!isEntryDrag(event)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    over.value = "__bin__";
  }

  // @intent:INT-0428 Drag & drop for the explorers (G-code files, Machines, Profiles)
  async function onBinDrop(event: DragEvent) {
    if (!isEntryDrag(event)) return;
    event.preventDefault();
    const source = event.dataTransfer?.getData(ENTRY_DRAG_TYPE) || dragging.value;
    onDragEnd();
    if (source) await options.remove(source);
  }

  return { dragging, over, onDragStart, onDragEnd, onDragOver, onDragLeave, onDrop, onBinOver, onBinDrop, canDrop };
}
