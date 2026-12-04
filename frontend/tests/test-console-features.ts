// Frontend tests for the new console features (issue #40).
//
// Run with: node --test frontend/tests/test-console-features.mjs
//
// These tests cover the **static structure** of the new console
// features because we cannot drive a Pinia store from bare
// ``node --test`` (no Pinia runtime, no Vue runtime). The
// companion ``vite build`` step in CI validates the dynamic
// / type-level regressions.
//
// The features under test are:
//
//   * ``console.js`` — Pinia store with log-level filtering. The
//     store exposes a ``filteredMessages`` ``computed`` (i.e. a
//     getter) that filters by the active ``filterLevel``.
//   * ``gcodes.js``  — autocomplete dictionary +
//     ``filterAutocompleteCommands`` helper.
//   * ``ConsolePanel.vue`` — autocomplete menu, keyboard navigation,
//     level chip row, level-aware message list.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "../..");

const consoleStorePath = resolve(repoRoot, "frontend/src/stores/console.ts");
const gcodesPath = resolve(repoRoot, "frontend/src/config/gcodes.ts");
const consolePanelPath = resolve(
  repoRoot,
  "frontend/src/components/ConsolePanel.vue",
);

function readText(path) {
  return readFileSync(path, "utf-8");
}

// ---------------------------------------------------------------------- //
// console store                                                           //
// ---------------------------------------------------------------------- //


