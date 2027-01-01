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
  '.vue': 'vue',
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

/** Lines that may appear between an @intent annotation and the method it annotates. */
export const ANNOTATION_GAP_LINE = /^\s*(?:\/\/|#|\/\*|\*|\*\/|@|\[|$)/;

export interface MethodSpan {
  name: string;
  kind: 'method' | 'function';
  /** 1-indexed line number of the method/function declaration. */
  startLine: number;
  /** 1-indexed closing line number of the method/function block. */
  endLine: number;
}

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

/**
 * Finds the 1-indexed closing line of a brace-delimited method/function block,
 * ignoring braces inside string literals and comments.
 * Falls back cleanly for single-expression arrow functions without `{}`.
 */
export function findBraceBlockEnd(lines: string[], startIndex: number): number {
  let depth = 0;
  let seenOpenBrace = false;
  let inBlockComment = false;
  let inString: '"' | "'" | '`' | null = null;

  for (let i = startIndex; i < lines.length; i++) {
    const line = lines[i];
    let escaped = false;

    for (let c = 0; c < line.length; c++) {
      const ch = line[c];
      const next = c + 1 < line.length ? line[c + 1] : '';

      if (inBlockComment) {
        if (ch === '*' && next === '/') {
          inBlockComment = false;
          c++;
        }
        continue;
      }

      if (inString) {
        if (escaped) {
          escaped = false;
        } else if (ch === '\\') {
          escaped = true;
        } else if (ch === inString) {
          inString = null;
        }
        continue;
      }

      if (ch === '/' && next === '/') {
        break; // rest of line is line comment
      }
      if (ch === '/' && next === '*') {
        inBlockComment = true;
        c++;
        continue;
      }
      if (ch === '"' || ch === "'" || ch === '`') {
        inString = ch;
        continue;
      }

      if (ch === '{') {
        depth++;
        seenOpenBrace = true;
      } else if (ch === '}') {
        if (seenOpenBrace) {
          depth--;
          if (depth === 0) {
            return i + 1;
          }
        }
      } else if (!seenOpenBrace && ch === ';' && i === startIndex) {
        // Single-line expression arrow function or abstract signature ending in ';'
        return i + 1;
      }
    }

    // Single-line expression arrow function without semicolon or braces
    if (!seenOpenBrace && i === startIndex && /=>\s*[^{]/.test(line)) {
      // Advance until a line ending with ';' or next blank/closing line if multi-line expression
      if (line.trim().endsWith(';') || !line.trim().endsWith('(')) {
        return i + 1;
      }
    }
  }

  return startIndex + 1;
}

/**
 * Finds the 1-indexed closing line of a Python `def` block using indentation.
 */
export function findPythonBlockEnd(lines: string[], startIndex: number): number {
  const startLine = lines[startIndex];
  const baseIndent = startLine.length - startLine.trimStart().length;

  // Skip past a multi-line `def ...:` header if needed
  let bodySearchStart = startIndex;
  for (let i = startIndex; i < Math.min(lines.length, startIndex + 15); i++) {
    bodySearchStart = i;
    const stripped = lines[i].replace(/#.*$/, '').trimEnd();
    if (stripped.endsWith(':')) {
      break;
    }
  }

  let lastBodyLine = bodySearchStart;
  for (let i = bodySearchStart + 1; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();
    if (trimmed.length === 0) {
      continue;
    }
    const indent = line.length - line.trimStart().length;
    if (indent <= baseIndent) {
      break;
    }
    lastBodyLine = i;
  }

  return lastBodyLine + 1;
}

/**
 * A Vue single-file component's lines with everything outside its `<script>` blocks
 * blanked, so line numbers stay those of the file and template / style text is never
 * read as code.
 */
export function vueScriptLines(lines: string[]): string[] {
  let inScript = false;
  return lines.map((line) => {
    if (!inScript) {
      if (/^\s*<script\b[^>]*>\s*$/i.test(line)) {
        inScript = true;
      }
      return '';
    }
    if (/^\s*<\/script>/i.test(line)) {
      inScript = false;
      return '';
    }
    return line;
  });
}

/**
 * Extracts all methods and functions with their full [startLine, endLine] block spans.
 * A `.vue` file (language `vue`) is read as TypeScript inside its `<script>` blocks only.
 */
export function extractMethodsFromLines(language: string, lines: string[]): MethodSpan[] {
  if (language === 'vue') {
    return extractMethodsFromLines('typescript', vueScriptLines(lines));
  }
  const found: MethodSpan[] = [];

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
        found.push({
          name: fnDecl[1],
          kind: 'function',
          startLine: lineNum,
          endLine: findBraceBlockEnd(lines, i),
        });
        continue;
      }

      // Arrow function assigned to const/let: export const foo = async (...) =>
      const arrowDecl = /^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*(?::[^=]+)?=>/.exec(
        line
      );
      if (arrowDecl && !CONTROL_FLOW_KEYWORDS.has(arrowDecl[1])) {
        found.push({
          name: arrowDecl[1],
          kind: 'function',
          startLine: lineNum,
          endLine: findBraceBlockEnd(lines, i),
        });
        continue;
      }

      // Class method: [modifiers] methodName(...)[: ReturnType] {
      const methodDecl = /^\s+(?:(?:public|private|protected|static|async|override|readonly|abstract)\s+)*([A-Za-z_$][A-Za-z0-9_$]*)\s*(?:<[^>]*>)?\s*\([^;]*\)\s*(?::\s*[^={;]+)?\{\s*$/.exec(
        line
      );
      if (methodDecl && !CONTROL_FLOW_KEYWORDS.has(methodDecl[1])) {
        found.push({
          name: methodDecl[1],
          kind: 'method',
          startLine: lineNum,
          endLine: findBraceBlockEnd(lines, i),
        });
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
        found.push({
          name,
          kind,
          startLine: lineNum,
          endLine: findPythonBlockEnd(lines, i),
        });
      }
    } else if (language === 'java' || language === 'csharp') {
      const jvmMethod = /^\s*(?:(?:public|private|protected|static|final|abstract|synchronized|override|virtual|async|sealed|extern|internal)\s+)+(?:<[^>]+>\s+)?[A-Za-z0-9_<>\[\],.?]+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*(?:throws\s+[^{]+)?\{\s*$/.exec(
        line
      );
      if (jvmMethod && !CONTROL_FLOW_KEYWORDS.has(jvmMethod[1])) {
        found.push({
          name: jvmMethod[1],
          kind: 'method',
          startLine: lineNum,
          endLine: findBraceBlockEnd(lines, i),
        });
      }
    } else if (language === 'go') {
      const goFn = /^\s*func\s+(?:\([^)]+\)\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]+\])?\s*\(/.exec(line);
      if (goFn) {
        const isMethod = /^\s*func\s+\(/.test(line);
        found.push({
          name: goFn[1],
          kind: isMethod ? 'method' : 'function',
          startLine: lineNum,
          endLine: findBraceBlockEnd(lines, i),
        });
      }
    } else if (language === 'rust') {
      const rsFn = /^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:<[^>]*>)?\s*\(/.exec(
        line
      );
      if (rsFn) {
        found.push({
          name: rsFn[1],
          kind: 'function',
          startLine: lineNum,
          endLine: findBraceBlockEnd(lines, i),
        });
      }
    } else if (language === 'kotlin') {
      const ktFn = /^\s*(?:(?:public|private|protected|internal|override|suspend|inline|open|final)\s+)*fun\s+(?:<[^>]*>\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\(/.exec(
        line
      );
      if (ktFn) {
        found.push({
          name: ktFn[1],
          kind: 'function',
          startLine: lineNum,
          endLine: findBraceBlockEnd(lines, i),
        });
      }
    }
  }

  return found;
}

/**
 * Given a 0-indexed line containing an `@intent:ID` comment, walks downward across
 * contiguous comments, decorators/annotations, and blank lines (up to 8 lines) to
 * find the single method/function declaration directly beneath it.
 * Returns null if the annotation is not placed directly above a method/function.
 */
export function findAttachedMethod(
  lines: string[],
  annotationLineIndex: number,
  methodsByStartLine: Map<number, MethodSpan>
): MethodSpan | null {
  for (let i = annotationLineIndex + 1, steps = 0; i < lines.length && steps < 8; i++, steps++) {
    const lineNum = i + 1;
    const method = methodsByStartLine.get(lineNum);
    if (method) {
      return method;
    }
    if (!ANNOTATION_GAP_LINE.test(lines[i])) {
      return null;
    }
  }
  return null;
}

/**
 * Extracts methods/functions from a list of repository files and computes which
 * @intent IDs cover each method (via its attached METHOD anchor, or optionally
 * an explicit @intent-file FILE anchor when allowFileIntent is true).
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
    if (lines.length > 0 && lines[lines.length - 1] === '' && rawContent.endsWith('\n')) {
      lines.pop();
    }
    const methods = extractMethodsFromLines(language, lines);
    const fileAnchors = anchorsByFile.get(relStr) ?? [];

    for (const m of methods) {
      const covering = new Set<string>();

      for (const a of fileAnchors) {
        if (
          a.scope === 'METHOD' &&
          a.symbolName === m.name &&
          m.startLine >= a.startLine &&
          m.startLine <= a.endLine
        ) {
          covering.add(a.intentId);
        }
        if (options.allowFileIntent && a.scope === 'FILE') {
          covering.add(a.intentId);
        }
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
