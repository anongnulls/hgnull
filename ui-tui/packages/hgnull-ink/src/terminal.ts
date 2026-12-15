import { InputEvent, type KeypressData } from './types.js'

type SchemeMode = 'dark' | 'light'

let knownBgHex: string | undefined
let knownFgHex: string | undefined
let knownColorScheme: SchemeMode | undefined

const bgListeners = new Set<(hex: string) => void>()
const fgListeners = new Set<(hex: string) => void>()
const schemeListeners = new Set<(mode: SchemeMode) => void>()

let resolveQuerySent: (() => void) | undefined
export let terminalColorQuerySent: Promise<void> = new Promise<void>(resolve => {
  resolveQuerySent = resolve
})
let queryAlreadySent = false

export function markTerminalColorQuerySent(): void {
  if (!queryAlreadySent) {
    queryAlreadySent = true
    resolveQuerySent?.()
  }
}

export function probeTerminalColors(stdout?: NodeJS.WriteStream): void {
  if (stdout && stdout.isTTY) {
    try {
      // Query OSC 11 (bg), OSC 10 (fg), and enable/query Mode 2031 (color scheme).
      stdout.write('\x1b]11;?\x07\x1b]10;?\x07\x1b[?2031h\x1b[?996n')
    } catch {
      // Ignore write failures on closed or mocked TTY streams.
    }
  }

  markTerminalColorQuerySent()
}

export function parseOscColor(data: string): string | undefined {
  if (!data) {
    return undefined
  }

  const rgbMatch = /rgb:([0-9a-f]{1,4})\/([0-9a-f]{1,4})\/([0-9a-f]{1,4})/i.exec(data)

  if (rgbMatch) {
    const scale = (hex: string): string => {
      const val = Number.parseInt(hex, 16)
      const max = (1 << (hex.length * 4)) - 1
      const byte = max > 0 ? Math.round((val / max) * 255) : 0

      return Math.max(0, Math.min(255, byte)).toString(16).padStart(2, '0')
    }

    return `#${scale(rgbMatch[1]!)}${scale(rgbMatch[2]!)}${scale(rgbMatch[3]!)}`
  }

  const hexMatch = /#([0-9a-f]{6})\b/i.exec(data)

  if (hexMatch) {
    return `#${hexMatch[1]!.toLowerCase()}`
  }

  return undefined
}

export function notifyTerminalBackground(hex: string): void {
  knownBgHex = hex

  for (const listener of bgListeners) {
    listener(hex)
  }
}

export function notifyTerminalForeground(hex: string): void {
  knownFgHex = hex

  for (const listener of fgListeners) {
    listener(hex)
  }
}

export function notifyTerminalColorScheme(mode: SchemeMode): void {
  knownColorScheme = mode

  for (const listener of schemeListeners) {
    listener(mode)
  }
}

export function onTerminalBackground(listener: (hex: string) => void): void {
  bgListeners.add(listener)

  if (knownBgHex) {
    listener(knownBgHex)
  }
}

export function terminalBackgroundHex(): string | undefined {
  return knownBgHex
}

export function onTerminalForeground(listener: (hex: string) => void): void {
  fgListeners.add(listener)

  if (knownFgHex) {
    listener(knownFgHex)
  }
}

export function terminalForegroundHex(): string | undefined {
  return knownFgHex
}

export function onTerminalColorScheme(listener: (mode: SchemeMode) => void): () => void {
  schemeListeners.add(listener)

  if (knownColorScheme) {
    listener(knownColorScheme)
  }

  return () => {
    schemeListeners.delete(listener)
  }
}

export function terminalColorScheme(): SchemeMode | undefined {
  return knownColorScheme
}

export function isXtermJs(): boolean {
  const env = process.env

  if (env.HGNULL_DASHBOARD_TUI === '1') {
    return true
  }

  const prog = (env.TERM_PROGRAM ?? '').toLowerCase()

  return prog.includes('xterm.js') || prog === 'vscode'
}

// ── Clean-room VT / xterm / Meta-ESC / SGR-mouse / Kitty keypress parser ──

export interface ParserState {
  readonly pending: string
  readonly inPaste: boolean
  readonly pasteBuffer: string
}

export const INITIAL_STATE: ParserState = {
  inPaste: false,
  pasteBuffer: '',
  pending: ''
}

