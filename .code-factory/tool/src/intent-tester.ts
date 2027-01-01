import fs from 'node:fs';
import path from 'node:path';
import YAML from 'yaml';
import { scanRelativeFiles } from './file-scanner.js';
import { loadIntentIgnore } from './intent-ignore.js';
import { matchesAnyGlob, normalizePath } from './glob.js';
import { IntentRepository } from './intent-repository.js';
import { IntentScanner } from './intent-scanner.js';
import { extractMethodsWithCoverage } from './method-extractor.js';
import type {
  IntentTestOptions,
  IntentTestResult,
  IntentTestSuiteReport,
  ScanReport,
  TestFailure,
} from './types.js';

interface RawRepoTestConfig {
  id?: string;
  name?: string;
  type?: string;
  enabled?: boolean;
  paths?: string[];
  config?: {
    allowFileIntent?: boolean;
  };
}

interface RawCodeFactoryConfig {
  repoTests?: RawRepoTestConfig[];
}

function loadIntentRepoTests(repoRoot: string): RawRepoTestConfig[] {
  const configPath = path.resolve(repoRoot, 'code-factory.yaml');
  if (!fs.existsSync(configPath) || !fs.statSync(configPath).isFile()) {
    return [];
  }
  try {
    const raw = YAML.parse(fs.readFileSync(configPath, 'utf8')) as RawCodeFactoryConfig | null;
    if (!raw?.repoTests || !Array.isArray(raw.repoTests)) {
      return [];
    }
    return raw.repoTests.filter(
      (t) =>
        t &&
        t.enabled !== false &&
        (t.type === 'INTENT_LINKS_VALID' ||
          t.type === 'INTENT_COVERAGE' ||
          t.type === 'INTENT_METHOD_COVERAGE')
    );
  } catch {
    return [];
  }
}

function filterFiles(allFiles: string[], globs: string[] | undefined): string[] {
  if (!globs || globs.length === 0) {
    return [];
  }
  return allFiles.filter((file) => matchesAnyGlob(globs, file));
}

function evaluateIntentLinksValid(matchedFiles: string[], scan: ScanReport): TestFailure[] {
  const matched = new Set(matchedFiles.map(normalizePath));
  const failures: TestFailure[] = [];

  for (const broken of scan.brokenReferences) {
    if (matched.size === 0 || matched.has(broken.filePath)) {
      failures.push({
        filePath: broken.filePath,
        lineNumber: broken.lineNumber,
        message: broken.message,
      });
    }
  }

  for (const invalid of scan.invalidAnchors) {
    if (matched.size === 0 || matched.has(invalid.filePath)) {
      failures.push({
        filePath: invalid.filePath,
        lineNumber: invalid.lineNumber,
        message: invalid.message,
      });
    }
  }

  return failures;
}

function evaluateIntentCoverage(matchedFiles: string[], scan: ScanReport): TestFailure[] {
  const coveredFiles = new Set(scan.anchors.map((a) => a.filePath));
  const failures: TestFailure[] = [];

  for (const rel of matchedFiles) {
    const norm = normalizePath(rel);
    if (!coveredFiles.has(norm)) {
      failures.push({
        filePath: norm,
        lineNumber: 1,
        message: 'File is missing an @intent:INT-xxxx (method) or @intent-file:INT-xxxx (file) anchor.',
      });
    }
  }

  return failures;
}

function evaluateMethodCoverage(
  repoRoot: string,
  matchedFiles: string[],
  scan: ScanReport,
  allowFileIntent: boolean
): TestFailure[] {
  // .code-factory/intentignore: tests, generated code need no method intents
  const ignored = loadIntentIgnore(repoRoot);
  const targetFiles = matchedFiles.filter((f) => !ignored(f));
  const methods = extractMethodsWithCoverage(repoRoot, targetFiles, scan.anchors, {
    allowFileIntent,
  });
  const failures: TestFailure[] = [];

  for (const m of methods) {
    if (m.coveredByIntentIds.length === 0) {
      failures.push({
        filePath: m.filePath,
        lineNumber: m.startLine,
        message: `${m.kind === 'method' ? 'Method' : 'Function'} '${m.name}' (${m.language}) is missing an @intent:INT-xxxx annotation directly above it.`,
      });
    }
  }

  return failures;
}

function evaluateNoDrift(scan: ScanReport): TestFailure[] {
  return scan.anchors
    .filter((a) => a.drifted)
    .map((a) => ({
      filePath: a.filePath,
      lineNumber: a.startLine,
      message: `Intent '${a.intentId}' anchor '${a.anchorKey}' drifted (recorded ${a.recordedHash}, current ${a.contentHash}). Review rationale and run ack-drift.`,
    }));
}

function evaluateNoOrphans(scan: ScanReport): TestFailure[] {
  return scan.orphanedIntentIds.map((id) => ({
    filePath: `.code-factory/intents/${id}.yaml`,
    lineNumber: 1,
    message: `ACTIVE Intent '${id}' is orphaned (not referenced by any @intent or @intent-file anchor).`,
  }));
}

/**
 * Runs Intent DB invariant tests against a repository.
 *
 * Uses INTENT_LINKS_VALID / INTENT_COVERAGE / INTENT_METHOD_COVERAGE rules from
 * code-factory.yaml when present, and always runs a default INTENT_LINKS_VALID check.
 */
