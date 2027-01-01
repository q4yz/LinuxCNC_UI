import { ref, watch, type Ref } from "vue";

/** An on/off choice kept in this browser under ``key``. */
// @intent:INT-0570 An on/off choice kept in this browser
export function useStoredFlag(key: string, fallback: boolean): Ref<boolean> {
  const flag = ref(fallback);
  try {
    const stored = localStorage.getItem(key);
    if (stored !== null) flag.value = stored === "1";
  } catch { /* private mode: not remembered */ }
  watch(flag, (on) => {
    try { localStorage.setItem(key, on ? "1" : "0"); } catch { /* private mode */ }
  });
  return flag;
}
