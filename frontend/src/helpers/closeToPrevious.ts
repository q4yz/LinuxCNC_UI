// How a full-screen editor gets out of the way when it's closed.

import type { Router } from "vue-router";

// @intent:INT-0479 How a full-screen editor gets out of the way when it's closed
export function closeToPrevious(router: Router, fallbackName: string): void {
  const previous = (window.history.state as { back?: string | null } | null)?.back;
  if (previous) {
    router.back();
    return;
  }
  router
    .push({ name: fallbackName })
    .catch((err) => console.error("Router error on close:", err));
}
