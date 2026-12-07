export const CURRENT_INTENT_SCHEMA_VERSION = 1;

export type IntentStatus = 'ACTIVE' | 'SUPERSEDED' | 'DEPRECATED';
export type SymbolKind = 'method' | 'function' | 'class' | 'file';
export type SideEffectKind = 'pure' | 'io' | 'db' | 'network' | 'state';
export type ReusabilityKind = 'shared-candidate' | 'domain-specific' | 'internal';

/**
 * Git-tracked Intent DB record stored under .code-factory/intents/<ID>.yaml.
 * Includes schemaVersion, timestamps, provenance, and language/runtime compatibility
 * metadata so records stay forward-compatible as the Intent DB grows.
 */
export interface IntentEntry {
  /** Schema version for forward/backward compatibility migrations. */
  schemaVersion: number;
  id: string;
  title: string;
  status: string;

  // --- Compatibility & Merge-Safety Metadata ---
  /** Primary programming language (e.g. typescript, javascript, python, java, csharp, go, rust, kotlin). */
  language?: string | null;
  /** Optional language/toolchain version (e.g. ts-5.7, java-21, python-3.12). */
  languageVersion?: string | null;
  /** Optional target runtime (e.g. node, browser, jvm, cpython, edge) to prevent incompatible merges. */
  runtime?: string | null;
  /** Optional framework (e.g. angular, spring-boot, fastapi, react). */
  framework?: string | null;
  /** Optional architectural layer (e.g. shared, domain, application, ui, infrastructure). */
  layer?: string | null;
  /** Optional module, package, or bounded context name (e.g. billing, checkout, auth). */
  module?: string | null;
  /** Optional source repository identifier (useful when indexing multiple repos into one Elasticsearch cluster). */
  sourceRepo?: string | null;

  // --- Symbol & Behavioral Metadata ---
  /** Anchored symbol name (e.g. CheckoutService.createOrder). */
  symbolName?: string | null;
  /** Kind of anchored symbol (method, function, class, file). */
  symbolKind?: string | null;
  /** Optional method/function signature (e.g. "(amount: number, currency: string) => Money"). */
  signature?: string | null;
  /** Optional side-effect profile (pure, io, db, network, state). */
  sideEffects?: string | null;
  /** Optional reusability hint (shared-candidate, domain-specific, internal). */
  reusability?: string | null;

  // --- Rationale & Memory ---
  reason: string;
  whyThisWorkedBest: string;
  alternativesRejected: string[];
  lessonsLearned: string[];
  invariants: string[];
  tags: string[];
  linkedIssueId?: string | null;
  /** If status is SUPERSEDED, points to the replacing Intent ID. */
  supersededBy?: string | null;

  // --- Provenance & Timestamps ---
  /** ISO-8601 creation timestamp (preserved across updates). */
  createdAt?: string;
  /** ISO-8601 last-modified timestamp. */
  updatedAt?: string;
  /** Author or agent who created the record (e.g. human:alice, agent:claude). */
  createdBy?: string | null;
  /** Optional reviewer/approver. */
  reviewedBy?: string | null;

  /** Recorded SHA-256 content hashes per anchor key for code-drift detection. */
  anchorHashes: Record<string, string>;

  /** Forward-compatible custom metadata bag preserved untouched across versions. */
  metadata?: Record<string, unknown>;
}

export type AnchorScope = 'METHOD' | 'FILE';

export interface Anchor {
  anchorKey: string;
  intentId: string;
  scope: AnchorScope;
  filePath: string;
  symbolName: string | null;
  startLine: number;
  endLine: number;
  title: string | null;
  contentHash: string;
  recordedHash: string | null;
  drifted: boolean;
  snippet: string;
}

export interface ExtractedMethod {
  name: string;
  kind: 'method' | 'function';
  filePath: string;
  language: string;
  startLine: number;
  endLine: number;
  coveredByIntentIds: string[];
}

export interface BrokenReference {
  intentId: string;
  filePath: string;
  lineNumber: number;
  message: string;
}

export interface InvalidAnchor {
  intentIds: string[];
  filePath: string;
  lineNumber: number;
  message: string;
}

export interface ScanReport {
  repoRoot: string;
  scannedAt: string;
  intents: IntentEntry[];
  anchors: Anchor[];
  brokenReferences: BrokenReference[];
  invalidAnchors: InvalidAnchor[];
  orphanedIntentIds: string[];
  driftedAnchorKeys: string[];
}

export interface TestFailure {
  filePath: string;
  lineNumber: number | null;
  message: string;
}

