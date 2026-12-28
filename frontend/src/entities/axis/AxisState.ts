// Axis entity. Mirrors the ``AxisStateResponse`` Pydantic shape
// emitted by the base-thread snapshot endpoint.

export interface AxisStateParams {
  id?: string;
  jointNumbers?: number[];
  minLimit?: number;
  maxLimit?: number;
  maxVelocity?: number | null;
  maxAcceleration?: number | null;
}

/** A limit is only real when it is a positive, finite number. */
// @intent:INT-0448 Axis entity. Mirrors the AxisStateResponse Pydantic shape emitted by
const positiveOrNull = (value: unknown): number | null =>
  typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;

export class AxisState {
  private readonly _id: string;
  private readonly _jointNumbers: number[];
  private readonly _minLimit: number;
  private readonly _maxLimit: number;
  private readonly _maxVelocity: number | null;
  private readonly _maxAcceleration: number | null;

  constructor({
    id = "",
    jointNumbers = [],
    minLimit = 0,
    maxLimit = 0,
    maxVelocity = null,
    maxAcceleration = null,
  }: AxisStateParams = {}) {
    this._id = typeof id === "string" ? id.toLowerCase() : "";
    this._jointNumbers = Array.isArray(jointNumbers)
      ? jointNumbers.filter((n) => Number.isFinite(n)).map((n) => Number(n))
      : [];
    this._minLimit = Number.isFinite(minLimit) ? Number(minLimit) : 0;
    this._maxLimit = Number.isFinite(maxLimit) ? Number(maxLimit) : 0;
    this._maxVelocity = positiveOrNull(maxVelocity);
    this._maxAcceleration = positiveOrNull(maxAcceleration);
  }

  get id(): string {
    return this._id;
  }

  get jointNumbers(): number[] {
    return [...this._jointNumbers];
  }

  get minLimit(): number {
    return this._minLimit;
  }

  get maxLimit(): number {
    return this._maxLimit;
  }

  /** Axis velocity limit in mm/s, or ``null`` when unknown. */
  get maxVelocity(): number | null {
    return this._maxVelocity;
  }

  /** Axis acceleration limit in mm/s², or ``null`` when unknown. */
  get maxAcceleration(): number | null {
    return this._maxAcceleration;
  }
}
