import { createApp, nextTick } from "vue";
import { createPinia, setActivePinia } from "pinia";
import { expect, it, vi } from "vitest";
import AmsPanel from "../../src/components/filament/AmsPanel.vue";
import type { AmsState } from "../../src/facades/amsFacade";
import useBaseThreadStore from "../../src/stores/baseThread";
import { INTERP_STATE, TASK_MODE, TASK_STATE, useMachineStore } from "../../src/stores/stateFacade";
import { useAuthStore } from "../../src/stores/authStore";

it("an unknown loaded slot: no load or unload, and the card asks for the slot", async () => {
  const pinia = createPinia();
  setActivePinia(pinia);
  useAuthStore().can = () => true;
  const show = async (current: number, interp: number = INTERP_STATE.IDLE) => {
    useMachineStore().updateStatus({
      connectionStatus: "connected",
      status: { task_state: TASK_STATE.ON, estop: 0, task_mode: TASK_MODE.MDI, interp_state: interp, file: "" },
    });
    const host = document.createElement("div");
    const app = createApp(AmsPanel).use(pinia);
    useBaseThreadStore().applyAms({
      configured: true, slot_count: 1, connected: true, enabled: true, current_slot: current,
      slots: [{ index: 0, status: "ready" }], last_error: "",
    } as unknown as AmsState);
    app.mount(host);
    await vi.waitFor(() => expect(host.querySelector("[data-test=basecard-skeleton]")).toBeNull());
    await nextTick();
    const button = (id: string) => host.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`);
    const seen = {
      load: button("ams-load-0")?.disabled, unload: button("ams-unload")?.disabled,
      hint: button("ams-unload")?.title, asks: !!host.querySelector('[data-testid="ams-correction"]'),
    };
    app.unmount();
    return seen;
  };
  expect(await show(-2)).toEqual({ load: true, unload: true, hint: "Say which slot is loaded first", asks: true });
  expect(await show(-1)).toMatchObject({ load: false, unload: true, asks: false });
  expect(await show(0)).toMatchObject({ unload: false, asks: false });
  // the change itself says "unknown" while filament moves
  expect(await show(-2, INTERP_STATE.WAITING)).toMatchObject({ unload: true, asks: false });
});