export type IntentTestType =
  | 'INTENT_LINKS_VALID'
  | 'INTENT_COVERAGE'
  | 'INTENT_METHOD_COVERAGE'
  | 'INTENT_NO_DRIFT'
  | 'INTENT_NO_ORPHANS';

export interface IntentTestResult {
  testId: string;
  name: string;
  type: IntentTestType;
  passed: boolean;
  checkedFiles: number;
  failures: TestFailure[];
}

export interface IntentTestSuiteReport {
  repoRoot: string;
  executedAt: string;
  passed: boolean;
  totalTests: number;
  passedTests: number;
  failedTests: number;
  results: IntentTestResult[];
  scanSummary: {
    intentCount: number;
    anchorCount: number;
    brokenReferenceCount: number;
    invalidAnchorCount: number;
    orphanedIntentCount: number;
    driftedAnchorCount: number;
  };
}

export interface IntentTestOptions {
  /** Fail if any anchored code block has drifted from its recorded SHA-256 hash. */
  strictDrift?: boolean;
  /** Fail if any ACTIVE intent is not referenced by any @intent or @intent-file anchor. */
  strictOrphans?: boolean;
  /** Fail if any method/function lacks a method-level @intent:ID annotation above it. */
  requireMethodIntent?: boolean;
  /** When requireMethodIntent is true, allow an explicit @intent-file:ID to satisfy methods in that file. */
  allowFileIntentForMethods?: boolean;
  /** Additional file globs that must have at least one @intent or @intent-file anchor. */
  coverageGlobs?: string[];
  /** Optional path globs to restrict INTENT_LINKS_VALID and method coverage checks. */
  paths?: string[];
}

export interface IntentSearchDocument {
  schemaVersion: number;
  id: string;
  title: string;
  status: string;
  language: string;
  languages: string[];
  languageVersion: string | null;
  runtime: string | null;
  framework: string | null;
  layer: string | null;
  module: string | null;
  sourceRepo: string | null;
  symbolName: string | null;
  symbolKind: string | null;
  signature: string | null;
  sideEffects: string | null;
  reusability: string | null;
  reason: string;
  whyThisWorkedBest: string;
  invariants: string[];
  tags: string[];
  files: string[];
  searchableText: string;
  embedding: number[];
  createdAt: string;
  updatedAt: string;
  createdBy: string | null;
}

export interface IntentSearchOptions {
  /** Hard filter by language (e.g. typescript, java, python) — prevents cross-language matches. */
  language?: string;
  /** Hard filter by runtime (e.g. node, browser, jvm). */
  runtime?: string;
  /** Hard filter by framework (e.g. spring-boot, angular). */
  framework?: string;
  /** Hard filter by layer (e.g. shared, domain, application, ui). */
  layer?: string;
  /** Hard filter by module/bounded context. */
  module?: string;
  /** Hard filter by source repository. */
  sourceRepo?: string;
  /** Hard filter by status (e.g. ACTIVE). */
  status?: string;
  /** Hard filter by symbolKind (e.g. method, function, class, file). */
  symbolKind?: string;
  /** Hard filter by sideEffects (pure, io, db, network, state). */
  sideEffects?: string;
  /** Maximum number of results to return (default 10). */
  topK?: number;
  /** Minimum similarity score in [0, 1] (default 0.05). */
  minScore?: number;
}

export interface IntentSearchHit {
  score: number;
  intentId: string;
  title: string;
  language: string;
  runtime: string | null;
  framework: string | null;
  layer: string | null;
  module: string | null;
  sourceRepo: string | null;
  symbolName: string | null;
  symbolKind: string | null;
  sideEffects: string | null;
  status: string;
  reason: string;
  files: string[];
  tags: string[];
  createdAt: string;
  updatedAt: string;
}

export interface SimilarIntentPair {
  similarity: number;
  language: string;
  runtime: string | null;
  framework: string | null;
  left: IntentSearchHit;
  right: IntentSearchHit;
  mergeSuggestion: string;
}

export interface FindSimilarOptions {
  /** Restrict duplicate/merge search to a single language. Cross-language pairs are NEVER returned. */
  language?: string;
  /** Restrict to a specific runtime (e.g. node, browser, jvm). */
  runtime?: string;
  /** Prevent pairing intents with conflicting explicit runtimes (default: true). */
  requireCompatibleRuntime?: boolean;
  /** Require both intents to match on framework when set. */
  requireSameFramework?: boolean;
  /** Minimum cosine similarity threshold in [0, 1] (default 0.55). */
  minSimilarity?: number;
  /** Maximum number of similar pairs to return (default 20). */
  topK?: number;
}
