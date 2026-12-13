import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";

import { agentConfirmationsFacade, type AgentConfirmation } from "../facades/agentConfirmationsFacade";
import { useConsoleStore } from "./console";
import { useAuthStore } from "./authStore";
import { createBackendTransport } from "../agent/backendTransport";
import { assistantFacade } from "../facades/assistantFacade";
import {
  agentTransport,
  onAgentTransport,
  setAgentTransport,
  contextFor,
  loadHistory,
  newMessage,
  saveHistory,
  type ChatMessage,
} from "../agent/agentChat";

/** How often the panel asks for the assistant's pending actions while
 * the assistant is in use: panel open, a reply streaming, or an action
 * waiting (ms). */
export const CONFIRMATION_POLL_MS = 2000;
/** The same while nobody uses the assistant: an external MCP client's
 * request still unfolds the panel, a few seconds later. */
export const CONFIRMATION_IDLE_POLL_MS = 15000;

/** The assistant chat panel: open state, the conversation, sending, and
 * the assistant's actions waiting for the operator's approval. */
export const useAgentStore = defineStore("agent", () => {
  const open = ref(false);
  const messages = ref<ChatMessage[]>(loadHistory());
  const busy = ref(false);
  /** Text typed but not sent yet (kept while the panel is folded). */
  const draft = ref("");
  /** Assistant messages arrived while the panel was closed. */
  const unread = ref(0);
  let abort: AbortController | null = null;
  /** The assistant's actions: pending ones, and the last decided. */
  const confirmations = ref<AgentConfirmation[]>([]);
  const pending = computed(() => confirmations.value.filter((c) => c.decision === "pending"));
  /** Ids being answered right now (buttons disabled). */
  const answering = ref<string[]>([]);
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let polling = false;
  const seen = new Set<string>();

  // Reactive view of the (module-level) transport.
  const transport = ref(agentTransport());
  onAgentTransport((next) => (transport.value = next));
  const transportName = computed(() => transport.value.name);
  const connected = computed(() => transport.value.connected);

  /** Install the in-app assistant when an API key is set (or remove it). */
  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  async function refreshTransport(): Promise<void> {
    try {
      const config = await assistantFacade.config();
      if (!config.configured) {
        setAgentTransport(null);
        return;
      }
      const label = config.models.find((m) => m.id === config.model)?.label.replace(/\s*\(.*\)$/, "") ?? config.model;
      if (transport.value.name !== `Claude (${label})`) setAgentTransport(createBackendTransport(label));
    } catch {
      // system service unreachable: keep what we have
    }
  }

  watch(messages, (next) => saveHistory(next), { deep: true });
  watch(open, (isOpen) => {
    if (isOpen) unread.value = 0;
  });

  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  function toggle(next?: boolean): void {
    open.value = next ?? !open.value;
  }

  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  async function send(text: string = draft.value): Promise<void> {
    const content = text.trim();
    if (!content || busy.value) return;
    draft.value = "";
    messages.value.push(newMessage("user", content));
    const reply = newMessage("assistant", "");
    messages.value.push(reply);
    const index = messages.value.length - 1;
    // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
    const update = (patch: Partial<ChatMessage>) => {
      messages.value[index] = { ...messages.value[index], ...patch };
    };
    busy.value = true;
    abort = new AbortController();
    try {
      const history = contextFor(messages.value.slice(0, -1));
      const answer = await agentTransport().send(history, (partial) => update({ text: partial }), abort.signal);
      update({ text: answer.text });
    } catch (err) {
      const aborted = abort?.signal.aborted;
      update({ text: aborted ? "Stopped." : `The assistant failed: ${err instanceof Error ? err.message : String(err)}`, error: true });
    } finally {
      busy.value = false;
      abort = null;
      if (!open.value) unread.value += 1;
    }
  }

  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  function stop(): void {
    abort?.abort();
  }

  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  function clear(): void {
    if (busy.value) stop();
    messages.value = [];
    agentTransport().reset?.();
  }

  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  async function refreshConfirmations(): Promise<void> {
    // only who may answer them sees them (#131): a viewer would get 403s
    if (!useAuthStore().can("agent.approve")) {
      confirmations.value = [];
      return;
    }
    try {
      confirmations.value = await agentConfirmationsFacade.list();
    } catch {
      return; // system service unreachable: keep the last list
    }
    // A new request unfolds the panel: the operator must see it.
    const fresh = pending.value.filter((c) => !seen.has(c.id));
    fresh.forEach((c) => seen.add(c.id));
    if (fresh.length > 0) open.value = true;
  }

  /** Fast while the assistant is in use, slow otherwise (§4: a 2 s poll
   * from every open browser tab, all day, kept the CB1 busy). */
  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  function confirmationPollMs(): number {
    return open.value || busy.value || pending.value.length > 0 ? CONFIRMATION_POLL_MS : CONFIRMATION_IDLE_POLL_MS;
  }

  // Opening the panel asks at once instead of after the idle interval.
  watch(open, (isOpen) => {
    if (isOpen && polling) void pollTick();
  });

  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  async function pollTick(): Promise<void> {
    if (pollTimer !== null) clearTimeout(pollTimer);
    pollTimer = null;
    // A hidden tab asks nothing; it catches up when shown again.
    if (typeof document === "undefined" || !document.hidden) await refreshConfirmations();
    if (polling && pollTimer === null) pollTimer = setTimeout(() => void pollTick(), confirmationPollMs());
  }

  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  function startPolling(): void {
    if (polling) return;
    polling = true;
    void pollTick();
  }

  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  function stopPolling(): void {
    polling = false;
    if (pollTimer !== null) clearTimeout(pollTimer);
    pollTimer = null;
  }

  // @intent:INT-0095 The assistant panel talks to the system service's assistant and shows its approvals
  async function answer(id: string, approve: boolean, reason = ""): Promise<void> {
    if (answering.value.includes(id)) return;
    answering.value = [...answering.value, id];
    const item = confirmations.value.find((c) => c.id === id);
    try {
      const result = approve ? await agentConfirmationsFacade.approve(id, reason) : await agentConfirmationsFacade.deny(id, reason);
      const what = item ? `${item.summary} (${item.method} ${item.path})` : id;
      const console = useConsoleStore();
      if (result.ok) console.info(`Assistant: ${approve ? "approved" : "denied"} ${what}`);
      else console.error(`Assistant: could not ${approve ? "approve" : "deny"} ${what}: ${result.failureReason ?? ""}`);
      await refreshConfirmations();
    } finally {
      answering.value = answering.value.filter((x) => x !== id);
    }
  }

  return {
    open, messages, busy, draft, unread, transportName, connected, toggle, send, stop, clear, refreshTransport,
    confirmations, pending, answering, refreshConfirmations, startPolling, stopPolling,
    approve: (id: string) => answer(id, true),
    deny: (id: string, reason = "") => answer(id, false, reason),
  };
});
