// Fetch the FastAPI OpenAPI schemas from BOTH running backends (the
// machine backend on :8000 and the system service on :8001 — see
// backend/machine/main.py / backend/system/main.py) and regenerate a
// single strongly-typed client under `generated/api/` (gitignored —
// never committed) from their merged spec.

import { spawn } from 'node:child_process';
import { mkdir, readFile, writeFile, rm } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { mergeOpenApiSpecs } from './merge-openapi.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');

// ``installMode`` is enabled when invoked via the ``postinstall`` npm
// hook — typically a fresh checkout, no backend running. In that
// mode a missing backend logs a warning instead of failing the
// install; the user can run ``npm run generate-api`` once the
// backend is reachable.
//
// Detection narrows ``npm_lifecycle_event`` to the literal
// ``"postinstall"`` value. The previous check
// (``Boolean(process.env.npm_lifecycle_event)``) was a no-op
// distinction — every ``npm run X`` invocation sets that variable,
// so ``npm run generate-api`` silently entered install mode and
// ``process.exit(0)``'d on fetch failure. Restricting to
// ``"postinstall"`` makes ``npm run generate-api`` exit non-zero
// when the backend is unreachable, surfacing the error to the
// bash script's curl poll instead of swallowing it.
const installMode =
  process.argv.includes('--install') ||
  process.env.npm_lifecycle_event === 'postinstall';

const openApiUrl = process.env.OPENAPI_URL ?? 'http://127.0.0.1:8000/openapi.json';
const openApiUrlSystem = process.env.OPENAPI_URL_SYSTEM ?? 'http://127.0.0.1:8001/openapi.json';
// When both are set, the schemas are read from these files instead of
// fetched from the URLs above.
const openApiFile = process.env.OPENAPI_FILE;
const openApiFileSystem = process.env.OPENAPI_FILE_SYSTEM;
const generatedDir = path.join(projectRoot, 'generated');
const outputDir = path.join(generatedDir, 'api');
const cacheDir = path.join(generatedDir, '.openapi-cache');
const specPath = path.join(cacheDir, 'openapi.json');

const generatorArgs = [
  '--input', specPath,
  '--output', outputDir,
  '--client', 'fetch',
  '--useUnionTypes',
  '--exportCore', 'true',
  '--exportServices', 'true',
  '--exportModels', 'true',
  '--exportSchemas', 'false',
];

// @intent:INT-0085 The frontend client is generated from both backends' OpenAPI documents
async function fetchSpec(url) {
  console.log(`[generate-api] Fetching OpenAPI schema from ${url}`);
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`Failed to download OpenAPI schema from ${url}: HTTP ${response.status}`);
  }
  // Sanity check: must be parseable JSON, otherwise the generator will fail.
  return JSON.parse(await response.text());
}

// @intent:INT-0085 The frontend client is generated from both backends' OpenAPI documents
async function readSpec(file) {
  console.log(`[generate-api] Reading OpenAPI schema from ${file}`);
  return JSON.parse(await readFile(file, 'utf-8'));
}

// @intent:INT-0085 The frontend client is generated from both backends' OpenAPI documents
async function downloadSpec() {
  const fromFiles = Boolean(openApiFile && openApiFileSystem);
  const [machineSpec, systemSpec] = await Promise.all(
    fromFiles
      ? [readSpec(openApiFile), readSpec(openApiFileSystem)]
      : [fetchSpec(openApiUrl), fetchSpec(openApiUrlSystem)],
  );
  const merged = mergeOpenApiSpecs(machineSpec, systemSpec);
  const text = JSON.stringify(merged, null, 2);
  await mkdir(cacheDir, { recursive: true });
  await writeFile(specPath, text, 'utf-8');
  console.log(`[generate-api] Wrote merged spec to ${specPath} (${text.length} bytes)`);
}

// @intent:INT-0085 The frontend client is generated from both backends' OpenAPI documents
function runGenerator() {
  return new Promise((resolve, reject) => {
    const isWin = process.platform === 'win32';
    // Windows ships the CLI as ``node_modules/.bin/openapi.cmd``.
    // Node's ``spawn`` does not auto-resolve the ``.cmd`` extension
    // unless ``shell: true`` is set; with ``shell: true`` the OS
    // shell (cmd.exe on Windows, /bin/sh elsewhere) parses the
    // command and handles extensions + spaces correctly. We pass
    // the binary + args as a single shell-quoted string so paths
    // containing spaces (``C:\Users\...``) survive intact.
    const binExt = isWin ? '.cmd' : '';
    const bin = path.join(projectRoot, 'node_modules', '.bin', `openapi${binExt}`);
    const quoted = generatorArgs
      .map((a) => (/[\s"]/.test(a) ? `"${a.replace(/"/g, '\\"')}"` : a))
      .join(' ');
    const child = spawn(`"${bin}" ${quoted}`, {
      stdio: 'inherit',
      shell: true,
    });
    child.on('error', reject);
    child.on('exit', (code) => {
      if (code === 0) resolve();
      else reject(new Error(`openapi-typescript-codegen exited with code ${code}`));
    });
  });
}

// @intent:INT-0085 The frontend client is generated from both backends' OpenAPI documents
async function main() {
  try {
    await downloadSpec();
  } catch (error) {
    if (installMode) {
      console.warn(`[generate-api] Skipped (install mode): ${error.message}`);
      console.warn('[generate-api] A backend is not reachable — generated client was not regenerated.');
      console.warn(`[generate-api] Once both backends are running (${openApiUrl}, ${openApiUrlSystem}) run:`);
      console.warn('    npm run generate-api');
      process.exit(0);
    }
    console.error(`[generate-api] ${error.message}`);
    console.error('[generate-api] Are both backends (machine :8000, system :8001) running on the expected ports?');
    process.exit(1);
  }

  console.log('[generate-api] Regenerating client under', path.relative(projectRoot, outputDir));
  await rm(outputDir, { recursive: true, force: true });
  await runGenerator();
  console.log('[generate-api] Done.');
}

main().catch((error) => {
  console.error('[generate-api] Failed:', error);
  process.exit(1);
});
