// Typed wrapper for entity ids.

export class EntityId {
  private _value: string;
  private _kind: string;

  /**
   * @param {string} value
   * @param {string} [kind] Optional kind tag for debugging
   *  (``"sensor"``, ``"heater"``, ``"tool"``…). Has no semantic
   *  meaning at runtime.
   */
  constructor(value: string, kind: string = "entity") {
    if (typeof value !== "string" || value.length === 0) {
      throw new Error(`EntityId(${kind}): value must be a non-empty string`);
    }
    this._value = value;
    this._kind = kind;
  }

  get value() {
    return this._value;
  }

  // @intent:INT-0451 Typed wrapper for entity ids
  toString() {
    return this._value;
  }

  // @intent:INT-0451 Typed wrapper for entity ids
  equals(other: unknown): boolean {
    return other instanceof EntityId && other._value === this._value;
  }
}
