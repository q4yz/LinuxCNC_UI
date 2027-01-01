# Repository Agent Guide

## Stack and structure

- Treat this repository as a monorepo with **three** Python processes and one Vue SPA:
  - `backend/common/` — shared library (settings store, event bus, DTOs, domain file services, hardware abstraction, exceptions). Never runs by itself; both apps below push it onto `sys.path` at boot.
  - `backend/machine/` — FastAPI app, port 8000. Everything that needs a *live* LinuxCNC session: telemetry WebSocket, NML state/MDI, jogging, program execution, tools/temperature/camera.
  - `backend/system/` — FastAPI app, port 8001. The always-running half: machine-config profile CRUD + template generation, program uploads, macro CRUD, version/update, and the LinuxCNC *process* lifecycle (start/stop/switch).
  - `frontend/` — Vue 3 + Vite SPA, TypeScript.
  - See [.agent/context/ARCHITECTURE.md](.agent/context/ARCHITECTURE.md) for the full picture, including which module id lives in which app and how nginx/Vite route between them.
- Backend: keep FastAPI routes in `backend/<app>/routers/`, service logic in `backend/<app>/services/`, shared/cross-app code in `backend/common/`. Do not add endpoints directly to either `main.py` — each app has its own `_MODULE_DOMAINS` table; add a router there.
- Frontend: there is **no dynamic module registry** — components are imported directly where they're used. Keep `frontend/src/App.vue` focused on layout. Put reusable panels and widgets in `frontend/src/components/<domain>/`, page-level composition in `frontend/src/views/`, shared state in Pinia stores under `frontend/src/stores/`, the generated OpenAPI client under `frontend/generated/api/` (gitignored, regenerate with `npm run generate-api` — needs both backends running), and generated machine commands in `frontend/src/config/gcodes.js`.

## Typing discipline (both languages)

- **Python: no bare `dict` in a signature or a stored value.** A `dict[str, Any]` (or worse, an untyped `dict`) hides the actual shape from every caller and from the type checker. Use a `TypedDict`, a `@dataclass`, or a Pydantic `BaseModel` instead — pick whichever the surrounding code already uses (Pydantic for request/response/settings, dataclasses for internal graphs like `MachineConfigGraph`). A `dict` is acceptable only as a genuinely dynamic, short-lived local (e.g. building up a JSON payload immediately before `json.dumps`), never as a parameter, return, or field type.
- **TypeScript: no `any`.** Prefer a concrete interface/type; when the shape is genuinely unknown at compile time (e.g. a raw fetch response before validation), use `unknown` and narrow it, not `any`. If you're reaching for `any` to silence a type error, that's a signal the surrounding types are wrong or missing — fix those instead of suppressing them.
- Type hints on every new Python function signature (parameters and return); avoid `Optional[...]` sprawl — prefer a default/sentinel that keeps call sites simple where it makes sense.
- These are new rules being retrofitted onto an existing codebase — you will find bare `dict`/`Any` in old code. Don't do a drive-by rewrite of unrelated code you're not otherwise touching, but never *add* a new bare `dict` or `any`, and tighten the type of anything you touch directly.

## Backend conventions

- Use 4-space indentation, PEP 8 naming, and focused functions. Use `logging` rather than `print` for diagnostics.
- Define routers with a prefix and `tags=[...]`; give every endpoint meaningful `summary` and `description` metadata.
- Use Pydantic models for validated request, response, and configuration data. Preserve the existing async FastAPI lifecycle and avoid blocking the event loop.
- Access LinuxCNC through `backend/common/hardware/Connection.py` (imported as `from hardware import ...`) so development remains compatible with the mock facade under `backend/common/hardware/mock/`; do not import the real `linuxcnc` module directly in feature code.
- Preserve machine-safety behavior. Continuous jog must retain the 500 ms backend watchdog and approximately 250 ms frontend keepalive cadence.
- Each app's own imports stay flat (`from services.X import Y`, `from core.settings_store import ...`) — both `main.py` files and every `tests/conftest.py` push `backend/common` onto `sys.path` ahead of the app's own directory. Don't invent a different import style for new files.
- Run each app's test suite as a **separate** `pytest` invocation (`backend/common/tests`, `backend/machine/tests`, `backend/system/tests`) — collecting more than one in the same process raises `ImportPathMismatchError` (all three directories are named `tests` with no shared package root).

## Frontend conventions

- Use Vue 3 Composition API with `<script setup lang="ts">` and keep components small and single-purpose.
- Use 2-space indentation. Match the existing quote/semicolon style in the file you're editing.
- Access shared state directly through Pinia rather than prop drilling. Use `storeToRefs()` when destructuring reactive store state, and instantiate another store inside an action (not at module scope) when cross-store communication could create circular initialization.
- Keep machine and G-code strings out of components and stores; add centralized constants or generator functions to `frontend/src/config/gcodes.js`.
- Prefer Tailwind CSS v4 utility classes and existing shared styles (see `frontend/src/ui/`). Avoid new component-scoped CSS when the design can be expressed with existing utilities.
- Route HTTP and WebSocket access through the existing service/store patterns and the Vite `/api` and `/ws` proxies (`frontend/vite.config.mjs` — routes to machine :8000 vs system :8001 by path prefix, mirroring nginx in production); clean up timers, sockets, and Three.js/ECharts resources when components unmount.

