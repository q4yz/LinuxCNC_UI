// Logging for the settings core.

import { getActivePinia } from "pinia";
import { useConsoleStore } from "../../stores/console";

type Level = "debug" | "info" | "success" | "warning" | "error";

const BROWSER: Record<Level, (msg: string) => void> = {
  debug: (m) => console.debug(m),
  info: (m) => console.info(m),
  success: (m) => console.info(m),
  warning: (m) => console.warn(m),
  error: (m) => console.error(m),
};

// @intent:INT-0513 Logging for the settings core
export function settingsLog(level: Level, message: string, popup = false): void {
  if (!getActivePinia()) {
    BROWSER[level](message);
    return;
  }
  const consoleStore = useConsoleStore();
  if (level === "debug") consoleStore.debug(message);
  else consoleStore[level](message, popup ? { popup: true } : undefined);
}
