# Folder rules

Rules that hold for every file of a folder or layer. What is special about one
file is in that file's own intent (`.code-factory/intents/`), never here.

## Mappers turn pins into state DTOs and DTOs into response models, one direction each

In: `backend/common/mappers/`, `backend/common/mappers/axis/`, `backend/common/mappers/bed_mesh/`, `backend/common/mappers/calibration/`, `backend/common/mappers/fans/`, `backend/common/mappers/files/`, `backend/common/mappers/io/`, `backend/common/mappers/leds/`, `backend/common/mappers/mcu/`, `backend/common/mappers/print_tuning/`, `backend/common/mappers/temperature/`, `backend/common/mappers/tools/`, `backend/common/mappers/z_tilt/`

Services must not depend on HTTP models and routers must not read HAL; each feature needs pins from the profile, a state snapshot and a response. Static mapper classes per feature (profile -> pins, pins -> state DTO, DTO -> response) keep services and routers thin and make each step testable without HAL or FastAPI.

- Mappers have no side effects and keep no state.
- Response models are only built in mappers.
- Rejected: Pydantic response models built inside services: services would depend on the HTTP layer.

## Machine-backend routers are thin HTTP wrappers over services, permissioned by the route table

In: `backend/machine/routers/`

The machine backend runs inside LinuxCNC; its HTTP surface must stay small, typed and authorized per route, and the OpenAPI document is the source of the generated frontend client and the agent's tools. A router per feature only parses the request, calls one service and returns the mapper's response model with an operation_id; authorization comes from core.permissions through the app-wide dependency, so a route never checks roles itself.

