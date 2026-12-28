# Code-Factory — Intent CLI & MCP Server

Standalone **command-line tool and MCP server** (no UI) for Code-Factory's **Intent DB** feature: git-tracked code-to-rationale memory stored in `.code-factory/intents/*.yaml`, method-level intent enforcement, and **embedding-based semantic search** (local vector store or **Elasticsearch 8+ `dense_vector` kNN**) with strict **`language`** isolation so you can find similar methods and merge them into shared components without ever mixing incompatible languages (e.g., Java and JS/TS).

Lives under `codeFactory/intent/` so additional standalone Code-Factory features can be added in parallel (e.g., `codeFactory/architecture/`, `codeFactory/repo-tests/`).

## Setup

Requires **Node.js 20+**.

```bash
cd codeFactory/intent
npm install
npm run build
```

## How to Start It (MCP Online)

Start the MCP server over `stdio` pointing at your repository (defaults to the current working directory if omitted):

```bash
cd codeFactory/intent
npm run mcp -- /path/to/your/repo
```

For example, against the included [demo app](../../samples/demo-app):

```bash
npm run mcp -- ../../samples/demo-app
```

When the server is online, it logs to `stderr`:

```text
[code-factory-intent] MCP server online (stdio) — default repo: /path/to/your/repo
```

### Connect from an MCP Client (Cursor, Claude Desktop, Claude Code, Windsurf)

