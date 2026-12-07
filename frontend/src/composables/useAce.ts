// The ACE Pro's state for every card that shows it: part of the 1 Hz
// base-thread snapshot (``ace``, no endpoint of its own to poll), one shared
// state. An action's answer is shown at once, without waiting for the
// next snapshot. Actions report failures to the console.
import { computed, ref } from "vue";

import { describeErrorOr } from "../core/error-format";
import { aceFacade, type AceState } from "../facades/aceFacade";
import { useBaseThreadStore } from "../stores/baseThread";
import { useConsoleStore } from "../stores/console";

const busy = ref(false);

// @intent:INT-0091 Composables share one reactive state per concern across cards
export function useAce() {
  const store = useBaseThreadStore();
  const state = computed<AceState | null>(() => store.ace);

  // @intent:INT-0091 Composables share one reactive state per concern across cards
  async function run(what: string, action: () => Promise<AceState>): Promise<boolean> {
    busy.value = true;
    try {
      store.applyAce(await action());
      return true;
    } catch (error) {
      useConsoleStore().error(`ACE ${what}: ${describeErrorOr(error)}`, { popup: true });
      return false;
    } finally {
      busy.value = false;
    }
  }

  return {
    state,
    busy,
    load: (slot: number) => run(`load T${slot}`, () => aceFacade.change(slot)),
    unload: () => run("unload", () => aceFacade.change(-1)),
    feed: (index: number, length: number, speed: number) =>
      run(`feed T${index}`, () => aceFacade.feed(index, length, speed)),
    unwind: (index: number, length: number, speed: number) =>
      run(`wind back T${index}`, () => aceFacade.unwind(index, length, speed)),
    startDrying: (temp: number, minutes: number) => run("drying", () => aceFacade.startDrying(temp, minutes)),
    stopDrying: () => run("stop drying", () => aceFacade.stopDrying()),
    setCurrent: (slot: number) => run("set the loaded slot", () => aceFacade.setCurrent(slot)),
  };
}
