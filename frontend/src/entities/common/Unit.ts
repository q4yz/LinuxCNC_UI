// Temperature unit enum. Frozen; consumers use === comparison.
//
// Kept tiny on purpose: the only consumers today are the
// temperature module's display unit (the backend always reports °C;
// the frontend converts °C ↔ K / °F at the edge, with the helpers
// below) and the chart Y-axis label.

// Erasable ``as const`` object (not a TS ``enum``) so the runtime
// strip-types loader (``node --experimental-strip-types``) can load
// this module without a transform pass.
export const TemperatureUnit = {
  CELSIUS: "C",
  KELVIN: "K",
  FAHRENHEIT: "F",
} as const;
export type TemperatureUnit = (typeof TemperatureUnit)[keyof typeof TemperatureUnit];

export const TEMPERATURE_UNITS = Object.freeze(
  Object.values(TemperatureUnit),
);

// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function isTemperatureUnit(value: unknown): value is TemperatureUnit {
  return TEMPERATURE_UNITS.includes(value as TemperatureUnit);
}

const KELVIN_OFFSET = 273.15;

/** A °C reading in ``unit`` (unrounded). */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function celsiusTo(celsius: number, unit: TemperatureUnit | string): number {
  if (unit === TemperatureUnit.KELVIN) return celsius + KELVIN_OFFSET;
  if (unit === TemperatureUnit.FAHRENHEIT) return celsius * 9 / 5 + 32;
  return celsius;
}

/** A value typed in ``unit`` as °C — what the backend takes. */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function toCelsius(value: number, unit: TemperatureUnit | string): number {
  if (unit === TemperatureUnit.KELVIN) return value - KELVIN_OFFSET;
  if (unit === TemperatureUnit.FAHRENHEIT) return (value - 32) * 5 / 9;
  return value;
}

/** ``°C`` / ``K`` / ``°F``. */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function temperatureSymbol(unit: TemperatureUnit | string): string {
  if (unit === TemperatureUnit.KELVIN) return "K";
  if (unit === TemperatureUnit.FAHRENHEIT) return "°F";
  return "°C";
}

// Speed display unit. LinuxCNC reports speeds in mm/s (``stat`` and the
// axis limits); the UI shows them in the unit the operator picked in
// Settings → Machine → Speed unit.
export const SpeedUnit = {
  MM_PER_S: "mm/s",
  MM_PER_MIN: "mm/min",
} as const;
export type SpeedUnit = (typeof SpeedUnit)[keyof typeof SpeedUnit];

/** A speed in mm/s in ``unit`` (unrounded). */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function speedFromMmPerSec(mmPerSec: number, unit: SpeedUnit | string): number {
  return unit === SpeedUnit.MM_PER_MIN ? mmPerSec * 60 : mmPerSec;
}

/** A speed typed in ``unit`` as mm/s. */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function speedToMmPerSec(value: number, unit: SpeedUnit | string): number {
  return unit === SpeedUnit.MM_PER_MIN ? value / 60 : value;
}

/** ``mm/s`` / ``mm/min``. */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function speedSymbol(unit: SpeedUnit | string): string {
  return unit === SpeedUnit.MM_PER_MIN ? "mm/min" : "mm/s";
}

/** A value already in ``unit``, with the digits that unit needs (no symbol). */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function formatSpeedValue(value: number, unit: SpeedUnit | string): string {
  const digits = unit === SpeedUnit.MM_PER_MIN ? (value < 10 ? 1 : 0) : value < 10 ? 2 : 1;
  return value.toFixed(digits);
}

/** A speed in mm/s as ``"12.5 mm/s"`` / ``"750 mm/min"``. */
// @intent:INT-0089 Entities mirror the response models and mappers convert wire shapes into them
export function formatSpeed(mmPerSec: number, unit: SpeedUnit | string): string {
  return `${formatSpeedValue(speedFromMmPerSec(mmPerSec, unit), unit)} ${speedSymbol(unit)}`;
}
