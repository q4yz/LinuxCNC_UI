// Universal editor store. Owns every file-I/O concern the editor
// touches so ``EditorView`` (and any other consumer) never has to
// branch on file kind.

import { defineStore } from 'pinia'

import { describeErrorOr, errorStatus } from '../core/error-format'
import type { CommandResult } from '../entities/common/CommandResult'
import { filesFacade } from '../facades/filesFacade'
import { machineconfigFacade } from '../facades/machineconfigFacade'
import { macrosFacade } from '../facades/macrosFacade'
import type { MacroKind } from './macrosTypes'
import { machineLifecycleFacade } from '../facades/machineLifecycleFacade'

// ---------------------------------------------------------------------- //
// Source enum                                                              //
// ---------------------------------------------------------------------- //

export const EDITOR_SOURCES = Object.freeze({
  PROFILES: 'profiles',
  MACHINES: 'machines',
  M_CODES: 'm_codes',
  PROGRAMS: 'programs',
  MACROS: 'macros',
  MACHINE_LOG: 'machine_log',
} as const)
export type EditorSource = (typeof EDITOR_SOURCES)[keyof typeof EDITOR_SOURCES]

// Friendly operator-facing labels. The UI must never leak the raw
// enum (e.g. ``(m_codes)`` looks like an internal tag) so the
// editor header reads the label from this map. New sources need a
// single entry here; ``undefined`` falls back to the raw key so a
// missing label is obvious in dev rather than silent.
export const EDITOR_SOURCE_LABELS: Readonly<Record<EditorSource, string>> = Object.freeze({
  [EDITOR_SOURCES.PROFILES]: 'Profiles',
  [EDITOR_SOURCES.MACHINES]: 'Machine Templates',
  [EDITOR_SOURCES.M_CODES]:  'M-codes',
  [EDITOR_SOURCES.PROGRAMS]: 'G-code Programs',
  [EDITOR_SOURCES.MACROS]:   'Macros',
  [EDITOR_SOURCES.MACHINE_LOG]: 'Machine Log',
})

// @intent:INT-0532 Universal editor store
export function sourceLabel(source: string): string {
  return EDITOR_SOURCE_LABELS[source as EditorSource] ?? source
}

const READ_ONLY_SOURCES = new Set<string>([
  EDITOR_SOURCES.MACHINE_LOG,
])

// ---------------------------------------------------------------------- //
// Syntax-highlighting overlay                                              //
// ---------------------------------------------------------------------- //
//
// Comprehensive extension → mode map. The mode is purely a syntax
// highlighting hint; routing is source-driven. New extensions are
// added in one place — keep the list sorted for grep-ability.
// ``modeForFilename`` uses **only the last dot** so a multi-dot name
// like ``printer.cfg.txt`` still picks up its terminal extension's
// mode for CodeMirror's visual overlay without ever leaking back
// into the routing decision.

const EXTENSION_MODES: Record<string, string> = {
  // Machineconfig (Klipper / LinuxCNC INI-style)
  cfg: 'config',
  ini: 'ini',
  conf: 'config',
  toml: 'config',
  // LinuxCNC HAL files
  hal: 'hal',
  // Programs (G-code)
  gcode: 'gcode',
  gco: 'gcode',
  g: 'gcode',
  ngc: 'gcode',
  nc: 'gcode',
  // The tool table is written in G-code words (``T1 P1 Z-0.8 ;name``)
  tbl: 'gcode',
  // Code
  py: 'python',
  js: 'javascript',
  mjs: 'javascript',
  ts: 'typescript',
  tsx: 'typescript',
  jsx: 'javascript',
  json: 'json',
  // Web
  html: 'html',
  htm: 'html',
  css: 'css',
  scss: 'css',
  sass: 'css',
  xml: 'xml',
  svg: 'xml',
  // Docs / data
  yml: 'yaml',
  yaml: 'yaml',
  // Shell / config
  sh: 'shell',
  bash: 'shell',
  zsh: 'shell',
}