Add this entry to your MCP configuration (`mcp.json` / `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "code-factory-intent": {
      "command": "node",
      "args": [
        "/ABSOLUTE/PATH/TO/Code-Factory/codeFactory/intent/dist/cli.js",
        "mcp",
        "/ABSOLUTE/PATH/TO/TARGET/REPO"
      ],
      "env": {
        "ELASTICSEARCH_URL": "http://localhost:9200",
        "INTENT_EMBEDDING_PROVIDER": "local"
      }
    }
  }
}
```

### Available MCP Tools

| Tool | Description |
| --- | --- |
| `intent_list` | ID and title of every intent |
| `intent_get` | Why the code marked with this ID is the way it is, as short text (`details: true`: JSON with metadata, hashes and anchors) |
| `intent_for_file` | The same for every intent of a file and the ones they name as `Related: INT-0001 (title)` |
| `intent_scan` | Scan for `@intent` anchors, broken refs, unclosed `#region` blocks, orphans, and drift |
| `intent_test` | Run intent invariant tests (including `requireMethodIntent` for every method) |
| `intent_create` | Create a new Intent DB YAML record (with `language`, `framework`, `layer`, `symbolName`, `symbolKind`) |
| `intent_update` | Update an existing Intent DB YAML record |
| `intent_delete` | Delete an Intent DB YAML record |
| `intent_acknowledge_drift` | Refresh recorded SHA-256 `anchorHashes` after reviewing code changes |
| `intent_index` | Build or sync the embedding search index (Local vector store or Elasticsearch 8+) |
| `intent_search` | ID, title and files of the best matches; semantic embedding search plus word matches, with strict `language`, `framework`, `layer`, `status` filters |
| `intent_find_similar` | Find similar methods **within the same language** to merge into a shared component |

## How to Run the Tests (Check If Intent Tests Fail)

### 1. Run Intent Invariant Tests Against a Repository

- Exits with **`0`** when all intent tests pass.
- Exits with **`1`** when any intent test fails (ready for CI / git hooks).

```bash
cd codeFactory/intent

# Check broken @intent links and unclosed #region blocks
npm run intent:test -- ../../samples/demo-app

# Enforce that EVERY method/function has an @intent:ID anchor
npm run intent:test -- /path/to/repo --require-method-intent

# Fail if any anchored code block drifted from its recorded SHA-256 hash
npm run intent:test -- ../../samples/demo-app --strict-drift

# Fail if any ACTIVE intent is not referenced anywhere in code
npm run intent:test -- /path/to/repo --strict-orphans

# Output machine-readable JSON for CI
npm run intent:test -- /path/to/repo --require-method-intent --json
```

You can also enforce method-level intents permanently in your repo's `code-factory.yaml`:

```yaml
repoTests:
  - id: all-methods-have-intent
    name: Every method and function must declare an @intent anchor
    type: INTENT_METHOD_COVERAGE
    enabled: true
    paths:
      - src/**
```

### 2. Run in CI Without Committing Code-Factory Source (`export-test`)

If you only want to commit `.code-factory/intents/*.yaml` and **one tiny test file** into your target repository (with zero Code-Factory source code and zero `npm install` in CI), export the standalone test file:

```bash
cd codeFactory/intent
npm run cli -- export-test /path/to/your-app --require-method-intent
```

This creates `/path/to/your-app/tests/intent.test.mjs` (using only Node's built-in `node:test`, `node:fs`, `node:crypto`). Commit only `.code-factory/intents/*.yaml` and `tests/intent.test.mjs`, then run in CI:

```bash
node --test tests/intent.test.mjs
```

### 3. Run This Tool's Own Test Suite

Verifies the scanner, YAML repository, method-level enforcement, language-isolated embedding search, standalone exported CI test, CLI exit codes (`0` vs `1`), and live MCP `stdio` connectivity:

```bash
cd codeFactory/intent
npm test
```

## Semantic Embedding Search & Finding Mergeable Methods

### Future-Proof Metadata Schema (`schemaVersion: 1`)

Every Intent DB record includes versioning, timestamps, provenance, and compatibility metadata (auto-inferring `language` from anchored file extensions if omitted):

```yaml
schemaVersion: 1
id: INT-0012
title: Validate customer email address format and reject disposable domains
status: ACTIVE
language: typescript
languageVersion: ts-5.7
runtime: browser               # node | browser | jvm | cpython | edge
framework: angular
layer: application
module: onboarding
sourceRepo: customer-portal
symbolName: ProfileService.checkEmailAddress
symbolKind: method
signature: "(email: string) => ValidationResult"
sideEffects: pure              # pure | io | db | network | state
reusability: shared-candidate  # shared-candidate | domain-specific | internal
reason: Prevent invalid emails on profile updates
createdAt: "2026-12-06T14:07:14.000Z"
updatedAt: "2026-12-06T14:07:14.000Z"
createdBy: human:alice
metadata: {}                   # custom org/team fields preserved across versions
```

Both `search` and `find-similar` enforce hard `language` and compatible `runtime` filtering so **Java and TypeScript/JS** (or **browser-only TS and Node-only TS**) are never paired as merge candidates.

### CLI Search & Merge Discovery

```bash
# Build/refresh the embedding index
npm run cli -- index /path/to/repo

# Semantic search strictly filtered to TypeScript
npm run cli -- search "validate email disposable domain" /path/to/repo --language typescript

# Find duplicate/similar methods within the same language to merge into a shared component
npm run cli -- find-similar /path/to/repo --language typescript --min-similarity 0.55
```

### Scaling Up with Elasticsearch 8+ & Neural Embeddings

By default, search runs zero-infra with a local vector index (`.code-factory/intent-index.json`) and deterministic local embeddings. For large codebases, switch to **Elasticsearch 8+ `dense_vector` kNN** and **Ollama / OpenAI** embeddings via environment variables:

1. Start local Elasticsearch using the included [docker-compose.yml](docker-compose.yml):

   ```bash
   cd codeFactory/intent
   docker compose up -d
   ```

2. Point the CLI or MCP server at Elasticsearch and your embedding provider:

   ```bash
   # Elasticsearch backend
   export INTENT_SEARCH_BACKEND=elasticsearch
   export ELASTICSEARCH_URL=http://localhost:9200
   export ELASTICSEARCH_INDEX=code-factory-intents

   # Optional: Ollama local neural embeddings (or set OPENAI_API_KEY for OpenAI)
   export INTENT_EMBEDDING_PROVIDER=ollama
   export INTENT_EMBEDDING_BASE_URL=http://localhost:11434/v1
   export INTENT_EMBEDDING_MODEL=nomic-embed-text
   export INTENT_EMBEDDING_DIMS=768

   npm run cli -- index /path/to/repo
   npm run cli -- find-similar /path/to/repo --language typescript
   ```

## Code Anchor Syntax

Supported across `.ts`, `.tsx`, `.js`, `.jsx`, `.py`, `.java`, `.cs`, `.go`, `.rs`, `.kt`, `.vue`, `.html`, `.css`, `.scss`.
A `.vue` single-file component is read as TypeScript inside its `<script>` / `<script setup>`
blocks only (the `<script>` tag on a line of its own); template and style lines are never
methods, and the anchor is a `//` comment inside the script block:

- **Method-level intent (`@intent:ID`)** — works like an annotation placed directly above **one single method or function**. Its SHA-256 drift hash and line span cover **only that method's code block**, never the whole file.
- **File-level intent (`@intent-file:ID`)** — explicit opt-in marker when an intent intentionally applies to an entire file.

```ts
// File-level intent (explicit opt-in)
// @intent-file:INT-0001 Immutable shared value objects

export class CheckoutService {
  // Method-level intent annotation — scoped strictly to createOrder(...)
  // @intent:INT-0002 Order creation boundary
  createOrder(id: string, amount: number): Order {
    return new Order(new EntityId(id), new Money(amount, 'USD'));
  }
}
```

### Exempting paths from method coverage (`.code-factory/intentignore`)

With `--require-method-intent` (or `INTENT_REQUIRE_METHODS=true` for the exported test) every
method and function needs an `@intent` annotation. Paths listed in
`.code-factory/intentignore` are exempt from that check — tests, generated code — while the
anchors in them are still validated. One gitignore-like glob per line:

```
# tests and generated code need no method intents
tests/
frontend/generated/
*.spec.ts
src/gen/*.py
```

A trailing `/` means the whole directory; a pattern without a `/` (`tests/`, `*.spec.ts`)
matches at any depth, one with a `/` inside (`frontend/generated/`, `src/gen/*.py`) from the
repository root. `#` starts a comment line (not after a pattern), `**` matches any depth.

Both `cf-intent test` and the exported standalone test read it.

## Module Layout

- [src/intent-ignore.ts](src/intent-ignore.ts) — `.code-factory/intentignore`: paths exempt from method coverage
- [src/cli.ts](src/cli.ts) — Command-line interface (`mcp`, `test`, `index`, `search`, `find-similar`, `scan`, `list`, `get`, `for-file`, `create`, `ack-drift`, `export-test`)
- [src/mcp-server.ts](src/mcp-server.ts) — MCP `stdio` server exposing Intent DB & semantic search tools
- [src/method-extractor.ts](src/method-extractor.ts) — Multi-language method/function block extractor & method-level intent coverage checker
- [src/embeddings.ts](src/embeddings.ts) — Pluggable embedding providers (`local-hash`, Ollama, OpenAI-compatible)
- [src/search-index.ts](src/search-index.ts) — Local vector index & Elasticsearch 8+ `dense_vector` kNN backend with strict `language` filtering
- [src/intent-scanner.ts](src/intent-scanner.ts) — Single-method `@intent:ID` annotation & explicit `@intent-file:ID` anchor extractor with SHA-256 drift detection
- [src/intent-tester.ts](src/intent-tester.ts) — Intent invariant test runner
- [src/export-test.ts](src/export-test.ts) — Zero-dependency standalone CI test generator (`export-test`)
- [src/intent-repository.ts](src/intent-repository.ts) — Git-tracked `.code-factory/intents/*.yaml` CRUD
- [docker-compose.yml](docker-compose.yml) — Optional single-node Elasticsearch 8 container for large-scale kNN search
- [test/intent.test.ts](test/intent.test.ts) — Unit, method-coverage, embedding search, standalone CI export, CLI exit-code, and MCP integration tests
