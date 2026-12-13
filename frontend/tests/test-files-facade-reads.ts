// Program reads: one request per file at a time, and a size limit for
// the text editor (a 20-30 MB print froze the browser there).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const src = resolve(dirname(fileURLToPath(import.meta.url)), "../src");
const facade = readFileSync(resolve(src, "facades/filesFacade.ts"), "utf-8");

test("concurrent reads of one program share a request", () => {
  assert.match(facade, /const pending = inFlightReads\.get\(name\);\n\s+if \(pending\) return pending;/);
  assert.match(facade, /\.finally\(\(\) => inFlightReads\.delete\(name\)\)/, "a settled read is forgotten");
});

test("only the editor is limited; preview and download read everything", () => {
  assert.match(facade, /if \(text\.length > EDITOR_MAX_CHARS\)/);
  const editor = readFileSync(resolve(src, "stores/editor.ts"), "utf-8");
  assert.match(editor, /filesFacade\.readFileForEditor\(name\)/);
  const manager = readFileSync(resolve(src, "components/FileManager.vue"), "utf-8");
  assert.doesNotMatch(manager, /readFileForEditor/);
});