// Remora board configs are JSON in a ``.txt``: ``config.txt``,
// ``config_mcu.txt``, one per board.
const REMORA_CONFIG = /^config(_.+)?\.txt$/

const DEFAULT_SYNTAX_MODE = 'text'

// @intent:INT-0532 Universal editor store
export function modeForFilename(filename: string): string {
  if (!filename) return DEFAULT_SYNTAX_MODE
  const lower = filename.toLowerCase().split('/').pop() ?? ''
  if (REMORA_CONFIG.test(lower)) return 'json'
  const dot = lower.lastIndexOf('.')
  if (dot < 0) return DEFAULT_SYNTAX_MODE
  const ext = lower.slice(dot + 1)
  return EXTENSION_MODES[ext] ?? DEFAULT_SYNTAX_MODE
}

/** M-codes have no extension (``M190``): their first line names the language. */
// @intent:INT-0532 Universal editor store
export function modeForShebang(content: string): string {
  const [, interpreter] = /^#!.*\b(python|bash|sh)/.exec(content) ?? []
  if (!interpreter) return DEFAULT_SYNTAX_MODE
  return interpreter === 'python' ? 'python' : 'shell'
}

// ---------------------------------------------------------------------- //
// Source-driven dispatch                                                   //
// ---------------------------------------------------------------------- //
//
// Single point where ``source + name`` → backend call is decided. The
// extension is never consulted here — that's the whole point of the
// refactor. Adding a new source means one new branch + a new entry
// in :data:`EDITOR_SOURCES`.

/** A failed write throws, like a failed read: the editor shows it. */
// @intent:INT-0532 Universal editor store
function orThrow(result: CommandResult): void {
  if (!result.ok) throw new Error(result.failureReason ?? 'Save failed')
}

// @intent:INT-0532 Universal editor store
async function readProfileContent(name: string): Promise<string> {
  return (await machineconfigFacade.readProfile(name))?.content ?? ''
}

// @intent:INT-0532 Universal editor store
async function writeProfileContent(name: string, content: string): Promise<void> {
  orThrow(await machineconfigFacade.writeProfile(name, content))
}

// @intent:INT-0532 Universal editor store
async function readMachineContent(name: string): Promise<string> {
  return (await machineconfigFacade.readMachine(name))?.content ?? ''
}

// @intent:INT-0532 Universal editor store
async function writeMachineContent(name: string, content: string): Promise<void> {
  orThrow(await machineconfigFacade.writeMachine(name, content))
}

// @intent:INT-0532 Universal editor store
async function readMCodeContent(name: string): Promise<string> {
  return machineconfigFacade.readMCode(name)
}

// @intent:INT-0532 Universal editor store
async function writeMCodeContent(name: string, content: string): Promise<void> {
  orThrow(await machineconfigFacade.writeMCode(name, content))
}

// @intent:INT-0532 Universal editor store
async function readProgramContent(name: string): Promise<string> {
  // A 404 is a brand-new file: the editor mounts with empty content.
  // Anything else bubbles up.
  try {
    return await filesFacade.readFileForEditor(name)
  } catch (error: unknown) {
    if (errorStatus(error) === 404) return ''
    throw error
  }
}

// @intent:INT-0532 Universal editor store
async function writeProgramContent(name: string, content: string): Promise<void> {
  orThrow(await filesFacade.writeFile(name, content))
}

// @intent:INT-0532 Universal editor store
async function readMacroContent(name: string): Promise<string> {
  const { baseName, kind } = _macroSplitName(name)
  return macrosFacade.readContent(baseName, kind)
}

// @intent:INT-0532 Universal editor store
async function writeMacroContent(name: string, content: string): Promise<void> {
  const { baseName, kind } = _macroSplitName(name)
  orThrow(await macrosFacade.writeContent(baseName, content, kind))
}

