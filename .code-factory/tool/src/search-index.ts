import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import {
  cosineSimilarity,
  createEmbeddingProviderFromEnv,
  type EmbeddingProvider,
} from './embeddings.js';
import { IntentRepository } from './intent-repository.js';
import { IntentScanner } from './intent-scanner.js';
import { inferLanguageFromPath } from './method-extractor.js';
import {
  CURRENT_INTENT_SCHEMA_VERSION,
  type Anchor,
  type FindSimilarOptions,
  type IntentEntry,
  type IntentSearchDocument,
  type IntentSearchHit,
  type IntentSearchOptions,
  type SimilarIntentPair,
} from './types.js';

export interface IntentSearchBackend {
  readonly name: string;
  indexDocuments(docs: IntentSearchDocument[], dimensions: number): Promise<{ indexed: number; backend: string }>;
  search(queryText: string, queryVector: number[], options?: IntentSearchOptions): Promise<IntentSearchHit[]>;
  findSimilarPairs(options?: FindSimilarOptions): Promise<SimilarIntentPair[]>;
}

function buildSearchableText(entry: IntentEntry, anchors: Anchor[]): string {
  const parts = [
    entry.title,
    entry.symbolName ?? '',
    entry.signature ?? '',
    entry.module ?? '',
    entry.reason,
    entry.whyThisWorkedBest,
    entry.invariants.join(' '),
    entry.lessonsLearned.join(' '),
    entry.tags.join(' '),
    anchors.map((a) => `${a.symbolName ?? ''} ${a.title ?? ''} ${a.filePath}`).join(' '),
  ];
  return parts.filter((p) => p && p.trim().length > 0).join('\n');
}

function resolveDocumentLanguages(entry: IntentEntry, anchors: Anchor[]): { primary: string; all: string[] } {
  const set = new Set<string>();
  if (entry.language && entry.language.trim()) {
    set.add(entry.language.trim().toLowerCase());
  }
  for (const a of anchors) {
    const inferred = inferLanguageFromPath(a.filePath);
    if (inferred !== 'unknown') {
      set.add(inferred);
    }
  }
  const all = Array.from(set);
  const primary = entry.language?.trim().toLowerCase() || all[0] || 'unknown';
  return { primary, all: all.length > 0 ? all : ['unknown'] };
}

function toHit(doc: IntentSearchDocument, score: number): IntentSearchHit {
  return {
    score: Number(score.toFixed(4)),
    intentId: doc.id,
    title: doc.title,
    language: doc.language,
    runtime: doc.runtime,
    framework: doc.framework,
    layer: doc.layer,
    module: doc.module,
    sourceRepo: doc.sourceRepo,
    symbolName: doc.symbolName,
    symbolKind: doc.symbolKind,
    sideEffects: doc.sideEffects,
    status: doc.status,
    reason: doc.reason,
    files: doc.files,
    tags: doc.tags,
    createdAt: doc.createdAt,
    updatedAt: doc.updatedAt,
  };
}

// The hash embedding of a long text is blurred; a word of the query in the
// title or the file name says more than one in the text.
const NAME_WEIGHT = 0.6;
const TEXT_WEIGHT = 0.3;
// More than all else together: a query that names an ID wants that intent first.
const ID_BONUS = 2;

function words(text: string): Set<string> {
  const spaced = text.replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase();
  return new Set(spaced.split(/[^\p{L}\p{N}]+/u).filter((word) => word.length > 1));
}

function wordScore(query: Set<string>, doc: IntentSearchDocument): number {
  if (!query.size) return 0;
  const share = (text: string) => {
    const found = words(text);
    return [...query].filter((word) => found.has(word)).length / query.size;
  };
  const name = [doc.id, doc.title, doc.symbolName ?? '', ...doc.files.map((file) => path.basename(file))].join(' ');
  return NAME_WEIGHT * share(name) + TEXT_WEIGHT * share(doc.searchableText);
}

