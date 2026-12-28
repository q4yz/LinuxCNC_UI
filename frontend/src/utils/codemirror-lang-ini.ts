import { StreamLanguage } from '@codemirror/language'
import { properties } from '@codemirror/legacy-modes/mode/properties'

// @intent:INT-0559 codemirror-lang-ini
export const ini = () => StreamLanguage.define(properties)