## Quality, architecture, and scope

- **Clean layered architecture, single source of truth, and stable patterns over short code.** Follow the established layer boundaries ([`.agent/context/BACKEND_LAYERS.md`](.agent/context/BACKEND_LAYERS.md): `Router → Service → DTO → Mapper → Storage`; compiler-driven HAL via `hardware.json` + MCU routers; HAL as the single source of truth for live machine state). Never duplicate a transport, pin parser, protocol, or simulator to save a few lines — converge on the existing pattern.
- Make the smallest change that solves the requested concern; do not mix in unrelated refactors or generated build output.
- Validate external input, return actionable API errors, and never weaken emergency-stop, jog-watchdog, file-path, or hardware-fallback safeguards.
- There is a real, substantial pytest suite (three separate suites — see above) and a frontend `node --test` suite. `vue-tsc --build` (`npm run typecheck`) gates the frontend, and `mypy` (`backend/mypy.ini`, run once per app) gates the backend for the bare-`dict`/generic rule specifically — see [.agent/TEST.md](.agent/TEST.md). Neither gate is `--strict`: mypy's `disable_error_code` list defers pre-existing type debt unrelated to that rule, and there is still no lint banning TypeScript's explicit `any` (code review only). See the technical-debt list in [.agent/HANDOFF.md](.agent/HANDOFF.md) § 2. Run every command in [.agent/TEST.md](.agent/TEST.md) before handoff.

## Intent DB (Code-Factory)

### Read the why before you edit

The code shows what it does. The intent says **why**: old requirements, failures on the real machine, and solutions that were already tried and rejected. You cannot see these in the code, and tests may not cover them.

Before the first edit of a file:

1. Ask the MCP server: `intent_for_file` (without MCP: `node .code-factory/intent.mjs for-file <file>`). It returns the reason, rejected alternatives and rules, also of related intents. Do not open the YAML files.
2. Tell the user in one or two lines which rules affect your change, or "no intent affects this".
3. If the code looks odd or unnecessary, assume there is a reason. Look for it before you remove it. If you find none, ask.

If your change breaks a rule, stop and ask the user. If they agree, update the intent in the same commit.

After the edit, write down what the next agent cannot see in the code: what failed, what surprised you, what must not change. Do not describe what the code does. If there is nothing new, write nothing.

In Claude Code a hook (`.claude/settings.json` → `.code-factory/show-intent.mjs`) also shows the intents before the first edit and before `git commit`, once per session, in case nobody asked. Other agents have to ask themselves.

### Merging similar code

1. Find candidates with `intent_find_similar` (without MCP: `node .code-factory/intent.mjs find-similar .`). It compares the intents' words, so it is a list of places to look, not of duplicates; also grep for the line that repeats.
2. Read both intents: is there a reason they are separate?
3. Compare the code.
4. No reason, same code: merge, run the tests, and combine both reasons in the intent that stays. Delete the intent of a file that is gone.
5. They must stay separate: write why as a rule (`invariants`) in one of the intents, naming the other place, so nobody tries it again.

### Records, anchors and the CI gate

- **Folder rules:** what holds for all routers, stores, HAL mappers, … is in [FOLDER_RULES.md](.agent/context/FOLDER_RULES.md). Read the section of the folder you work in.
- **Purpose:** `.code-factory/intents/*.yaml` is the codebase's structured decision index and agent search engine. Use it to **find where a concern already lives** (preventing duplicate implementations) and to **check *why* a method or line exists** (reason, rejected alternatives, invariants) while keeping the source code itself concise and uncluttered.
- **Anchor placement:** Every method and function outside `.code-factory/intentignore` must have an `@intent:INT-xxxx <title>` comment directly above it (`# @intent:INT-xxxx …` above Python decorators, `// @intent:INT-xxxx …` in TS/Vue `<script setup>`). Whole-file decisions use `@intent-file:INT-xxxx …`. Do **not** use `#region` blocks or place `@intent:` on anything other than a method/function — CI rejects them.
- **Adding & reviewing anchors:**
  - **Small and local: every file has its own intent.** Never anchor one intent in several files; a rule for a whole folder goes into [FOLDER_RULES.md](.agent/context/FOLDER_RULES.md). A method with its own decision gets its own intent on top.
  - New file: `node .code-factory/intent.mjs create . …`, then anchor its methods with `python3 .code-factory/annotate.py add INT-xxxx <file>`. A new method in an existing file uses the file's intent.
  - Several files work together: name the main one's intent in the last line of the reason, `Related: INT-xxxx (title)`.
  - Nothing to say about why? Write exactly `Nothing recorded yet.` as the reason. Never invent one. Replace it when you learn something.
  - **Comments:** a file header is one short summary; the story behind it goes into the file's intent. A trap stays next to the line it is about, in one line.
  - After changing an anchored method and verifying its record still holds, refresh its drift hash: `node .code-factory/intent.mjs ack-drift INT-xxxx .`. One intent at a time, after re-reading its rules — never all of them with a script.
- **Strict CI gate:** CI runs:
  `INTENT_REQUIRE_METHODS=true INTENT_STRICT_DRIFT=true INTENT_STRICT_ORPHANS=true node --test .code-factory/intent.test.mjs`
  — failing on uncovered methods, unacknowledged drift, broken refs, `#region` blocks, or unreferenced active records. See [.code-factory/README.md](.code-factory/README.md).
