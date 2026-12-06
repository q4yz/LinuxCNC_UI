import fs from 'node:fs';
import path from 'node:path';
import { normalizePath } from './glob.js';
import type { Anchor, ExtractedMethod } from './types.js';

const EXTENSION_TO_LANGUAGE: Record<string, string> = {
  '.ts': 'typescript',
  '.tsx': 'typescript',
  '.js': 'javascript',
  '.jsx': 'javascript',
  '.mjs': 'javascript',
  '.cjs': 'javascript',
  '.py': 'python',
  '.java': 'java',
  '.cs': 'csharp',
  '.go': 'go',
  '.rs': 'rust',
  '.kt': 'kotlin',
};

const CONTROL_FLOW_KEYWORDS = new Set([
  'if',
  'else',
  'for',
  'while',
  'switch',
  'catch',
  'finally',
  'try',
  'return',
  'new',
  'throw',
  'typeof',
  'delete',
  'void',
  'await',
  'yield',
  'super',
  'this',
  'constructor',
  'get',
  'set',
]);

const INLINE_INTENT_COMMENT = /^\s*(?:\/\/|#|\/\*)\s*@intent:([A-Za-z0-9_,-]+)/;
const DECORATOR_OR_COMMENT_LINE = /^\s*(?:\/\/|#|\/\*|\*|@|\[|$)/;

/**
 * Infers normalized language identifier from a file path extension.
 */
export function inferLanguageFromPath(filePath: string): string {
  const lower = filePath.toLowerCase();
  for (const [ext, lang] of Object.entries(EXTENSION_TO_LANGUAGE)) {
    if (lower.endsWith(ext)) {
      return lang;
    }
  }
  return 'unknown';
}

function isCommentLine(line: string): boolean {
  const trimmed = line.trim();
  return (
    trimmed.startsWith('//') ||
    trimmed.startsWith('#') ||
    trimmed.startsWith('/*') ||
    trimmed.startsWith('*') ||
    trimmed.startsWith('*/')
  );
}

function findNearbyIntentComments(lines: string[], methodLineIndex: number): string[] {
  const ids: string[] = [];
  // Walk upward across contiguous comments, decorators/annotations, and blank lines (up to 6 lines)
  let steps = 0;
  for (let i = methodLineIndex - 1; i >= 0 && steps < 6; i--, steps++) {
    const line = lines[i];
    const match = INLINE_INTENT_COMMENT.exec(line);
    if (match) {
      for (const part of match[1].split(',')) {
        const trimmed = part.trim();
        if (trimmed) ids.push(trimmed);
      }
      continue;
    }
    if (!DECORATOR_OR_COMMENT_LINE.test(line)) {
      break;
    }
  }
  return ids;
}

function extractMethodsFromLines(
  filePath: string,
  language: string,
  lines: string[]
): Array<{ name: string; kind: 'method' | 'function'; startLine: number; endLine: number }> {
  const found: Array<{ name: string; kind: 'method' | 'function'; startLine: number; endLine: number }> = [];

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (isCommentLine(line)) {
      continue;
    }
    const lineNum = i + 1;

    if (language === 'typescript' || language === 'javascript') {
      // Named function declaration: export async function foo(...)
      const fnDecl = /^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*(?:<[^>]*>)?\s*\(/.exec(
        line
      );
      if (fnDecl && !CONTROL_FLOW_KEYWORDS.has(fnDecl[1])) {
        found.push({ name: fnDecl[1], kind: 'function', startLine: lineNum, endLine: lineNum });
        continue;
      }

      // Arrow function assigned to const/let: export const foo = async (...) =>
      const arrowDecl = /^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*(?::[^=]+)?=>/.exec(
        line
      );
      if (arrowDecl && !CONTROL_FLOW_KEYWORDS.has(arrowDecl[1])) {
        found.push({ name: arrowDecl[1], kind: 'function', startLine: lineNum, endLine: lineNum });
        continue;
      }

      // Class method: [modifiers] methodName(...)[: ReturnType] {
      const methodDecl = /^\s+(?:(?:public|private|protected|static|async|override|readonly|abstract)\s+)*([A-Za-z_$][A-Za-z0-9_$]*)\s*(?:<[^>]*>)?\s*\([^;]*\)\s*(?::\s*[^={;]+)?\{\s*$/.exec(
        line
      );
      if (methodDecl && !CONTROL_FLOW_KEYWORDS.has(methodDecl[1])) {
        found.push({ name: methodDecl[1], kind: 'method', startLine: lineNum, endLine: lineNum });
        continue;
      }
    } else if (language === 'python') {
      const pyDef = /^(\s*)(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(/.exec(line);
      if (pyDef) {
        const name = pyDef[2];
        // Skip dunder methods like __init__, __repr__
        if (name.startsWith('__') && name.endsWith('__')) {
          continue;
        }
        const kind = pyDef[1].length > 0 ? 'method' : 'function';
        found.push({ name, kind, startLine: lineNum, endLine: lineNum });
      }
    } else if (language === 'java' || language === 'csharp') {
      const jvmMethod = /^\s*(?:(?:public|private|protected|static|final|abstract|synchronized|override|virtual|async|sealed|extern|internal)\s+)+(?:<[^>]+>\s+)?[A-Za-z0-9_<>\[\],.?]+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*(?:throws\s+[^{]+)?\{\s*$/.exec(
        line
      );
      if (jvmMethod && !CONTROL_FLOW_KEYWORDS.has(jvmMethod[1])) {
        found.push({ name: jvmMethod[1], kind: 'method', startLine: lineNum, endLine: lineNum });
      }
    } else if (language === 'go') {
      const goFn = /^\s*func\s+(?:\([^)]+\)\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]+\])?\s*\(/.exec(line);
      if (goFn) {
        const isMethod = /^\s*func\s+\(/.test(line);
        found.push({ name: goFn[1], kind: isMethod ? 'method' : 'function', startLine: lineNum, endLine: lineNum });
      }
    } else if (language === 'rust') {
      const rsFn = /^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:<[^>]*>)?\s*\(/.exec(
        line
      );
      if (rsFn) {
        found.push({ name: rsFn[1], kind: 'function', startLine: lineNum, endLine: lineNum });
      }
    } else if (language === 'kotlin') {
      const ktFn = /^\s*(?:(?:public|private|protected|internal|override|suspend|inline|open|final)\s+)*fun\s+(?:<[^>]*>\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\(/.exec(
        line
      );
      if (ktFn) {
        found.push({ name: ktFn[1], kind: 'function', startLine: lineNum, endLine: lineNum });
      }
    }
  }

  return found;
}

/**
 * Extracts methods/functions from a list of repository files and computes which
 * @intent IDs cover each method (via enclosing #region, directly preceding @intent
 * comment, or optionally file-level @intent).
 */
export function extractMethodsWithCoverage(
  repoRoot: string,
  relativeFiles: string[],
  anchors: Anchor[],
  options: { allowFileIntent?: boolean } = {}
): ExtractedMethod[] {
  const normalizedRoot = path.resolve(repoRoot);
  const anchorsByFile = new Map<string, Anchor[]>();
  for (const anchor of anchors) {
    const list = anchorsByFile.get(anchor.filePath) ?? [];
    list.push(anchor);
    anchorsByFile.set(anchor.filePath, list);
  }

  const results: ExtractedMethod[] = [];

  for (const rel of relativeFiles) {
    const relStr = normalizePath(rel);
    const language = inferLanguageFromPath(relStr);
    if (language === 'unknown') {
      continue;
    }

    const absPath = path.resolve(normalizedRoot, relStr);
    let rawContent: string;
    try {
      rawContent = fs.readFileSync(absPath, 'utf8');
    } catch {
      continue;
    }

    const lines = rawContent.split(/\r?\n/);
    const methods = extractMethodsFromLines(relStr, language, lines);
    const fileAnchors = anchorsByFile.get(relStr) ?? [];

    for (const m of methods) {
      const covering = new Set<string>();

      // 1. Check enclosing #region anchors
      for (const a of fileAnchors) {
        if (a.scope === 'REGION' && m.startLine >= a.startLine && m.startLine <= a.endLine) {
          covering.add(a.intentId);
        }
        if (options.allowFileIntent && a.scope === 'FILE') {
          covering.add(a.intentId);
        }
      }

      // 2. Check @intent:ID comment immediately above the method
      for (const id of findNearbyIntentComments(lines, m.startLine - 1)) {
        covering.add(id);
      }

      results.push({
        name: m.name,
        kind: m.kind,
        filePath: relStr,
        language,
        startLine: m.startLine,
        endLine: m.endLine,
        coveredByIntentIds: Array.from(covering),
      });
    }
  }

  return results;
}
