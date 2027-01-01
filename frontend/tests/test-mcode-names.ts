import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { mcodeBadge, mcodeLabel, validateMacroKindName } from "../src/parsers/macrosParser";

test("the M-code list names the REMAPs' files by their code", () => {
  // the same pairs as the backend's REMAPs (core/filament_contract.py)
  const contract = readFileSync(new URL("../../backend/common/core/filament_contract.py", import.meta.url), "utf8");
  for (const [, code, ngc] of contract.matchAll(/"(M64\d)": \(\w+, "(\w+)"/g)) {
    assert.equal(mcodeLabel(`${ngc}.ngc`), `${code} · ${ngc}.ngc`);
  }
  assert.equal(mcodeLabel("ams_change.ngc"), "M640 · ams_change.ngc");
  assert.equal(mcodeLabel("M104"), "M104");
  assert.equal(mcodeBadge("io_move.ngc"), "subroutine");
  assert.equal(mcodeBadge("m600.ngc"), "M-code");
});

test("M-code names: programs and .ngc files, nothing else", () => {
  for (const name of ["M100", "M199", "ams_change.ngc"]) assert.equal(validateMacroKindName("mcode", name), name);
  for (const name of ["M99", "M200", "ui_backend.py", "../x.ngc"]) assert.throws(() => validateMacroKindName("mcode", name));
});
