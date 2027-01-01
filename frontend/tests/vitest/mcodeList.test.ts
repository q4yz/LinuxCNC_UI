import { createApp } from "vue";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ list: vi.fn(), read: vi.fn(), write: vi.fn(), remove: vi.fn(), open: vi.fn() }));
vi.mock("../../src/facades/macrosFacade", () => ({ macrosFacade: mocks, default: mocks }));
vi.mock("../../src/helpers/openInEditor", () => ({ openInEditor: mocks.open }));
vi.mock("../../src/core/confirm", () => ({ useConfirm: async () => true, ModalButtonStyle: { DANGER: "danger" } }));

import McodeList from "../../src/components/macros/McodeList.vue";
import { CommandResult } from "../../src/entities/common/CommandResult";

const row = (name: string, read_only: boolean, has_default: boolean) => ({
  name, path: name, kind: "file", size_bytes: 1, modified: "2026-12-29T10:00:00Z",
  macro_name: name, macro_kind: "mcode", read_only, has_default,
});

let host: HTMLElement;
const button = (what: string, name: string) =>
  host.querySelector<HTMLButtonElement>(`[data-test="mcodes-${what}-${name}"]`);

beforeEach(() => {
  mocks.list.mockResolvedValue({ macros: [row("ams_load.ngc", true, true), row("M101", false, false)] });
  mocks.write.mockResolvedValue(CommandResult.success());
  mocks.remove.mockResolvedValue(CommandResult.success());
  mocks.read.mockResolvedValue("default text");
  host = document.createElement("div");
  const pinia = createPinia();
  setActivePinia(pinia);
  createApp(McodeList).use(pinia).mount(host);
});

it("a default is customized, then the default comes back", async () => {
  await vi.waitFor(() => expect(button("customize", "ams_load.ngc")).not.toBeNull());
  expect(button("remove", "ams_load.ngc")).toBeNull();
  expect(button("remove", "M101")?.textContent).toContain("Delete");

  button("open", "ams_load.ngc")?.click();
  expect(mocks.open).toHaveBeenLastCalledWith({ source: "m_codes", name: "ams_load.ngc", readOnly: true });

  button("customize", "ams_load.ngc")?.click();
  await vi.waitFor(() => expect(button("remove", "ams_load.ngc")?.textContent).toContain("Back to default"));
  expect(mocks.write).toHaveBeenCalledWith("ams_load.ngc", "default text", "mcode");
  expect(mocks.open).toHaveBeenLastCalledWith({ source: "m_codes", name: "ams_load.ngc" });

  button("remove", "ams_load.ngc")?.click();
  await vi.waitFor(() => expect(button("customize", "ams_load.ngc")).not.toBeNull());
  expect(mocks.remove).toHaveBeenCalledWith("ams_load.ngc", "mcode");
});
