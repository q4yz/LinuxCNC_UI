import { defineAsyncComponent, type Component } from "vue";
import { normaliseParts, type MachinePart } from "../../helpers/machineParts";
import { BaseSetting, type SettingOptions } from "../core/BaseSetting";

// Lazy: the editor .vue is only loaded when the Settings view renders it.
const SettingMachineParts = defineAsyncComponent(() => import("../components/SettingMachineParts.vue"));

/** The machine's parts in the 3D viewer: their models and what moves them. */
export class MachinePartsSetting extends BaseSetting<MachinePart[]> {
  constructor(category: string, label: string, key: string, options: SettingOptions = {}) {
    super(category, label, key, [], options);
  }

  get type(): string {
    return "machine-parts";
  }

  get component(): Component {
    return SettingMachineParts;
  }

  get wide(): boolean {
    return true;
  }

  // @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
  validate(raw: unknown): MachinePart[] | undefined {
    return Array.isArray(raw) ? normaliseParts(raw) : undefined;
  }
}
