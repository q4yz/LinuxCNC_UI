<script setup lang="ts">
import SettingInput from "./SettingInput.vue";
import type { NumberSetting } from "../types/NumberSetting";

defineProps<{ setting: NumberSetting }>();

// @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
const parseNumber = (raw: string) => (raw.trim() === "" ? undefined : Number(raw));
</script>

<template>
  <SettingInput
      :setting="setting"
      input-type="number"
      :parse="parseNumber"
      :min="setting.bounds.min"
      :max="setting.bounds.max"
      :step="setting.bounds.step"
  />
</template>