export interface ParsedTerminalEvent {
  readonly kind: 'osc-bg' | 'osc-fg' | 'color-scheme' | 'focus'
  readonly value: string
}

export interface ParsedMouseEvent {
  readonly kind: 'mouse'
  readonly action: 'down' | 'up' | 'drag' | 'move'
  readonly button: number
  readonly col: number
  readonly row: number
  readonly shift: boolean
  readonly alt: boolean
  readonly ctrl: boolean
  readonly raw: string
}

export type ParsedItem = KeypressData | ParsedTerminalEvent | ParsedMouseEvent

const PASTE_START = '\x1b[200~'
const PASTE_END = '\x1b[201~'

function decodeModifiers(modParam: number): {
  shift: boolean
  alt: boolean
  meta: boolean
  ctrl: boolean
  super: boolean
} {
  const bits = Math.max(0, modParam - 1)

  return {
    alt: (bits & 2) !== 0,
    ctrl: (bits & 4) !== 0,
    meta: (bits & 2) !== 0,
    shift: (bits & 1) !== 0,
    super: (bits & 8) !== 0
  }
}

const SPECIAL_TILDE_KEYS: Readonly<Record<number, string>> = {
  1: 'home',
  3: 'delete',
  4: 'end',
  5: 'pageUp',
  6: 'pageDown',
  7: 'home',
  8: 'end'
}

const ARROW_LETTER_KEYS: Readonly<Record<string, string>> = {
  A: 'up',
  B: 'down',
  C: 'right',
  D: 'left',
  F: 'end',
  H: 'home'
}

function keyFromKittyCodepoint(codepoint: number): { name?: string; input: string } {
  switch (codepoint) {
    case 9:
      return { input: '\t', name: 'tab' }
    case 13:
      return { input: '\r', name: 'return' }
    case 27:
      return { input: '', name: 'escape' }
    case 127:
      return { input: '', name: 'backspace' }
    default: {
      if (codepoint >= 32 && codepoint <= 0x10ffff) {
        return { input: String.fromCodePoint(codepoint) }
      }

      return { input: '' }
    }
  }
}

