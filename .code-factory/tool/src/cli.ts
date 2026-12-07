#!/usr/bin/env node
import path from 'node:path';
import { normalizePath } from './glob.js';
import { IntentRepository } from './intent-repository.js';
import { IntentScanner } from './intent-scanner.js';
import { runIntentTests } from './intent-tester.js';
import { exportStandaloneIntentTest } from './export-test.js';
import { startIntentMcpServer } from './mcp-server.js';
import { IntentSearchService } from './search-index.js';
import type { IntentTestSuiteReport, ScanReport } from './types.js';

interface ParsedArgs {
  command: string;
  positionals: string[];
  flags: Record<string, string | boolean | string[]>;
}

function parseArgs(argv: string[]): ParsedArgs {
  const args = argv.slice(2);
  const command = args[0] ?? 'help';
  const positionals: string[] = [];
  const flags: Record<string, string | boolean | string[]> = {};

  for (let i = 1; i < args.length; i++) {
    const token = args[i];
    if (token.startsWith('--')) {
      const raw = token.slice(2);
      const eqIdx = raw.indexOf('=');
      let key: string;
      let val: string | boolean;

      if (eqIdx >= 0) {
        key = raw.slice(0, eqIdx);
        val = raw.slice(eqIdx + 1);
      } else {
        key = raw;
        const next = args[i + 1];
        if (next !== undefined && !next.startsWith('--')) {
          val = next;
          i++;
        } else {
          val = true;
        }
      }

      const existing = flags[key];
      if (existing === undefined) {
        flags[key] = val;
      } else if (Array.isArray(existing)) {
        existing.push(String(val));
      } else {
        flags[key] = [String(existing), String(val)];
      }
    } else {
      positionals.push(token);
    }
  }

  return { command, positionals, flags };
}

function getStringFlag(flags: ParsedArgs['flags'], key: string): string | undefined {
  const val = flags[key];
  if (typeof val === 'string') return val;
  if (Array.isArray(val) && val.length > 0) return val[val.length - 1];
  return undefined;
}

function getNumberFlag(flags: ParsedArgs['flags'], key: string): number | undefined {
  const raw = getStringFlag(flags, key);
  if (raw === undefined) return undefined;
  const num = Number(raw);
  return Number.isFinite(num) ? num : undefined;
}

function getArrayFlag(flags: ParsedArgs['flags'], key: string): string[] {
  const val = flags[key];
  if (val === undefined || typeof val === 'boolean') return [];
  return Array.isArray(val) ? val : [val];
}

function getBoolFlag(flags: ParsedArgs['flags'], key: string): boolean {
  const val = flags[key];
  return val === true || val === 'true' || val === '1';
}

function resolveRepoArg(positionals: string[], flags: ParsedArgs['flags'], posIndex = 0): string {
  const fromFlag = getStringFlag(flags, 'repo');
  const raw = fromFlag ?? positionals[posIndex] ?? process.cwd();
  return path.resolve(raw);
}

