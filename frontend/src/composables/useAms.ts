// The AMS's state for every card that shows it: part of the 1 Hz
// base-thread snapshot (``ams``, no endpoint of its own to poll), one shared
// ``busy`` flag while a command is on the wire, and toast-on-error feedback.
import { computed, ref } from "vue";

import { useBaseThreadStore } from "../stores/baseThread";
import { useConsoleStore } from "../stores/console";
import { amsFacade, type AmsMaterial, type AmsState } from "../facades/amsFacade";
import { describeErrorOr } from "../core/error-format";

const busy = ref(false);

// @intent:INT-0091 Shared card state and behaviours live in composables over the stores
export function useAms() {
  const store = useBaseThreadStore();
  const state = computed<AmsState | null>(() => store.ams);

  // @intent:INT-0091 Shared card state and behaviours live in composables over the stores
  async function run(what: string, action: () => Promise<AmsState>): Promise<boolean> {
    busy.value = true;
    try {
      store.applyAms(await action());
      return true;
    } catch (error) {
      useConsoleStore().error(`AMS ${what}: ${describeErrorOr(error)}`, { popup: true });
      return false;
    } finally {
      busy.value = false;
    }
  }

  return {
    state,
    busy,
    /** Load slot 0-3 (M640 through MDI). */
    load: (slot: number) => run(`load T${slot}`, () => amsFacade.change(slot)),
    unload: () => run("unload", () => amsFacade.change(-1)),
    feed: (index: number, length: number, speed: number) =>
      run(`feed T${index}`, () => amsFacade.feed(index, length, speed)),
    unwind: (index: number, length: number, speed: number) =>
      run(`wind back T${index}`, () => amsFacade.unwind(index, length, speed)),
    setCurrent: (slot: number) => run("set the loaded slot", () => amsFacade.setCurrent(slot)),
    setMaterial: (index: number, material: AmsMaterial | null) =>
      run(`set the filament of T${index}`, () => amsFacade.setMaterial(index, material)),
  };
}