test("console store exposes the four canonical log levels", () => {
  const text = readText(consoleStorePath);
  // The store exports ``LOG_LEVELS`` (all / debug / info / warning /
  // error) so the chip row can iterate the same vocabulary the
  // store validates against. Order is the current authoritative
  // sequence; ``debug`` sits between ``all`` and ``info`` so the
  // ``filteredMessages`` index comparison keeps the severity
  // ordering correct.
  assert.match(
    text,
    /export\s+const\s+LOG_LEVELS\s*=\s*\[\s*['"]all['"]\s*,\s*['"]debug['"]\s*,\s*['"]info['"]\s*,\s*['"]warning['"]\s*,\s*['"]error['"]\s*\]/,
  );
});


test("console store exports a type-to-level mapping", () => {
  const text = readText(consoleStorePath);
  // The mapping table drives the ``level`` field on every
  // message. ``info`` / ``success`` / ``command`` collapse to
  // ``info`` so the ``Info`` chip surfaces the historic rows.
  assert.match(text, /typeToLevel/);
  assert.match(text, /TYPE_TO_LEVEL/);
  assert.match(text, /success:\s*['"]info['"]/);
  assert.match(text, /command:\s*['"]info['"]/);
  assert.match(text, /warning:\s*['"]warning['"]/);
  assert.match(text, /error:\s*['"]error['"]/);
});


test("console store attaches a level field to every message", () => {
  const text = readText(consoleStorePath);
  // ``_addMessage`` (the internal helper used by every public
  // level action) must decorate the row with ``level`` so the
  // getter can filter without re-deriving the value every time.
  assert.match(text, /level\s*=\s*typeToLevel\(type\)/);
  assert.match(text, /level,/);
});


test("console store exposes a filteredMessages getter", () => {
  const text = readText(consoleStorePath);
  // The getter must be a Pinia getter (under ``getters``) so the
  // computed dependency tracking kicks in.
  assert.match(text, /getters\s*:/);
  assert.match(text, /filteredMessages\s*:\s*\(state\)/);
  // The filter must short-circuit on ``all`` and otherwise
  // compare ``msg.level`` against the active ``filterLevel``.
  assert.match(text, /if\s*\(\s*state\.filterLevel\s*===\s*['"]all['"]/);
  assert.match(text, /state\.filterLevel/);
  assert.match(text, /msg\.level/);
});


test("console store guards setFilterLevel against unknown values", () => {
  const text = readText(consoleStorePath);
  assert.match(text, /setFilterLevel\(\s*level\s*:/);
  // The body must reject unknown levels so the chip row cannot
  // point the store at a value the getter does not understand.
  assert.match(text, /if\s*\(\s*!LOG_LEVELS\.includes\(level\)\s*\)\s*return/);
});


test("console store exposes a debug action that routes through _addMessage", () => {
  const text = readText(consoleStorePath);
  // The current store exposes a ``debug(text, opts?)`` action
  // that delegates to the internal ``_addMessage(text, 'debug')``
  // helper. The legacy ``addDebug`` shim was removed in favor
  // of direct level-named actions. Issue #99 added the optional
  // ``opts`` parameter for the popup channel; the regex accepts
  // either the legacy or the enriched signature so this test is
  // not coupled to the parameter list shape.
  assert.match(text, /debug\s*\(\s*text/);
  assert.match(text, /_addMessage\(text,\s*['"]debug['"]\)/);
});


// ---------------------------------------------------------------------- //
// gcodes autocomplete dictionary                                          //
// ---------------------------------------------------------------------- //


test("gcodes exports an autocomplete dictionary covering G and M codes", () => {
  const text = readText(gcodesPath);
  // The dictionary must be a single exported constant so the
  // console can import it without registering a service.
  assert.match(text, /export\s+const\s+AUTOCOMPLETE_COMMANDS/);
  // Spot-check the canonical motion / motion-modal codes.
  assert.match(text, /['"]G0['"]/);
  assert.match(text, /['"]G1['"]/);
  assert.match(text, /['"]G21['"]/);
  assert.match(text, /['"]G90['"]/);
  // M-codes.
  assert.match(text, /['"]M3['"]/);
  assert.match(text, /['"]M5['"]/);
  assert.match(text, /['"]M30['"]/);
  // System commands.
  assert.match(text, /['"]HOME['"]/);
  assert.match(text, /['"]ESTOP['"]/);
});


test("gcodes entries carry a category and description", () => {
  const text = readText(gcodesPath);
  // Every entry must have the four documented fields so the
  // autocomplete menu can render the description column.
  assert.match(text, /category:\s*['"]gcode['"]/);
  assert.match(text, /category:\s*['"]mcode['"]/);
  assert.match(text, /category:\s*['"]macro['"]/);
  assert.match(text, /description:/);
});


test("filterAutocompleteCommands returns empty for empty input", () => {
  // Round-trip the function via a fresh ``data:`` import so the
  // test does not depend on the rest of the source tree (the
  // helper is a pure function).
  const tmp = resolve(here, "../src/config/gcodes.ts");
  const url = "file://" + tmp;
  // We use a dynamic import in a Promise so ``node --test`` does
  // not have to be configured for ESM.
  return import(url).then((mod) => {
    assert.deepEqual(mod.filterAutocompleteCommands(""), []);
    assert.deepEqual(mod.filterAutocompleteCommands("   "), []);
    assert.deepEqual(mod.filterAutocompleteCommands(null), []);
  });
});


test("filterAutocompleteCommands is case-insensitive on the label", () => {
  const url = "file://" + resolve(here, "../src/config/gcodes.ts");
  return import(url).then((mod) => {
    const matches = mod.filterAutocompleteCommands("g1", 5);
    assert.ok(matches.length > 0, "G1 must match for lowercase 'g1'");
    assert.ok(matches.some((entry) => entry.label === "G1"));
  });
});


test("filterAutocompleteCommands caps the result count", () => {
  const url = "file://" + resolve(here, "../src/config/gcodes.ts");
  return import(url).then((mod) => {
    // ``G`` is a prefix for many G-codes; the helper must cap
    // the result to the supplied limit so the menu never
    // overflows the viewport.
    const matches = mod.filterAutocompleteCommands("G", 3);
    assert.equal(matches.length, 3);
  });
});


test("filterAutocompleteCommands matches descriptions", () => {
  const url = "file://" + resolve(here, "../src/config/gcodes.ts");
  return import(url).then((mod) => {
    // Searching for the description snippet must surface
    // relevant commands even when the label does not start
    // with the query.
    const matches = mod.filterAutocompleteCommands("dwell", 5);
    assert.ok(matches.length > 0);
    assert.ok(matches.some((entry) => entry.label === "G4"));
  });
});


// ---------------------------------------------------------------------- //
// ConsolePanel.vue                                                        //
// ---------------------------------------------------------------------- //


test("ConsolePanel renders a log-level chip row", () => {
  const text = readText(consolePanelPath);
  // The chip row iterates ``LOG_LEVELS`` so the UI cannot drift
  // out of sync with the store's vocabulary.
  assert.match(text, /v-for="level in LOG_LEVELS"/);
  // Each chip must be a button with the active-state flag bound
  // to ``filterLevel``.
  assert.match(text, /@click="filterLevel = level"/);
  assert.match(text, /filterLevel === level/);
});


test("ConsolePanel virtualizes filteredMessages only, not the raw array", () => {
  const text = readText(consolePanelPath);
  // The message list is virtualized (only visible rows are ever
  // mounted, so the DOM cost stays flat regardless of how long the
  // session's history grows) via @tanstack/vue-virtual, sized off
  // the getter — not the raw messages array — so the level filter
  // still actually hides rows.
  assert.match(text, /useVirtualizer/);
  assert.match(text, /from ['"]@tanstack\/vue-virtual['"]/);
  assert.match(text, /count:\s*consoleStore\.filteredMessages\.length/);
  assert.match(text, /v-for="virtualRow in rowVirtualizer\.getVirtualItems\(\)"/);
  assert.match(text, /consoleStore\.filteredMessages\[virtualRow\.index\]/);
  // Ensure the raw array is not what sizes the virtualizer.
  assert.doesNotMatch(text, /count:\s*consoleStore\.messages\.length/);
});

test("ConsolePanel auto-scrolls without a deep watch on the message array", () => {
  const text = readText(consolePanelPath);
  // A deep watch on ``messages`` walks every message object's
  // fields on every mutation — expensive for an unbounded,
  // ever-growing console log. Watching ``.length`` catches the same
  // "a row was added" signal at a fraction of the cost.
  assert.match(text, /watch\(\s*\(\)\s*=>\s*consoleStore\.filteredMessages\.length/);
  assert.doesNotMatch(text, /watch\(\s*\(\)\s*=>\s*consoleStore\.messages\s*,[\s\S]*?\{\s*deep:\s*true\s*\}/);
  assert.match(text, /rowVirtualizer\.value\.scrollToIndex\(/);
});


test("ConsolePanel wires the autocomplete menu", () => {
  const text = readText(consolePanelPath);
  // The menu is ``v-if``-ed on the computed ``suggestions`` so
  // it auto-hides when the input is empty.
  assert.match(text, /v-if="showSuggestions && suggestions\.length > 0"/);
  // Each row is clickable via ``mousedown.prevent`` so the
  // input does not lose focus before the handler fires.
  assert.match(text, /@mousedown\.prevent="selectSuggestion\(entry\)"/);
});


test("ConsolePanel handles ArrowUp, ArrowDown, Tab, Enter and Escape", () => {
  const text = readText(consolePanelPath);
  // The ``onKeyDown`` handler must intercept the navigation keys
  // while the menu is open. ``preventDefault`` keeps the browser
  // from moving the caret on ArrowUp / ArrowDown.
  assert.match(text, /event\.key === ['"]ArrowDown['"]/);
  assert.match(text, /event\.key === ['"]ArrowUp['"]/);
  assert.match(text, /event\.key === ['"]Tab['"]/);
  assert.match(text, /event\.key === ['"]Enter['"]/);
  assert.match(text, /event\.key === ['"]Escape['"]/);
  assert.match(text, /moveSuggestion\(1\)/);
  assert.match(text, /moveSuggestion\(-1\)/);
});


test("ConsolePanel hides the menu when the input is empty", () => {
  const text = readText(consolePanelPath);
  // ``onInput`` opens the menu only when there is non-whitespace
  // content so the menu never opens on focus alone.
  assert.match(text, /commandInput\.value\.trim\(\)\.length > 0/);
});


test("ConsolePanel cleans up its document listener on unmount", () => {
  const text = readText(consolePanelPath);
  // A document-level ``mousedown`` listener is required to hide
  // the menu when the user clicks outside; the ``onBeforeUnmount``
  // hook must remove it so the panel does not leak the callback
  // across hot reloads.
  assert.match(text, /document\.addEventListener\(\s*['"]mousedown['"]/);
  assert.match(text, /document\.removeEventListener\(\s*['"]mousedown['"]/);
  assert.match(text, /onBeforeUnmount/);
});


test("ConsolePanel renders level-aware Tailwind colors", () => {
  const text = readText(consolePanelPath);
  // Red for Error, Yellow for Warning, Gray for Debug — the
  // exact mapping the issue specifies.
  assert.match(text, /text-red-400/);
  assert.match(text, /text-yellow-400/);
  assert.match(
    text,
    /case\s+['"]debug['"]:\s*return\s*['"]text-gray-500 italic['"]/,
  );
});


test("ConsolePanel imports the autocomplete helper locally", () => {
  const text = readText(consolePanelPath);
  // The panel must import the dictionary from the config module
  // (per MODULE_SYSTEM_ROADMAP.md's "no machine constants in
  // components" rule).
  assert.match(
    text,
    /import\s*\{[^}]*filterAutocompleteCommands[^}]*\}\s*from\s*['"]\.\.\/config\/gcodes['"]/,
  );
});


// ---------------------------------------------------------------------- //
// Toast store (issue #99)                                                //
// ---------------------------------------------------------------------- //
//
// The toast store is a Pinia composable backed by ``core/toast.js``.
// Tests cannot drive Pinia from bare ``node --test`` (see
// ``.agent/LESSONS_LEARNED.md`` § 5.2), so the three checks below
// are static-structural: they read the source file and assert on
// the contract surface (method names, duration defaults, colour
// palette).
//
// The companion ``vite build`` step in CI validates the dynamic
// regressions (Pinia boot, reactive state).

const toastStorePath = resolve(repoRoot, "frontend/src/core/toast.ts");
const toastContainerPath = resolve(
  repoRoot,
  "frontend/src/components/ToastContainer.vue",
);


test("toast store exposes success/error/warn/info methods", () => {
  const text = readText(toastStorePath);
  // Each method must be defined as an action on the Pinia store so
  // the same call site (e.g. ``useToast().error(msg)``) works
  // everywhere. The four canonical types match the console store's
  // level vocabulary.
  for (const method of ["success", "error", "warn", "info"]) {
    assert.match(
      text,
      new RegExp(`\\b${method}\\s*\\(\\s*body\\b`),
      `expected '${method}(body, ...)' on the toast store`,
    );
  }
  // ``useToast`` is the documented composable entry point and
  // delegates to ``useToastStore``. The wrapper hides Pinia's
  // import noise from call sites.
  assert.match(text, /export\s+const\s+useToast\s*=/);
  assert.match(text, /useToastStore\s*\(\s*\)/);
});


test("toast store defaults every type to a 5s lifetime", () => {
  const text = readText(toastStorePath);
  // The default dwell time is five seconds for all four action
  // types (success / info / warn / error). Operators get a
  // consistent dwell window regardless of severity; callers opt
  // out with ``{ lifetime: null }`` (persist) or override with
  // ``{ lifetime: <seconds> }``.
  assert.match(text, /DEFAULT_LIFETIME_SECONDS\s*=\s*5/);
  // Each action routes through ``_resolveLifetime`` so the default
  // is applied uniformly. ``_resolveLifetime`` returns
  // ``DEFAULT_LIFETIME_SECONDS`` for ``undefined``, ``null`` for
  // an explicit persist request, and the input otherwise.
  assert.match(text, /_resolveLifetime\s*\(/);
  for (const method of ["success", "info", "warn", "error"]) {
    assert.match(
      text,
      new RegExp(`\\b${method}\\s*\\(\\s*body\\b`),
      `expected ${method}(body, opts?) on the toast store`,
    );
  }
  // ``dismiss`` and ``clear`` are the lifecycle hooks the container
  // calls to remove toasts.
  assert.match(text, /dismiss\s*\(\s*id\s*:/);
  assert.match(text, /clear\s*\(\s*\)/);
});


test("toast methods accept (msg, opts) and honour a custom lifetime in seconds", () => {
  const text = readText(toastStorePath);
  // ``opts.lifetime`` is in **seconds** and flows through to the
  // internal ``durationMs`` (milliseconds) on the stored entry.
  // ``_resolveLifetime`` accepts ``undefined`` (default), ``null``
  // (persist), or a finite positive number; anything else is
  // rejected with a ``console.warn`` and treated as persist.
  assert.match(text, /opts\.lifetime/);
  assert.match(text, /Number\.isFinite/);
  assert.match(text, /lifetime\s*===\s*null/);
  assert.match(text, /lifetime\s*===\s*undefined/);
  // The store also carries a colour-palette table the container
  // reads so the two files stay in sync without re-deriving.
  assert.match(text, /TOAST_TYPE_STYLES\s*=/);
  for (const type of ["success", "info", "warn", "error"]) {
    assert.match(
      text,
      new RegExp(`${type}\\s*:\\s*\\{`),
      `expected TOAST_TYPE_STYLES.${type} palette`,
    );
  }
  // The container references the same constants so a palette
  // rename surfaces as a build break.
  const containerText = readText(toastContainerPath);
  assert.match(containerText, /TOAST_TYPE_STYLES/);
  assert.match(containerText, /styleFor\(/);
});


test("ToastContainer is anchored to the bottom-right corner", () => {
  const text = readText(toastContainerPath);
  // The container sits at ``fixed bottom-4 right-4`` so popups do
  // not cover the top app bar / navigation header. ``top-4`` was
  // the legacy anchor; the new contract forbids it.
  assert.match(text, /fixed\s+bottom-4\s+right-4/);
  assert.doesNotMatch(text, /fixed\s+top-4\s+right-4/);
});


// ---------------------------------------------------------------------- //
// Console store popup option (issue #99)                                 //
// ---------------------------------------------------------------------- //


test("console store forwards opts.popup to the toast layer", () => {
  const text = readText(consoleStorePath);
  // Every level action delegates to ``_emitToast(level, text, opts)``
  // which inspects ``opts.popup`` and dispatches to the matching
  // toast type. The dynamic-import wrapper keeps the toast layer
  // optional so a missing import never crashes the console pipeline.
  assert.match(text, /_emitToast\s*\(/);
  assert.match(text, /opts\.popup/);
  assert.match(text, /import\(['"]\.\.\/core\/toast['"]\)/);
  // Each action must pass ``opts`` through to ``_emitToast``.
  for (const method of ["error", "info", "warning", "success", "debug"]) {
    assert.match(
      text,
      new RegExp(`${method}\\s*\\(\\s*text\\s*:[\\s\\S]*?opts\\s*\\?\\s*:`),
      `expected ${method}(text: ..., opts?: ...) signature`,
    );
  }
});


test("console store default popup option is false (backward compatible)", () => {
  const text = readText(consoleStorePath);
  // The helper short-circuits when ``opts.popup`` is falsy so
  // existing call sites that omit the option are unaffected. The
  // early-return path is the single line that makes the contract
  // safe under the migration window.
  assert.match(
    text,
    /if\s*\(\s*!\s*opts\s*\|\|\s*!\s*opts\.popup\s*\)\s*return/,
  );
});

test("suggestions offer the UI's own commands under their Klipper names", async () => {
  const mod = await import("../src/config/gcodes");
  const labels = (q: string) => mod.filterAutocompleteCommands(q, 20).map((m: { label: string }) => m.label);
  assert.ok(labels("Z_TILT").includes("Z_TILT_ADJUST"));
  assert.ok(labels("BED").includes("BED_MESH_CALIBRATE"));
  assert.ok(labels("PROBE").includes("PROBE_ACCURACY"));
  assert.ok(labels("G29").includes("G29"));
  // found by their comment too
  assert.ok(labels("repeatability").includes("PROBE_ACCURACY"));
  // the old shortcodes went to LinuxCNC as invalid MDI
  assert.deepEqual(labels("POWER"), []);
  assert.ok(!labels("ESTOP").includes("ESTOP"));
});

test("the console opens at the newest message, not a scroll short of it", () => {
  const text = readText(consolePanelPath);
  assert.match(text, /el\.scrollTop = el\.scrollHeight/, "the container goes to its real bottom");
  assert.match(text, /watch\(messageContainer, \(el\) => \{ if \(el\) scrollToBottom\(\) \}\)/, "on show");
  assert.match(text, /watch\(\(\) => rowVirtualizer\.value\.getTotalSize\(\)/, "after the rows are measured");
  assert.match(text, /@scroll\.passive="onScroll"/);
});