// Macros are ``.ngc`` or ``.py`` files. The universal editor treats the
// **displayed filename** (``home_all.ngc``) as the single ``name``
// payload, so the macros dispatch peels the extension off before
// hitting the backend; a bare name is an ``.ngc``.
// @intent:INT-0532 Universal editor store
function _macroSplitName(name: string): { baseName: string; kind: MacroKind } {
  const lower = (name || '').toLowerCase()
  if (lower.endsWith('.ngc')) {
    return { baseName: name.slice(0, -4), kind: 'ngc' }
  }
  if (lower.endsWith('.py')) {
    return { baseName: name.slice(0, -3), kind: 'py' }
  }
  return { baseName: name, kind: 'ngc' }
}

// @intent:INT-0532 Universal editor store
async function readMachineLogContent(): Promise<string> {
  const result = await machineLifecycleFacade.getConsoleLog()
  return result.exists
    ? result.log || '(log file is empty — nothing has been written to it yet)'
    : 'No console log yet — start the machine to generate one.'
}

// @intent:INT-0532 Universal editor store
async function dispatchRead(source: EditorSource, name: string): Promise<string> {
  switch (source) {
    case EDITOR_SOURCES.PROFILES: return readProfileContent(name)
    case EDITOR_SOURCES.MACHINES: return readMachineContent(name)
    case EDITOR_SOURCES.M_CODES:  return readMCodeContent(name)
    case EDITOR_SOURCES.PROGRAMS: return readProgramContent(name)
    case EDITOR_SOURCES.MACROS:   return readMacroContent(name)
    case EDITOR_SOURCES.MACHINE_LOG: return readMachineLogContent()
    default:
      throw new Error(`Unknown editor source: ${JSON.stringify(source)}`)
  }
}

// @intent:INT-0532 Universal editor store
async function dispatchWrite(source: EditorSource, name: string, content: string): Promise<void> {
  switch (source) {
    case EDITOR_SOURCES.PROFILES: return writeProfileContent(name, content)
    case EDITOR_SOURCES.MACHINES: return writeMachineContent(name, content)
    case EDITOR_SOURCES.M_CODES:  return writeMCodeContent(name, content)
    case EDITOR_SOURCES.PROGRAMS: return writeProgramContent(name, content)
    case EDITOR_SOURCES.MACROS:   return writeMacroContent(name, content)
    default:
      throw new Error(`Source ${JSON.stringify(source)} is read-only or unknown`)
  }
}

// ---------------------------------------------------------------------- //
// Error formatting                                                         //
// ---------------------------------------------------------------------- //

// @intent:INT-0532 Universal editor store
function describeError(error: unknown): string {
  return describeErrorOr(error, 'Unknown error')
}

// ---------------------------------------------------------------------- //
// Store                                                                   //
// ---------------------------------------------------------------------- //

interface EditorState {
  source: EditorSource;
  name: string;
  readOnly: boolean;
  syntaxMode: string;
  content: string;
  pristineContent: string;
  isLoading: boolean;
  isSaving: boolean;
  error: string | null;
}