export function parseMultipleKeypresses(
  state: ParserState,
  chunk: string
): readonly [ParsedItem[], ParserState] {
  const items: ParsedItem[] = []
  let buf = state.pending + chunk
  let inPaste = state.inPaste
  let pasteBuffer = state.pasteBuffer
  let i = 0

  while (i < buf.length) {
    if (inPaste) {
      const endIdx = buf.indexOf(PASTE_END, i)

      if (endIdx === -1) {
        // Keep a short tail in case PASTE_END is split across chunks.
        const safeCut = Math.max(i, buf.length - PASTE_END.length + 1)
        pasteBuffer += buf.slice(i, safeCut)

        return [items, { inPaste: true, pasteBuffer, pending: buf.slice(safeCut) }]
      }

      pasteBuffer += buf.slice(i, endIdx)
      items.push({
        input: pasteBuffer,
        isPasted: true,
        kind: 'key',
        raw: PASTE_START + pasteBuffer + PASTE_END
      })
      pasteBuffer = ''
      inPaste = false
      i = endIdx + PASTE_END.length
      continue
    }

    const ch = buf[i]!

    if (ch === '\x1b') {
      const rem = buf.slice(i)

      // Bracketed paste start
      if (rem.startsWith(PASTE_START)) {
        inPaste = true
        pasteBuffer = ''
        i += PASTE_START.length
        continue
      }

      // OSC responses: ESC ] ... (BEL | ESC \)
      if (rem.startsWith('\x1b]')) {
        const belIdx = rem.indexOf('\x07', 2)
        const stIdx = rem.indexOf('\x1b\\', 2)
        const end =
          belIdx !== -1 && (stIdx === -1 || belIdx < stIdx)
            ? { end: belIdx + 1, body: rem.slice(2, belIdx) }
            : stIdx !== -1
              ? { end: stIdx + 2, body: rem.slice(2, stIdx) }
              : null

        if (!end) {
          // Incomplete OSC — buffer if short, otherwise drop.
          if (rem.length < 128) {
            return [items, { inPaste, pasteBuffer, pending: rem }]
          }

          i += 2
          continue
        }

        if (end.body.startsWith('11;')) {
          const hex = parseOscColor(end.body.slice(3))

          if (hex) {
            items.push({ kind: 'osc-bg', value: hex })
          }
        } else if (end.body.startsWith('10;')) {
          const hex = parseOscColor(end.body.slice(3))

          if (hex) {
            items.push({ kind: 'osc-fg', value: hex })
          }
        }

        i += end.end
        continue
      }

      // CSI sequences: ESC [ ...
      if (rem.startsWith('\x1b[')) {
        // Mode 2031 color scheme report: ESC [ ? 997 ; 1 n (dark) | 2 n (light)
        const schemeMatch = /^\x1b\[\?997;([12])n/.exec(rem)

        if (schemeMatch) {
          items.push({ kind: 'color-scheme', value: schemeMatch[1] === '2' ? 'light' : 'dark' })
          i += schemeMatch[0].length
          continue
        }

        // Focus in/out: ESC [ I / ESC [ O
        if (rem.startsWith('\x1b[I') || rem.startsWith('\x1b[O')) {
          items.push({ kind: 'focus', value: rem[2] === 'I' ? 'in' : 'out' })
          i += 3
          continue
        }

        // SGR mouse: ESC [ < btn ; col ; row (M|m)
        const mouseMatch = /^\x1b\[<(\d+);(\d+);(\d+)([Mm])/.exec(rem)

        if (mouseMatch) {
          const btn = Number(mouseMatch[1])
          const col = Math.max(0, Number(mouseMatch[2]) - 1)
          const row = Math.max(0, Number(mouseMatch[3]) - 1)
          const press = mouseMatch[4] === 'M'
          const shift = (btn & 4) !== 0
          const alt = (btn & 8) !== 0
          const ctrl = (btn & 16) !== 0

          if (press && (btn === 64 || (btn & 67) === 64)) {
            items.push({ input: '', kind: 'key', name: 'wheelUp', raw: mouseMatch[0], wheelUp: true })
          } else if (press && (btn === 65 || (btn & 67) === 65)) {
            items.push({ input: '', kind: 'key', name: 'wheelDown', raw: mouseMatch[0], wheelDown: true })
          } else if ((btn & 64) === 0) {
            const isMotion = (btn & 32) !== 0
            const baseBtn = btn & 3
            const action: ParsedMouseEvent['action'] = !press
              ? 'up'
              : isMotion
                ? baseBtn === 3
                  ? 'move'
                  : 'drag'
                : 'down'

            items.push({
              action,
              alt,
              button: action === 'move' ? -1 : baseBtn,
              col,
              ctrl,
              kind: 'mouse',
              raw: mouseMatch[0],
              row,
              shift
            })
          }

          i += mouseMatch[0].length
          continue
        }

        // Shift+Tab: ESC [ Z
        if (rem.startsWith('\x1b[Z')) {
          items.push({ input: '\t', kind: 'key', name: 'tab', raw: '\x1b[Z', shift: true })
          i += 3
          continue
        }

        // Kitty keyboard protocol: ESC [ <codepoint>(:<alt>)? (;<mod>)? u
        const kittyMatch = /^\x1b\[(\d+)(?::\d+)*(?:;(\d+)(?::\d+)?)?u/.exec(rem)

        if (kittyMatch) {
          const cp = Number(kittyMatch[1])
          const mods = decodeModifiers(kittyMatch[2] ? Number(kittyMatch[2]) : 1)
          const base = keyFromKittyCodepoint(cp)
          const shiftedInput =
            mods.shift && base.input.length === 1 && base.input >= 'a' && base.input <= 'z'
              ? base.input.toUpperCase()
              : base.input

          items.push({
            ...mods,
            input: shiftedInput,
            isControlChord: mods.ctrl && shiftedInput.length === 1,
            kind: 'key',
            name: base.name,
            raw: kittyMatch[0]
          })
          i += kittyMatch[0].length
          continue
        }

        // Standard CSI: ESC [ (params)? <final>
        const csiMatch = /^\x1b\[(\d+)?(?:;(\d+))?([A-Za-z~])/.exec(rem)

        if (csiMatch) {
          const p1 = csiMatch[1] ? Number(csiMatch[1]) : undefined
          const p2 = csiMatch[2] ? Number(csiMatch[2]) : undefined
          const final = csiMatch[3]!
          const mods = decodeModifiers(p2 ?? 1)

          if (final === '~' && p1 !== undefined && SPECIAL_TILDE_KEYS[p1]) {
            items.push({
              ...mods,
              input: '',
              kind: 'key',
              name: SPECIAL_TILDE_KEYS[p1],
              raw: csiMatch[0]
            })
          } else if (ARROW_LETTER_KEYS[final]) {
            items.push({
              ...mods,
              input: '',
              kind: 'key',
              name: ARROW_LETTER_KEYS[final],
              raw: csiMatch[0]
            })
          }

          i += csiMatch[0].length
          continue
        }

        // Partial CSI — wait for rest if very short.
        if (rem.length < 16 && /^\x1b\[[0-9;?<>:]*$/.test(rem)) {
          return [items, { inPaste, pasteBuffer, pending: rem }]
        }

        i += 2
        continue
      }

      // SS3 sequences: ESC O A/B/C/D/F/H
      if (rem.startsWith('\x1bO') && rem.length >= 3 && ARROW_LETTER_KEYS[rem[2]!]) {
        items.push({ input: '', kind: 'key', name: ARROW_LETTER_KEYS[rem[2]!], raw: rem.slice(0, 3) })
        i += 3
        continue
      }

      // Bare Escape (at end of chunk)
      if (rem.length === 1) {
        items.push({ input: '', kind: 'key', name: 'escape', raw: '\x1b' })
        i += 1
        continue
      }

      // Meta + Backspace (ESC \x7f or ESC \x08)
      const next = rem[1]!

      if (next === '\x7f' || next === '\x08') {
        items.push({ alt: true, input: '', kind: 'key', meta: true, name: 'backspace', raw: rem.slice(0, 2) })
        i += 2
        continue
      }

      // Meta + Return (ESC \r or ESC \n)
      if (next === '\r' || next === '\n') {
        items.push({ alt: true, input: '\r', kind: 'key', meta: true, name: 'return', raw: rem.slice(0, 2) })
        i += 2
        continue
      }

      // Meta + printable character (e.g. ESC d -> meta + "d")
      const nextCode = next.charCodeAt(0)

      if (nextCode >= 32 && nextCode <= 126) {
        items.push({
          alt: true,
          ctrl: false,
          input: next,
          kind: 'key',
          meta: true,
          name: next.toLowerCase(),
          raw: rem.slice(0, 2),
          shift: next >= 'A' && next <= 'Z'
        })
        i += 2
        continue
      }

      // Fallback bare Escape
      items.push({ input: '', kind: 'key', name: 'escape', raw: '\x1b' })
      i += 1
      continue
    }

    // Return / Enter
    if (ch === '\r' || ch === '\n') {
      items.push({ input: '', kind: 'key', name: 'return', raw: ch })
      i += 1
      continue
    }

    // Tab
    if (ch === '\t') {
      items.push({ input: '\t', kind: 'key', name: 'tab', raw: ch })
      i += 1
      continue
    }

    // Backspace (\x7f or \x08)
    if (ch === '\x7f' || ch === '\x08') {
      items.push({ input: '', kind: 'key', name: 'backspace', raw: ch })
      i += 1
      continue
    }

    // Control chords \x01..\x1a (Ctrl+A .. Ctrl+Z)
    const code = ch.charCodeAt(0)

    if (code >= 1 && code <= 26) {
      const letter = String.fromCharCode(code + 96)
      items.push({
        ctrl: true,
        input: letter,
        isControlChord: true,
        kind: 'key',
        name: letter,
        raw: ch
      })
      i += 1
      continue
    }

    // Coalesce consecutive plain printable characters within one read chunk so
    // IME recomposition bursts (e.g. Vietnamese Telex) commit atomically.
    const start = i
    while (i < buf.length) {
      const c = buf.charCodeAt(i)
      if (c === 0x1b || c === 0x0d || c === 0x0a || c === 0x09 || c === 0x7f || c === 0x08 || (c >= 1 && c <= 26)) {
        break
      }
      const cp = buf.codePointAt(i)!
      i += cp > 0xffff ? 2 : 1
    }

    const textRun = buf.slice(start, i)

    items.push({
      input: textRun,
      kind: 'key',
      raw: textRun,
      shift: textRun.length === 1 && textRun >= 'A' && textRun <= 'Z'
    })
  }

  return [items, { inPaste, pasteBuffer, pending: '' }]
}

export function keypressToInputEvent(kp: KeypressData): InputEvent {
  return new InputEvent(kp)
}