function matchesMetadataFilters(doc: IntentSearchDocument, options: IntentSearchOptions): boolean {
  if (options.language) {
    const want = options.language.trim().toLowerCase();
    if (doc.language !== want && !doc.languages.includes(want)) {
      return false;
    }
  }
  if (options.runtime) {
    if ((doc.runtime ?? '').toLowerCase() !== options.runtime.trim().toLowerCase()) {
      return false;
    }
  }
  if (options.framework) {
    if ((doc.framework ?? '').toLowerCase() !== options.framework.trim().toLowerCase()) {
      return false;
    }
  }
  if (options.layer) {
    if ((doc.layer ?? '').toLowerCase() !== options.layer.trim().toLowerCase()) {
      return false;
    }
  }
  if (options.module) {
    if ((doc.module ?? '').toLowerCase() !== options.module.trim().toLowerCase()) {
      return false;
    }
  }
  if (options.sourceRepo) {
    if ((doc.sourceRepo ?? '').toLowerCase() !== options.sourceRepo.trim().toLowerCase()) {
      return false;
    }
  }
  if (options.status) {
    if (doc.status.toUpperCase() !== options.status.trim().toUpperCase()) {
      return false;
    }
  }
  if (options.symbolKind) {
    if ((doc.symbolKind ?? '').toLowerCase() !== options.symbolKind.trim().toLowerCase()) {
      return false;
    }
  }
  if (options.sideEffects) {
    if ((doc.sideEffects ?? '').toLowerCase() !== options.sideEffects.trim().toLowerCase()) {
      return false;
    }
  }
  return true;
}

function areRuntimesCompatible(left: IntentSearchDocument, right: IntentSearchDocument, requireCompatible: boolean): boolean {
  if (!requireCompatible) return true;
  if (left.runtime && right.runtime && left.runtime !== right.runtime) {
    return false;
  }
  return true;
}

function buildMergeSuggestion(left: IntentSearchDocument, right: IntentSearchDocument, similarity: number): string {
  const pct = Math.round(similarity * 100);
  const envLabel = left.runtime && left.runtime === right.runtime ? `${left.language}/${left.runtime}` : left.language;
  return (
    `Both ${left.id} and ${right.id} are ${envLabel} intents (${pct}% semantic similarity). ` +
    `Consider extracting shared logic into a common ${envLabel} module/component.`
  );
}

/**
 * Local file-backed vector search index stored at <repoRoot>/.code-factory/intent-index.json.
 * Ideal for local dev, small/medium repos, and zero-infra CI testing.
 */
export class LocalVectorSearchBackend implements IntentSearchBackend {
  readonly name = 'local-vector';
  private readonly indexFilePath: string;

  constructor(private readonly repoRoot: string) {
    this.indexFilePath = path.resolve(repoRoot, '.code-factory', 'intent-index.json');
  }

  /** Changes when a record is added, changed or removed. */
  private fingerprint(): string {
    const dir = path.resolve(this.repoRoot, '.code-factory', 'intents');
    const hash = crypto.createHash('sha256');
    for (const name of fs.existsSync(dir) ? fs.readdirSync(dir).sort() : []) {
      const { size, mtimeMs } = fs.statSync(path.join(dir, name));
      hash.update(`${name}:${size}:${mtimeMs}\n`);
    }
    return hash.digest('hex');
  }

  /** The index is missing or older than the records. */
  isStale(): boolean {
    try {
      const index = JSON.parse(fs.readFileSync(this.indexFilePath, 'utf8')) as { fingerprint?: string };
      return index.fingerprint !== this.fingerprint();
    } catch {
      return true;
    }
  }

  private loadDocs(): IntentSearchDocument[] {
    if (!fs.existsSync(this.indexFilePath)) {
      return [];
    }
    const raw = JSON.parse(fs.readFileSync(this.indexFilePath, 'utf8')) as {
      documents?: IntentSearchDocument[];
    };
    return Array.isArray(raw.documents) ? raw.documents : [];
  }

  async indexDocuments(
    docs: IntentSearchDocument[],
    dimensions: number
  ): Promise<{ indexed: number; backend: string }> {
    fs.mkdirSync(path.dirname(this.indexFilePath), { recursive: true });
    // Written beside it first: another session may be reading the index.
    const partial = `${this.indexFilePath}.${process.pid}`;
    fs.writeFileSync(
      partial,
      JSON.stringify(
        {
          schemaVersion: CURRENT_INTENT_SCHEMA_VERSION,
          indexedAt: new Date().toISOString(),
          fingerprint: this.fingerprint(),
          dimensions,
          documents: docs,
        },
        null,
        2
      ),
      'utf8'
    );
    fs.renameSync(partial, this.indexFilePath);
    return { indexed: docs.length, backend: this.name };
  }

