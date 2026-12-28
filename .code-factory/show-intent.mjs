#!/usr/bin/env node
// Claude Code hook (.claude/settings.json): shows an agent the reasons and
// rules behind the code it is about to change. Zero dependencies.
//
// Before Edit / Write: the intents of that file. Before `git commit`: those of
// every changed file, which also covers edits made with shell commands.
// Each intent stops the agent once per session (exit 2 = blocked, stderr goes
// to the agent); trying again goes through. Any failure here lets the tool run.
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = realpathSync(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const CODE = /\.(py|ts|tsx|js|mjs|vue)$/;
const ANCHOR = /^\s*(?:\/\/|#|\/\*)\s*@intent(?:-file)?:([A-Za-z0-9_,-]+)/gm;
const GIT_COMMIT = /\bgit\b[^|;&\n]*\scommit\b/;
const FIELDS = ['title', 'status', 'reason', 'whyThisWorkedBest', 'alternativesRejected', 'invariants', 'lessonsLearned'];
// More intents than this in one commit are listed by file name only.
const MAX_FULL = 15;

function read(path) {
  try {
    return readFileSync(path, 'utf8');
  } catch {
    return '';
  }
}

function intentsOf(file) {
  const path = resolve(ROOT, file);
  const rel = relative(ROOT, path);
  if (rel.startsWith('..') || isAbsolute(rel) || !CODE.test(path)) return [];
  return [...read(path).matchAll(ANCHOR)].flatMap((match) => match[1].split(','));
}

function changedFiles() {
  const git = (...args) => execFileSync('git', ['-C', ROOT, ...args], { encoding: 'utf8' }).split('\0').filter(Boolean);
  return [...git('diff', '--name-only', '-z', 'HEAD'), ...git('ls-files', '--others', '--exclude-standard', '-z')];
}

// The record without its metadata and hashes; empty lists are left out.
function record(id) {
  let keep = false;
  const lines = read(join(ROOT, '.code-factory/intents', `${id}.yaml`)).split('\n').filter((line) => {
    const key = /^([A-Za-z]+):(.*)$/.exec(line);
    if (key) keep = FIELDS.includes(key[1]) && key[2].trim() !== '[]';
    return keep && line.trim();
  });
  return lines.length ? [id, ...lines.map((line) => `  ${line}`)].join('\n') : '';
}

function main() {
  const input = JSON.parse(readFileSync(0, 'utf8'));
  const tool = input.tool_input ?? {};
  const commit = input.tool_name === 'Bash';
  if (commit && !GIT_COMMIT.test(tool.command ?? '')) return 0;
  const files = commit ? changedFiles() : [tool.file_path ?? ''];

  // A subagent has its own context: it has not seen what the main agent saw.
  const session = `${input.session_id ?? 'none'}-${input.agent_id ?? 'main'}`.replace(/[^\w-]/g, '_');
  const dir = join(tmpdir(), 'code-factory-intents');
  const seenFile = join(dir, session);
  const seen = new Set(read(seenFile).split('\n'));
  const ids = [...new Set(files.flatMap(intentsOf))].filter((id) => !seen.has(id));
  const records = ids.map((id) => [id, record(id)]).filter(([, text]) => text);
  if (!records.length) return 0;

  mkdirSync(dir, { recursive: true });
  writeFileSync(seenFile, [...seen, ...ids].join('\n'));
  const more = records.slice(MAX_FULL).map(([id]) => `.code-factory/intents/${id}.yaml`);
  console.error([
    commit
      ? 'You have not seen the intents of these changed files yet. Check that your change keeps their rules, then commit again:'
      : `Why ${relative(ROOT, resolve(ROOT, files[0]))} is the way it is. Read this, then repeat the edit:`,
    ...records.slice(0, MAX_FULL).map(([, text]) => text),
    ...(more.length ? [`Read these too:\n${more.join('\n')}`] : []),
    'Tell the user in one or two lines which rules affect your change. If it breaks one, ask first.',
  ].join('\n\n'));
  return 2;
}

try {
  process.exitCode = main();
} catch (error) {
  console.error(`show-intent: ${error.message}`);
  process.exitCode = 0;
}
