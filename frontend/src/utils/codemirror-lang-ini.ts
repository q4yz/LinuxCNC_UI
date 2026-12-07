import { StreamLanguage } from '@codemirror/language'
import { properties } from '@codemirror/legacy-modes/mode/properties'

// @intent:INT-0100 Editors highlight G-code, HAL and INI with small CodeMirror language packs
export const ini = () => StreamLanguage.define(properties)