  async search(
    queryText: string,
    queryVector: number[],
    options: IntentSearchOptions = {}
  ): Promise<IntentSearchHit[]> {
    const docs = this.loadDocs();
    const topK = options.topK ?? 10;
    const minScore = options.minScore ?? 0.05;
    const queryWords = words(queryText);
    const queryIds = new Set(queryText.toUpperCase().match(/[A-Z0-9_]+-\d+/g) ?? []);

    const scored: IntentSearchHit[] = [];
    for (const doc of docs) {
      if (!matchesMetadataFilters(doc, options)) {
        continue;
      }
      const score = cosineSimilarity(queryVector, doc.embedding) + wordScore(queryWords, doc)
        + (queryIds.has(doc.id.toUpperCase()) ? ID_BONUS : 0);
      if (score >= minScore) {
        scored.push(toHit(doc, score));
      }
    }

    scored.sort((a, b) => b.score - a.score);
    return scored.slice(0, topK);
  }

  async findSimilarPairs(options: FindSimilarOptions = {}): Promise<SimilarIntentPair[]> {
    const docs = this.loadDocs().filter((d) => d.status.toUpperCase() === 'ACTIVE');
    const minSimilarity = options.minSimilarity ?? 0.55;
    const topK = options.topK ?? 20;
    const langFilter = options.language?.trim().toLowerCase();
    const runtimeFilter = options.runtime?.trim().toLowerCase();
    const requireCompatibleRuntime = options.requireCompatibleRuntime ?? true;

    const pairs: SimilarIntentPair[] = [];

    for (let i = 0; i < docs.length; i++) {
      const left = docs[i];
      if (left.language === 'unknown') continue;
      if (langFilter && left.language !== langFilter) continue;
      if (runtimeFilter && (left.runtime ?? '').toLowerCase() !== runtimeFilter) continue;

      for (let j = i + 1; j < docs.length; j++) {
        const right = docs[j];
        // HARD GUARDRAIL: Never propose merging intents from different languages (e.g. java vs javascript)
        if (left.language !== right.language) {
          continue;
        }
        if (runtimeFilter && (right.runtime ?? '').toLowerCase() !== runtimeFilter) {
          continue;
        }
        if (!areRuntimesCompatible(left, right, requireCompatibleRuntime)) {
          continue;
        }
        if (options.requireSameFramework && (left.framework ?? '') !== (right.framework ?? '')) {
          continue;
        }

        const sim = cosineSimilarity(left.embedding, right.embedding);
        if (sim >= minSimilarity) {
          pairs.push({
            similarity: Number(sim.toFixed(4)),
            language: left.language,
            runtime: left.runtime === right.runtime ? left.runtime : null,
            framework: left.framework === right.framework ? left.framework : null,
            left: toHit(left, sim),
            right: toHit(right, sim),
            mergeSuggestion: buildMergeSuggestion(left, right, sim),
          });
        }
      }
    }

    pairs.sort((a, b) => b.similarity - a.similarity);
    return pairs.slice(0, topK);
  }
}

export interface ElasticsearchConfig {
  url: string;
  indexName: string;
  apiKey?: string;
  username?: string;
  password?: string;
}

/**
 * Elasticsearch 8+ dense_vector kNN + keyword-filtered search backend for large Intent DBs.
 * Enforces hard `term` filters on `language` (and optional `runtime`/`framework`/`layer`/`status`)
 * inside kNN search so cross-language merges (e.g. Java + JS) never happen.
 */
export class ElasticsearchSearchBackend implements IntentSearchBackend {
  readonly name = 'elasticsearch';
  private readonly baseUrl: string;
  private readonly indexName: string;
  private readonly headers: Record<string, string>;

  constructor(config: ElasticsearchConfig) {
    this.baseUrl = config.url.replace(/\/+$/, '');
    this.indexName = config.indexName;
    this.headers = { 'Content-Type': 'application/json' };
    if (config.apiKey) {
      this.headers.Authorization = `ApiKey ${config.apiKey}`;
    } else if (config.username && config.password) {
      const encoded = Buffer.from(`${config.username}:${config.password}`).toString('base64');
      this.headers.Authorization = `Basic ${encoded}`;
    }
  }

