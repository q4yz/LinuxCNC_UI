import { createApp, h, nextTick } from "vue";
import { expect, it } from "vitest";
import EyeToggle from "../../src/components/viewer/EyeToggle.vue";
import { useStoredFlag } from "../../src/composables/useStoredFlag";

it("the eye switches what is shown, and the browser remembers it", async () => {
  localStorage.removeItem("t.flag");
  const host = document.createElement("div");
  const app = createApp({
    setup() {
      const flag = useStoredFlag("t.flag", true);
      return () => h(EyeToggle, { label: "Working area", modelValue: flag.value, "onUpdate:modelValue": (on: boolean) => { flag.value = on; } });
    },
  });
  app.mount(host);
  const button = host.querySelector("button");
  const open = button?.querySelector("svg")?.innerHTML;
  expect(button?.getAttribute("aria-pressed")).toBe("true");

  button?.click();
  await nextTick();
  expect(button?.getAttribute("aria-pressed")).toBe("false");
  expect(button?.querySelector("svg")?.innerHTML).not.toBe(open);
  expect(useStoredFlag("t.flag", true).value).toBe(false);
  app.unmount();
});
