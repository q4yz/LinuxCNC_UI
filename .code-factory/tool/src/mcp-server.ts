import fs from 'node:fs';
import path from 'node:path';
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { z } from 'zod';
import { normalizePath } from './glob.js';
import { fileIntentsText, intentText, isEmptyIntent } from './intent-text.js';
import { IntentRepository } from './intent-repository.js';
import { IntentScanner } from './intent-scanner.js';
import { runIntentTests } from './intent-tester.js';
import { exportStandaloneIntentTest } from './export-test.js';
import { IntentSearchService } from './search-index.js';
import type { IntentSearchHit } from './types.js';

function jsonResult(data: unknown, isError = false) {
  return {
    content: [{ type: 'text' as const, text: JSON.stringify(data, null, 2) }],
    ...(isError ? { isError: true } : {}),
  };
}

function textResult(text: string) {
  return { content: [{ type: 'text' as const, text }] };
}

// Sent to every client on connect.
const INSTRUCTIONS = `Why the code is the way it is: old requirements, failures, rejected solutions and rules that must hold.
Ask intent_for_file before you edit or explain a file, and intent_get for an ID you meet in the code (@intent:INT-0001).
Use intent_search to find where something lives. Do not open the files in .code-factory/intents/ yourself.`;

/**
 * Creates a configured MCP server exposing Code-Factory Intent DB tools.
 */
