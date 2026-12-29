import { createApp, nextTick } from "vue";
import { createPinia, setActivePinia } from "pinia";
import { expect, it, vi } from "vitest";
import JogControls from "../../src/components/machine/JogControls.vue";
import { SpeedScale, speedMarks } from "../../src/helpers/speedScale";
import { jogSpeedScale } from "../../src/settings/definitions/machine";
import { toAxisState } from "../../src/mappers/baseThreadMapper";
import useBaseThreadStore from "../../src/stores/baseThread";

const labels = (min: number, max: number, scale: SpeedScale) =>
  speedMarks(min, max, scale).filter((m) => m.label).map((m) => m.label);

it("the marks are round speeds where the slider has them", () => {
  expect(labels(3.16, 500, SpeedScale.LOG)).toEqual(["5", "10", "20", "50", "100", "200", "500"]);
  expect(labels(3.16, 500, SpeedScale.LINEAR)).toEqual(["100", "200", "300", "400", "500"]);
  const at = (scale: SpeedScale) => speedMarks(1, 100, scale).find((m) => m.label === "10")?.at;
  expect(at(SpeedScale.LOG)).toBeCloseTo(0.5);
  expect(speedMarks(1, 99, SpeedScale.LINEAR).find((m) => m.label === "20")?.at).toBeCloseTo(19 / 98);
  expect(speedMarks(3, 2, SpeedScale.LOG)).toEqual([]);
});

it("switching the scale keeps the speed", async () => {
  const pinia = createPinia();
  setActivePinia(pinia);
  useBaseThreadStore().axes = { x: toAxisState({ id: "x", max_velocity: 100 }) };
  const host = document.createElement("div");
  const app = createApp(JogControls).use(pinia);
  app.mount(host);
  const slider = () => host.querySelector("input[type=range]") as HTMLInputElement;
  await vi.waitFor(() => expect(slider()).not.toBeNull());
  expect(host.textContent).not.toContain("Hold Numpad");
  expect(Number(slider().max)).toBeCloseTo(2);
  slider().value = "1";
  slider().dispatchEvent(new Event("change"));
  await vi.waitFor(() => expect(host.textContent).toContain("10.0 mm/s"));

  jogSpeedScale.hydrate(SpeedScale.LINEAR);
  await nextTick();
  expect(Number(slider().max)).toBeCloseTo(100);
  expect(Number(slider().value)).toBeCloseTo(10);
  expect(host.textContent).toContain("10.0 mm/s");
  slider().value = "50";
  slider().dispatchEvent(new Event("change"));
  await vi.waitFor(() => expect(host.textContent).toContain("50.0 mm/s"));
  jogSpeedScale.hydrate(undefined);
  app.unmount();
});