function printUsage(): void {
  console.log(`Code-Factory Intent CLI & MCP Server (no UI)

Usage:
  cf-intent <command> [options]

Commands:
  mcp [repoPath]                 Start the MCP server online over stdio
  test [repoPath]                Run intent invariant tests (exits 1 if any fail)
    --require-method-intent      Enforce that EVERY method/function has an @intent anchor
    --allow-file-intent          Allow file-level @intent to satisfy --require-method-intent
    --strict-drift               Fail if any anchored code drifted from recorded hash
    --strict-orphans             Fail if any ACTIVE intent is unreferenced in code
    --coverage <glob>            Require matching files to have an @intent anchor (repeatable)
    --path <glob>                Restrict link & method checks to matching files (repeatable)
    --json                       Output JSON report
  index [repoPath]               Build/sync embedding index (Local vector or Elasticsearch)
    --json                       Output JSON
  search <query> [repoPath]      Semantic embedding search over Intent DB
    --language <lang>            Hard filter by language (e.g. typescript, java, python)
    --framework <fw>             Hard filter by framework (e.g. angular, spring, node)
    --layer <layer>              Hard filter by layer (e.g. shared, domain, application, ui)
    --status <status>            Filter by status (e.g. ACTIVE)
    --symbol-kind <kind>         Filter by symbol kind (method, function, class, file)
    --top-k <n>                  Max results (default: 10)
    --min-score <0..1>           Minimum similarity score (default: 0.05)
    --json                       Output JSON
  find-similar [repoPath]        Find similar same-language intents to merge into a shared component
    --language <lang>            Restrict to a single language (cross-language pairs are never merged)
    --same-framework             Require matching framework as well
    --min-similarity <0..1>      Minimum cosine similarity (default: 0.55)
    --top-k <n>                  Max pairs (default: 20)
    --json                       Output JSON
  scan [repoPath]                Scan repo for @intent anchors, broken refs, drift & orphans
    --json                       Output JSON report
  list [repoPath]                List all Intent DB records (.code-factory/intents/*.yaml)
    --json                       Output JSON
  get <id> [repoPath]            Show an Intent DB record and its code anchors
    --json                       Output JSON
  for-file <file> [repoPath]     Show intents linked to a specific file
    --json                       Output JSON
  create [repoPath]              Create a new Intent DB record
    --title <text>               Title (required)
    --id <id>                    Explicit ID (auto-assigns INT-xxxx if omitted)
    --language <lang>            Language (e.g. typescript, java, python)
    --framework <fw>             Framework/runtime (e.g. angular, spring, node)
    --layer <layer>              Architectural layer (e.g. shared, domain, application)
    --symbol <name>              Anchored symbol name (e.g. InvoiceService.calculateTax)
    --symbol-kind <kind>         method | function | class | file
    --reason <text>              Reason for decision
    --why <text>                 Why this worked best
    --status <ACTIVE|...>        Status (default: ACTIVE)
    --invariant <text>           Invariant rule (repeatable)
    --rejected <text>            Rejected alternative (repeatable)
    --lesson <text>              Lesson learned (repeatable)
    --tag <text>                 Tag (repeatable)
    --issue <id>                 Linked issue ID
  ack-drift <id> [repoPath]      Acknowledge code drift and update anchorHashes
  export-test [repoPath]         Generate a zero-dep CI test file (no Code-Factory source needed)
    --out <relPath>              Output path in target repo (default: tests/intent.test.mjs)
    --require-method-intent      Bake method-level intent enforcement into exported test
    --strict-drift               Bake SHA-256 drift check into exported test
    --strict-orphans             Bake orphan check into exported test
    --json                       Output JSON
  help                           Show this help message
`);
}

function printScanReport(report: ScanReport): void {
  console.log(`Intent Scan — ${report.repoRoot}`);
  console.log(
    `  Intents: ${report.intents.length} | Anchors: ${report.anchors.length} | ` +
      `Broken refs: ${report.brokenReferences.length} | Invalid anchors: ${report.invalidAnchors.length} | ` +
      `Orphans: ${report.orphanedIntentIds.length} | Drifted: ${report.driftedAnchorKeys.length}`
  );

  if (report.brokenReferences.length > 0) {
    console.log('\nBroken References:');
    for (const b of report.brokenReferences) {
      console.log(`  [ERROR] ${b.filePath}:${b.lineNumber} — ${b.message}`);
    }
  }
  if (report.invalidAnchors.length > 0) {
    console.log('\nInvalid Anchors:');
    for (const inv of report.invalidAnchors) {
      console.log(`  [ERROR] ${inv.filePath}:${inv.lineNumber} — ${inv.message}`);
    }
  }
  if (report.driftedAnchorKeys.length > 0) {
    console.log('\nDrifted Anchors:');
    for (const key of report.driftedAnchorKeys) {
      console.log(`  [DRIFT] ${key}`);
    }
  }
  if (report.orphanedIntentIds.length > 0) {
    console.log('\nOrphaned ACTIVE Intents:');
    for (const id of report.orphanedIntentIds) {
      console.log(`  [ORPHAN] ${id}`);
    }
  }
}

