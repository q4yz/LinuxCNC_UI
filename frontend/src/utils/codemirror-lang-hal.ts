// HAL (LinuxCNC Hardware Abstraction Layer) language pack for
// CodeMirror 6.

import { StreamLanguage } from '@codemirror/language'
import { clike } from '@codemirror/legacy-modes/mode/clike'

const halKeywords =
  'loadusr loadrt unloadusr unloadrt ' +
  'addf delf ' +
  'setp sets ' +
  'newsig delsig ' +
  'linkps links unlinkp ' +
  'net ' +
  'show comp'

const halAtoms = 'true false yes no'

// @intent:INT-0558 HAL (LinuxCNC Hardware Abstraction Layer) language pack for CodeMirror
export const hal = () =>
  StreamLanguage.define(
    clike({
      name: 'hal',
      keywords: keyWords(halKeywords),
      atoms: keyWords(halAtoms),
      dontAlignCalls: true,
    })
  )

// @intent:INT-0558 HAL (LinuxCNC Hardware Abstraction Layer) language pack for CodeMirror
function keyWords(str: string): Record<string, boolean> {
  const obj: Record<string, boolean> = {}
  for (const w of str.split(/\s+/)) {
    if (w) obj[w] = true
  }
  return obj
}
