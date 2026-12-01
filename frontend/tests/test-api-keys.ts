// Slicer API keys: the account menu opens a dialog that lists, makes (shown
// once) and revokes keys; the login token is no longer handed to slicers
// (it ended with a password change -> "role 'viewer' may not 'files.write'").
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const src = resolve(dirname(fileURLToPath(import.meta.url)), "../src");
const read = (p: string) => readFileSync(resolve(src, p), "utf-8");

test("the account menu opens the API keys dialog instead of copying the login token", () => {
  const menu = read("components/account/AccountMenu.vue");
  assert.match(menu, /Slicer API keys/);
  assert.match(menu, /<ApiKeysDialog v-if="keysOpen"/);
  assert.doesNotMatch(menu, /getToken\(\)/);
});

test("the dialog lists, makes and revokes keys through the auth facade", () => {
  const dialog = read("components/account/ApiKeysDialog.vue");
  assert.match(dialog, /authFacade\.listApiKeys\(\)/);
  assert.match(dialog, /authFacade\.createApiKey\(/);
  assert.match(dialog, /authFacade\.deleteApiKey\(row\.id\)/);
  assert.match(dialog, /not shown again/);
});
