import { createApp, h, nextTick } from "vue";
import { createPinia, setActivePinia } from "pinia";
import { expect, it, vi } from "vitest";
import DroPanel from "../../src/components/machine/DroPanel.vue";
import ProbingPanel from "../../src/components/probing/ProbingPanel.vue";
import { useMachineStore } from "../../src/stores/machine";

it("the DRO and Probing show and switch the same work coordinate system", async () => {
  const pinia = createPinia();
  setActivePinia(pinia);
  const store = useMachineStore();
  const change = vi.spyOn(store, "setCoordinateSystem").mockResolvedValue(undefined as never);
  const host = document.createElement("div");
  const app = createApp({ render: () => [h(DroPanel), h(ProbingPanel)] }).use(pinia);
  app.mount(host);
  const selects = () => Array.from(host.querySelectorAll<HTMLSelectElement>("[data-test=wcs-select]"));
  await vi.waitFor(() => expect(selects()).toHaveLength(2));
  const shown = () => selects().map((s) => s.selectedOptions[0]?.textContent?.trim());
  expect(shown()).toEqual(["—", "—"]);

  store.status.g5xIndex = 2;
  await nextTick();
  expect(shown()).toEqual(["G55", "G55"]);

  const probing = selects()[1];
  probing.selectedIndex = Array.from(probing.options).findIndex((o) => o.textContent?.trim() === "G57");
  probing.dispatchEvent(new Event("change"));
  expect(change).toHaveBeenCalledWith("G57");
  store.status.g5xIndex = 4;
  await nextTick();
  expect(shown()).toEqual(["G57", "G57"]);
  app.unmount();
});
