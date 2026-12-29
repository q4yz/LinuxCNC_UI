// G-code (RS-274 / LinuxCNC) language pack for CodeMirror 6.

import { StreamLanguage } from '@codemirror/language'
import { simpleMode } from '@codemirror/legacy-modes/mode/simple-mode'

const NUMBER = String.raw`[-+]?(?:\d+\.?\d*|\.\d+)`
// @intent:INT-0557 G-code (RS-274 / LinuxCNC) language pack for CodeMirror 6
const word = (letters: string) => new RegExp(String.raw`([${letters}])(\s*${NUMBER})`, 'i')
// The value is an expression or a parameter, coloured on its own.
// @intent:INT-0557 G-code (RS-274 / LinuxCNC) language pack for CodeMirror 6
const wordBeforeExpression = (letters: string) => new RegExp(String.raw`[${letters}](?=\s*[-+]?[\[#])`, 'i')
const CODES = 'GMT'
const AXES_AND_PARAMETERS = 'A-FH-LP-SU-Z'

// @intent:INT-0557 G-code (RS-274 / LinuxCNC) language pack for CodeMirror 6
export const gcode = () =>
  StreamLanguage.define(
    simpleMode({
      start: [
        { regex: /;.*/, token: 'comment' },
        // Comments LinuxCNC acts on, then plain ones.
        { regex: /\(\s*(?:msg|debug|print|abort|log|logopen|logappend|logclose|probeopen|probeclose)\b[^)]*\)?/i, token: 'string' },
        { regex: /\([^)]*\)?/, token: 'comment' },
        { regex: /\s+/, token: null },
        { regex: /o(?:<[^>]*>|\d+|(?=[#[]))/i, token: 'labelName' },
        { regex: /(?:sub|endsub|call|return|if|elseif|else|endif|while|endwhile|do|repeat|endrepeat|break|continue)\b/i, token: 'keyword' },
        { regex: /(?:eq|ne|gt|ge|lt|le|and|or|xor|mod)\b/i, token: 'operator' },
        { regex: /(?:abs|acos|asin|atan|cos|exp|fix|fup|ln|round|sin|sqrt|tan|exists)(?=\s*\[)/i, token: 'labelName' },
        { regex: /#+(?:<[^>]*>|\d+)/, token: 'atom' },
        { regex: word(CODES), token: ['keyword', 'number'] },
        { regex: wordBeforeExpression(CODES), token: 'keyword' },
        { regex: /N\d+/i, token: 'meta' },
        { regex: word(AXES_AND_PARAMETERS), token: ['propertyName', 'number'] },
        { regex: wordBeforeExpression(AXES_AND_PARAMETERS), token: 'propertyName' },
        // Any other name (slicer commands) in one piece, not letter by letter.
        { regex: /[a-z_]\w*/i, token: null },
        { regex: new RegExp(NUMBER), token: 'number' },
        { regex: /./, token: null },
      ],
      languageData: {
        commentTokens: { line: ';' },
        name: 'gcode',
      },
    })
  )
