export interface EmbeddingProvider {
  readonly name: string;
  readonly dimensions: number;
  embed(texts: string[]): Promise<number[][]>;
}

/**
 * Normalizes a vector to unit L2 length for cosine similarity.
 */
export function l2Normalize(vec: number[]): number[] {
  let normSq = 0;
  for (let i = 0; i < vec.length; i++) {
    normSq += vec[i] * vec[i];
  }
  if (normSq === 0) {
    return vec;
  }
  const invNorm = 1 / Math.sqrt(normSq);
  return vec.map((v) => v * invNorm);
}

export function cosineSimilarity(a: number[], b: number[]): number {
  const len = Math.min(a.length, b.length);
  if (len === 0) return 0;
  let dot = 0;
  let magA = 0;
  let magB = 0;
  for (let i = 0; i < len; i++) {
    dot += a[i] * b[i];
    magA += a[i] * a[i];
    magB += b[i] * b[i];
  }
  if (magA === 0 || magB === 0) return 0;
  return dot / (Math.sqrt(magA) * Math.sqrt(magB));
}

function fnv1a32(str: string, seed = 2166136261): number {
  let hash = seed >>> 0;
  for (let i = 0; i < str.length; i++) {
    hash ^= str.charCodeAt(i);
    hash = Math.imul(hash, 16777619) >>> 0;
  }
  return hash;
}

function tokenizeForEmbedding(text: string): string[] {
  // Split camelCase and snake_case so "formatCurrency" and "format_currency" share tokens
  const expanded = text
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_\-/.:()[\]{},;]+/g, ' ')
    .toLowerCase();

  const words = expanded
    .split(/\s+/)
    .map((w) => w.trim())
    .filter((w) => w.length >= 2);

  const features: string[] = [];
  for (const w of words) {
    features.push(`w:${w}`);
    // Add 3-char trigrams for fuzzy/stem matching (e.g. calculate/calculation, invoice/invoicing)
    if (w.length >= 4) {
      for (let i = 0; i <= w.length - 3; i++) {
        features.push(`g:${w.slice(i, i + 3)}`);
      }
    }
  }
  // Word bigrams capture phrase intent (e.g. "validate email", "calculate tax")
  for (let i = 0; i < words.length - 1; i++) {
    features.push(`b:${words[i]}_${words[i + 1]}`);
  }
  return features;
}

/**
 * Zero-dependency deterministic dense embedding provider using signed feature hashing.
 * Works completely offline for local dev and CI; swap to OpenAI/Ollama for neural embeddings.
 */
export class LocalHashEmbeddingProvider implements EmbeddingProvider {
  readonly name = 'local-hash';
  readonly dimensions: number;

  constructor(dimensions = 256) {
    this.dimensions = dimensions;
  }

  async embed(texts: string[]): Promise<number[][]> {
    return texts.map((text) => {
      const vec = new Array<number>(this.dimensions).fill(0);
      const features = tokenizeForEmbedding(text);
      for (const feat of features) {
        const idx = fnv1a32(feat, 2166136261) % this.dimensions;
        const sign = (fnv1a32(feat, 374761393) & 1) === 0 ? 1 : -1;
        const weight = feat.startsWith('w:') ? 2.0 : feat.startsWith('b:') ? 1.5 : 0.6;
        vec[idx] += sign * weight;
      }
      return l2Normalize(vec);
    });
  }
}

export interface OpenAICompatibleConfig {
  baseUrl: string;
  model: string;
  apiKey?: string;
  dimensions: number;
}

/**
 * OpenAI-compatible HTTP embedding provider (supports OpenAI, Ollama /v1, Azure, LiteLLM, vLLM).
 */
export class OpenAICompatibleEmbeddingProvider implements EmbeddingProvider {
  readonly name: string;
  readonly dimensions: number;
  private readonly baseUrl: string;
  private readonly model: string;
  private readonly apiKey?: string;

  constructor(config: OpenAICompatibleConfig) {
    this.baseUrl = config.baseUrl.replace(/\/+$/, '');
    this.model = config.model;
    this.apiKey = config.apiKey;
    this.dimensions = config.dimensions;
    this.name = `openai-compatible:${config.model}`;
  }

  async embed(texts: string[]): Promise<number[][]> {
    if (texts.length === 0) return [];
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
    };
    if (this.apiKey) {
      headers.Authorization = `Bearer ${this.apiKey}`;
    }

    const res = await fetch(`${this.baseUrl}/embeddings`, {
      method: 'POST',
      headers,
      body: JSON.stringify({
        model: this.model,
        input: texts,
      }),
    });

    if (!res.ok) {
      const errBody = await res.text();
      throw new Error(`Embedding request failed (${res.status}): ${errBody}`);
    }

    const json = (await res.json()) as {
      data: Array<{ index: number; embedding: number[] }>;
    };
    const sorted = [...json.data].sort((a, b) => a.index - b.index);
    return sorted.map((item) => l2Normalize(item.embedding));
  }
}

/**
 * Creates an EmbeddingProvider from environment variables:
 *   INTENT_EMBEDDING_PROVIDER = local | openai | ollama
 *   INTENT_EMBEDDING_MODEL    = text-embedding-3-small | nomic-embed-text | ...
 *   INTENT_EMBEDDING_BASE_URL = https://api.openai.com/v1 | http://localhost:11434/v1
 *   INTENT_EMBEDDING_API_KEY  = (or OPENAI_API_KEY)
 *   INTENT_EMBEDDING_DIMS     = 256 | 768 | 1536
 */
export function createEmbeddingProviderFromEnv(env: NodeJS.ProcessEnv = process.env): EmbeddingProvider {
  const explicit = (env.INTENT_EMBEDDING_PROVIDER ?? '').trim().toLowerCase();
  const apiKey = env.INTENT_EMBEDDING_API_KEY ?? env.OPENAI_API_KEY;
  const provider = explicit || (apiKey ? 'openai' : 'local');

  if (provider === 'ollama') {
    return new OpenAICompatibleEmbeddingProvider({
      baseUrl: env.INTENT_EMBEDDING_BASE_URL ?? 'http://localhost:11434/v1',
      model: env.INTENT_EMBEDDING_MODEL ?? 'nomic-embed-text',
      apiKey: env.INTENT_EMBEDDING_API_KEY,
      dimensions: Number(env.INTENT_EMBEDDING_DIMS ?? 768),
    });
  }

  if (provider === 'openai') {
    return new OpenAICompatibleEmbeddingProvider({
      baseUrl: env.INTENT_EMBEDDING_BASE_URL ?? 'https://api.openai.com/v1',
      model: env.INTENT_EMBEDDING_MODEL ?? 'text-embedding-3-small',
      apiKey,
      dimensions: Number(env.INTENT_EMBEDDING_DIMS ?? 1536),
    });
  }

  return new LocalHashEmbeddingProvider(Number(env.INTENT_EMBEDDING_DIMS ?? 256));
}
