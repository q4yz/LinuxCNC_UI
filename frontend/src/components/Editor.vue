<script setup lang="ts">
// "Dumb" CodeMirror wrapper.

import { computed } from 'vue'
import { Codemirror } from 'vue-codemirror'
import { javascript } from '@codemirror/lang-javascript'
import { json } from '@codemirror/lang-json'
import { oneDark } from '@codemirror/theme-one-dark'
import { currentMode } from '../theme/theme'
import { config, ini } from '../utils/codemirror-lang-ini'
import { hal } from '../utils/codemirror-lang-hal'
import { gcode } from '../utils/codemirror-lang-gcode'
import { StreamLanguage } from '@codemirror/language'
import type { Extension } from '@codemirror/state'
import { css } from '@codemirror/legacy-modes/mode/css'
import { python } from '@codemirror/legacy-modes/mode/python'
import { shell } from '@codemirror/legacy-modes/mode/shell'
import { html, xml } from '@codemirror/legacy-modes/mode/xml'
import { yaml } from '@codemirror/legacy-modes/mode/yaml'

const props = defineProps({
  filename: { type: String, required: true },
  modelValue: { type: String, default: '' },
  readOnly: { type: Boolean, default: false },
  /** A key of ``LANGUAGES``; any other mode is plain text. */
  mode: { type: String, default: 'config' }
})

const emit = defineEmits(['update:modelValue'])

const LANGUAGES: Record<string, () => Extension> = {
  config,
  ini,
  hal,
  gcode,
  javascript: () => javascript(),
  typescript: () => javascript({ typescript: true }),
  json,
  python: () => StreamLanguage.define(python),
  shell: () => StreamLanguage.define(shell),
  xml: () => StreamLanguage.define(xml),
  html: () => StreamLanguage.define(html),
  css: () => StreamLanguage.define(css),
  yaml: () => StreamLanguage.define(yaml),
}

// Dark theme: ``oneDark``. Light theme: CodeMirror's own light colours
// (vue-codemirror's basic setup brings them).
const editorExtensions = computed(() => {
  const language = LANGUAGES[props.mode]
  const theme = currentMode.value === 'dark' ? [oneDark] : []
  return language ? [language(), ...theme] : theme
})

// Forward CodeMirror's update event directly to the parent. No
// local state, no debouncing — the parent controls cadence.
// @intent:INT-0363 "Dumb" CodeMirror wrapper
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