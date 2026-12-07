import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { scanRelativeFiles } from './file-scanner.js';
import { normalizePath } from './glob.js';
import { IntentRepository } from './intent-repository.js';
import {
  extractMethodsFromLines,
  findAttachedMethod,
  inferLanguageFromPath,
  type MethodSpan,
} from './method-extractor.js';
import type {
  Anchor,
  BrokenReference,
  IntentEntry,
  InvalidAnchor,
  ScanReport,
} from './types.js';

const SCANNABLE_EXTENSIONS = new Set([
  '.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs',
  '.py', '.java', '.cs', '.go', '.rs', '.kt', '.vue', '.html', '.css', '.scss',
]);

const LEGACY_REGION = /^\s*(?:\/\/|#|\/\*)\s*#region\s+@intent:([A-Za-z0-9_,-]+)/;
const FILE_INTENT = /^\s*(?:\/\/|#|\/\*)\s*@intent-file:([A-Za-z0-9_,-]+)(?:\s+(.*?))?(?:\s*\*\/)?\s*$/;
const METHOD_INTENT = /^\s*(?:\/\/|#|\/\*)\s*@intent:([A-Za-z0-9_,-]+)(?:\s+(.*?))?(?:\s*\*\/)?\s*$/;

function isScannable(relPath: string): boolean {
  const lower = relPath.toLowerCase();
  for (const ext of SCANNABLE_EXTENSIONS) {
    if (lower.endsWith(ext)) {
      return true;
    }
  }
  return false;
}

function parseIds(raw: string): string[] {
  return raw
    .split(',')
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
}

function joinLines(lines: string[], startLine1: number, endLine1: number): string {
  const start = Math.max(0, startLine1 - 1);
  const end = Math.min(lines.length, endLine1);
  return lines.slice(start, end).join('\n');
}

function buildSnippet(lines: string[], startLine1: number, endLine1: number, maxLines: number): string {
  const start = Math.max(0, startLine1 - 1);
  const boundedEnd = Math.min(lines.length, endLine1);
  const end = Math.min(boundedEnd, start + maxLines);
  const snippetLines = lines.slice(start, end);
  if (end < boundedEnd) {
    snippetLines.push('// ... (truncated)');
  }
  return snippetLines.join('\n');
}

function sha256Short(input: string): string {
  const hex = crypto.createHash('sha256').update(input, 'utf8').digest('hex');
  return `sha256:${hex.slice(0, 16)}`;
}

/**
 * Pure scanner extracting annotation-style single-method anchors (`@intent:ID` placed
 * directly above one method/function block) and explicit file-level anchors (`@intent-file:ID`).
 */
export class IntentScanner {
  scan(repoRoot: string, allRelativeFiles: string[], intents: IntentEntry[]): ScanReport {
    const normalizedRoot = path.resolve(repoRoot);
    const intentById = new Map<string, IntentEntry>();
    for (const entry of intents) {
      if (entry.id && entry.id.trim()) {
        intentById.set(entry.id, entry);
      }
    }

    const anchors: Anchor[] = [];
    const brokenReferences: BrokenReference[] = [];
    const invalidAnchors: InvalidAnchor[] = [];
    const referencedIntentIds = new Set<string>();
    const driftedAnchorKeys: string[] = [];

    for (const rel of allRelativeFiles) {
      const relStr = normalizePath(rel);
      if (!isScannable(relStr)) {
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
      // Match Java Files.readAllLines behavior: a trailing newline does not create an extra empty line.
      if (lines.length > 0 && lines[lines.length - 1] === '' && rawContent.endsWith('\n')) {
        lines.pop();
      }

      const language = inferLanguageFromPath(relStr);
      const methods = language === 'unknown' ? [] : extractMethodsFromLines(language, lines);
      const methodsByStartLine = new Map<number, MethodSpan>();
      for (const m of methods) {
        methodsByStartLine.set(m.startLine, m);
      }

      const usedKeysInFile = new Set<string>();

      for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        const lineNum = i + 1;

        const legacyRegion = LEGACY_REGION.exec(line);
        if (legacyRegion) {
          const ids = parseIds(legacyRegion[1]);
          invalidAnchors.push({
            intentIds: ids,
            filePath: relStr,
            lineNumber: lineNum,
            message: `#region @intent:${ids.join(',')} is not supported. Place @intent:ID directly above a single method, or use @intent-file:ID for a file-level intent.`,
          });
          continue;
        }

        const fileIntent = FILE_INTENT.exec(line);
        if (fileIntent) {
          const ids = parseIds(fileIntent[1]);
          const title = fileIntent[2]?.trim() || null;
          const content = joinLines(lines, 1, lines.length);
          const hash = sha256Short(content);
          const snippet = buildSnippet(lines, 1, Math.min(lines.length, 25), 25);

          for (const id of ids) {
            referencedIntentIds.add(id);
            if (!intentById.has(id)) {
              brokenReferences.push({
                intentId: id,
                filePath: relStr,
                lineNumber: lineNum,
                message: `File intent anchor references unknown Intent ID '${id}'.`,
              });
            }
            const anchorKey = `${relStr}#file:${id}`;
            const entry = intentById.get(id);
            const recorded = entry?.anchorHashes?.[anchorKey] ?? null;
            const drifted = recorded !== null && recorded !== hash;
            if (drifted) {
              driftedAnchorKeys.push(anchorKey);
            }
            anchors.push({
              anchorKey,
              intentId: id,
              scope: 'FILE',
              filePath: relStr,
              symbolName: null,
              startLine: lineNum,
              endLine: lines.length,
              title,
              contentHash: hash,
              recordedHash: recorded,
              drifted,
              snippet,
            });
          }
          continue;
        }

        const methodIntent = METHOD_INTENT.exec(line);
        if (methodIntent) {
          const ids = parseIds(methodIntent[1]);
          const title = methodIntent[2]?.trim() || null;

          for (const id of ids) {
            if (!intentById.has(id)) {
              brokenReferences.push({
                intentId: id,
                filePath: relStr,
                lineNumber: lineNum,
                message: `Method intent anchor references unknown Intent ID '${id}'.`,
              });
            }
          }

          const method = findAttachedMethod(lines, i, methodsByStartLine);
          if (!method) {
            invalidAnchors.push({
              intentIds: ids,
              filePath: relStr,
              lineNumber: lineNum,
              message: `@intent:${ids.join(',')} must be placed directly above a single method or function. Use @intent-file:${ids.join(',')} for a file-level intent.`,
            });
            continue;
          }

          const content = joinLines(lines, lineNum, method.endLine);
          const hash = sha256Short(content);
          const snippet = buildSnippet(lines, lineNum, method.endLine, 40);

          for (const id of ids) {
            referencedIntentIds.add(id);
            const baseKey = `${relStr}#method:${id}:${method.name}`;
            const anchorKey = usedKeysInFile.has(baseKey) ? `${baseKey}:${method.startLine}` : baseKey;
            usedKeysInFile.add(anchorKey);

            const entry = intentById.get(id);
            const recorded = entry?.anchorHashes?.[anchorKey] ?? null;
            const drifted = recorded !== null && recorded !== hash;
            if (drifted) {
              driftedAnchorKeys.push(anchorKey);
            }
            anchors.push({
              anchorKey,
              intentId: id,
              scope: 'METHOD',
              filePath: relStr,
              symbolName: method.name,
              startLine: lineNum,
              endLine: method.endLine,
              title,
              contentHash: hash,
              recordedHash: recorded,
              drifted,
              snippet,
            });
          }
        }
      }
    }

    const orphanedIntentIds: string[] = [];
    for (const entry of intents) {
      if (entry.status.toUpperCase() === 'ACTIVE' && !referencedIntentIds.has(entry.id)) {
        orphanedIntentIds.push(entry.id);
      }
    }

    return {
      repoRoot: normalizedRoot,
      scannedAt: new Date().toISOString(),
      intents,
      anchors,
      brokenReferences,
      invalidAnchors,
      orphanedIntentIds,
      driftedAnchorKeys,
    };
  }

  scanRepo(repoRoot: string, repo = new IntentRepository()): ScanReport {
    const allFiles = scanRelativeFiles(repoRoot);
    const intents = repo.findAll(repoRoot);
    return this.scan(repoRoot, allFiles, intents);
  }

  acknowledgeDrift(repoRoot: string, intentId: string, repo = new IntentRepository()): IntentEntry {
    const entry = repo.findById(repoRoot, intentId);
    if (!entry) {
      throw new Error(`Intent not found: ${intentId}`);
    }
    const report = this.scanRepo(repoRoot, repo);
    const refreshed: Record<string, string> = {};
    for (const anchor of report.anchors) {
      if (anchor.intentId === intentId) {
        refreshed[anchor.anchorKey] = anchor.contentHash;
      }
    }
    entry.anchorHashes = refreshed;
    return repo.save(repoRoot, entry);
  }

  mapFileToIntentIds(report: ScanReport): Record<string, string[]> {
    const map = new Map<string, Set<string>>();
    for (const anchor of report.anchors) {
      if (!map.has(anchor.filePath)) {
        map.set(anchor.filePath, new Set());
      }
      map.get(anchor.filePath)!.add(anchor.intentId);
    }
    const out: Record<string, string[]> = {};
    for (const [filePath, ids] of map.entries()) {
      out[filePath] = Array.from(ids);
    }
    return out;
  }
}