  private async ensureIndex(dimensions: number): Promise<void> {
    const head = await fetch(`${this.baseUrl}/${encodeURIComponent(this.indexName)}`, {
      method: 'HEAD',
      headers: this.headers,
    });
    if (head.ok) {
      return;
    }

    const mapping = {
      mappings: {
        properties: {
          schemaVersion: { type: 'integer' },
          id: { type: 'keyword' },
          title: { type: 'text' },
          status: { type: 'keyword' },
          language: { type: 'keyword' },
          languages: { type: 'keyword' },
          languageVersion: { type: 'keyword' },
          runtime: { type: 'keyword' },
          framework: { type: 'keyword' },
          layer: { type: 'keyword' },
          module: { type: 'keyword' },
          sourceRepo: { type: 'keyword' },
          symbolName: { type: 'keyword' },
          symbolKind: { type: 'keyword' },
          signature: { type: 'text' },
          sideEffects: { type: 'keyword' },
          reusability: { type: 'keyword' },
          reason: { type: 'text' },
          whyThisWorkedBest: { type: 'text' },
          invariants: { type: 'text' },
          tags: { type: 'keyword' },
          files: { type: 'keyword' },
          searchableText: { type: 'text' },
          createdAt: { type: 'date' },
          updatedAt: { type: 'date' },
          createdBy: { type: 'keyword' },
          embedding: {
            type: 'dense_vector',
            dims: dimensions,
            index: true,
            similarity: 'cosine',
          },
        },
      },
    };

    const createRes = await fetch(`${this.baseUrl}/${encodeURIComponent(this.indexName)}`, {
      method: 'PUT',
      headers: this.headers,
      body: JSON.stringify(mapping),
    });
    if (!createRes.ok) {
      throw new Error(`Elasticsearch index creation failed (${createRes.status}): ${await createRes.text()}`);
    }
  }

  async indexDocuments(
    docs: IntentSearchDocument[],
    dimensions: number
  ): Promise<{ indexed: number; backend: string }> {
    await this.ensureIndex(dimensions);
    if (docs.length === 0) {
      return { indexed: 0, backend: this.name };
    }

    const ndjsonLines: string[] = [];
    for (const doc of docs) {
      const docId = doc.sourceRepo ? `${doc.sourceRepo}::${doc.id}` : doc.id;
      ndjsonLines.push(JSON.stringify({ index: { _index: this.indexName, _id: docId } }));
      ndjsonLines.push(JSON.stringify(doc));
    }

    const bulkRes = await fetch(`${this.baseUrl}/_bulk?refresh=true`, {
      method: 'POST',
      headers: {
        ...this.headers,
        'Content-Type': 'application/x-ndjson',
      },
      body: `${ndjsonLines.join('\n')}\n`,
    });

    if (!bulkRes.ok) {
      throw new Error(`Elasticsearch bulk index failed (${bulkRes.status}): ${await bulkRes.text()}`);
    }
    return { indexed: docs.length, backend: this.name };
  }

  async search(
    queryText: string,
    queryVector: number[],
    options: IntentSearchOptions = {}
  ): Promise<IntentSearchHit[]> {
    const topK = options.topK ?? 10;
    const minScore = options.minScore ?? 0.05;
    const filters: Array<Record<string, unknown>> = [];

    if (options.language) filters.push({ term: { languages: options.language.trim().toLowerCase() } });
    if (options.runtime) filters.push({ term: { runtime: options.runtime.trim().toLowerCase() } });
    if (options.framework) filters.push({ term: { framework: options.framework.trim().toLowerCase() } });
    if (options.layer) filters.push({ term: { layer: options.layer.trim().toLowerCase() } });
    if (options.module) filters.push({ term: { module: options.module.trim().toLowerCase() } });
    if (options.sourceRepo) filters.push({ term: { sourceRepo: options.sourceRepo.trim() } });
    if (options.status) filters.push({ term: { status: options.status.trim().toUpperCase() } });
    if (options.symbolKind) filters.push({ term: { symbolKind: options.symbolKind.trim().toLowerCase() } });
    if (options.sideEffects) filters.push({ term: { sideEffects: options.sideEffects.trim().toLowerCase() } });

    const body: Record<string, unknown> = {
      size: topK,
      knn: {
        field: 'embedding',
        query_vector: queryVector,
        k: topK,
        num_candidates: Math.max(topK * 5, 50),
        ...(filters.length > 0 ? { filter: filters } : {}),
      },
      query: {
        bool: {
          should: [
            {
              multi_match: {
                query: queryText,
                fields: ['title^3', 'symbolName^2', 'reason^2', 'searchableText'],
                boost: 0.25,
              },
            },
          ],
          ...(filters.length > 0 ? { filter: filters } : {}),
        },
      },
    };

    const res = await fetch(`${this.baseUrl}/${encodeURIComponent(this.indexName)}/_search`, {
      method: 'POST',
      headers: this.headers,
      body: JSON.stringify(body),
    });

    if (!res.ok) {
      throw new Error(`Elasticsearch search failed (${res.status}): ${await res.text()}`);
    }

    const json = (await res.json()) as {
      hits?: { hits?: Array<{ _score: number; _source: IntentSearchDocument }> };
    };
    const hits = json.hits?.hits ?? [];
    return hits
      .filter((h) => h._score >= minScore)
      .map((h) => toHit(h._source, h._score));
  }