export function createIntentMcpServer(defaultRepoRoot: string = process.cwd()): McpServer {
  const resolvedDefault = path.resolve(defaultRepoRoot);
  const repository = new IntentRepository();
  const scanner = new IntentScanner();
  const searchService = new IntentSearchService(repository, scanner);

  const server = new McpServer({
    name: 'code-factory-intent',
    version: '0.3.0',
  }, { instructions: INSTRUCTIONS });

  const resolveRepo = (repoPath?: string): string =>
    repoPath && repoPath.trim() ? path.resolve(repoPath) : resolvedDefault;

  server.tool(
    'intent_list',
    'List the ID and title of every intent in a repository.',
    {
      details: z.boolean().optional().describe('Also return metadata, hashes and anchors, as JSON.'),
      repoPath: z.string().optional().describe('Path to the target repository (defaults to server workspace root).'),
    },
    async ({ repoPath, details }) => {
      const root = resolveRepo(repoPath);
      const intents = repository.findAll(root);
      if (!details) return textResult(intents.map((entry) => `${entry.id} ${entry.title}${isEmptyIntent(entry) ? ' (empty)' : ''}`).join('\n'));
      return jsonResult({ repoRoot: root, count: intents.length, intents });
    }
  );

  server.tool(
    'intent_get',
    'Why the code marked @intent:<ID> is the way it is: reason, rejected alternatives, rules.',
    {
      intentId: z.string().describe('Intent ID, e.g. INT-0001'),
      details: z.boolean().optional().describe('Also return metadata, hashes and anchors, as JSON.'),
      repoPath: z.string().optional().describe('Path to the target repository.'),
    },
    async ({ intentId, repoPath, details }) => {
      const root = resolveRepo(repoPath);
      const intent = repository.findById(root, intentId);
      if (!intent) {
        return jsonResult({ error: `Intent not found: ${intentId}` }, true);
      }
      if (!details) return textResult(intentText(intent));
      const report = scanner.scanRepo(root, repository);
      const anchors = report.anchors.filter((a) => a.intentId === intentId);
      return jsonResult({ intent, anchors });
    }
  );

  server.tool(
    'intent_for_file',
    'Why a file is the way it is: the reason, rejected alternatives and rules of its intents and the related ones. Call it before you edit or explain the file.',
    {
      filePath: z.string().describe('File path, relative to the repository or absolute, e.g. ts/shared/money.ts'),
      details: z.boolean().optional().describe('Also return metadata, hashes and anchors, as JSON.'),
      repoPath: z.string().optional().describe('Path to the target repository.'),
    },
    async ({ filePath, repoPath, details }) => {
      const root = resolveRepo(repoPath);
      const absolute = path.resolve(root, filePath);
      if (!fs.existsSync(absolute)) return jsonResult({ error: `File not found: ${filePath}` }, true);
      const normFile = normalizePath(path.relative(root, absolute));
      const report = scanner.scanRepo(root, repository);
      const anchors = report.anchors.filter((a) => a.filePath === normFile);
      const intentIds = new Set(anchors.map((a) => a.intentId));
      const intents = report.intents.filter((i) => intentIds.has(i.id));
      if (!details) return textResult(fileIntentsText(normFile, intents, report.intents));
      return jsonResult({ filePath: normFile, intents, anchors });
    }
  );

  server.tool(
    'intent_scan',
    'Scan a repository for method-level @intent:ID annotations and file-level @intent-file:ID anchors, broken references, invalid/misplaced anchors, orphaned intents, and code drift.',
    {
      repoPath: z.string().optional().describe('Path to the target repository.'),
    },
    async ({ repoPath }) => {
      const root = resolveRepo(repoPath);
      const report = scanner.scanRepo(root, repository);
      return jsonResult(report);
    }
  );

  server.tool(
    'intent_test',
    'Run Intent DB invariant tests (broken @intent links, invalid/misplaced anchors, method-level intent enforcement, drift, orphans, coverage) and report pass/fail status.',
    {
      repoPath: z.string().optional().describe('Path to the target repository.'),
      requireMethodIntent: z
        .boolean()
        .optional()
        .describe('Enforce that every method and function has an @intent:ID annotation directly above it.'),
      allowFileIntentForMethods: z
        .boolean()
        .optional()
        .describe('When requireMethodIntent is true, allow explicit @intent-file:ID to cover methods in that file.'),
      strictDrift: z.boolean().optional().describe('Fail if any anchored code block drifted from its recorded hash.'),
      strictOrphans: z.boolean().optional().describe('Fail if any ACTIVE intent is not referenced in code.'),
      coverageGlobs: z.array(z.string()).optional().describe('Optional file globs that must each contain at least one @intent anchor.'),
      paths: z.array(z.string()).optional().describe('Optional path globs to restrict INTENT_LINKS_VALID and method checks.'),
    },
    async ({
      repoPath,
      requireMethodIntent,
      allowFileIntentForMethods,
      strictDrift,
      strictOrphans,
      coverageGlobs,
      paths,
    }) => {
      const root = resolveRepo(repoPath);
      const report = runIntentTests(
        root,
        {
          requireMethodIntent,
          allowFileIntentForMethods,
          strictDrift,
          strictOrphans,
          coverageGlobs,
          paths,
        },
        repository,
        scanner
      );
      return jsonResult(report);
    }
  );

  server.tool(
    'intent_create',
    'Create a new git-tracked Intent DB YAML record in .code-factory/intents/. Auto-assigns INT-xxxx if id is omitted.',
    {
      repoPath: z.string().optional().describe('Path to the target repository.'),
      id: z.string().optional().describe('Optional explicit Intent ID (e.g. INT-0004).'),
      title: z.string().describe('Short descriptive title of the design decision.'),
      status: z.enum(['ACTIVE', 'SUPERSEDED', 'DEPRECATED']).optional().describe('Lifecycle status (default ACTIVE).'),
      language: z.string().optional().describe('Programming language (e.g. typescript, javascript, java, python, csharp, go).'),
      languageVersion: z.string().optional().describe('Optional language/toolchain version (e.g. ts-5.7, java-21, python-3.12).'),
      runtime: z.string().optional().describe('Optional target runtime (e.g. node, browser, jvm, cpython, edge).'),
      framework: z.string().optional().describe('Optional framework (e.g. angular, spring-boot, fastapi, react).'),
      layer: z.string().optional().describe('Optional architectural layer (e.g. shared, domain, application, ui).'),
      module: z.string().optional().describe('Optional module/package/bounded-context name (e.g. billing, checkout).'),
      sourceRepo: z.string().optional().describe('Optional source repository identifier for multi-repo search.'),
      symbolName: z.string().optional().describe('Anchored method/function/class name (e.g. CheckoutService.createOrder).'),
      symbolKind: z.enum(['method', 'function', 'class', 'file']).optional().describe('Kind of anchored symbol.'),
      signature: z.string().optional().describe('Optional method/function signature.'),
      sideEffects: z.enum(['pure', 'io', 'db', 'network', 'state']).optional().describe('Side-effect profile.'),
      reusability: z.enum(['shared-candidate', 'domain-specific', 'internal']).optional().describe('Reusability hint.'),
      reason: z.string().optional().describe('Why this decision was needed.'),
      whyThisWorkedBest: z.string().optional().describe('Why the chosen approach worked best.'),
      alternativesRejected: z.array(z.string()).optional().describe('Alternatives that were considered and rejected.'),
      lessonsLearned: z.array(z.string()).optional().describe('Key lessons learned.'),
      invariants: z.array(z.string()).optional().describe('Invariants that must remain true when modifying anchored code.'),
      tags: z.array(z.string()).optional().describe('Categorization tags.'),
      linkedIssueId: z.string().optional().describe('Optional linked issue ID.'),
      supersededBy: z.string().optional().describe('Replacing Intent ID when status is SUPERSEDED.'),
      createdBy: z.string().optional().describe('Author or agent identifier (e.g. human:alice, agent:claude).'),
      reviewedBy: z.string().optional().describe('Reviewer or approver identifier.'),
      metadata: z.record(z.unknown()).optional().describe('Forward-compatible custom metadata key-value map.'),
    },
    async ({ repoPath, ...fields }) => {
      const root = resolveRepo(repoPath);
      const saved = repository.save(root, fields);
      return jsonResult(saved);
    }
  );

  server.tool(
    'intent_update',
    'Update an existing Intent DB YAML record by ID (preserves schemaVersion and createdAt).',
    {
      repoPath: z.string().optional().describe('Path to the target repository.'),
      id: z.string().describe('Intent ID to update, e.g. INT-0001.'),
      title: z.string().optional(),
      status: z.enum(['ACTIVE', 'SUPERSEDED', 'DEPRECATED']).optional(),
      language: z.string().nullable().optional(),
      languageVersion: z.string().nullable().optional(),
      runtime: z.string().nullable().optional(),
      framework: z.string().nullable().optional(),
      layer: z.string().nullable().optional(),
      module: z.string().nullable().optional(),
      sourceRepo: z.string().nullable().optional(),
      symbolName: z.string().nullable().optional(),
      symbolKind: z.enum(['method', 'function', 'class', 'file']).nullable().optional(),
      signature: z.string().nullable().optional(),
      sideEffects: z.enum(['pure', 'io', 'db', 'network', 'state']).nullable().optional(),
      reusability: z.enum(['shared-candidate', 'domain-specific', 'internal']).nullable().optional(),
      reason: z.string().optional(),
      whyThisWorkedBest: z.string().optional(),
      alternativesRejected: z.array(z.string()).optional(),
      lessonsLearned: z.array(z.string()).optional(),
      invariants: z.array(z.string()).optional(),
      tags: z.array(z.string()).optional(),
      linkedIssueId: z.string().nullable().optional(),
      supersededBy: z.string().nullable().optional(),
      createdBy: z.string().nullable().optional(),
      reviewedBy: z.string().nullable().optional(),
      metadata: z.record(z.unknown()).optional(),
    },
    async ({ repoPath, id, ...patch }) => {
      const root = resolveRepo(repoPath);
      const existing = repository.findById(root, id);
      if (!existing) {
        return jsonResult({ error: `Intent not found: ${id}` }, true);
      }
      const merged = {
        ...existing,
        ...Object.fromEntries(Object.entries(patch).filter(([, v]) => v !== undefined)),
        id,
      };
      const saved = repository.save(root, merged);
      return textResult(intentText(saved));
    }
  );

  server.tool(
    'intent_delete',
    'Delete an Intent DB YAML record by ID.',
    {
      intentId: z.string().describe('Intent ID to delete, e.g. INT-0001.'),
      repoPath: z.string().optional().describe('Path to the target repository.'),
    },
    async ({ intentId, repoPath }) => {
      const root = resolveRepo(repoPath);
      const deleted = repository.delete(root, intentId);
      if (!deleted) {
        return jsonResult({ error: `Intent not found: ${intentId}` }, true);
      }
      return jsonResult({ deleted: true, intentId });
    }
  );

  server.tool(
    'intent_acknowledge_drift',
    'Acknowledge code drift for an Intent ID by updating its recorded SHA-256 anchorHashes to match current code.',
    {
      intentId: z.string().describe('Intent ID whose drift is being acknowledged.'),
      repoPath: z.string().optional().describe('Path to the target repository.'),
    },
    async ({ intentId, repoPath }) => {
      const root = resolveRepo(repoPath);
      try {
        const updated = scanner.acknowledgeDrift(root, intentId, repository);
        return textResult(`${updated.id}: ${Object.keys(updated.anchorHashes).length} anchor hash(es) recorded.`);
      } catch (err) {
        return jsonResult({ error: err instanceof Error ? err.message : String(err) }, true);
      }
    }
  );

  server.tool(
    'intent_index',
    'Build or refresh the embedding search index (Local vector store or Elasticsearch 8+ dense_vector) for all Intent DB records.',
    {
      repoPath: z.string().optional().describe('Path to the target repository.'),
    },
    async ({ repoPath }) => {
      const root = resolveRepo(repoPath);
      const result = await searchService.indexRepo(root);
      return jsonResult(result);
    }
  );

  server.tool(
    'intent_search',
    'Find where a behavior lives: ID, title and files of the best matching intents. Several descriptive words work better than one.',
    {
      query: z.string().describe('Natural-language query describing the behavior or method you are looking for.'),
      repoPath: z.string().optional().describe('Path to the target repository.'),
      language: z.string().optional().describe('Hard filter by language (e.g. typescript, java, python) so incompatible languages are excluded.'),
      framework: z.string().optional().describe('Hard filter by framework/runtime (e.g. angular, spring, node).'),
      layer: z.string().optional().describe('Hard filter by architectural layer (e.g. shared, domain, application, ui).'),
      status: z.string().optional().describe('Filter by status (e.g. ACTIVE).'),
      symbolKind: z.string().optional().describe('Filter by symbol kind (method, function, class, file).'),
      topK: z.number().int().positive().optional().describe('Maximum number of hits (default 10).'),
      minScore: z.number().min(0).max(1).optional().describe('Minimum similarity score (default 0.05).'),
      details: z.boolean().optional().describe('Also return metadata, hashes and anchors, as JSON.'),
    },
    async ({ query, details, repoPath, language, framework, layer, status, symbolKind, topK, minScore }) => {
      const root = resolveRepo(repoPath);
      const hits = await searchService.search(root, query, {
        language,
        framework,
        layer,
        status,
        symbolKind,
        topK,
        minScore,
      });
      if (!details) {
        const lines = hits.map((hit) => `${hit.intentId} ${hit.title}${isEmptyIntent(hit) ? ' (empty)' : ''}\n  ${hit.files.join(', ')}`);
        return textResult(lines.join('\n') || `Nothing found for: ${query}`);
      }
      return jsonResult({ query, count: hits.length, hits });
    }
  );

  server.tool(
    'intent_find_similar',
    'Find pairs of semantically similar methods/intents within the SAME language (never mixing e.g. Java and JS) that are candidates to merge into a shared component.',
    {
      repoPath: z.string().optional().describe('Path to the target repository.'),
      language: z.string().optional().describe('Optional language to inspect (e.g. typescript, java, python). Cross-language pairs are never returned.'),
      requireSameFramework: z.boolean().optional().describe('Also require both intents to share the same framework.'),
      minSimilarity: z.number().min(0).max(1).optional().describe('Minimum cosine similarity threshold (default 0.55).'),
      topK: z.number().int().positive().optional().describe('Maximum number of merge-candidate pairs to return (default 20).'),
      details: z.boolean().optional().describe('Also return metadata, hashes and anchors, as JSON.'),
    },
    async ({ repoPath, language, requireSameFramework, minSimilarity, topK, details }) => {
      const root = resolveRepo(repoPath);
      const pairs = await searchService.findSimilar(root, {
        language,
        requireSameFramework,
        minSimilarity,
        topK,
      });
      if (!details) {
        const side = (hit: IntentSearchHit) => `  ${hit.intentId} ${hit.title}${isEmptyIntent(hit) ? ' (empty)' : ''}: ${hit.files.join(', ')}`;
        return textResult(pairs.map((pair) => `${pair.similarity}\n${side(pair.left)}\n${side(pair.right)}`).join('\n') || 'No similar intents.');
      }
      return jsonResult({ count: pairs.length, pairs });
    }
  );

  server.tool(
    'intent_export_test',
    'Export a single zero-dependency Node.js CI test file (tests/intent.test.mjs) into a target repo so CI can verify intents without committing Code-Factory source code.',
    {
      repoPath: z.string().optional().describe('Target repository path.'),
      outFile: z.string().optional().describe('Relative output file path (default: tests/intent.test.mjs).'),
      requireMethodIntent: z.boolean().optional().describe('Enforce @intent on every method/function by default.'),
      strictDrift: z.boolean().optional().describe('Enforce SHA-256 drift check by default.'),
      strictOrphans: z.boolean().optional().describe('Enforce no orphaned ACTIVE intents by default.'),
    },
    async ({ repoPath, outFile, requireMethodIntent, strictDrift, strictOrphans }) => {
      const root = resolveRepo(repoPath);
      const result = exportStandaloneIntentTest(root, {
        outFile,
        requireMethodIntent,
        strictDrift,
        strictOrphans,
      });
      return jsonResult(result);
    }
  );

  return server;
}

/**
 * Starts the Code-Factory Intent MCP server over stdio.
 * Logs status messages only to stderr so stdout remains clean for MCP JSON-RPC frames.
 */
export async function startIntentMcpServer(defaultRepoRoot: string = process.cwd()): Promise<void> {
  const resolvedRoot = path.resolve(defaultRepoRoot);
  const server = createIntentMcpServer(resolvedRoot);
  const transport = new StdioServerTransport();
  await server.connect(transport);
  console.error(`[code-factory-intent] MCP server online (stdio) — default repo: ${resolvedRoot}`);
}
