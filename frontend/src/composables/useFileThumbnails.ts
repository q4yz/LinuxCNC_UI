// Reactive per-filename thumbnail cache for the G-code file list.

import { ref } from "vue";

import { fetchFileThumbnail, type FileThumbnail } from "../helpers/fileThumbnails";

const EMPTY: FileThumbnail = { dataUrl: null, width: null, height: null };

// @intent:INT-0429 Reactive per-filename thumbnail cache for the G-code file list
export function useFileThumbnails() {
  const thumbnails = ref<Record<string, FileThumbnail>>({});

  // @intent:INT-0429 Reactive per-filename thumbnail cache for the G-code file list
  async function ensure(filename: string): Promise<void> {
    if (thumbnails.value[filename]) return;
    // Placeholder so repeat calls don't refetch while in flight.
    thumbnails.value[filename] = EMPTY;
    thumbnails.value[filename] = await fetchFileThumbnail(filename);
  }

  return { thumbnails, ensure };
}

export default useFileThumbnails;
