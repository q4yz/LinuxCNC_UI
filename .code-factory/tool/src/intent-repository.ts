import fs from 'node:fs';
import path from 'node:path';
import YAML from 'yaml';
import { CURRENT_INTENT_SCHEMA_VERSION, type IntentEntry } from './types.js';

export const INTENTS_REL_DIR = '.code-factory/intents';

const VALID_ID = /^[A-Za-z0-9_-]+$/;
const NUMERIC_ID = /^INT-(\d+)$/;

function cleanLower(val: unknown): string | undefined {
  if (typeof val !== 'string') return undefined;
  const trimmed = val.trim().toLowerCase();
  return trimmed.length > 0 ? trimmed : undefined;
}

function cleanStr(val: unknown): string | undefined {
  if (typeof val !== 'string') return undefined;
  const trimmed = val.trim();
  return trimmed.length > 0 ? trimmed : undefined;
}

function normalizeEntry(raw: Partial<IntentEntry> | null | undefined, fallbackId?: string): IntentEntry {
  const id = (raw?.id ?? fallbackId ?? '').trim();
  const schemaVersion =
    typeof raw?.schemaVersion === 'number' && Number.isInteger(raw.schemaVersion) && raw.schemaVersion >= 1
      ? raw.schemaVersion
      : CURRENT_INTENT_SCHEMA_VERSION;

  const language = cleanLower(raw?.language);
  const languageVersion = cleanStr(raw?.languageVersion);
  const runtime = cleanLower(raw?.runtime);
  const framework = cleanLower(raw?.framework);
  const layer = cleanLower(raw?.layer);
  const mod = cleanLower(raw?.module);
  const sourceRepo = cleanStr(raw?.sourceRepo);
  const symbolName = cleanStr(raw?.symbolName);
  const symbolKind = cleanLower(raw?.symbolKind);
  const signature = cleanStr(raw?.signature);
  const sideEffects = cleanLower(raw?.sideEffects);
  const reusability = cleanLower(raw?.reusability);
  const supersededBy = cleanStr(raw?.supersededBy);
  const createdBy = cleanStr(raw?.createdBy);
  const reviewedBy = cleanStr(raw?.reviewedBy);
  const createdAt = cleanStr(raw?.createdAt);
  const updatedAt = cleanStr(raw?.updatedAt);
  const metadata =
    raw?.metadata && typeof raw.metadata === 'object' && !Array.isArray(raw.metadata)
      ? { ...raw.metadata }
      : undefined;

  const entry: IntentEntry = {
    schemaVersion,
    id,
    title: typeof raw?.title === 'string' ? raw.title : '',
    status: typeof raw?.status === 'string' && raw.status.trim() ? raw.status.trim() : 'ACTIVE',
    ...(language ? { language } : {}),
    ...(languageVersion ? { languageVersion } : {}),
    ...(runtime ? { runtime } : {}),
    ...(framework ? { framework } : {}),
    ...(layer ? { layer } : {}),
    ...(mod ? { module: mod } : {}),
    ...(sourceRepo ? { sourceRepo } : {}),
    ...(symbolName ? { symbolName } : {}),
    ...(symbolKind ? { symbolKind } : {}),
    ...(signature ? { signature } : {}),
    ...(sideEffects ? { sideEffects } : {}),
    ...(reusability ? { reusability } : {}),
    reason: typeof raw?.reason === 'string' ? raw.reason : '',
    whyThisWorkedBest: typeof raw?.whyThisWorkedBest === 'string' ? raw.whyThisWorkedBest : '',
    alternativesRejected: Array.isArray(raw?.alternativesRejected) ? raw.alternativesRejected.map(String) : [],
    lessonsLearned: Array.isArray(raw?.lessonsLearned) ? raw.lessonsLearned.map(String) : [],
    invariants: Array.isArray(raw?.invariants) ? raw.invariants.map(String) : [],
    tags: Array.isArray(raw?.tags) ? raw.tags.map(String) : [],
    linkedIssueId: raw?.linkedIssueId ?? null,
    ...(supersededBy ? { supersededBy } : {}),
    ...(createdAt ? { createdAt } : {}),
    ...(updatedAt ? { updatedAt } : {}),
    ...(createdBy ? { createdBy } : {}),
    ...(reviewedBy ? { reviewedBy } : {}),
    anchorHashes:
      raw?.anchorHashes && typeof raw.anchorHashes === 'object' && !Array.isArray(raw.anchorHashes)
        ? Object.fromEntries(Object.entries(raw.anchorHashes).map(([k, v]) => [String(k), String(v)]))
        : {},
    ...(metadata && Object.keys(metadata).length > 0 ? { metadata } : {}),
  };
  return entry;
}

