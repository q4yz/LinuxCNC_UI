#!/usr/bin/env node
// Runs the intent tool (tool/): `node .code-factory/intent.mjs for-file FILE`,
// `… get INT-0001`, `… search "words"`, `… mcp .` (the MCP server, .mcp.json).
// Builds it first when it was never built or its source changed (git pull).
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const TOOL = join(dirname(fileURLToPath(import.meta.url)), 'tool');
const CLI = join(TOOL, 'dist/cli.js');
const STAMP = join(TOOL, 'dist/.built-from');
const DEPS_STAMP = join(TOOL, 'node_modules/.built-from');
const LOCK = join(TOOL, '.building');
const LOCK_MAX_MS = 180_000;

const read = (path) => (existsSync(path) ? readFileSync(path, 'utf8') : '');
const hash = (paths) => paths.reduce((sum, path) => sum.update(readFileSync(join(TOOL, path))), createHash('sha256')).digest('hex');

// stdout belongs to the MCP protocol: npm's output goes to stderr.
function npm(...args) {
  const run = spawnSync('npm', args, { cwd: TOOL, stdio: ['ignore', 2, 2], shell: process.platform === 'win32' });
  if (run.status !== 0) throw new Error(`npm ${args[0]} failed`);
}

// Two sessions may start at once; the second waits for the first.
function lock() {
  for (;;) {
    try {
      mkdirSync(LOCK);
      return;
    } catch (error) {
      if (error.code !== 'EEXIST') throw error;
      if (Date.now() - (statSync(LOCK, { throwIfNoEntry: false })?.mtimeMs ?? 0) > LOCK_MAX_MS) rmSync(LOCK, { recursive: true, force: true });
      else Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 200);
    }
  }
}

function build() {
  const deps = hash(['package-lock.json']);
  const source = hash(['package-lock.json', 'tsconfig.json', ...readdirSync(join(TOOL, 'src')).sort().map((name) => `src/${name}`)]);
  const current = () => existsSync(CLI) && read(STAMP) === source;
  if (current()) return;
  lock();
  try {
    if (current()) return;
    console.error('[intent] building the tool …');
    if (read(DEPS_STAMP) !== deps) {
      npm('ci', '--include=dev', '--no-audit', '--no-fund');
      writeFileSync(DEPS_STAMP, deps);
    }
    npm('run', 'build');
    writeFileSync(STAMP, source);
  } finally {
    rmSync(LOCK, { recursive: true, force: true });
  }
}

try {
  build();
} catch (error) {
  console.error(`[intent] ${error.message}${existsSync(CLI) ? ' — using the last build' : ''}`);
}
if (existsSync(CLI)) await import(pathToFileURL(CLI).href);
else process.exitCode = 1;
