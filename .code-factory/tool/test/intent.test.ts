import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';
import { IntentRepository } from '../src/intent-repository.js';
import { IntentScanner } from '../src/intent-scanner.js';
import { fileIntentsText, intentText } from '../src/intent-text.js';
import { vueScriptLines } from '../src/method-extractor.js';
import { parseIntentIgnore } from '../src/intent-ignore.js';
import { runIntentTests } from '../src/intent-tester.js';
import { IntentSearchService } from '../src/search-index.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
// Compiled test runs from dist-test/test/intent.test.js -> ../../.. is repo root
const INTENT_PKG_ROOT = path.resolve(__dirname, '..', '..');
const REPO_ROOT = path.resolve(INTENT_PKG_ROOT, '..', '..');
const DEMO_APP = path.join(REPO_ROOT, 'samples', 'demo-app');
const CLI_ENTRY = path.join(INTENT_PKG_ROOT, 'dist', 'cli.js');

function makeTempRepo(): string {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'cf-intent-test-'));
}

describe('Code-Factory Intent DB — Scanner, Repository & Tester', () => {
  it('scans samples/demo-app and finds all 3 intents (1 FILE + 2 METHOD anchors)', () => {
    const repo = new IntentRepository();
    const scanner = new IntentScanner();
    const report = scanner.scanRepo(DEMO_APP, repo);

    assert.equal(report.intents.length, 3);
    assert.equal(report.anchors.length, 3);
    assert.equal(report.brokenReferences.length, 0);
    assert.equal(report.invalidAnchors.length, 0);

    const fileAnchor = report.anchors.find((a) => a.intentId === 'INT-0001');
    assert.equal(fileAnchor?.scope, 'FILE');
    assert.equal(fileAnchor?.symbolName, null);

    const tsMethod = report.anchors.find((a) => a.intentId === 'INT-0002');
    assert.equal(tsMethod?.scope, 'METHOD');
    assert.equal(tsMethod?.symbolName, 'createOrder');
    assert.equal(tsMethod?.anchorKey, 'ts/application/checkout-service.ts#method:INT-0002:createOrder');

    const pyMethod = report.anchors.find((a) => a.intentId === 'INT-0003');
    assert.equal(pyMethod?.scope, 'METHOD');
    assert.equal(pyMethod?.symbolName, 'issue');
    assert.equal(pyMethod?.anchorKey, 'py/application/billing_workflow.py#method:INT-0003:issue');
  });

  it('passes intent tests on samples/demo-app', () => {
    const suite = runIntentTests(DEMO_APP);
    assert.equal(suite.passed, true);
    assert.equal(suite.failedTests, 0);
    assert.ok(suite.totalTests >= 1);
  });

  it('fails intent tests when a method or file anchor references an unknown ID', () => {
    const tmp = makeTempRepo();
    try {
      fs.mkdirSync(path.join(tmp, 'src'), { recursive: true });
      fs.writeFileSync(
        path.join(tmp, 'src', 'broken.ts'),
        '// @intent-file:INT-9999 Non-existent intent\nexport const x = 1;\n',
        'utf8'
      );

      const suite = runIntentTests(tmp);
      assert.equal(suite.passed, false);
      assert.equal(suite.failedTests, 1);
      assert.equal(suite.results[0].failures.length, 1);
      assert.match(suite.results[0].failures[0].message, /INT-9999/);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it('rejects misplaced @intent not directly above a method and rejects legacy #region @intent', () => {
    const tmp = makeTempRepo();
    try {
      const repo = new IntentRepository();
      repo.save(tmp, { id: 'INT-0001', title: 'Test intent' });

      fs.mkdirSync(path.join(tmp, 'src'), { recursive: true });
      fs.writeFileSync(
        path.join(tmp, 'src', 'misplaced.ts'),
        '// @intent:INT-0001 Floating above a constant instead of a method\nexport const y = 2;\n',
        'utf8'
      );
      fs.writeFileSync(
        path.join(tmp, 'src', 'legacy.ts'),
        '// #region @intent:INT-0001 Legacy region\nexport const z = 3;\n// #endregion\n',
        'utf8'
      );

      const suite = runIntentTests(tmp);
      assert.equal(suite.passed, false);
      assert.equal(suite.scanSummary.invalidAnchorCount, 2);
      assert.ok(
        suite.results[0].failures.some((f) => f.message.includes('@intent-file:INT-0001')),
        'Expected hint to use @intent-file for non-method intent'
      );
      assert.ok(
        suite.results[0].failures.some((f) => f.message.includes('#region @intent:INT-0001 is not supported')),
        'Expected rejection of legacy #region @intent'
      );
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it('scopes @intent strictly to one method block so editing a sibling method does NOT cause drift', () => {
    const tmp = makeTempRepo();
    try {
      const repo = new IntentRepository();
      const scanner = new IntentScanner();
      repo.save(tmp, { id: 'INT-0001', title: 'Immutable rate calculation' });
      repo.save(tmp, { id: 'INT-0002', title: 'Helper calculation' });

      const filePath = path.join(tmp, 'src', 'calc.ts');
      fs.mkdirSync(path.dirname(filePath), { recursive: true });
      fs.writeFileSync(
        filePath,
        [
          'export class Calculator {',
          '  // @intent:INT-0001 Rate calc',
          '  calculateRate(amount: number): number {',
          '    return amount * 0.05;',
          '  }',
          '',
          '  // @intent:INT-0002 Sibling helper',
          '  formatLabel(name: string): string {',
          '    return name.trim();',
          '  }',
          '}',
        ].join('\n'),
        'utf8'
      );

      scanner.acknowledgeDrift(tmp, 'INT-0001', repo);
      scanner.acknowledgeDrift(tmp, 'INT-0002', repo);
      assert.equal(runIntentTests(tmp, { strictDrift: true }).passed, true);

      // Edit ONLY the sibling method (formatLabel) — INT-0001 on calculateRate MUST NOT drift!
      fs.writeFileSync(
        filePath,
        [
          'export class Calculator {',
          '  // @intent:INT-0001 Rate calc',
          '  calculateRate(amount: number): number {',
          '    return amount * 0.05;',
          '  }',
          '',
          '  // @intent:INT-0002 Sibling helper',
          '  formatLabel(name: string): string {',
          '    return name.trim().toUpperCase();',
          '  }',
          '}',
        ].join('\n'),
        'utf8'
      );

      const scanAfterSiblingEdit = scanner.scanRepo(tmp, repo);
      assert.deepEqual(scanAfterSiblingEdit.driftedAnchorKeys, ['src/calc.ts#method:INT-0002:formatLabel']);

      // Now edit calculateRate itself — INT-0001 drifts, then clears after acknowledgeDrift
      fs.writeFileSync(
        filePath,
        [
          'export class Calculator {',
          '  // @intent:INT-0001 Rate calc',
          '  calculateRate(amount: number): number {',
          '    return amount * 0.15;',
          '  }',
          '',
          '  // @intent:INT-0002 Sibling helper',
          '  formatLabel(name: string): string {',
          '    return name.trim().toUpperCase();',
          '  }',
          '}',
        ].join('\n'),
        'utf8'
      );

      const driftedSuite = runIntentTests(tmp, { strictDrift: true });
      assert.equal(driftedSuite.passed, false);
      assert.equal(driftedSuite.scanSummary.driftedAnchorCount, 2);

      scanner.acknowledgeDrift(tmp, 'INT-0001', repo);
      scanner.acknowledgeDrift(tmp, 'INT-0002', repo);
      assert.equal(runIntentTests(tmp, { strictDrift: true }).passed, true);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it('fails strictOrphans and coverageGlobs when invariants are violated', () => {
    const tmp = makeTempRepo();
    try {
      const repo = new IntentRepository();
      repo.save(tmp, { id: 'INT-0001', title: 'Orphaned decision', status: 'ACTIVE' });

      fs.mkdirSync(path.join(tmp, 'src'), { recursive: true });
      fs.writeFileSync(path.join(tmp, 'src', 'uncovered.ts'), 'export const a = 1;\n', 'utf8');

      const suite = runIntentTests(tmp, {
        strictOrphans: true,
        coverageGlobs: ['src/**/*.ts'],
      });
      assert.equal(suite.passed, false);
      assert.equal(suite.failedTests, 2);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it('enforces single-method @intent annotations across TypeScript, Python, and Java', () => {
    const tmp = makeTempRepo();
    try {
      const repo = new IntentRepository();
      repo.save(tmp, { id: 'INT-0001', title: 'Covered method', language: 'typescript' });
      repo.save(tmp, { id: 'INT-0002', title: 'Covered python helper', language: 'python' });

      fs.mkdirSync(path.join(tmp, 'src'), { recursive: true });
      fs.writeFileSync(
        path.join(tmp, 'src', 'service.ts'),
        [
          'export class PricingService {',
          '  // @intent:INT-0001 Covered method',
          '  calculateTotal(a: number): number {',
          '    return a * 1.1;',
          '  }',
          '  uncoveredHelper(b: number): number {',
          '    return b + 1;',
          '  }',
          '}',
        ].join('\n'),
        'utf8'
      );
      fs.writeFileSync(
        path.join(tmp, 'src', 'billing.py'),
        [
          '# @intent:INT-0002 Covered python helper',
          'def covered_py():',
          '    return 1',
          '',
          'def missing_py():',
          '    return 2',
        ].join('\n'),
        'utf8'
      );
      fs.writeFileSync(
        path.join(tmp, 'src', 'Order.java'),
        [
          'public class Order {',
          '  public int missingJavaMethod() {',
          '    return 42;',
          '  }',
          '}',
        ].join('\n'),
        'utf8'
      );

      const failSuite = runIntentTests(tmp, { requireMethodIntent: true });
      assert.equal(failSuite.passed, false);
      const methodResult = failSuite.results.find((r) => r.type === 'INTENT_METHOD_COVERAGE');
      assert.ok(methodResult);
      assert.equal(methodResult.failures.length, 3);
      assert.ok(methodResult.failures.some((f) => f.message.includes('uncoveredHelper')));
      assert.ok(methodResult.failures.some((f) => f.message.includes('missing_py')));
      assert.ok(methodResult.failures.some((f) => f.message.includes('missingJavaMethod')));

      // Now annotate each remaining method individually and verify it passes
      fs.writeFileSync(
        path.join(tmp, 'src', 'service.ts'),
        [
          'export class PricingService {',
          '  // @intent:INT-0001 Covered method',
          '  calculateTotal(a: number): number {',
          '    return a * 1.1;',
          '  }',
          '  // @intent:INT-0001 Covered helper',
          '  uncoveredHelper(b: number): number {',
          '    return b + 1;',
          '  }',
          '}',
        ].join('\n'),
        'utf8'
      );
      fs.writeFileSync(
        path.join(tmp, 'src', 'billing.py'),
        [
          '# @intent:INT-0002 Covered python helper',
          'def covered_py():',
          '    return 1',
          '',
          '# @intent:INT-0002 Covered second helper',
          'def missing_py():',
          '    return 2',
        ].join('\n'),
        'utf8'
      );
      fs.writeFileSync(
        path.join(tmp, 'src', 'Order.java'),
        [
          'public class Order {',
          '  // @intent:INT-0001 Covered java method',
          '  public int missingJavaMethod() {',
          '    return 42;',
          '  }',
          '}',
        ].join('\n'),
        'utf8'
      );

      const passSuite = runIntentTests(tmp, { requireMethodIntent: true });
      assert.equal(passSuite.passed, true);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });
  it('exempts .code-factory/intentignore paths (tests, generated code) from method coverage only', () => {
    assert.deepEqual(parseIntentIgnore('# tests\n\ntests/\nfrontend/generated/\n*.spec.ts\nsrc/gen/*.py\n'), [
      '**/tests/**',
      'frontend/generated/**',
      '**/*.spec.ts',
      'src/gen/*.py',
    ]);
    const tmp = makeTempRepo();
    try {
      const repo = new IntentRepository();
      repo.save(tmp, { id: 'INT-0001', title: 'Covered method', language: 'python' });
      fs.mkdirSync(path.join(tmp, 'src'), { recursive: true });
      fs.mkdirSync(path.join(tmp, 'backend', 'tests'), { recursive: true });
      fs.mkdirSync(path.join(tmp, 'generated'), { recursive: true });
      fs.writeFileSync(path.join(tmp, 'src', 'app.py'), '# @intent:INT-0001 Covered\ndef covered():\n    return 1\n', 'utf8');
      fs.writeFileSync(path.join(tmp, 'backend', 'tests', 'test_app.py'), 'def test_covered():\n    assert True\n', 'utf8');
      fs.writeFileSync(path.join(tmp, 'generated', 'client.ts'), 'export function call(): number {\n  return 1;\n}\n', 'utf8');

      // no ignore file: the test function and the generated client count
      const before = runIntentTests(tmp, { requireMethodIntent: true });
      const beforeMethods = before.results.find((r) => r.type === 'INTENT_METHOD_COVERAGE');
      assert.equal(beforeMethods?.failures.length, 2);

      fs.writeFileSync(path.join(tmp, '.code-factory', 'intentignore'), '# not product code\ntests/\ngenerated/\n', 'utf8');
      assert.equal(runIntentTests(tmp, { requireMethodIntent: true }).passed, true);

      // an uncovered method outside the ignored paths still fails
      fs.writeFileSync(path.join(tmp, 'src', 'other.py'), 'def missing():\n    return 2\n', 'utf8');
      const after = runIntentTests(tmp, { requireMethodIntent: true });
      const afterMethods = after.results.find((r) => r.type === 'INTENT_METHOD_COVERAGE');
      assert.deepEqual(afterMethods?.failures.map((f) => f.filePath), ['src/other.py']);

      // anchors in ignored paths are still checked
      fs.rmSync(path.join(tmp, 'src', 'other.py'));
      fs.writeFileSync(path.join(tmp, 'backend', 'tests', 'test_app.py'), '# @intent:INT-9999 Unknown\ndef test_covered():\n    assert True\n', 'utf8');
      assert.equal(runIntentTests(tmp, { requireMethodIntent: true }).passed, false);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it('reads a .vue file as TypeScript inside its <script> blocks only', () => {
    const vue = [
      '<template>',
      '  <button @click="save()">Save</button>',
      '</template>',
      '',
      '<script setup lang="ts">',
      "import { ref } from 'vue';",
      '// @intent:INT-0001 Saving the form',
      'function save(): void {',
      '  count.value++;',
      '}',
      'const reset = () => {',
      '  count.value = 0;',
      '};',
      '</script>',
      '',
      '<style scoped>',
      '  .row(a) {',
      '  }',
      '</style>',
    ];
    assert.deepEqual(vueScriptLines(vue).map((l, i) => (l ? i + 1 : 0)).filter(Boolean), [6, 7, 8, 9, 10, 11, 12, 13]);
    const tmp = makeTempRepo();
    try {
      const repo = new IntentRepository();
      repo.save(tmp, { id: 'INT-0001', title: 'Saving the form', language: 'typescript' });
      fs.mkdirSync(path.join(tmp, 'src'), { recursive: true });
      fs.writeFileSync(path.join(tmp, 'src', 'Form.vue'), vue.join('\n'), 'utf8');

      // save() is covered; reset (line 11) is not; template and style lines are never methods
      const result = runIntentTests(tmp, { requireMethodIntent: true });
      const methods = result.results.find((r) => r.type === 'INTENT_METHOD_COVERAGE');
      assert.deepEqual(methods?.failures.map((f) => [f.filePath, f.lineNumber]), [['src/Form.vue', 11]]);

      fs.writeFileSync(
        path.join(tmp, 'src', 'Form.vue'),
        vue.map((l) => (l === 'const reset = () => {' ? '// @intent:INT-0001 Saving the form\n' + l : l)).join('\n'),
        'utf8'
      );
      assert.equal(runIntentTests(tmp, { requireMethodIntent: true }).passed, true);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });
});

describe('Code-Factory Intent Embedding Search & Same-Language Merge Discovery', () => {
  it('finds similar methods in the same language and NEVER pairs Java with TypeScript/JS', async () => {
    const tmp = makeTempRepo();
    try {
      const repo = new IntentRepository();
      repo.save(tmp, {
        id: 'INT-0001',
        title: 'Validate customer email address format and reject disposable domains',
        language: 'typescript',
        framework: 'angular',
        layer: 'ui',
        symbolName: 'SignupForm.validateEmailAddress',
        symbolKind: 'method',
        reason: 'Prevent invalid customer emails during onboarding signup',
        tags: ['email', 'validation'],
      });
      repo.save(tmp, {
        id: 'INT-0002',
        title: 'Validate user email address format and block disposable email domains',
        language: 'typescript',
        framework: 'angular',
        layer: 'application',
        symbolName: 'ProfileService.checkEmailAddress',
        symbolKind: 'method',
        reason: 'Prevent invalid user emails during profile update',
        tags: ['email', 'validation'],
      });
      repo.save(tmp, {
        id: 'INT-0003',
        title: 'Validate customer email address format and reject disposable domains',
        language: 'java',
        framework: 'spring',
        layer: 'domain',
        symbolName: 'EmailValidator.validateEmailAddress',
        symbolKind: 'method',
        reason: 'Prevent invalid customer emails on backend API',
        tags: ['email', 'validation'],
      });

      const searchService = new IntentSearchService(repo);
      const indexResult = await searchService.indexRepo(tmp);
      assert.equal(indexResult.indexed, 3);

      // Search filtered to typescript must NEVER return INT-0003 (java)
      const tsHits = await searchService.search(tmp, 'validate email address disposable domain', {
        language: 'typescript',
      });
      assert.equal(tsHits.length, 2);
      assert.ok(tsHits.every((h) => h.language === 'typescript'));

      // Find-similar must pair INT-0001 <-> INT-0002 (both typescript) and NEVER pair INT-0003 (java)
      const pairs = await searchService.findSimilar(tmp, { minSimilarity: 0.4 });
      assert.equal(pairs.length, 1);
      assert.equal(pairs[0].language, 'typescript');
      assert.deepEqual([pairs[0].left.intentId, pairs[0].right.intentId].sort(), ['INT-0001', 'INT-0002']);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it('persists schemaVersion, createdAt/updatedAt, custom metadata, and blocks conflicting runtimes from merging', async () => {
    const tmp = makeTempRepo();
    try {
      const repo = new IntentRepository();
      const created = repo.save(tmp, {
        id: 'INT-0010',
        title: 'Serialize session token for local storage',
        language: 'typescript',
        languageVersion: 'ts-5.7',
        runtime: 'browser',
        sideEffects: 'state',
        createdBy: 'human:alice',
        metadata: { team: 'identity', compliance: 'soc2' },
      });

      assert.equal(created.schemaVersion, 1);
      assert.ok(created.createdAt && created.createdAt.includes('T'));
      assert.ok(created.updatedAt && created.updatedAt.includes('T'));
      assert.deepEqual(created.metadata, { team: 'identity', compliance: 'soc2' });

      // Updating must preserve original createdAt
      const updated = repo.save(tmp, { ...created, title: 'Serialize session token for browser storage' });
      assert.equal(updated.createdAt, created.createdAt);
      assert.equal(updated.schemaVersion, 1);

      // Node-only TypeScript intent with identical text must NOT be paired with browser-only TS intent
      repo.save(tmp, {
        id: 'INT-0011',
        title: 'Serialize session token for browser storage',
        language: 'typescript',
        runtime: 'node',
        sideEffects: 'io',
      });

      const searchService = new IntentSearchService(repo);
      await searchService.indexRepo(tmp);
      const pairs = await searchService.findSimilar(tmp, { minSimilarity: 0.4 });
      assert.equal(pairs.length, 0, 'Conflicting runtimes (browser vs node) must not be proposed as merge candidates');
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });
});

describe('Code-Factory Intent CLI', () => {
  it('exits 0 on valid repo and exits 1 when intent tests fail', () => {
    const okOut = execFileSync(process.execPath, [CLI_ENTRY, 'test', DEMO_APP, '--json'], {
      encoding: 'utf8',
    });
    const okJson = JSON.parse(okOut);
    assert.equal(okJson.passed, true);

    const tmp = makeTempRepo();
    try {
      fs.mkdirSync(path.join(tmp, 'src'), { recursive: true });
      fs.writeFileSync(path.join(tmp, 'src', 'bad.ts'), '// @intent:INT-404\n', 'utf8');

      let exitCode = 0;
      let stdout = '';
      try {
        execFileSync(process.execPath, [CLI_ENTRY, 'test', tmp, '--json'], {
          encoding: 'utf8',
        });
      } catch (err: unknown) {
        const e = err as { status?: number; stdout?: string };
        exitCode = e.status ?? 0;
        stdout = e.stdout ?? '';
      }
      assert.equal(exitCode, 1, 'Expected CLI test command to exit with status 1 on failure');
      const failJson = JSON.parse(stdout);
      assert.equal(failJson.passed, false);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it('exports a zero-dependency tests/intent.test.mjs that runs standalone via node --test', () => {
    const tmp = makeTempRepo();
    try {
      const repo = new IntentRepository();
      repo.save(tmp, { id: 'INT-0001', title: 'Calculate discount', language: 'typescript' });

      fs.mkdirSync(path.join(tmp, 'src'), { recursive: true });
      fs.writeFileSync(
        path.join(tmp, 'src', 'pricing.ts'),
        [
          'export class Pricing {',
          '  // @intent:INT-0001 Calculate discount',
          '  applyDiscount(price: number): number {',
          '    return price * 0.9;',
          '  }',
          '}',
        ].join('\n'),
        'utf8'
      );

      // Export standalone test with method-level enforcement baked in
      execFileSync(
        process.execPath,
        [CLI_ENTRY, 'export-test', tmp, '--require-method-intent'],
        { encoding: 'utf8' }
      );

      const exportedTest = path.join(tmp, 'tests', 'intent.test.mjs');
      assert.ok(fs.existsSync(exportedTest));

      // Strip NODE_TEST_CONTEXT so nested `node --test` runs as a fresh top-level test runner
      const cleanEnv = { ...process.env };
      delete cleanEnv.NODE_TEST_CONTEXT;

      // Runs directly in the target repo with zero node_modules and zero Code-Factory source -> PASS (exit 0)
      execFileSync(process.execPath, ['--test', exportedTest], {
        cwd: tmp,
        env: cleanEnv,
        encoding: 'utf8',
      });

      // Add an uncovered method -> standalone CI test must FAIL (exit 1)
      fs.writeFileSync(
        path.join(tmp, 'src', 'pricing.ts'),
        [
          'export class Pricing {',
          '  // @intent:INT-0001 Calculate discount',
          '  applyDiscount(price: number): number {',
          '    return price * 0.9;',
          '  }',
          '  missingIntentMethod(x: number): number {',
          '    return x + 1;',
          '  }',
          '}',
        ].join('\n'),
        'utf8'
      );

      let failCode = 0;
      try {
        execFileSync(process.execPath, ['--test', exportedTest], {
          cwd: tmp,
          env: cleanEnv,
          encoding: 'utf8',
        });
      } catch (err: unknown) {
        failCode = (err as { status?: number }).status ?? 0;
      }
      assert.equal(failCode, 1, 'Expected exported standalone CI test to fail when a method lacks @intent');

      // .code-factory/intentignore exempts the path from method coverage -> PASS again
      fs.mkdirSync(path.join(tmp, 'src', 'tests'), { recursive: true });
      fs.renameSync(path.join(tmp, 'src', 'pricing.ts'), path.join(tmp, 'src', 'tests', 'pricing.ts'));
      fs.writeFileSync(path.join(tmp, '.code-factory', 'intentignore'), '# test helpers\ntests/\n', 'utf8');
      execFileSync(process.execPath, ['--test', exportedTest], {
        cwd: tmp,
        env: cleanEnv,
        encoding: 'utf8',
      });

      // a .vue component: only its <script> block is code; an uncovered function fails
      fs.writeFileSync(
        path.join(tmp, 'src', 'Card.vue'),
        ['<template>', '  <p>{{ label() }}</p>', '</template>', '<script setup lang="ts">', 'function label(): string {', "  return 'x';", '}', '</script>'].join('\n'),
        'utf8'
      );
      let vueCode = 0;
      try {
        execFileSync(process.execPath, ['--test', exportedTest], { cwd: tmp, env: cleanEnv, encoding: 'utf8' });
      } catch (err: unknown) {
        vueCode = (err as { status?: number }).status ?? 0;
      }
      assert.equal(vueCode, 1, 'Expected an uncovered function in a .vue <script> block to fail');
      fs.writeFileSync(
        path.join(tmp, 'src', 'Card.vue'),
        ['<template>', '  <p>{{ label() }}</p>', '</template>', '<script setup lang="ts">', '// @intent:INT-0001 Calculate discount', 'function label(): string {', "  return 'x';", '}', '</script>'].join('\n'),
        'utf8'
      );
      execFileSync(process.execPath, ['--test', exportedTest], { cwd: tmp, env: cleanEnv, encoding: 'utf8' });
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });
});

describe('What an agent gets of an intent', () => {
  const makeRepo = (): string => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'intent-text-'));
    const repo = new IntentRepository();
    fs.writeFileSync(path.join(root, 'a.py'), '# @intent:INT-0001 Jog guard\ndef a(): ...\n');
    fs.writeFileSync(path.join(root, 'b.py'), '# @intent:INT-0002 b\ndef b(): ...\n');
    repo.save(root, { id: 'INT-0001', title: 'Jog guard', reason: 'A jog did not stop.', invariants: ['Never set jog-active.'], anchorHashes: { x: 'sha256:1' } });
    repo.save(root, { id: 'INT-0002', title: 'b', reason: 'Nothing recorded yet.\n\nRelated: INT-0001 (Jog guard)' });
    return root;
  };

  it('is the reason and the rules, without metadata, hashes and empty lists', () => {
    const entry = new IntentRepository().findById(makeRepo(), 'INT-0001')!;
    assert.equal(intentText(entry), 'INT-0001 Jog guard\nA jog did not stop.\nRules:\n- Never set jog-active.');
  });

  it('includes the related intents of a file', () => {
    const root = makeRepo();
    const { intents } = new IntentScanner().scanRepo(root);
    const own = intents.filter((entry) => entry.id === 'INT-0002');
    const text = fileIntentsText('b.py', own, intents);
    assert.match(text, /^INT-0002 b\nNothing recorded yet\./);
    assert.match(text, /\n\nINT-0001 Jog guard\n/);
    assert.equal(fileIntentsText('c.py', [], intents), 'No intent in c.py.');
  });

  it('is found first by its ID, also inside a question', async () => {
    const root = makeRepo();
    for (const query of ['INT-0002', 'int-0002', 'why jog guard INT-0002?']) {
      assert.equal((await new IntentSearchService().search(root, query))[0].intentId, 'INT-0002', query);
    }
  });

  it('is searched in an index that follows the records', async () => {
    const root = makeRepo();
    const search = new IntentSearchService();
    assert.equal((await search.search(root, 'jog guard'))[0].intentId, 'INT-0001');
    new IntentRepository().save(root, { id: 'INT-0003', title: 'Spool holder', reason: 'New.' });
    assert.equal((await search.search(root, 'spool holder'))[0].intentId, 'INT-0003');
    new IntentRepository().delete(root, 'INT-0003');
    assert.ok((await search.search(root, 'spool holder')).every((hit) => hit.intentId !== 'INT-0003'));
  });
});

describe('Code-Factory Intent MCP Server (stdio)', () => {
  it('comes online, exposes intent + search tools, and runs intent_test & intent_search over MCP', async () => {
    const transport = new StdioClientTransport({
      command: process.execPath,
      args: [CLI_ENTRY, 'mcp', DEMO_APP],
      stderr: 'pipe',
    });
    const client = new Client({ name: 'intent-test-client', version: '0.2.0' });

    try {
      await client.connect(transport);
      const { tools } = await client.listTools();
      const toolNames = tools.map((t) => t.name);

      assert.ok(toolNames.includes('intent_list'));
      assert.ok(toolNames.includes('intent_scan'));
      assert.ok(toolNames.includes('intent_test'));
      assert.ok(toolNames.includes('intent_for_file'));
      assert.ok(toolNames.includes('intent_create'));
      assert.ok(toolNames.includes('intent_index'));
      assert.ok(toolNames.includes('intent_search'));
      assert.ok(toolNames.includes('intent_find_similar'));

      const testCall = await client.callTool({
        name: 'intent_test',
        arguments: {},
      });
      const testContent = testCall.content as Array<{ type: string; text: string }>;
      const report = JSON.parse(testContent[0].text);
      assert.equal(report.passed, true);
      assert.equal(report.scanSummary.intentCount, 3);

      const similarCall = await client.callTool({ name: 'intent_find_similar', arguments: { minSimilarity: 0 } });
      assert.match((similarCall.content as Array<{ type: string; text: string }>)[0].text, /^[\d.]+\n  INT-\d+ .+: \S+\n  INT-\d+ .+: \S+/);

      const searchCall = await client.callTool({
        name: 'intent_search',
        arguments: { query: 'immutable money currency value objects', language: 'typescript' },
      });
      const searchContent = searchCall.content as Array<{ type: string; text: string }>;
      assert.match(searchContent[0].text, /^INT-\d+ .+\n  \S+\.ts/);
      const detailed = await client.callTool({
        name: 'intent_search',
        arguments: { query: 'immutable money currency value objects', language: 'typescript', details: true },
      });
      const searchResult = JSON.parse((detailed.content as Array<{ type: string; text: string }>)[0].text);
      assert.ok(searchResult.count >= 1);
      assert.equal(searchResult.hits[0].language, 'typescript');
    } finally {
      await client.close();
    }
  });
});
