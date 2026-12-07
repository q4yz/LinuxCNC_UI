// Every HAL pin for the Debug page's pin tree (`GET /api/v1/hal/layout`
// via ../../../facades/halFacade.ts), as `HalPin`s.

import { halFacade } from "../../../facades/halFacade";
import type { HalPinResource } from "../../../../generated/api";
import type { HalPin, PinType } from "./types";

const VALID_TYPES: ReadonlySet<Exclude<PinType, "auto">> = new Set(["bit", "float", "s32", "u32"]);

// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
function pinType(token: string): Exclude<PinType, "auto"> | null {
  return VALID_TYPES.has(token as Exclude<PinType, "auto">) ? (token as Exclude<PinType, "auto">) : null;
}

// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
function halPinFromResource(res: HalPinResource): HalPin | null {
  const type = pinType(res.type);
  if (!type) return null;
  return {
    id: res.id,
    fullName: res.full_name,
    type,
    direction: res.direction === "out" ? "out" : "in",
    componentName: res.component_name ?? undefined,
    description: res.description ?? undefined,
  };
}

/** Every pin once; `null` on a transport failure (the caller shows Retry). */
// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
export async function loadHalPins(): Promise<HalPin[] | null> {
  const layout = await halFacade.fetchLayout();
  if (!layout) return null;
  const pins: HalPin[] = [];
  const seen = new Set<string>();
  for (const raw of [...(layout.in_pins ?? []), ...(layout.out_pins ?? [])]) {
    const pin = halPinFromResource(raw);
    if (pin && !seen.has(pin.id)) {
      seen.add(pin.id);
      pins.push(pin);
    }
  }
  return pins;
}
