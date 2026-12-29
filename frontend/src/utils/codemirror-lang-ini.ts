import { StreamLanguage } from '@codemirror/language'
import { simpleMode } from '@codemirror/legacy-modes/mode/simple-mode'

const SECTION = { regex: /\s*\[[^\]]*\]/, sol: true, token: 'keyword' }
const COMMENT_LINE = { regex: /\s*[#;].*/, sol: true, token: 'comment' }
const VALUE = [
  { regex: /\s+/, token: null },
  { regex: /\S+/, token: 'string' },
]

/** LinuxCNC ``.ini``: ``KEY = value``. */
// @intent:INT-0559 codemirror-lang-ini
export const ini = () =>
  StreamLanguage.define(
    simpleMode({
      start: [
        SECTION,
        COMMENT_LINE,
        { regex: /(\s*[^\s=][^=]*)(=)/, sol: true, token: ['propertyName', 'operator'] },
        ...VALUE,
      ],
      languageData: { commentTokens: { line: '#' }, name: 'ini' },
    })
  )

/** The UI's ``.cfg`` profiles: ``key: value  # comment``. */
// @intent:INT-0559 codemirror-lang-ini
export const config = () =>
  StreamLanguage.define(
    simpleMode({
      start: [
        SECTION,
        COMMENT_LINE,
        { regex: /([^\s=:][^=:]*)([=:])/, sol: true, token: ['propertyName', 'operator'] },
        { regex: /\s+[#;].*/, token: 'comment' },
        ...VALUE,
      ],
      languageData: { commentTokens: { line: '#' }, name: 'config' },
    })
  )
