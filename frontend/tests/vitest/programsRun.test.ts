import { createPinia, setActivePinia } from "pinia";
import { createApp, h, nextTick, ref } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";
import { expect, it, vi } from "vitest";
import FileManager from "../../src/components/FileManager.vue";
import { FileEntry } from "../../src/entities/files";
import { CommandResult } from "../../src/entities/common/CommandResult";
import { progressFacade } from "../../src/facades/progressFacade";
import { INTERP_STATE, TASK_STATE, useMachineStore } from "../../src/stores/stateFacade";

const listFiles = vi.hoisted(() => vi.fn());
vi.mock("../../src/facades/filesFacade", () => ({ filesFacade: { listFiles } }));
vi.mock("../../src/composables/useMachineOnline", () => ({ useMachineOnline: () => ({ isMachineOnline: ref(true) }) }));
vi.mock("../../src/composables/useFileThumbnails", () => ({
  useFileThumbnails: () => ({ thumbnails: ref({}), ensure: vi.fn() }),
}));

it("Run starts the loaded program, only from its own row and only when it can start", async () => {
  const entry = (name: string) => new FileEntry({ name, path: name, sizeBytes: 1, modified: "2026-01-01T00:00:00Z" });
  listFiles.mockResolvedValue([entry("a.ngc"), entry("b.ngc")]);
  const run = vi.spyOn(progressFacade, "runProgram").mockResolvedValue(CommandResult.success({ commandId: "run" }));
  const pinia = createPinia();
  setActivePinia(pinia);
  const machine = useMachineStore();
  machine.connectionStatus = "connected";
  Object.assign(machine.status, {
    task_state: TASK_STATE.ON, estop: 0, interp_state: INTERP_STATE.IDLE, file: "/home/cnc/nc_files/a.ngc",
  });
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/", component: FileManager }] });
  const host = document.createElement("div");
  const app = createApp({ render: () => h(FileManager) }).use(pinia).use(router);
  app.mount(host);
  const button = (file: string) => host.querySelector<HTMLButtonElement>(`[data-test="file-row-run-${file}"]`);
  await vi.waitFor(() => expect(button("a.ngc")).not.toBeNull());
  expect(button("b.ngc")).toBeNull();

  button("a.ngc")?.click();
  await vi.waitFor(() => expect(run).toHaveBeenCalledTimes(1));

  machine.status.task_state = TASK_STATE.OFF;
  await nextTick();
  expect(button("a.ngc")?.disabled).toBe(true);
  app.unmount();
});
