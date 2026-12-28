// Live print tuning: the Z offset (babystepping), flow (M221), pressure
// advance, excluded objects and the slicer's progress (M73).
import { computed, ref } from "vue";

import { describeErrorOr } from "../core/error-format";
import { printTuningFacade, type PrintTuningState } from "../facades/printTuningFacade";
import { useBaseThreadStore } from "../stores/baseThread";
import { useConsoleStore } from "../stores/console";

const busy = ref(false);

// @intent:INT-0433 Live print tuning
export function usePrintTuning() {
  const store = useBaseThreadStore();
  const state = computed<PrintTuningState | null>(() => store.printTuning);

  // @intent:INT-0433 Live print tuning
  async function run(what: string, action: () => Promise<PrintTuningState>): Promise<void> {
    busy.value = true;
    try {
      store.applyPrintTuning(await action());
    } catch (error) {
      useConsoleStore().error(`${what}: ${describeErrorOr(error)}`);
    } finally {
      busy.value = false;
    }
  }

  return {
    state,
    busy,
    adjustZ: (delta: number) => run("Z offset", () => printTuningFacade.adjustZ(delta)),
    resetZ: () => run("Z offset", () => printTuningFacade.setZ(0)),
    setFlow: (percent: number) => run("Flow", () => printTuningFacade.setFlow(percent)),
    setPressureAdvance: (k: number) => run("Pressure advance", () => printTuningFacade.setPressureAdvance(k)),
    exclude: (index: number, excluded: boolean) => run("Exclude object", () => printTuningFacade.exclude(index, excluded)),
  };
}