  async findSimilarPairs(options: FindSimilarOptions = {}): Promise<SimilarIntentPair[]> {
    const minSimilarity = options.minSimilarity ?? 0.55;
    const topK = options.topK ?? 20;
    const requireCompatibleRuntime = options.requireCompatibleRuntime ?? true;
    const filters: Array<Record<string, unknown>> = [{ term: { status: 'ACTIVE' } }];
    if (options.language) filters.push({ term: { language: options.language.trim().toLowerCase() } });
    if (options.runtime) filters.push({ term: { runtime: options.runtime.trim().toLowerCase() } });

    const listRes = await fetch(`${this.baseUrl}/${encodeURIComponent(this.indexName)}/_search`, {
      method: 'POST',
      headers: this.headers,
      body: JSON.stringify({
        size: 1000,
        query: { bool: { filter: filters } },
      }),
    });
    if (!listRes.ok) {
      throw new Error(`Elasticsearch scan failed (${listRes.status}): ${await listRes.text()}`);
    }

    const listJson = (await listRes.json()) as {
      hits?: { hits?: Array<{ _source: IntentSearchDocument }> };
    };
    const docs = (listJson.hits?.hits ?? []).map((h) => h._source);
    const seenPairs = new Set<string>();
    const pairs: SimilarIntentPair[] = [];

    for (const doc of docs) {
      if (!doc.language || doc.language === 'unknown' || !Array.isArray(doc.embedding)) {
        continue;
      }
      const knnFilters: Array<Record<string, unknown>> = [
        { term: { language: doc.language } },
        { term: { status: 'ACTIVE' } },
      ];
      if (options.requireSameFramework && doc.framework) {
        knnFilters.push({ term: { framework: doc.framework } });
      }

      const knnRes = await fetch(`${this.baseUrl}/${encodeURIComponent(this.indexName)}/_search`, {
        method: 'POST',
        headers: this.headers,
        body: JSON.stringify({
          size: 10,
          knn: {
            field: 'embedding',
            query_vector: doc.embedding,
            k: 10,
            num_candidates: 50,
            filter: knnFilters,
          },
        }),
      });
      if (!knnRes.ok) continue;

      const knnJson = (await knnRes.json()) as {
        hits?: { hits?: Array<{ _score: number; _source: IntentSearchDocument }> };
      };

      for (const hit of knnJson.hits?.hits ?? []) {
        const other = hit._source;
        if (other.id === doc.id || other.language !== doc.language) continue;
        if (!areRuntimesCompatible(doc, other, requireCompatibleRuntime)) continue;
        const pairKey = [doc.id, other.id].sort().join('::');
        if (seenPairs.has(pairKey)) continue;
        seenPairs.add(pairKey);

        const sim = cosineSimilarity(doc.embedding, other.embedding);
        if (sim >= minSimilarity) {
          pairs.push({
            similarity: Number(sim.toFixed(4)),
            language: doc.language,
            runtime: doc.runtime === other.runtime ? doc.runtime : null,
            framework: doc.framework === other.framework ? doc.framework : null,
            left: toHit(doc, sim),
            right: toHit(other, sim),
            mergeSuggestion: buildMergeSuggestion(doc, other, sim),
          });
        }
      }
    }

    pairs.sort((a, b) => b.similarity - a.similarity);
    return pairs.slice(0, topK);
  }
}

/**
 * Selects Elasticsearch when ELASTICSEARCH_URL or INTENT_SEARCH_BACKEND=elasticsearch is set;
 * otherwise defaults to the zero-infra LocalVectorSearchBackend.
 */
