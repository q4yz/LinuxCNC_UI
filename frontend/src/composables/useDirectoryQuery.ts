// Keeps a file explorer's open directory in the URL.

import { computed, type WritableComputedRef } from "vue";
import { useRoute, useRouter } from "vue-router";

// @intent:INT-0427 Keeps a file explorer's open directory in the URL
export function useDirectoryQuery(key: string): WritableComputedRef<string> {
  const route = useRoute();
  const router = useRouter();

  return computed<string>({
    get() {
      const raw = route.query[key];
      return typeof raw === "string" ? raw : "";
    },
    set(next) {
      const query = { ...route.query };
      // The root folder is the default — leave it out so a plain
      // `/config` URL stays clean.
      if (next) query[key] = next;
      else delete query[key];
      // `replace`: browsing folders refines where you are rather than
      // stacking a history entry per click, so Close/back still returns
      // to the page you came from — with this folder restored.
      void router.replace({ query });
    },
  });
}
