// Base class for every UI setting.
//
//   export const estopDisablesPower = new CheckboxSetting(
//     "Machine", "Turn power off on E-Stop", "machine.estop_disables_power", false);
//
//   if (estopDisablesPower.value) { ... }      // anywhere, reactive
//
// A setting is defined once in ``settings/definitions/*`` (eagerly
// imported), registers itself, shows up in the generated Settings view
// under its category, and is persisted in the system service's single
// settings store under its namespaced key.
//
// Value semantics:
//   * normal: ``value`` = stored value, or the default until/unless one
//     is stored (UI-only settings — a default is fine).
//   * ``critical``: something outside this browser depends on it (the
//     camera supervisor reads it). Never served from the session cache:
//     ``value`` is ``null`` until a fresh ``load()`` has read it.
//
// Subclasses must not declare class fields: field initializers run after
// ``super()``, i.e. after registration. Type config (options, min/max)
// goes through ``options.config`` so it is part of the signature used to
// detect conflicting definitions.

import { markRaw, ref, shallowRef, type Component } from "vue";
import { CommandResult } from "../../entities/common/CommandResult";
import { reportCommandFailure } from "../../core/error-format";
import { settingsFacade } from "../../facades/settingsFacade";
import { describeError } from "../../core/error-format";
import { settingsRegistry } from "./settingsRegistry";
import { settingsLog } from "./settingsLog";

export interface SettingOptions {
  /** Read fresh, never from cache; no default shown until loaded. */
  critical?: boolean;
  /** Longer help text shown under the label. */
  description?: string;
  /** Sort order inside the category (lower first, then by label). */
  order?: number;
  /** Type-specific configuration (select options, number bounds, …). */
  config?: Record<string, unknown>;
}

// @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
const fmt = (value: unknown) => {
  if (value === undefined) return "unset";
  const text = JSON.stringify(value);
  return text && text.length > 80 ? `${text.slice(0, 77)}...` : String(text);
};

export abstract class BaseSetting<T> {
  readonly category: string;
  readonly label: string;
  readonly key: string;
  readonly defaultValue: T;
  readonly critical: boolean;
  readonly description: string;
  readonly order: number;
  protected readonly config: Readonly<Record<string, unknown>>;

  private readonly _stored = shallowRef<T | undefined>(undefined);
  /** The previous save of this setting: saves go out one after another, in
   * the order they were made — parallel writes of a whole value (a list of
   * buttons, a layout) could reach the server, and their answers the page,
   * the other way round, and the older value would win. */
  private _saving: Promise<unknown> = Promise.resolve();
  private readonly _loaded = ref(false);

  constructor(category: string, label: string, key: string, defaultValue: T, options: SettingOptions = {}) {
    this.category = category;
    this.label = label;
    this.key = key;
    this.defaultValue = defaultValue;
    this.critical = options.critical === true;
    this.description = options.description ?? "";
    this.order = options.order ?? 0;
    this.config = Object.freeze({ ...(options.config ?? {}) });
    // Keep the instance out of Vue's deep reactivity: a reactive proxy
    // would unwrap ``_stored`` and break ``.value``. The refs inside
    // already make ``value`` reactive.
    markRaw(this);
    settingsRegistry.register(this);
  }

  /** Short type tag, part of the signature (``checkbox``, ``select``…). */
  abstract get type(): string;

  /** The editor takes the row's full width, below the label (a big editor). */
  get wide(): boolean {
    return false;
  }

  /** The value's unit, shown in the row's unit column ("" for none). */
  get unit(): string {
    return "";
  }

  /** The editor component the Settings view renders (gets ``:setting``). */
  abstract get component(): Component;

  /** Coerce/check a raw stored value; ``undefined`` = invalid. */
  abstract validate(raw: unknown): T | undefined;

  /** Current value — see the class header for the critical rule. */
  get value(): T | null {
    const stored = this._stored.value;
    if (this.critical) return this._loaded.value ? (stored ?? this.defaultValue) : null;
    return stored ?? this.defaultValue;
  }

  /** ``true`` once the backend value (or "unset") is known. */
  get isLoaded(): boolean {
    return this._loaded.value;
  }

  /** ``true`` when a value is stored (i.e. not the default). */
  get isStored(): boolean {
    return this._stored.value !== undefined;
  }

  /** The value is this user's own, on top of the admin's shared one. */
  get isPersonal(): boolean {
    return settingsRegistry.isPersonal(this.key);
  }

  /** Machine-wide (read by the backends): only an admin changes it. */
  get isMachine(): boolean {
    return settingsRegistry.isMachineKey(this.key);
  }

  /** Identity for duplicate-definition detection. */
  // @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
  signature(): string {
    return JSON.stringify([
      this.type,
      this.category,
      this.label,
      this.defaultValue,
      this.critical,
      this.description,
      this.order,
      this.config,
    ]);
  }

  /** Apply a raw backend value (``undefined`` = unset). Used by the registry and ``load``. */
  // @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
  hydrate(raw: unknown): void {
    if (raw === undefined) {
      this._stored.value = undefined;
    } else {
      const valid = this.validate(raw);
      if (valid === undefined) {
        settingsLog("warning", `Setting ${this.key}: stored value ${fmt(raw)} is invalid — using default ${fmt(this.defaultValue)}`);
      }
      this._stored.value = valid;
    }
    this._loaded.value = true;
  }

  /** Fresh read of this one key (critical settings, or an explicit refresh). */
  // @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
  async load(): Promise<boolean> {
    try {
      const { found, value } = await settingsFacade.read(this.key);
      this.hydrate(found ? value : undefined);
      return true;
    } catch (err: unknown) {
      settingsLog("warning", `Setting ${this.key}: could not load (${describeError(err)})`);
      return false;
    }
  }

  /**
   * Persist ``next``. The backend echoes what it stored; that echo
   * becomes the value (it is what the editors' sync contract waits
   * for). A failure leaves the value untouched and is reported.
   */
  // @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
  async save(next: T): Promise<CommandResult> {
    const valid = this.validate(next);
    if (valid === undefined) {
      const result = CommandResult.failure(`Invalid value ${fmt(next)} for setting ${this.key}`, {
        commandId: `setting:write:${this.key}`,
      });
      reportCommandFailure(`save setting ${this.label}`, result);
      return result;
    }
    const write = this._saving.then(() => settingsFacade.write(this.key, valid));
    this._saving = write.catch(() => undefined);
    const { result, value } = await write;
    if (result.failed) {
      reportCommandFailure(`save setting ${this.label}`, result);
      return result;
    }
    this.hydrate(value);
    settingsLog("debug", `Setting ${this.key}: saved ${fmt(value)}`);
    return result;
  }

  /** Remove the stored value — for a user their own value goes and the
   * admin's applies again; for the admin the default applies again. */
  // @intent:INT-0096 UI settings are typed setting objects in one registry, stored by the backend
  async reset(): Promise<CommandResult> {
    const result = await settingsFacade.reset(this.key);
    if (result.failed) {
      reportCommandFailure(`reset setting ${this.label}`, result);
      return result;
    }
    this.hydrate(undefined);
    // A user's reset falls back to the admin's value, not the default.
    await settingsRegistry.refetch();
    settingsLog("debug", `Setting ${this.key}: reset (now ${fmt(this.value)})`);
    return result;
  }
}
