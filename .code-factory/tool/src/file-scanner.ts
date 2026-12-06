import fs from 'node:fs';
import path from 'node:path';
import { normalizePath } from './glob.js';

const IGNORED_DIRS = new Set([
  '.git',
  'node_modules',
  'target',
  'dist',
  'dist-test',
  '.angular',
  '__pycache__',
  '.venv',
  'venv',
  '.mypy_cache',
  '.pytest_cache',
  '.code-factory',
  'build',
  '.gradle',
  '.idea',
]);

/**
 * Recursively scans a repository root and returns sorted, forward-slash normalized
 * relative paths for all regular files outside ignored build/VCS directories.
 */
export function scanRelativeFiles(repoRoot: string): string[] {
  const normalizedRoot = path.resolve(repoRoot);
  if (!fs.existsSync(normalizedRoot) || !fs.statSync(normalizedRoot).isDirectory()) {
    throw new Error(`Repository directory does not exist: ${normalizedRoot}`);
  }

  const results: string[] = [];

  function walk(currentDir: string): void {
    const entries = fs.readdirSync(currentDir, { withFileTypes: true });
    for (const entry of entries) {
      if (entry.isDirectory()) {
        if (IGNORED_DIRS.has(entry.name)) {
          continue;
        }
        walk(path.join(currentDir, entry.name));
      } else if (entry.isFile()) {
        const fullPath = path.join(currentDir, entry.name);
        const rel = path.relative(normalizedRoot, fullPath);
        results.push(normalizePath(rel));
      }
    }
  }

  walk(normalizedRoot);
  results.sort((a, b) => a.localeCompare(b));
  return results;
}
