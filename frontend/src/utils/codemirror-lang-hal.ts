// HAL (LinuxCNC Hardware Abstraction Layer) language pack for
// CodeMirror 6.

import { StreamLanguage } from '@codemirror/language'
import { simpleMode } from '@codemirror/legacy-modes/mode/simple-mode'

// The halcmd commands; they only count at the start of a line.
const COMMAND =
  /\s*(?:loadrt|loadusr|unloadrt|unloadusr|unload|waitusr|addf|delf|start|stop|setp|sets|getp|gets|ptype|stype|newsig|delsig|net|linkpp|linkps|linksp|unlinkp|alias|unalias|lock|unlock|source|show|list|save|status|print|echo|unecho|quit|exit)(?=\s|$)/

// @intent:INT-0558 HAL (LinuxCNC Hardware Abstraction Layer) language pack for CodeMirror
export const hal = () =>
  StreamLanguage.define(
    simpleMode({
      start: [
        { regex: COMMAND, sol: true, token: 'keyword' },
        { regex: /#.*/, token: 'comment' },
        { regex: /\s+/, token: null },
        { regex: /"[^"]*"?|'[^']*'?/, token: 'string' },
        // A value from the ini file: [SECTION]KEY
        { regex: /\[\w+\]\(?\w+\)?/, token: 'typeName' },
        { regex: /<?=>?|<=/, token: 'operator' },
        { regex: /(?:true|false)(?![\w.-])/i, token: 'atom' },
        { regex: /[-+]?(?:0x[\da-f]+|(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(?![\w.-])/i, token: 'number' },
        // Pins, signals, components
        { regex: /[\w.:-]+/, token: 'propertyName' },
        { regex: /./, token: null },
      ],
      languageData: {
        commentTokens: { line: '#' },
        name: 'hal',
      },
    })
  )
