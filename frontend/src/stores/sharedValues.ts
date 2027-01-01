// stores/sharedValues.ts
// Operator UI values every client shows the same (#128): the sliders
// that steer only the browser (jog speed, the extruder's jog speed and
// distance) and so have no machine pin to read back.
import { defineStore } from "pinia";
import { ref } from "vue";

export type SharedValue = number | string | boolean | null;

type Sender = (key: string, value: SharedValue) => void;
// The transport (``servoThreadFacade`` registers itself): the store
// does not know the WebSocket, and tests plug in their own.
let sender: Sender | null = null;
// @intent:INT-0537 stores/sharedValues.ts Operator UI values every client shows the same
export function setSharedValueSender(next: Sender | null): void {
  sender = next;
}

export const useSharedValuesStore = defineStore("sharedValues", () => {
  const values = ref<Record<string, SharedValue>>({});

  // @intent:INT-0537 stores/sharedValues.ts Operator UI values every client shows the same
  function apply(key: string, value: SharedValue): void {
    values.value = { ...values.value, [key]: value };
  }

  // @intent:INT-0537 stores/sharedValues.ts Operator UI values every client shows the same
  function replaceAll(next: Record<string, SharedValue>): void {
    values.value = { ...next };
  }

  /** Set locally (optimistic; the backend's echo confirms) and send to every client. */
  // @intent:INT-0537 stores/sharedValues.ts Operator UI values every client shows the same
  function publish(key: string, value: SharedValue): void {
    apply(key, value);
    sender?.(key, value);
  }

  return { values, apply, replaceAll, publish };
});