export function createSearchBackendFromEnv(
  repoRoot: string,
  env: NodeJS.ProcessEnv = process.env
): IntentSearchBackend {
  const backend = (env.INTENT_SEARCH_BACKEND ?? '').trim().toLowerCase();
  if (backend === 'elasticsearch' || (!backend && env.ELASTICSEARCH_URL)) {
    return new ElasticsearchSearchBackend({
      url: env.ELASTICSEARCH_URL ?? 'http://localhost:9200',
      indexName: env.ELASTICSEARCH_INDEX ?? 'code-factory-intents',
      apiKey: env.ELASTICSEARCH_API_KEY,
      username: env.ELASTICSEARCH_USERNAME,
      password: env.ELASTICSEARCH_PASSWORD,
    });
  }
  return new LocalVectorSearchBackend(repoRoot);
}

/**
 * High-level service combining scanning, embedding generation, and vector/Elasticsearch indexing.
 */
export class IntentSearchService {
  constructor(
    private readonly repo = new IntentRepository(),
    private readonly scanner = new IntentScanner(),
    private readonly embedder: EmbeddingProvider = createEmbeddingProviderFromEnv()
  ) {}

  async indexRepo(
    repoRoot: string,
    backend: IntentSearchBackend = createSearchBackendFromEnv(repoRoot)
  ): Promise<{ indexed: number; backend: string; embeddingProvider: string; dimensions: number }> {
    const scan = this.scanner.scanRepo(repoRoot, this.repo);
    const anchorsByIntent = new Map<string, Anchor[]>();
    for (const a of scan.anchors) {
      const list = anchorsByIntent.get(a.intentId) ?? [];
      list.push(a);
      anchorsByIntent.set(a.intentId, list);
    }

    const texts = scan.intents.map((entry) => buildSearchableText(entry, anchorsByIntent.get(entry.id) ?? []));
    const embeddings = await this.embedder.embed(texts);
    const nowIso = new Date().toISOString();

    const docs: IntentSearchDocument[] = scan.intents.map((entry, idx) => {
      const anchors = anchorsByIntent.get(entry.id) ?? [];
      const { primary, all } = resolveDocumentLanguages(entry, anchors);
      const files = Array.from(new Set(anchors.map((a) => a.filePath)));
      return {
        schemaVersion: entry.schemaVersion ?? CURRENT_INTENT_SCHEMA_VERSION,
        id: entry.id,
        title: entry.title,
        status: entry.status,
        language: primary,
        languages: all,
        languageVersion: entry.languageVersion ?? null,
        runtime: entry.runtime ?? null,
        framework: entry.framework ?? null,
        layer: entry.layer ?? null,
        module: entry.module ?? null,
        sourceRepo: entry.sourceRepo ?? null,
        symbolName: entry.symbolName ?? null,
        symbolKind: entry.symbolKind ?? null,
        signature: entry.signature ?? null,
        sideEffects: entry.sideEffects ?? null,
        reusability: entry.reusability ?? null,
        reason: entry.reason,
        whyThisWorkedBest: entry.whyThisWorkedBest,
        invariants: entry.invariants,
        tags: entry.tags,
        files,
        searchableText: texts[idx],
        embedding: embeddings[idx],
        createdAt: entry.createdAt ?? entry.updatedAt ?? nowIso,
        updatedAt: entry.updatedAt ?? nowIso,
        createdBy: entry.createdBy ?? null,
      };
    });

    const result = await backend.indexDocuments(docs, this.embedder.dimensions);
    return {
      ...result,
      embeddingProvider: this.embedder.name,
      dimensions: this.embedder.dimensions,
    };
  }

  async search(
    repoRoot: string,
    query: string,
    options: IntentSearchOptions = {},
    backend: IntentSearchBackend = createSearchBackendFromEnv(repoRoot)
  ): Promise<IntentSearchHit[]> {
    if (backend instanceof LocalVectorSearchBackend && backend.isStale()) {
      await this.indexRepo(repoRoot, backend);
    }
    const [queryVector] = await this.embedder.embed([query]);
    return backend.search(query, queryVector, options);
  }

  async findSimilar(
    repoRoot: string,
    options: FindSimilarOptions = {},
    backend: IntentSearchBackend = createSearchBackendFromEnv(repoRoot)
  ): Promise<SimilarIntentPair[]> {
    if (backend instanceof LocalVectorSearchBackend && backend.isStale()) {
      await this.indexRepo(repoRoot, backend);
    }
    return backend.findSimilarPairs(options);
  }
}