export const useEditorStore = defineStore('editor', {
  state: (): EditorState => ({
    // Source-driven identity: the caller pins these via
    // ``open({source, name, ...})``. The URL the operator sees in the
    // browser bar is also derived from these, so the editor is
    // always deep-linkable.
    source: '' as EditorSource,
    name: '',
    // ``readOnly`` is the property the ``<Editor>`` child consumes
    // to gate the editor surface. ``syntaxMode`` is the CodeMirror
    // language pack — purely visual.
    readOnly: false,
    syntaxMode: DEFAULT_SYNTAX_MODE,
    content: '',
    pristineContent: '',
    // Async I/O flags — components watch these to drive spinners.
    isLoading: false,
    isSaving: false,
    // Last error from ``loadFile`` / ``saveFile`` (or ``null``).
    error: null,
  }),

  getters: {
    canSave: (state) => !state.readOnly && state.source.length > 0 && state.name.length > 0,
    hasContent: (state) => state.content.length > 0,
    isDirty: (state) => state.content !== state.pristineContent,
  },

  actions: {
    /**
     * Open the editor on a file identified by ``source`` + ``name``.
     */
    open({
      source,
      name,
      readOnly,
      content = '',
    }: {
      source: string;
      name: string;
      readOnly?: boolean;
      content?: string;
    }) {
      if (!Object.values(EDITOR_SOURCES).includes(source as EditorSource)) {
        throw new Error(`Invalid editor source: ${JSON.stringify(source)}`)
      }
      const sourceValue = source as EditorSource
      this.source = sourceValue
      this.name = name
      // Read-only by default for the two compile-time roots.
      this.readOnly = readOnly ?? READ_ONLY_SOURCES.has(source)
      this.syntaxMode = modeForFilename(name)
      this.content = content
      this.pristineContent = content
      this.error = null
      this.isLoading = false
      this.isSaving = false
    },

    /**
     * Fetch the active ``name`` from ``source``'s backend and write
     * the result into ``state.content``. The caller is expected to
     * have already populated ``source`` / ``name`` (via
     * ``open()``).
     */
    // @intent:INT-0532 Universal editor store
    async loadFile() {
      if (!this.source || !this.name) {
        throw new Error('loadFile requires source + name')
      }
      this.isLoading = true
      this.error = null
      try {
        const text = await dispatchRead(this.source, this.name)
        this.content = text
        this.pristineContent = text
        if (this.syntaxMode === DEFAULT_SYNTAX_MODE) this.syntaxMode = modeForShebang(text)
      } catch (error: unknown) {
        this.error = describeError(error)
        throw error
      } finally {
        this.isLoading = false
      }
    },

    /**
     * Persist ``content`` to ``source``'s backend. Returns ``true``
     * on success, ``false`` (and sets ``state.error``) on failure.
     */
    // @intent:INT-0532 Universal editor store
    async saveFile(content: string) {
      if (this.readOnly) {
        this.error = 'Editor is read-only.'
        return false
      }
      if (!this.source || !this.name) {
        this.error = 'saveFile requires source + name'
        return false
      }
      // FastAPI rejects a zero-byte ``text/plain`` body with
      // ``422``. Normalise ``""`` → ``"\n"`` at the dispatch
      // boundary so every backend write (profile, m-code, macro,
      // program) lands a single newline instead of failing. The
      // envelope-shape endpoints (``m_codes``, ``macros``) accept
      // JSON with an empty string fine; the safety net still costs
      // nothing.
      const safe = content.length === 0 ? '\n' : content

      this.isSaving = true
      this.error = null
      try {
        await dispatchWrite(this.source, this.name, safe)
        this.content = safe
        this.pristineContent = safe
        return true
      } catch (error: unknown) {
        this.error = describeError(error)
        return false
      } finally {
        this.isSaving = false
      }
    },

    /**
     * Clear the editor state. The next ``open()`` starts fresh.
     */
    // @intent:INT-0532 Universal editor store
    close() {
      this.source = '' as EditorSource
      this.name = ''
      this.readOnly = false
      this.syntaxMode = DEFAULT_SYNTAX_MODE
      this.content = ''
      this.pristineContent = ''
      this.error = null
      this.isLoading = false
      this.isSaving = false
    },
  },
})

// ---- Public re-exports ------------------------------------------- //
//
// External consumers (EditorView, tests, the openInEditor helper)
// import the dispatch helpers + the syntax-mode resolver so the
// public surface stays in one place.

// ``EDITOR_SOURCES`` / ``EDITOR_SOURCE_LABELS`` / ``sourceLabel``
// / ``EXTENSION_MODES`` / ``DEFAULT_SYNTAX_MODE`` are already
// exported via ``export const`` / ``export function`` above.
// ``dispatchRead`` / ``dispatchWrite`` are local — re-export them
// under their public aliases (``readBySource`` / ``writeBySource``)
// so external callers do not reach into the store internals.
export {
  EXTENSION_MODES,
  DEFAULT_SYNTAX_MODE,
  EDITOR_SOURCES as SOURCES,
  dispatchRead as readBySource,
  dispatchWrite as writeBySource,
}