- Routes name their operation_id (the generated client and the agent's tools are named from it); the few without one are deprecated or streams.
- Routes do not read HAL or LinuxCNC directly; services do.
- Rejected: Logic in route functions: untestable without FastAPI and duplicated between HTTP and the agent.
- Rejected: Role checks inside routes: easy to forget; the table fails closed instead.

## System-backend routers are thin HTTP wrappers over services, permissioned by the route table

In: `backend/system/routers/`

The always-up system backend serves configuration, files, accounts, the assistant and the LinuxCNC lifecycle while the machine may be off; its API must be typed and authorized per route. One router per area delegates to a service and returns typed models with an operation_id; authorization is the app-wide dependency over core.permissions, and secrets (the assistant's API key) are write-only in responses.

- Routes name their operation_id and return typed models.
- Secrets are never returned by a read route.
- Rejected: Logic in route functions: untestable without FastAPI and duplicated for the agent.

## Each component maps to a HalFragment; its realtime and UI halves are separate mappers

In: `backend/system/services/halcompiler/components/`

Each feature (heaters, fans, steppers, probe, LEDs, shaping, z tilt, the ACE) needs realtime HAL in machine.hal and webgui nets in webgui_connections.hal, and both must change together without knowing other components. A mapper per component and file returns only its own fragment (loadrt, addf with order tiers, pin requests, firmware modules) and connects its pins with get_signal (INT-0115); the realtime half never references webgui pins, so machine.hal runs without the UI and the webgui half is applied after the machine backend is up.

- A mapper never emits net lines; it returns a HalFragment and connects signals with get_signal.
- machine.hal contains no webgui.* pins.
- Rejected: One big generator function: every component change touched the same code.

## Facades are the only callers of the generated client and return typed entities

In: `frontend/src/core/`, `frontend/src/facades/`, `frontend/src/services/`

Components and stores must not depend on the generated client's shapes, which change whenever a route changes. One facade per backend area wraps the generated service, maps responses into entities and wraps commands in CommandResult; errors become one operator-readable string in one place.

- Only facades call the generated services; other modules import its types at most.
- Rejected: Calling the generated services from components: every route change touched many components.

## Entities mirror the response models and mappers convert wire shapes into them

In: `frontend/src/entities/axis/`, `frontend/src/entities/common/`, `frontend/src/entities/machine/`, `frontend/src/entities/servoThread/`, `frontend/src/entities/temperature/`, `frontend/src/entities/tools/`, `frontend/src/mappers/`

The UI needs typed values (temperatures with units, axis positions, ids) independent of snake_case wire shapes. Small value objects and frozen enums with getters, built only by mappers from the generated responses, keep formatting and clamping rules in one place.

- Mappers are pure functions from wire shape to entity.

## Pinia stores own client state and front the facades

In: `frontend/src/stores/`

Many views show the same machine, files, macros, cameras and temperatures; state must be fetched once and shared. A store per area holds state, calls facades and exposes actions; high-rate telemetry goes into the servo-thread store by reference, slow data into the base-thread store. Values every client must see the same (#128) sync through sharedValues.

- The backend is the source of truth; stores hold copies.
- Rejected: Component-local fetches: duplicate requests and views disagreeing.

## Composables share one reactive state per concern across cards

In: `frontend/src/composables/`, `frontend/src/ui/`

Cards on different pages need the same derived state (loaded program, machine online, ACE, print tuning) and the same behaviours (drag & drop, floating panels). Module-level refs inside a composable make one shared instance with one rule (e.g. which program is loaded) for every card; per-browser display preferences stay local.

- Rejected: Repeating the logic per component: lists highlighted the loaded program differently.

## Pure UI helpers keep no Vue or imports so node tests load them directly

In: `frontend/src/components/`, `frontend/src/components/bedmesh/`, `frontend/src/components/debug/hal-pins/`, `frontend/src/components/io/`, `frontend/src/components/machineconfig/`, `frontend/src/components/tools/`, `frontend/src/config/`, `frontend/src/helpers/`, `frontend/src/ui/`

Card logic (heater view, bed mesh colours, drag targets, release order, file formats, thumbnails) must be unit-tested quickly. Keeping the logic in plain TypeScript modules beside the components lets node --test load them through the strip-types loader; config tables (calibration cards, probing cycles, G-code lists) are data, not code paths.

- Files documented as import-free stay import-free.
- Rejected: Logic in .vue files: only testable with a component test setup.

## Editors highlight G-code, HAL and INI with small CodeMirror language packs

In: `frontend/src/utils/`

The universal editor edits NGC programs, HAL files and INI files. StreamLanguage packs built on CodeMirror's simpleMode/clike/properties modes are small and enough for highlighting; no full grammar is needed.


## Views compose panels for one page and keep page-level state only

In: `frontend/src/views/`

Pages (dashboard, files, editor, calibration, bed mesh, config) combine many cards and need routing, unsaved-changes and permission handling. A view arranges panels (from the page layout setting where the page has one) and owns only page state such as the open file or the selected tab; the cards hold their own logic and reach the backend through stores, composables and facades.

- Rejected: Big page components with the cards' logic inline: not reusable on the dashboard or in floating panels.

## Base UI primitives give every form the same look and optimistic backend sync

In: `frontend/src/ui/`

Checkboxes, ranges, menus, drawers, tooltips, drop zones and macro buttons appear on every page and must behave the same. Small primitives in src/ui with typed props; controls bound to a backend value use the shared useBackendSync state machine (optimistic value, revert on error), so every form handles latency and failure the same way.

- Rejected: Per-card inputs: inconsistent styling and error handling.

## Machine cards show store state and send commands through facades

In: `frontend/src/components/`, `frontend/src/components/bedmesh/`, `frontend/src/components/calibration/`, `frontend/src/components/camera/`, `frontend/src/components/debug/`, `frontend/src/components/debug/hal-pins/`, `frontend/src/components/filament/`, `frontend/src/components/io/`, `frontend/src/components/machine/`, `frontend/src/components/print/`, `frontend/src/components/probing/`, `frontend/src/components/temperature/`, `frontend/src/components/tools/`

Jogging, DRO, tools, temperatures, IO, LEDs, the ACE, probing, calibration, bed mesh, cameras and print tuning each need a card usable on the dashboard, its own page or a floating panel. A card reads its state from stores and composables (the 10 Hz telemetry, the 1 Hz snapshot) and sends commands through facades; pure logic sits in a sibling .ts helper that node tests load, so the card stays thin and placeable anywhere.

- Cards do not call the generated client directly.
- Rejected: Cards polling the backend themselves: duplicated requests and cards disagreeing.
