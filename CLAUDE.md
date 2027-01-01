# Claude Code Instructions

Follow [`AGENTS.md`](AGENTS.md) and [`.agent/AGENT.md`](.agent/AGENT.md) as the single source of truth for architecture, layer boundaries, typing rules, and testing.

## Use the Code-Factory Intent MCP Server Proactively

This repository configures the `code-factory-intent` MCP server in [`.mcp.json`](.mcp.json) and provides the project skill [`.claude/skills/code-factory-intent/SKILL.md`](.claude/skills/code-factory-intent/SKILL.md).

- **Before adding a new file, endpoint, service, mapper, or helper:** call `intent_search` / `intent_find_similar` to find where that concern already lives and avoid duplicates.
- **Before editing an anchored file or method:** call `intent_for_file` (or `intent_get`) to read the reason, rejected alternatives, and invariants.
- **After editing code:** anchor every new method (`@intent:INT-xxxx <title>` directly above the method — never `#region`), call `intent_acknowledge_drift` after confirming invariants still hold, and verify `INTENT_REQUIRE_METHODS=true INTENT_STRICT_DRIFT=true INTENT_STRICT_ORPHANS=true node --test .code-factory/intent.test.mjs` passes.
