<script setup lang="ts">
// Slicer API keys (OctoPrint upload): one per slicer / computer. A key
// acts as this account, survives a password change and "log out on every
// device", and is shown only when it is made (stored as a hash). Revoke
// it here.
import { onMounted, ref } from "vue";

import BaseButton from "../../ui/BaseButton.vue";
import BaseInput from "../../ui/BaseInput.vue";
import { authFacade } from "../../facades/authFacade";
import { useConsoleStore } from "../../stores/console";

const emit = defineEmits<{ (e: "close"): void }>();
const consoleStore = useConsoleStore();

interface KeyRow { id: number; label: string; prefix: string; created_at: number; last_used?: number | null }

const keys = ref<KeyRow[]>([]);
const label = ref("");
const created = ref<string | null>(null);
const busy = ref(false);
const error = ref("");

// @intent:INT-0094 The client keeps the session token and hides what the role may not open
async function load(): Promise<void> {
  try {
    keys.value = (await authFacade.listApiKeys()).keys as KeyRow[];
    error.value = "";
  } catch (err: unknown) {
    error.value = err instanceof Error ? err.message : String(err);
  }
}

// @intent:INT-0094 The client keeps the session token and hides what the role may not open
async function create(): Promise<void> {
  busy.value = true;
  try {
    const answer = await authFacade.createApiKey(label.value.trim() || "slicer");
    created.value = answer.key;
    label.value = "";
    await load();
  } catch (err: unknown) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
  }
}

// @intent:INT-0094 The client keeps the session token and hides what the role may not open
async function copy(): Promise<void> {
  if (!created.value) return;
  try {
    await navigator.clipboard.writeText(created.value);
    consoleStore.success("API key copied: paste it as the slicer's OctoPrint API key");
  } catch {
    window.prompt("API key for the slicer (OctoPrint API key):", created.value);
  }
}

// @intent:INT-0094 The client keeps the session token and hides what the role may not open
async function revoke(row: KeyRow): Promise<void> {
  if (!window.confirm(`Revoke the API key "${row.label}" (${row.prefix}…)? A slicer using it can no longer upload.`)) return;
  try {
    await authFacade.deleteApiKey(row.id);
    await load();
  } catch (err: unknown) {
    error.value = err instanceof Error ? err.message : String(err);
  }
}

// @intent:INT-0094 The client keeps the session token and hides what the role may not open
const when = (t?: number | null) => (t ? new Date(t * 1000).toLocaleString() : "never");

onMounted(load);
</script>

<template>
  <div class="fixed inset-0 z-[90] flex items-center justify-center bg-black/70 p-4" @click.self="emit('close')">
    <div class="w-full max-w-md space-y-3 rounded-xl border border-gray-700 bg-gray-900 p-5" data-testid="api-keys-dialog">
      <h2 class="text-lg font-bold text-gray-100">Slicer API keys</h2>
      <p class="text-xs text-gray-400">
        Paste a key as the slicer's <b>OctoPrint API key</b>. It uploads as you, keeps working after a
        password change, and is shown only once — make one per slicer, revoke it here.
      </p>

      <div v-if="created" class="space-y-2 rounded border border-emerald-700 bg-emerald-950/40 p-3" data-testid="api-key-new">
        <div class="text-xs text-emerald-300">New key — copy it now, it is not shown again:</div>
        <code class="block break-all font-mono text-xs text-gray-100">{{ created }}</code>
        <BaseButton size="sm" variant="success" @click="copy">Copy</BaseButton>
      </div>

      <ul class="space-y-1 text-sm" data-testid="api-key-list">
        <li v-if="!keys.length" class="text-xs text-gray-500">No keys yet.</li>
        <li v-for="row in keys" :key="row.id" class="flex items-center justify-between gap-2 rounded bg-gray-800/60 px-3 py-2">
          <div class="min-w-0">
            <div class="truncate text-gray-100">{{ row.label }} <span class="font-mono text-xs text-gray-500">{{ row.prefix }}…</span></div>
            <div class="text-[11px] text-gray-500">made {{ when(row.created_at) }} · last used {{ when(row.last_used) }}</div>
          </div>
          <button type="button" class="text-xs text-red-300 hover:underline" @click="revoke(row)">Revoke</button>
        </li>
      </ul>

      <div class="flex gap-2">
        <BaseInput v-model="label" class="flex-1" placeholder="What for, e.g. OrcaSlicer on the laptop" data-testid="api-key-label" />
        <BaseButton :loading="busy" @click="create">New key</BaseButton>
      </div>
      <p v-if="error" class="text-xs text-red-300">{{ error }}</p>
      <div class="flex justify-end">
        <BaseButton variant="secondary" @click="emit('close')">Close</BaseButton>
      </div>
    </div>
  </div>
</template>
