// Macro name rules, the same as the backend's ``MacroStorage`` /
// ``MCodeFileService``: ``ngc`` / ``py`` names ``^[A-Za-z0-9._-]{1,64}$``,
// M-codes M100..M199 or a REMAP's ``<name>.ngc``. (The ``.macro`` format and its parser were removed:
// macros are ``.ngc`` and ``.py``.)

import type { MacroKind } from "../stores/macrosTypes";

/**
 * Same rules as ``MacroStorage._validate`` on the backend. Used by
 * the management panel so a typo surfaces before the round-trip.
 * Returns the trimmed name (unchanged on success).
 */
// @intent:INT-0099 G-code and macro names are parsed in the browser with the backend's rules
export function validateMacroName(name: string): string {
  if (typeof name !== "string" || name === "" || name === "." || name === "..") {
    throw new Error(`invalid macro name: ${JSON.stringify(name)}`);
  }
  if (!/^[A-Za-z0-9._-]{1,64}$/.test(name)) {
    throw new Error(
      `invalid macro name: ${JSON.stringify(name)} (must match ^[A-Za-z0-9._-]{1,64}$)`,
    );
  }
  return name;
}

/**
 * Regex for valid M-code names. Mirrors
 * ``MCodeFileService.MCODE_NAME`` on the backend — M100..M199
 * inclusive (so ``M1\d{2}`` covers the entire range; the regex
 * matches exactly 4 characters: ``M`` followed by ``1`` and two
 * digits).
 */
export const MCODE_NAME_REGEX = /^M1\d{2}$/;

/** Every file the M-code list shows (``MCodeFileService.FILE_NAME``): the
 * programs above and the ``.ngc`` subroutines behind M600 and M640..M644. */
export const MCODE_FILE_REGEX = /^(?:M1\d{2}|[a-z][a-z0-9_]{0,59}\.ngc)$/;

/** The code LinuxCNC runs each ``.ngc`` for (its REMAPs in machine.ini). */
const REMAPPED_MCODES: Readonly<Record<string, string>> = {
  "m600.ngc": "M600",
  "ams_change.ngc": "M640",
  "ams_unload.ngc": "M641",
  "ams_load.ngc": "M642",
  "ams_feed.ngc": "M643",
  "ams_assist.ngc": "M644",
};

/** What the list calls a file: ``M640 · ams_change.ngc``. */
// @intent:INT-0099 G-code and macro names are parsed in the browser with the backend's rules
export function mcodeLabel(name: string): string {
  const code = REMAPPED_MCODES[name];
  return code ? `${code} · ${name}` : name;
}

/** "M-code", or "subroutine" for a file only other M-codes call. */
// @intent:INT-0099 G-code and macro names are parsed in the browser with the backend's rules
export function mcodeBadge(name: string): string {
  return MCODE_NAME_REGEX.test(name) || REMAPPED_MCODES[name] ? "M-code" : "subroutine";
}

/**
 * Kind-aware name validator. ``ngc`` and ``py`` use the
 * ``^[A-Za-z0-9._-]{1,64}$`` regex (same as
 * ``MacroStorage._validate``); ``mcode`` uses the canonical LinuxCNC
 * range M100..M199 or a REMAP's ``.ngc``. Out-of-range names throw so the
 * UI surfaces the same error the backend would. Returns the trimmed
 * name (unchanged on success).
 */
// @intent:INT-0099 G-code and macro names are parsed in the browser with the backend's rules
export function validateMacroKindName(kind: MacroKind, name: string): string {
  if (kind === "mcode") {
    if (!MCODE_FILE_REGEX.test(name)) {
      throw new Error(
        `invalid M-code name: ${JSON.stringify(name)} ` +
        '(M100..M199 or <name>.ngc)',
      );
    }
    return name;
  }
  // ngc / py
  return validateMacroName(name);
}
