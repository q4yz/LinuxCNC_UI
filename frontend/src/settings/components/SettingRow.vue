<script setup lang="ts">
// One row of the generated Settings view: label, help text, the
// setting's own editor (``setting.component``) and a reset-to-default
// button. Critical settings are read fresh every time the row mounts —
// they are never trusted from the session cache.
//
// Who changes what: the admin's values are the shared set (viewers and
// the agent see only those); a user's changes are their own, and their
// "reset" brings back the admin's value. Machine-wide settings (read by
// the backends) only an admin changes.
import { computed, onMounted } from "vue";
import type { BaseSetting } from "../core/BaseSetting";
import { useAuthStore } from "../../stores/authStore";
import HelpTooltip from "../../ui/HelpTooltip.vue";

const props = defineProps<{ setting: BaseSetting<unknown> }>();
const auth = useAuthStore();

const isAdmin = computed(() => auth.can("config.write"));
const canWrite = computed(() => auth.can("settings.write"));
/** This login may change the setting. */
const editable = computed(() => canWrite.value && (isAdmin.value || !props.setting.isMachine));
/** A user's own value (a reset brings back the admin's). */
const personal = computed(() => !isAdmin.value && props.setting.isPersonal);
const showReset = computed(() => editable.value && (isAdmin.value ? props.setting.isStored : personal.value));
const resetLabel = computed(() => (personal.value ? "use the admin's" : "reset"));
const resetTitle = computed(() =>
  personal.value ? "Drop your own value — the admin's applies again" : `Reset to default (${JSON.stringify(props.setting.defaultValue)})`,
);
const readOnlyNote = computed(() => {
  if (editable.value) return "";
  return canWrite.value ? "Set by the admin for everyone" : "Log in to change it";
});

onMounted(() => {
  if (props.setting.critical) void props.setting.load();
});
</script>

<template>
  <div
      class="flex gap-3"
      :class="setting.wide ? 'flex-col py-2.5' : 'flex-wrap items-center justify-between py-2'"
  >
    <div class="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
      <span class="text-sm font-medium text-gray-200">{{ setting.label }}</span>
      <HelpTooltip
          v-if="setting.description"
          :text="setting.description"
          :label="`About ${setting.label}`"
      />
      <span
          v-if="setting.critical"
          class="rounded border border-amber-700/80 px-1 text-[10px] uppercase tracking-wider text-amber-300"
          title="Read fresh from the backend every time — other parts of the system depend on it"
      >live</span>
      <span
          v-if="personal"
          class="rounded border border-sky-700/80 px-1 text-[10px] uppercase tracking-wider text-sky-300"
          title="Your own value — the others still see the admin's"
          :data-testid="`setting-personal-${setting.key}`"
      >yours</span>
      <span
          v-else-if="isAdmin && setting.isStored"
          class="rounded border border-gray-600 px-1 text-[10px] uppercase tracking-wider text-gray-400"
          title="Your values are the shared set: viewers and the agent see them, users start from them"
      >shared</span>
      <span
          v-if="readOnlyNote"
          class="rounded border border-amber-700/60 px-1 text-[10px] text-amber-300/80"
          :title="readOnlyNote"
          :data-testid="`setting-readonly-${setting.key}`"
      >read-only</span>
    </div>
    <!-- a big editor: below the label, the reset under it -->
    <div v-if="setting.wide" class="flex w-full flex-col items-stretch gap-2">
      <fieldset :disabled="!editable" class="contents" :class="editable ? '' : 'opacity-60'">
        <component :is="setting.component" :setting="setting" />
      </fieldset>
      <button
          v-if="showReset"
          type="button"
          class="self-start text-xs text-gray-400 hover:text-gray-200 underline"
          :title="resetTitle"
          :data-testid="`setting-reset-${setting.key}`"
          @click="setting.reset()"
      >{{ resetLabel }}</button>
    </div>
    <!-- three columns, the same widths in every row: value | unit | reset -->
    <div
        v-else
        class="ml-auto grid grid-cols-[auto_3rem_6rem] items-center gap-x-3"
        :data-testid="`setting-columns-${setting.key}`"
    >
      <fieldset :disabled="!editable" class="justify-self-end" :class="editable ? '' : 'opacity-60'">
        <component :is="setting.component" :setting="setting" />
      </fieldset>
      <span class="text-xs text-gray-400">{{ setting.unit }}</span>
      <span>
        <button
            v-if="showReset"
            type="button"
            class="whitespace-nowrap text-xs text-gray-400 hover:text-gray-200 underline"
            :title="resetTitle"
            :data-testid="`setting-reset-${setting.key}`"
            @click="setting.reset()"
        >{{ resetLabel }}</button>
      </span>
    </div>
  </div>
</template>