export function validateIntentId(id: string): void {
  if (!id || !VALID_ID.test(id)) {
    throw new Error(`Invalid Intent ID '${id}'. Use alphanumeric characters, '-', or '_'.`);
  }
}

function resolveIntentFile(repoRoot: string, intentId: string): string {
  validateIntentId(intentId);
  return path.resolve(repoRoot, INTENTS_REL_DIR, `${intentId}.yaml`);
}

function nextIntentId(existing: IntentEntry[]): string {
  let max = 0;
  for (const entry of existing) {
    const match = NUMERIC_ID.exec(entry.id ?? '');
    if (match) {
      max = Math.max(max, Number.parseInt(match[1], 10));
    }
  }
  return `INT-${String(max + 1).padStart(4, '0')}`;
}

/**
 * Git-native YAML repository storing Intent DB records in <repoRoot>/.code-factory/intents/<ID>.yaml.
 */
export class IntentRepository {
  findAll(repoRoot: string): IntentEntry[] {
    const dir = path.resolve(repoRoot, INTENTS_REL_DIR);
    if (!fs.existsSync(dir) || !fs.statSync(dir).isDirectory()) {
      return [];
    }

    const entries: IntentEntry[] = [];
    const files = fs.readdirSync(dir).filter((f) => f.endsWith('.yaml') || f.endsWith('.yml'));

    for (const fileName of files) {
      const fullPath = path.join(dir, fileName);
      if (!fs.statSync(fullPath).isFile()) {
        continue;
      }
      const rawText = fs.readFileSync(fullPath, 'utf8');
      const parsed = YAML.parse(rawText) as Partial<IntentEntry> | null;
      const fallbackId = fileName.replace(/\.(yaml|yml)$/, '');
      entries.push(normalizeEntry(parsed, fallbackId));
    }

    entries.sort((a, b) => a.id.localeCompare(b.id));
    return entries;
  }

  findById(repoRoot: string, intentId: string): IntentEntry | null {
    const file = resolveIntentFile(repoRoot, intentId);
    if (!fs.existsSync(file) || !fs.statSync(file).isFile()) {
      return null;
    }
    const rawText = fs.readFileSync(file, 'utf8');
    const parsed = YAML.parse(rawText) as Partial<IntentEntry> | null;
    return normalizeEntry(parsed, intentId);
  }

  save(repoRoot: string, input: Partial<IntentEntry>): IntentEntry {
    let id = (input.id ?? '').trim();
    if (!id) {
      id = nextIntentId(this.findAll(repoRoot));
    }
    validateIntentId(id);

    const existing = this.findById(repoRoot, id);
    const nowIso = new Date().toISOString();

    const entry = normalizeEntry(
      {
        ...input,
        schemaVersion: input.schemaVersion ?? existing?.schemaVersion ?? CURRENT_INTENT_SCHEMA_VERSION,
        createdAt: input.createdAt ?? existing?.createdAt ?? nowIso,
        updatedAt: nowIso,
      },
      id
    );
    entry.id = id;

    const file = resolveIntentFile(repoRoot, id);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    const serialized = YAML.stringify(entry, { lineWidth: 0 });
    fs.writeFileSync(file, serialized, 'utf8');
    return entry;
  }

  delete(repoRoot: string, intentId: string): boolean {
    const file = resolveIntentFile(repoRoot, intentId);
    if (!fs.existsSync(file)) {
      return false;
    }
    fs.unlinkSync(file);
    return true;
  }
}
