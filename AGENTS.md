# Agent Entry Point

Read [`.agent/AGENT.md`](.agent/AGENT.md) before making changes — it is the single source of truth for stack structure, typing discipline, layer boundaries (`Router → Service → DTO → Mapper → Storage`), and verification.

## First step before exploring, adding, or editing code

Query the **Code-Factory Intent DB** (`.code-factory/intents/`) first so you locate the existing owner of a concern, avoid creating duplicates, and respect documented invariants while keeping source code concise:

- **With MCP (`code-factory-intent`, configured in `.mcp.json`):** `intent_for_file` before you edit or explain a file, `intent_get` for an `@intent:INT-xxxx` in the code, `intent_search` / `intent_find_similar` to find where something lives.
- **Without MCP, the same as commands:** `node .code-factory/intent.mjs for-file <file>`, `… get INT-xxxx`, `… search "<descriptive query>"` (builds itself when needed).
- Do not open `.code-factory/intents/*.yaml` to read them: half of a file is hashes and metadata.

Before committing any code change, run the strict intent gate:
```bash
INTENT_REQUIRE_METHODS=true INTENT_STRICT_DRIFT=true INTENT_STRICT_ORPHANS=true node --test .code-factory/intent.test.mjs
```
and acknowledge reviewed drift with `node .code-factory/intent.mjs ack-drift INT-xxxx .` (or MCP `intent_acknowledge_drift`).
