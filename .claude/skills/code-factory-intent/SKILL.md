---
name: code-factory-intent
description: Use before adding new modules, endpoints, services, mappers, or helpers, before refactoring or editing anchored code, or when investigating why existing code in LinuxCNC_UI works a certain way. Uses the Code-Factory Intent DB (MCP or CLI) as a search engine to locate owners, avoid duplicates, check invariants, and satisfy strict CI intent checks.
---

# Code-Factory Intent Workflow

The `.code-factory/intents/*.yaml` database is this repository's decision index and search engine. Use it **proactively** before writing code so source files stay short, single-source-of-truth boundaries hold, and invariants are never silently broken.

## 1. Search Before Creating or Exploring

Whenever you are asked to add a feature, fix a bug, or find where a concern lives:

- **MCP (preferred in Claude Code via `.mcp.json` `code-factory-intent`):**
  - `intent_search` with a descriptive multi-word query (e.g. `"analog input io service"`, `"timelapse camera orientation"`, `"hal compiler io board"`).
  - `intent_find_similar` before introducing a new helper, service, or protocol to verify it does not duplicate an existing one.
  - `intent_for_file` before editing any file to inspect every decision and invariant tied to it.
- **CLI fallback (when MCP is not mounted):**
  - Ensure the tool is built once per checkout:
    `test -f .code-factory/tool/dist/cli.js || (cd .code-factory/tool && npm ci && npm run build)`
  - Search: `node .code-factory/tool/dist/cli.js search "<descriptive query>" .`
  - Inspect a record directly: read `.code-factory/intents/INT-xxxx.yaml`.

> Tip: The local search index uses lexical hash embeddings (`local-hash`), so **descriptive multi-word queries** work much better than single words.

## 2. Check "Why" Before Editing

- Read the linked `INT-xxxx.yaml` (`reason`, `why`, `rejectedAlternatives`, `invariants`) before modifying any method marked with `@intent:INT-xxxx`.
- Preserve every invariant, or explicitly update the YAML record if the user's request intentionally changes the decision.

## 3. Keep Anchors & Drift Clean After Editing

- **Every** new method or function outside `.code-factory/intentignore` must have `# @intent:INT-xxxx <title>` (Python, placed above decorators) or `// @intent:INT-xxxx <title>` (TypeScript / Vue `<script setup>`) directly above it.
- Never use `#region` blocks or put `@intent:` on non-methods (CI rejects them). Use `@intent-file:INT-xxxx` only for whole-file decisions.
- Anchor new methods quickly with `python3 .code-factory/annotate.py add INT-xxxx <file>`, or create a new intent record (`intent_create` / `cli.js create`) for a distinct new architectural decision.
- After reviewing your changes against the record's invariants, update drift hashes:
  - MCP: `intent_acknowledge_drift`
  - CLI: `node .code-factory/tool/dist/cli.js ack-drift INT-xxxx .`
- Verify the strict CI gate before finishing:
  ```bash
  INTENT_REQUIRE_METHODS=true INTENT_STRICT_DRIFT=true INTENT_STRICT_ORPHANS=true node --test .code-factory/intent.test.mjs
  ```
