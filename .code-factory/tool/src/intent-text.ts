import { IntentEntry } from './types.js';

const EMPTY = 'Nothing recorded yet.';
const RELATED = /^Related: (.*)$/m;

/** The intents named in `Related: INT-0001 (title); INT-0002 (title)`, the last line of a reason. */
export function relatedIntentIds(entry: IntentEntry): string[] {
  const line = RELATED.exec(entry.reason)?.[1] ?? '';
  return [...line.matchAll(/([A-Za-z0-9_-]+) \(/g)].map((match) => match[1]).filter((id) => /\d/.test(id));
}

/** Nobody has written down why yet. */
export function isEmptyIntent(entry: Pick<IntentEntry, 'reason'>): boolean {
  return !entry.reason.trim() || entry.reason.startsWith(EMPTY);
}

/** What an agent needs of a record: no metadata, no hashes, no empty lists. */
export function intentText(entry: IntentEntry): string {
  const status = entry.status.toUpperCase() === 'ACTIVE' ? '' : ` [${entry.status}]`;
  const parts = [`${entry.id}${status} ${entry.title}`, entry.reason.trim() || EMPTY];
  if (entry.whyThisWorkedBest) parts.push(`Why this worked best: ${entry.whyThisWorkedBest}`);
  for (const [heading, items] of [
    ['Rejected', entry.alternativesRejected],
    ['Rules', entry.invariants],
    ['Learned', entry.lessonsLearned],
  ] as const) {
    if (items.length) parts.push([`${heading}:`, ...items.map((item) => `- ${item}`)].join('\n'));
  }
  return parts.join('\n');
}

/** The intents of one file, then the ones they name as related. */
export function fileIntentsText(filePath: string, intents: IntentEntry[], all: IntentEntry[]): string {
  if (!intents.length) return `No intent in ${filePath}.`;
  const own = new Set(intents.map((entry) => entry.id));
  const relatedIds = new Set(intents.flatMap(relatedIntentIds));
  const related = all.filter((entry) => relatedIds.has(entry.id) && !own.has(entry.id));
  return [...intents, ...related].map(intentText).join('\n\n');
}
