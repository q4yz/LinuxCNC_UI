// G-code (RS-274 / LinuxCNC) language pack for CodeMirror 6.

import { StreamLanguage } from '@codemirror/language'
import { simpleMode } from '@codemirror/legacy-modes/mode/simple-mode'

// Motion / miscellaneous verb codes (G, M).
const VERB_RE = /^([GM])\s*(-?\d+(?:\.\d+)?)/i
// Block line number.
const LINE_NUMBER_RE = /^(N)(\d+)/i
// Subprogram / subroutine label.
const SUB_RE = /^(O)(\d+)/i
// Tool selection.
const TOOL_RE = /^(T)(\d+)/i
// Feed rate / spindle speed.
const SPINDLE_FEED_RE = /^([FS])\s*(-?\d+(?:\.\d+)?)/i
// Axis / arc / parameter words. Includes I, J, K, R for arc centres;
// P, L, Q for dwells / repeat counts.
const AXIS_RE = /^([XYZABCUVWIJKRPQL])\s*(-?\d+(?:\.\d+)?)/i

// @intent:INT-0557 G-code (RS-274 / LinuxCNC) language pack for CodeMirror 6
export const gcode = () =>
  StreamLanguage.define(
    simpleMode({
      start: [
        // Full-line ``;`` comment. Matches first so the rest of the
        // line is never tokenised as parameters.
        { regex: /^;.*$/, sol: true, token: 'comment' },
        // Inline ``;`` comment after a word, e.g. ``G1 X10 ; move``.
        { regex: /\s*;.*$/, token: 'comment' },
        // Whitespace — advance the stream, no token.
        { regex: /\s+/, token: null },
        // Worded codes (verb > line-number > sub-label > tool > rate
        // > axis). The letter and the number are emitted as separate
        // token tags so the theme can colour them independently.
        { regex: VERB_RE, token: ['keyword', 'number'] },
        { regex: LINE_NUMBER_RE, token: ['meta', 'number'] },
        { regex: SUB_RE, token: ['def', 'number'] },
        { regex: TOOL_RE, token: ['keyword', 'number'] },
        { regex: SPINDLE_FEED_RE, token: ['attributeName', 'number'] },
        { regex: AXIS_RE, token: ['propertyName', 'number'] },
        // Anything else (e.g. ``%``, ``(msg,...)``): consume one char
        // so the lexer never loops forever on an unrecognised byte.
        { regex: /./, token: null },
      ],
      languageData: {
        commentTokens: { line: ';' },
        name: 'gcode',
      },
    })
  )
