const ESC = '\x1b'
const BEL = '\x07'

// In-memory PUA markers emitted strictly by <Link> so trusted OSC-8 hyperlinks
// survive raw OSC-8 stripping on untrusted text.
export const LINK_OPEN_MARK = '\uE000'
export const LINK_SEP_MARK = '\uE001'
export const LINK_CLOSE_MARK = '\uE002'

// Strip control chars from hyperlink URLs so a link cannot break out of OSC 8.
// oxlint-disable-next-line no-control-regex
const UNSAFE_URL_CHARS_RE = /[\x00-\x1f\x7f\u0080-\u009f]/g

// Complete raw OSC 8 sequence (allowing preserved trusted-token placeholders
// between ESC and `]8;` so a trailing ESC inside a link label cannot splice
// with a following sibling's `]8;...` payload).
// oxlint-disable-next-line no-control-regex
const OSC8_COMPLETE_RE = /\x1b((?:\uE010\d+\uE011)*)\]8;[^\x07\x1b\r\n]*(?:\x07|\x1b\\)/g

// Unterminated raw OSC 8 opener (ESC ] 8 ; without BEL/ST before EOL/next ESC).
// oxlint-disable-next-line no-control-regex
const OSC8_UNTERMINATED_RE = /\x1b((?:\uE010\d+\uE011)*)\]8;/g

// oxlint-disable-next-line no-control-regex
const LINK_OPEN_RE = /\uE000([^\uE001\uE002]*)\uE001/g
const LINK_CLOSE_RE = /\uE002/g
const TOKEN_RESTORE_RE = /\uE010(\d+)\uE011/g

export function sanitizeLinkUrl(url: string): string {
  return url.replace(UNSAFE_URL_CHARS_RE, '')
}

export function stripRawOsc8(text: string): string {
  if (!text.includes(ESC)) {
    return text
  }

  let prev = text

  // Strip complete OSC-8 sequences to fixed point first so nested sequences
  // are removed intact before neutering any truly unterminated opener.
  for (let pass = 0; pass < 8; pass++) {
    const next = prev.replace(OSC8_COMPLETE_RE, '$1')

    if (next === prev) {
      break
    }

    prev = next
  }

  for (let pass = 0; pass < 4; pass++) {
    const next = prev.replace(OSC8_UNTERMINATED_RE, '$1')

    if (next === prev) {
      return next
    }

    prev = next
  }

  return prev
}

/**
 * Protect trusted `<Link>` open/close markers, strip all raw OSC-8 hyperlink
 * sequences in a fixed-point loop, and expand trusted markers into OSC-8 codes.
 */
export function finalizeSanitizedText(raw: string): string {
  if (!raw.includes(LINK_OPEN_MARK) && !raw.includes(LINK_CLOSE_MARK)) {
    return stripRawOsc8(raw)
  }

  const tokens: string[] = []
  const putToken = (seq: string) => {
    const idx = tokens.length
    tokens.push(seq)

    return `\uE010${idx}\uE011`
  }

  const masked = raw
    .replace(LINK_OPEN_RE, (_m, url: string) => putToken(`${ESC}]8;;${sanitizeLinkUrl(url)}${BEL}`))
    .replace(LINK_CLOSE_RE, () => putToken(`${ESC}]8;;${BEL}`))

  const sanitized = stripRawOsc8(masked)

  return sanitized.replace(TOKEN_RESTORE_RE, (_m, idxStr: string) => tokens[Number(idxStr)] ?? '')
}
