import fs from 'node:fs';
import path from 'node:path';
import { compileGlob, normalizePath } from './glob.js';

/** Repository-relative location of the ignore file. */
export const INTENT_IGNORE_FILE = '.code-factory/intentignore';

/**
 * Turns the lines of `.code-factory/intentignore` into globs (gitignore-like):
 * blank lines and `#` comments are skipped, a trailing `/` means the whole
 * directory, and a pattern without a `/` matches that name at any depth.
 */
export function parseIntentIgnore(text: string): string[] {
  const globs: string[] = [];
  for (const raw of text.split(/\r?\n/)) {
    let line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    if (line.endsWith('/')) line += '**';
    if (!line.replace(/\/\*\*$/, '').includes('/')) line = `**/${line}`;
    globs.push(normalizePath(line));
  }
  return globs;
}

/**
 * Paths listed in `.code-factory/intentignore` are exempt from method coverage
 * (`requireMethodIntent`): tests, generated code. Their anchors are still
 * checked. Returns a predicate over forward-slash relative paths.
 */
export function loadIntentIgnore(repoRoot: string): (relPath: string) => boolean {
  const file = path.join(repoRoot, INTENT_IGNORE_FILE);
  if (!fs.existsSync(file)) return () => false;
  const regexes = parseIntentIgnore(fs.readFileSync(file, 'utf8')).map(compileGlob);
  return (relPath: string) => {
    const rel = normalizePath(relPath);
    return regexes.some((re) => re.test(rel));
  };
}
