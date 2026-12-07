<script setup lang="ts">
// "Dumb" CodeMirror wrapper. Receives ``modelValue`` and emits
// updates; the parent (``EditorView``) owns all file I/O through
// ``useEditorStore``. This component is a pure presentation layer —
// it does not fetch, save, or even know what file it is editing.
//
// Note on the API surface: the component only declares the
// ``update:modelValue`` emit. Earlier iterations also declared
// ``close`` and ``save`` emits but nothing fired them — the
// parent (``EditorView``) handles those actions via its own
// ``@click`` handlers on the header buttons. Keeping the API
// minimal avoids the dead-code smell that future maintainers
// would chase.

import { computed } from 'vue'
import { Codemirror } from 'vue-codemirror'
import { javascript } from '@codemirror/lang-javascript'
import { json } from '@codemirror/lang-json'
import { oneDark } from '@codemirror/theme-one-dark'
import { ini } from '../utils/codemirror-lang-ini'
import { hal } from '../utils/codemirror-lang-hal'
import { gcode } from '../utils/codemirror-lang-gcode'
import { StreamLanguage } from '@codemirror/language'
import { python } from '@codemirror/legacy-modes/mode/python'

const props = defineProps({
  filename: { type: String, required: true },
  modelValue: { type: String, default: '' },
  readOnly: { type: Boolean, default: false },
  /**
   * Editor mode. Controls which CodeMirror language extension is
   * loaded:
   *   ``"profile"`` / ``"config"`` / ``"ini"`` / ``"cfg"`` —
   *     Klipper/LinuxCNC INI-style configuration. Highlighted via
   *     the ``properties`` StreamLanguage.
   *   ``"hal"`` — LinuxCNC HAL files. Highlighted with a C-like
   *     grammar and HAL keywords.
   *   ``"gcode"`` / ``"ngc"`` — G-code (RS-274 / LinuxCNC).
   *   ``"js"`` / ``"javascript"`` — JavaScript syntax highlighting.
   *   ``"json"`` — JSON syntax highlighting.
   *   ``"text"`` — Plain text fallback.
   */
  mode: { type: String, default: 'config' }
})

const emit = defineEmits(['update:modelValue'])

// Pick the CodeMirror extensions for the active mode. ``oneDark``
// is always present so the surrounding dark theme is consistent
// across file types. A language pack is added per mode so that
// tokens actually get coloured — a theme alone cannot highlight
// plain text.
const editorExtensions = computed(() => {
  const m = (props.mode || 'config').toLowerCase()
  switch (m) {
    case 'js':
    case 'javascript':
      return [javascript(), oneDark]
    case 'json':
      return [json(), oneDark]
    case 'config':
      return [ini(), oneDark]
    case 'hal':
      return [hal(), oneDark]
    case 'gcode':
      return [gcode(), oneDark]
    case 'python':
      return [StreamLanguage.define(python), oneDark]
    default:
      return [oneDark]
  }
})

// Forward CodeMirror's update event directly to the parent. No
// local state, no debouncing — the parent controls cadence.
// @intent:INT-0105 File explorers and the editor share listing, drag and drop and the universal editor
function forwardUpdate(value: string) {
  emit('update:modelValue', value)
}
</script>

<template>
  <div class="flex h-full min-h-0 w-full flex-col bg-gray-900 text-gray-200">
    <!-- ``min-h-0`` is the key CSS property that lets the inner
         scroller overflow inside a flex column without breaking
         the page layout. Loading state lives in the parent. -->
    <div class="editor-shell min-h-0 flex-1 overflow-hidden">
      <Codemirror
        :model-value="modelValue"
        @update:model-value="forwardUpdate"
        :extensions="editorExtensions"
        :disabled="readOnly"
        class="editor-codemirror"
      />
    </div>
  </div>
</template>

<style>
/* The scoped styles previously declared here have been moved to
 * ``frontend/src/style.css`` — see the comment block at the top of
 * that file for context. They used ``:deep(...)`` selectors to reach
 * into the ``vue-codemirror`` child component; without ``scoped``
 * those selectors become global and ``.cm-editor`` / ``.cm-scroller``
 * collide with any other CodeMirror mount (currently there is only
 * one, so the global styles are safe).
 */
</style>