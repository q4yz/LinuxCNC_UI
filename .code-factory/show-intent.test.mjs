// node --test .code-factory/show-intent.test.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { cpSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, beforeEach, it } from 'node:test';
import { fileURLToPath } from 'node:url';

const SCRIPT = fileURLToPath(new URL('show-intent.mjs', import.meta.url));
const dirs = [];
let repo;

function hook(tool_name, tool_input, extra = {}) {
  const run = spawnSync('node', [join(repo, '.code-factory/show-intent.mjs')], {
    input: JSON.stringify({ session_id: 's', tool_name, tool_input, ...extra }),
    encoding: 'utf8',
    env: { ...process.env, TMPDIR: join(repo, 'tmp') },
  });
  return { blocked: run.status === 2, text: run.stderr };
}

const edit = (file, extra) => hook('Edit', { file_path: join(repo, file) }, extra);

beforeEach(() => {
  repo = mkdtempSync(join(tmpdir(), 'show-intent-'));
  dirs.push(repo);
  for (const dir of ['.code-factory/intents', 'tmp']) mkdirSync(join(repo, dir), { recursive: true });
  cpSync(SCRIPT, join(repo, '.code-factory/show-intent.mjs'));
  writeFileSync(join(repo, '.code-factory/intents/INT-0001.yaml'),
    'id: INT-0001\ntitle: Jog guard\nreason: A jog did not stop.\nlessonsLearned: []\ninvariants:\n  - Never set jog-active.\ntags:\n  - x\nanchorHashes:\n  a.py: sha256:1\n');
  writeFileSync(join(repo, '.gitignore'), 'tmp/\n');
  writeFileSync(join(repo, 'a.py'), '# @intent:INT-0001 Jog guard\ndef a(): ...\n');
  writeFileSync(join(repo, 'b.py'), 'x = 1\n');
  const git = (...args) => assert.equal(spawnSync('git', ['-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@t', ...args]).status, 0);
  git('init', '-q');
  git('add', '-A');
  git('commit', '-q', '-m', 'x');
});

after(() => dirs.forEach((dir) => rmSync(dir, { recursive: true, force: true })));

it('blocks the first edit with the reason and rules, then lets it through', () => {
  const first = edit('a.py');
  assert.ok(first.blocked);
  assert.match(first.text, /A jog did not stop/);
  assert.match(first.text, /Never set jog-active/);
  assert.doesNotMatch(first.text, /sha256|lessonsLearned|tags/);
  assert.ok(!edit('a.py').blocked);
});

it('shows it again to another session and to a subagent', () => {
  edit('a.py');
  assert.ok(edit('a.py', { session_id: 'other' }).blocked);
  assert.ok(edit('a.py', { agent_id: 'sub' }).blocked);
});

it('does not hold up files without an intent, new files or files elsewhere', () => {
  for (const file of ['b.py', 'new.py', '../a.py']) assert.ok(!edit(file).blocked, file);
});

it('is silent about an empty intent but shows the related one', () => {
  const intent = (id, reason) => writeFileSync(join(repo, `.code-factory/intents/${id}.yaml`), `id: ${id}\ntitle: t\nreason: ${reason}\n`);
  intent('INT-0002', 'Nothing recorded yet.');
  intent('INT-0003', '|-\n  Nothing recorded yet.\n\n  Related: INT-0001 (Jog guard)');
  writeFileSync(join(repo, 'c.py'), '# @intent:INT-0002 t\ndef c(): ...\n');
  writeFileSync(join(repo, 'd.py'), '# @intent:INT-0003 t\ndef d(): ...\n');
  assert.ok(!edit('c.py').blocked);
  const related = edit('d.py');
  assert.match(related.text, /INT-0001\n/);
  assert.doesNotMatch(related.text, /Nothing recorded/);
});

it('checks files changed by a shell command before the commit', () => {
  const commit = { command: 'git add -A && git commit -m "x"' };
  assert.ok(!hook('Bash', commit).blocked);
  writeFileSync(join(repo, 'a.py'), '# @intent:INT-0001 Jog guard\ndef a(): return 1\n');
  assert.ok(!hook('Bash', { command: 'git status' }).blocked);
  assert.ok(hook('Bash', commit).blocked);
  assert.ok(!hook('Bash', commit).blocked);
});

it('lets the tool run when the hook itself fails', () => {
  const run = spawnSync('node', [join(repo, '.code-factory/show-intent.mjs')], { input: 'no json', encoding: 'utf8' });
  assert.equal(run.status, 0);
});