export function runIntentTests(
  repoRoot: string,
  options: IntentTestOptions = {},
  repo = new IntentRepository(),
  scanner = new IntentScanner()
): IntentTestSuiteReport {
  const normalizedRoot = path.resolve(repoRoot);
  const allFiles = scanRelativeFiles(normalizedRoot);
  const intents = repo.findAll(normalizedRoot);
  const scan = scanner.scan(normalizedRoot, allFiles, intents);

  const configuredTests = loadIntentRepoTests(normalizedRoot);
  const results: IntentTestResult[] = [];
  let hasConfiguredMethodTest = false;

  if (options.paths && options.paths.length > 0) {
    const matched = filterFiles(allFiles, options.paths);
    const failures = evaluateIntentLinksValid(matched, scan);
    results.push({
      testId: 'intent-links-valid',
      name: 'All @intent method annotations and @intent-file markers must reference valid Intent DB entries',
      type: 'INTENT_LINKS_VALID',
      passed: failures.length === 0,
      checkedFiles: matched.length,
      failures,
    });
  } else if (configuredTests.length > 0) {
    for (const cfg of configuredTests) {
      const matched = filterFiles(allFiles, cfg.paths);
      if (cfg.type === 'INTENT_LINKS_VALID') {
        const failures = evaluateIntentLinksValid(matched, scan);
        results.push({
          testId: cfg.id ?? 'intent-links-valid',
          name: cfg.name ?? 'All @intent method annotations and @intent-file markers must reference valid Intent DB entries',
          type: 'INTENT_LINKS_VALID',
          passed: failures.length === 0,
          checkedFiles: matched.length,
          failures,
        });
      } else if (cfg.type === 'INTENT_COVERAGE') {
        const failures = evaluateIntentCoverage(matched, scan);
        results.push({
          testId: cfg.id ?? 'intent-coverage',
          name: cfg.name ?? 'Matched files must have at least one @intent or @intent-file anchor',
          type: 'INTENT_COVERAGE',
          passed: failures.length === 0,
          checkedFiles: matched.length,
          failures,
        });
      } else if (cfg.type === 'INTENT_METHOD_COVERAGE') {
        hasConfiguredMethodTest = true;
        const targetFiles = matched.length > 0 ? matched : allFiles;
        const failures = evaluateMethodCoverage(
          normalizedRoot,
          targetFiles,
          scan,
          Boolean(cfg.config?.allowFileIntent || options.allowFileIntentForMethods)
        );
        results.push({
          testId: cfg.id ?? 'intent-method-coverage',
          name: cfg.name ?? 'All methods and functions must have an @intent annotation',
          type: 'INTENT_METHOD_COVERAGE',
          passed: failures.length === 0,
          checkedFiles: targetFiles.length,
          failures,
        });
      }
    }
  } else {
    const failures = evaluateIntentLinksValid([], scan);
    results.push({
      testId: 'intent-links-valid',
      name: 'All @intent method annotations and @intent-file markers must reference valid Intent DB entries',
      type: 'INTENT_LINKS_VALID',
      passed: failures.length === 0,
      checkedFiles: allFiles.length,
      failures,
    });
  }

  if (options.requireMethodIntent && !hasConfiguredMethodTest) {
    const targetFiles =
      options.paths && options.paths.length > 0 ? filterFiles(allFiles, options.paths) : allFiles;
    const failures = evaluateMethodCoverage(
      normalizedRoot,
      targetFiles,
      scan,
      Boolean(options.allowFileIntentForMethods)
    );
    results.push({
      testId: 'intent-method-coverage',
      name: 'Every method and function must have an @intent annotation',
      type: 'INTENT_METHOD_COVERAGE',
      passed: failures.length === 0,
      checkedFiles: targetFiles.length,
      failures,
    });
  }

  if (options.coverageGlobs && options.coverageGlobs.length > 0) {
    const matched = filterFiles(allFiles, options.coverageGlobs);
    const failures = evaluateIntentCoverage(matched, scan);
    results.push({
      testId: 'cli-intent-coverage',
      name: `Files matching [${options.coverageGlobs.join(', ')}] must have an @intent or @intent-file anchor`,
      type: 'INTENT_COVERAGE',
      passed: failures.length === 0,
      checkedFiles: matched.length,
      failures,
    });
  }

  if (options.strictDrift) {
    const failures = evaluateNoDrift(scan);
    results.push({
      testId: 'intent-no-drift',
      name: 'No anchored code blocks have drifted from recorded Intent hashes',
      type: 'INTENT_NO_DRIFT',
      passed: failures.length === 0,
      checkedFiles: scan.anchors.length,
      failures,
    });
  }

  if (options.strictOrphans) {
    const failures = evaluateNoOrphans(scan);
    results.push({
      testId: 'intent-no-orphans',
      name: 'All ACTIVE Intent DB records are referenced by at least one code anchor',
      type: 'INTENT_NO_ORPHANS',
      passed: failures.length === 0,
      checkedFiles: scan.intents.length,
      failures,
    });
  }

  const passedTests = results.filter((r) => r.passed).length;
  const failedTests = results.length - passedTests;

  return {
    repoRoot: normalizedRoot,
    executedAt: new Date().toISOString(),
    passed: failedTests === 0,
    totalTests: results.length,
    passedTests,
    failedTests,
    results,
    scanSummary: {
      intentCount: scan.intents.length,
      anchorCount: scan.anchors.length,
      brokenReferenceCount: scan.brokenReferences.length,
      invalidAnchorCount: scan.invalidAnchors.length,
      orphanedIntentCount: scan.orphanedIntentIds.length,
      driftedAnchorCount: scan.driftedAnchorKeys.length,
    },
  };
}
