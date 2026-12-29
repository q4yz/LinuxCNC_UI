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

it("LEDs are rows of the card, without a heading of their own", async () => {
  const pinia = createPinia();
  setActivePinia(pinia);
  const host = document.createElement("div");
  const app = createApp(IoPanel).use(pinia);
  app.mount(host);
  await vi.waitFor(() => expect(host.querySelector("[data-test=basecard-skeleton]")).toBeNull());
  useBaseThreadStore().applyLeds([
    { id: "case", segments: [{ first: 1, count: 1, red: 1, green: 0, blue: 0 }] },
  ] as Parameters<ReturnType<typeof useBaseThreadStore>["applyLeds"]>[0]);
  await nextTick();
  const row = host.querySelector('[data-testid="led-case"]');
  expect(row?.querySelector<HTMLInputElement>("input[type=color]")?.value).toBe("#ff0000");
  expect(host.textContent).not.toContain("LEDs");
  app.unmount();
});
