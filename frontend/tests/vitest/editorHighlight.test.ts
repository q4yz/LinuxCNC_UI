import { highlightTree } from "@lezer/highlight";
import { oneDarkHighlightStyle } from "@codemirror/theme-one-dark";
import type { StreamLanguage } from "@codemirror/language";
import { createApp, h, nextTick } from "vue";
import { expect, it } from "vitest";
import Editor from "../../src/components/Editor.vue";
import { modeForFilename, modeForShebang } from "../../src/stores/editor";
import { gcode } from "../../src/utils/codemirror-lang-gcode";
import { hal } from "../../src/utils/codemirror-lang-hal";
import { config, ini } from "../../src/utils/codemirror-lang-ini";

/** The pieces of ``text`` that share a colour, as the dark theme draws them. */
function coloured(language: StreamLanguage<unknown>, text: string): string[] {
  const pieces: { text: string; style: string; end: number }[] = [];
  highlightTree(language.parser.parse(text), oneDarkHighlightStyle, (from, to, style) => {
    const last = pieces.at(-1);
    if (last && last.end === from && last.style === style) {
      last.text += text.slice(from, to);
      last.end = to;
    } else pieces.push({ text: text.slice(from, to), style, end: to });
  });
  return pieces.map((p) => p.text.trim());
}

it.each([
  ["G1 X-10.5Y.5 F1500 ; move X5", ["G", "1", "X", "-10.5", "Y", ".5", "F", "1500", "; move X5"]],
  ["(ABORT, Error: no G1 X5)", ["(ABORT, Error: no G1 X5)"]],
  ["o<z_touch> sub", ["o<z_touch>", "sub"]],
  ["O11 if [#5070 EQ 0]", ["O11", "if", "#5070", "EQ", "0"]],
  ["G10 L20 P0 Z[#<_hal[axis.z.pos-cmd]>]", ["G", "10", "L", "20", "P", "0", "Z", "#<_hal[axis.z.pos-cmd]>"]],
  ["EXCLUDE_OBJECT_START", []],
])("G-code: %s", (line, pieces) => {
  expect(coloured(gcode(), line)).toEqual(pieces);
});

it.each([
  ["# in0 = it's the default", ["# in0 = it's the default"]],
  ["net x-pos joint.0.pos-cmd => stepgen.0.cmd # note", ["net", "x-pos", "joint.0.pos-cmd", "=>", "stepgen.0.cmd", "# note"]],
  ["setp stepgen.0.scale [JOINT_0]SCALE", ["setp", "stepgen.0.scale", "[JOINT_0]SCALE"]],
  ["\tsetp and2.0.in0 -1.5", ["setp", "and2.0.in0", "-1.5"]],
])("HAL: %s", (line, pieces) => {
  expect(coloured(hal(), line)).toEqual(pieces);
});

it("ini and cfg: section, key, value; a comment after a value only in cfg", () => {
  expect(coloured(ini(), "[EMC]\nVERSION = 1.1\n# note")).toEqual(["[EMC]", "VERSION", "=", "1.1", "# note"]);
  expect(coloured(ini(), "A = 1 #2")).toEqual(["A", "=", "1", "#2"]);
  expect(coloured(config(), "[mcu]\nposition_max: 200 # bed\n  G28")).toEqual(
    ["[mcu]", "position_max", ":", "200", "# bed", "G28"]);
});

it("the language comes from the name, for M-codes from the first line", () => {
  const modes = ["a.ngc", "a.g", "a.gco", "tool.tbl", "Machine.INI", "printer.cfg", "x/config_mcu_a.txt", "notes.txt", "M190"];
  expect(modes.map(modeForFilename)).toEqual(
    ["gcode", "gcode", "gcode", "gcode", "ini", "config", "json", "text", "text"]);
  expect(modeForShebang("#!/usr/bin/env python3\n")).toBe("python");
  expect(modeForShebang("#!/bin/bash\n")).toBe("shell");
  expect(modeForShebang("plain")).toBe("text");
});

it.each([
  ["panel.xml", "<a b=\"1\"/>"], ["a.yaml", "a: 1 # x"], ["a.sh", "if true; then echo \"x\"; fi"],
  ["a.css", "a { color: red }"], ["a.html", "<p class=\"x\">"], ["a.ts", "const a: number = 1"],
  ["a.json", "{\"a\": 1}"], ["a.py", "def f(): return 1"], ["a.hal", "# x"],
])("the editor colours %s", async (filename, modelValue) => {
  const host = document.createElement("div");
  const app = createApp({ render: () => h(Editor, { filename, modelValue, mode: modeForFilename(filename) }) });
  app.mount(host);
  await nextTick();
  expect(host.querySelectorAll(".cm-line span").length).toBeGreaterThan(0);
  app.unmount();
});