function printTestReport(report: IntentTestSuiteReport): void {
  const statusLabel = report.passed ? 'PASS' : 'FAIL';
  console.log(`Intent Tests [${statusLabel}] — ${report.repoRoot}`);
  console.log(
    `  Tests: ${report.passedTests}/${report.totalTests} passed | ` +
      `Intents: ${report.scanSummary.intentCount} | Anchors: ${report.scanSummary.anchorCount}`
  );

  for (const res of report.results) {
    const icon = res.passed ? 'PASS' : 'FAIL';
    console.log(`\n  [${icon}] ${res.testId} (${res.type}) — ${res.name}`);
    for (const failure of res.failures) {
      const loc = failure.lineNumber ? `${failure.filePath}:${failure.lineNumber}` : failure.filePath;
      console.log(`         - ${loc}: ${failure.message}`);
    }
  }
}

async function main(): Promise<void> {
  const { command, positionals, flags } = parseArgs(process.argv);
  const asJson = getBoolFlag(flags, 'json');
  const repo = new IntentRepository();
  const scanner = new IntentScanner();
  const searchService = new IntentSearchService(repo, scanner);

  try {
    switch (command) {
      case 'mcp': {
        const repoRoot = resolveRepoArg(positionals, flags, 0);
        await startIntentMcpServer(repoRoot);
        break;
      }

      case 'test': {
        const repoRoot = resolveRepoArg(positionals, flags, 0);
        const report = runIntentTests(
          repoRoot,
          {
            requireMethodIntent: getBoolFlag(flags, 'require-method-intent'),
            allowFileIntentForMethods: getBoolFlag(flags, 'allow-file-intent'),
            strictDrift: getBoolFlag(flags, 'strict-drift'),
            strictOrphans: getBoolFlag(flags, 'strict-orphans'),
            coverageGlobs: getArrayFlag(flags, 'coverage'),
            paths: getArrayFlag(flags, 'path'),
          },
          repo,
          scanner
        );
        if (asJson) {
          console.log(JSON.stringify(report, null, 2));
        } else {
          printTestReport(report);
        }
        process.exitCode = report.passed ? 0 : 1;
        break;
      }

      case 'index': {
        const repoRoot = resolveRepoArg(positionals, flags, 0);
        const result = await searchService.indexRepo(repoRoot);
        if (asJson) {
          console.log(JSON.stringify(result, null, 2));
        } else {
          console.log(
            `Indexed ${result.indexed} intent(s) into ${result.backend} using ${result.embeddingProvider} (${result.dimensions}d).`
          );
        }
        break;
      }

      case 'search': {
        const query = positionals[0];
        if (!query) {
          throw new Error('Missing required argument: <query>');
        }
        const repoRoot = resolveRepoArg(positionals, flags, 1);
        const hits = await searchService.search(repoRoot, query, {
          language: getStringFlag(flags, 'language'),
          framework: getStringFlag(flags, 'framework'),
          layer: getStringFlag(flags, 'layer'),
          status: getStringFlag(flags, 'status'),
          symbolKind: getStringFlag(flags, 'symbol-kind'),
          topK: getNumberFlag(flags, 'top-k'),
          minScore: getNumberFlag(flags, 'min-score'),
        });
        if (asJson) {
          console.log(JSON.stringify(hits, null, 2));
        } else if (hits.length === 0) {
          console.log(`No matching intents found for "${query}".`);
        } else {
          console.log(`Search results for "${query}" (${hits.length}):`);
          for (const h of hits) {
            const meta = [h.language, h.framework, h.layer].filter(Boolean).join('/');
            console.log(`  [${h.score.toFixed(3)}] ${h.intentId} (${meta}) — ${h.title}`);
            if (h.files.length) console.log(`          files: ${h.files.join(', ')}`);
          }
        }
        break;
      }

      case 'find-similar': {
        const repoRoot = resolveRepoArg(positionals, flags, 0);
        const pairs = await searchService.findSimilar(repoRoot, {
          language: getStringFlag(flags, 'language'),
          requireSameFramework: getBoolFlag(flags, 'same-framework'),
          minSimilarity: getNumberFlag(flags, 'min-similarity'),
          topK: getNumberFlag(flags, 'top-k'),
        });
        if (asJson) {
          console.log(JSON.stringify(pairs, null, 2));
        } else if (pairs.length === 0) {
          console.log('No same-language merge-candidate intent pairs found above threshold.');
        } else {
          console.log(`Found ${pairs.length} same-language merge candidate(s):`);
          for (const p of pairs) {
            console.log(
              `  [${(p.similarity * 100).toFixed(1)}%] (${p.language}) ${p.left.intentId} <-> ${p.right.intentId}`
            );
            console.log(`          Left : ${p.left.title} (${p.left.files.join(', ') || 'no files'})`);
            console.log(`          Right: ${p.right.title} (${p.right.files.join(', ') || 'no files'})`);
            console.log(`          Hint : ${p.mergeSuggestion}`);
          }
        }
        break;
      }

      case 'scan': {
        const repoRoot = resolveRepoArg(positionals, flags, 0);
        const report = scanner.scanRepo(repoRoot, repo);
        if (asJson) {
          console.log(JSON.stringify(report, null, 2));
        } else {
          printScanReport(report);
        }
        break;
      }

      case 'list': {
        const repoRoot = resolveRepoArg(positionals, flags, 0);
        const intents = repo.findAll(repoRoot);
        if (asJson) {
          console.log(JSON.stringify(intents, null, 2));
        } else if (intents.length === 0) {
          console.log(`No Intent DB records found in ${repoRoot}/.code-factory/intents`);
        } else {
          for (const entry of intents) {
            const langTag = entry.language ? ` (${entry.language})` : '';
            console.log(`${entry.id} [${entry.status}]${langTag} ${entry.title}`);
          }
        }
        break;
      }

      case 'get': {
        const intentId = positionals[0];
        if (!intentId) {
          throw new Error('Missing required argument: <intentId>');
        }
        const repoRoot = resolveRepoArg(positionals, flags, 1);
        const entry = repo.findById(repoRoot, intentId);
        if (!entry) {
          throw new Error(`Intent not found: ${intentId}`);
        }
        const report = scanner.scanRepo(repoRoot, repo);
        const anchors = report.anchors.filter((a) => a.intentId === intentId);
        if (asJson) {
          console.log(JSON.stringify({ intent: entry, anchors }, null, 2));
        } else {
          console.log(`${entry.id} [${entry.status}] ${entry.title}`);
          if (entry.language) console.log(`  Language: ${entry.language}`);
          if (entry.framework) console.log(`  Framework: ${entry.framework}`);
          if (entry.layer) console.log(`  Layer: ${entry.layer}`);
          if (entry.symbolName) console.log(`  Symbol: ${entry.symbolName} (${entry.symbolKind ?? 'unknown'})`);
          if (entry.reason) console.log(`  Reason: ${entry.reason}`);
          if (entry.whyThisWorkedBest) console.log(`  Why this worked best: ${entry.whyThisWorkedBest}`);
          if (entry.invariants.length) console.log(`  Invariants: ${entry.invariants.join('; ')}`);
          console.log(`  Anchors (${anchors.length}):`);
          for (const a of anchors) {
            console.log(
              `    - ${a.filePath}:${a.startLine}-${a.endLine} (${a.scope}${a.drifted ? ', DRIFTED' : ''})`
            );
          }
        }
        break;
      }

      case 'for-file': {
        const targetFile = positionals[0];
        if (!targetFile) {
          throw new Error('Missing required argument: <filePath>');
        }
        const repoRoot = resolveRepoArg(positionals, flags, 1);
        const normFile = normalizePath(targetFile);
        const report = scanner.scanRepo(repoRoot, repo);
        const anchors = report.anchors.filter((a) => a.filePath === normFile);
        const ids = new Set(anchors.map((a) => a.intentId));
        const intents = report.intents.filter((i) => ids.has(i.id));
        if (asJson) {
          console.log(JSON.stringify({ filePath: normFile, intents, anchors }, null, 2));
        } else if (intents.length === 0) {
          console.log(`No intents linked to ${normFile}`);
        } else {
          console.log(`Intents for ${normFile}:`);
          for (const entry of intents) {
            console.log(`  - ${entry.id} [${entry.status}] ${entry.title}`);
          }
        }
        break;
      }

      case 'create': {
        const repoRoot = resolveRepoArg(positionals, flags, 0);
        const title = getStringFlag(flags, 'title');
        if (!title) {
          throw new Error('Missing required flag: --title <text>');
        }
        const saved = repo.save(repoRoot, {
          id: getStringFlag(flags, 'id'),
          title,
          status: getStringFlag(flags, 'status') ?? 'ACTIVE',
          language: getStringFlag(flags, 'language') ?? null,
          languageVersion: getStringFlag(flags, 'language-version') ?? null,
          runtime: getStringFlag(flags, 'runtime') ?? null,
          framework: getStringFlag(flags, 'framework') ?? null,
          layer: getStringFlag(flags, 'layer') ?? null,
          module: getStringFlag(flags, 'module') ?? null,
          sourceRepo: getStringFlag(flags, 'source-repo') ?? null,
          symbolName: getStringFlag(flags, 'symbol') ?? null,
          symbolKind: getStringFlag(flags, 'symbol-kind') ?? null,
          signature: getStringFlag(flags, 'signature') ?? null,
          sideEffects: getStringFlag(flags, 'side-effects') ?? null,
          reusability: getStringFlag(flags, 'reusability') ?? null,
          reason: getStringFlag(flags, 'reason') ?? '',
          whyThisWorkedBest: getStringFlag(flags, 'why') ?? '',
          alternativesRejected: getArrayFlag(flags, 'rejected'),
          lessonsLearned: getArrayFlag(flags, 'lesson'),
          invariants: getArrayFlag(flags, 'invariant'),
          tags: getArrayFlag(flags, 'tag'),
          linkedIssueId: getStringFlag(flags, 'issue') ?? null,
          createdBy: getStringFlag(flags, 'created-by') ?? null,
        });
        if (asJson) {
          console.log(JSON.stringify(saved, null, 2));
        } else {
          console.log(`Created ${saved.id} -> ${path.join(repoRoot, '.code-factory/intents', `${saved.id}.yaml`)}`);
        }
        break;
      }

      case 'ack-drift': {
        const intentId = positionals[0];
        if (!intentId) {
          throw new Error('Missing required argument: <intentId>');
        }
        const repoRoot = resolveRepoArg(positionals, flags, 1);
        const updated = scanner.acknowledgeDrift(repoRoot, intentId, repo);
        if (asJson) {
          console.log(JSON.stringify(updated, null, 2));
        } else {
          console.log(
            `Acknowledged drift for ${updated.id} (${Object.keys(updated.anchorHashes).length} anchor hash(es) recorded).`
          );
        }
        break;
      }

      case 'export-test': {
        const repoRoot = resolveRepoArg(positionals, flags, 0);
        const result = exportStandaloneIntentTest(repoRoot, {
          outFile: getStringFlag(flags, 'out'),
          requireMethodIntent: getBoolFlag(flags, 'require-method-intent'),
          strictDrift: getBoolFlag(flags, 'strict-drift'),
          strictOrphans: getBoolFlag(flags, 'strict-orphans'),
        });
        if (asJson) {
          console.log(JSON.stringify(result, null, 2));
        } else {
          console.log(`Exported standalone CI test -> ${result.testFilePath}`);
          console.log(`Intents directory          -> ${result.intentsDir}`);
          console.log(`Run in CI (zero deps)      -> ${result.runCommand}`);
        }
        break;
      }

      case 'help':
      case '--help':
      case '-h': {
        printUsage();
        break;
      }

      default: {
        console.error(`Unknown command: ${command}\n`);
        printUsage();
        process.exitCode = 1;
      }
    }
  } catch (err) {
    console.error(`Error: ${err instanceof Error ? err.message : String(err)}`);
    process.exitCode = 1;
  }
}

await main();
