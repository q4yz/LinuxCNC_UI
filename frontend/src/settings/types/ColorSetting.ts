import { defineAsyncComponent, type Component } from "vue";
import { BaseSetting, type SettingOptions } from "../core/BaseSetting";

// Lazy: the editor .vue is only loaded when the Settings view renders it.
const SettingColor = defineAsyncComponent(() => import("../components/SettingColor.vue"));

const HEX = /^#[0-9a-f]{6}$/;

export interface ColorPreset {
  value: string;
  label: string;
}

/** One colour (``#rrggbb``, lower case): a few presets, or any other. */
export class ColorSetting extends BaseSetting<string> {
  constructor(
    category: string,
    label: string,
    key: string,
    defaultValue: string,
    presets: ColorPreset[],
    options: SettingOptions = {},
  ) {
    super(category, label, key, defaultValue, { ...options, config: { presets } });
  }

  get type(): string {
    return "color";
  }

  get component(): Component {
    return SettingColor;
  }

  get presets(): ColorPreset[] {
    return (this.config.presets as ColorPreset[]) ?? [];
  }

  // @intent:INT-0574 ColorSetting
  validate(raw: unknown): string | undefined {
    const hex = typeof raw === "string" ? raw.toLowerCase() : "";
    return HEX.test(hex) ? hex : undefined;
  }
}
