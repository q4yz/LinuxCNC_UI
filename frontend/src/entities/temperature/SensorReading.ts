// Temperature domain entities.

import { EntityId } from "../common/EntityId";
import { Temperature } from "../common/Temperature";
import { TemperatureUnit } from "../common/Unit";

export interface SensorReadingParams {
  id: string | EntityId;
  actualCelsius: number;
}

export class SensorReading {
  private readonly _id: EntityId;
  private readonly _actual: Temperature;

  constructor({ id, actualCelsius }: SensorReadingParams) {
    this._id = id instanceof EntityId ? id : new EntityId(id, "sensor");
    this._actual = new Temperature(actualCelsius);
  }

  get id(): string {
    return this._id.value;
  }

  /** Typed id (escape hatch when consumers need it). */
  get entityId(): EntityId {
    return this._id;
  }

  get actualCelsius(): number {
    return this._actual.celsius;
  }

  /** Read-only — sensors are never directly targetable. */
  get isControllable(): boolean {
    return false;
  }

  /** Convenience Temperature handle. */
  get actual(): Temperature {
    return this._actual;
  }

  /** Format the actual temp for the active display unit. */
  // @intent:INT-0458 Temperature domain entities
  formatActual(unit: TemperatureUnit): string {
    return this._actual.formatIn(unit);
  }

  /** Plain number in the active unit. */
  // @intent:INT-0458 Temperature domain entities
  actualInUnit(unit: TemperatureUnit): number {
    return this._actual.toUnit(unit);
  }
}