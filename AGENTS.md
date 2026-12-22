# Agent Entry Point

Read [`.agent/AGENT.md`](.agent/AGENT.md) before making changes — it is the single source of truth for stack structure, typing discipline, layer boundaries (`Router → Service → DTO → Mapper → Storage`), and verification.

## First step before exploring, adding, or editing code

Query the **Code-Factory Intent DB** (`.code-factory/intents/`) first so you locate the existing owner of a concern, avoid creating duplicates, and respect documented invariants while keeping source code concise:

- **With MCP (`code-factory-intent`, configured in `.mcp.json`):** call `intent_search`, `intent_find_similar`, or `intent_for_file`.
- **With CLI (no MCP):** run `node .code-factory/tool/dist/cli.js search "<descriptive query>" .` (build once per checkout if `dist/` is missing: `cd .code-factory/tool && npm ci && npm run build`).

Before committing any code change, run the strict intent gate:
```bash
INTENT_REQUIRE_METHODS=true INTENT_STRICT_DRIFT=true INTENT_STRICT_ORPHANS=true node --test .code-factory/intent.test.mjs
```
and acknowledge reviewed drift with `node .code-factory/tool/dist/cli.js ack-drift INT-xxxx .` (or MCP `intent_acknowledge_drift`).
