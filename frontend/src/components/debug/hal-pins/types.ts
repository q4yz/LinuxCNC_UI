// A HAL pin as the Debug page's pin tree shows it (from the backend's
// `HalPinResource`, `GET /api/v1/hal/layout`; see ./loadHalPins.ts).

export type PinType = "bit" | "float" | "s32" | "u32" | "auto";

export type PortDirection = "in" | "out";

/** `direction` follows HAL: "out" pins write a value, "in" pins read one. */
export interface HalPin {
  id: string;
  fullName: string;
  type: Exclude<PinType, "auto">;
  direction: PortDirection;
  /** HAL component that owns the pin (e.g. "parport.0"). */
  componentName?: string;
  description?: string;
}
