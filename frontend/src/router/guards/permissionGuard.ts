// Tabs only some roles may open (#131): a route's ``meta.permission``
// (``core/permissions.py``; Config and Debug are admin-only).
import type { RouteLocationNormalized, Router } from "vue-router";

import { useAuthStore } from "../../stores/authStore";

/** The permission a route needs, or ``undefined``. */
// @intent:INT-0498 Tabs only some roles may open (#131)
export function routePermission(route: Pick<RouteLocationNormalized, "meta">): string | undefined {
  const value = route.meta?.permission;
  return typeof value === "string" ? value : undefined;
}

/** May the current login open a tab that needs ``permission``? Unknown
 * yet (no answer from the backend): no — the tab appears once it knows. */
// @intent:INT-0498 Tabs only some roles may open (#131)
export function mayOpen(permission: string | undefined): boolean {
  if (!permission) return true;
  const auth = useAuthStore();
  return auth.me !== null && auth.can(permission);
}

// @intent:INT-0498 Tabs only some roles may open (#131)
export function installPermissionGuard(router: Router): void {
  router.beforeEach(async (to) => {
    const permission = routePermission(to);
    if (!permission) return true;
    const auth = useAuthStore();
    if (auth.me === null) await auth.refresh();
    return mayOpen(permission) ? true : { name: "dashboard" };
  });
}
