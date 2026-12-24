import { createApp, nextTick } from "vue";
import { createPinia, setActivePinia } from "pinia";
import { expect, it, vi } from "vitest";
import IoPanel from "../../src/components/io/IoPanel.vue";
import { toSnapshot } from "../../src/mappers/baseThreadMapper";
import useBaseThreadStore from "../../src/stores/baseThread";

it("the I/O card shows an [analog_input] with its live value", async () => {
  const pinia = createPinia();
  setActivePinia(pinia);
  const host = document.createElement("div");
  const app = createApp(IoPanel).use(pinia);
  app.mount(host);
  // BaseCard shows a skeleton first
  await vi.waitFor(() => expect(host.querySelector("[data-test=basecard-skeleton]")).toBeNull());
  const store = useBaseThreadStore();
  for (const [value, text] of [[0.4567, "0.457"], [0.9, "0.900"], [null, "—"]] as const) {
    store.applyIo(toSnapshot({ io: { analog_inputs: [{ id: "buffer_sensor", value }] } }).io);
    await nextTick();
    const row = host.querySelector('[data-testid="io-analog-buffer_sensor"]');
    expect(row?.textContent).toContain("buffer sensor");
    expect(row?.textContent).toContain(text);
  }
  app.unmount();
});
