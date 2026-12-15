import { writeSync } from 'node:fs'

export const TERMINAL_MODE_RESET =
  "\x1b[0'z" + // DEC locator reporting
  "\x1b[0'{" + // selectable locator events
  '\x1b[?2031l' + // color-scheme notifications
  '\x1b[?2029l' + // passive mouse
  '\x1b[?1016l' + // SGR-pixels mouse
  '\x1b[?1015l' + // urxvt decimal mouse
  '\x1b[?1006l' + // SGR mouse
  '\x1b[?1005l' + // UTF-8 extended mouse
  '\x1b[?1003l' + // any-motion mouse
  '\x1b[?1002l' + // button-motion mouse
  '\x1b[?1001l' + // highlight mouse
  '\x1b[?1000l' + // click mouse
  '\x1b[?9l' + // X10 mouse
  '\x1b[?1004l' + // focus events
  '\x1b[?2004l' + // bracketed paste
  '\x1b[?1049l' + // alternate screen
  '\x1b[<u' + // kitty keyboard
  '\x1b[>4m' + // modifyOtherKeys
  '\x1b[0m' + // attributes
  '\x1b[0 q' + // restore default cursor style
  '\x1b[?25h' // cursor visible

type ResettableStream = Pick<NodeJS.WriteStream, 'isTTY' | 'write'> & {
  fd?: number
}

/** Native mode leaves its frame in the primary buffer; wipe it on exit so the shell prompt starts clean. */
export function clearNativeTuiFrame(stream: ResettableStream = process.stdout): boolean {
  if (!stream.isTTY) {
    return false
  }

  try {
    stream.write('\x1b[2J\x1b[H')

    return true
  } catch {
    return false
  }
}

// OSC 10/11 set the terminal's DEFAULT foreground/background — so every cell,
// including text rendered with no explicit color (markdown body, borders,
// third-party output), takes the skin instead of the host profile's defaults.
// OSC 110/111 restore the terminal's own values. We only reset what we
// actually painted, so a skinless session leaves the terminal untouched.
const HEX_RE = /^#[0-9a-f]{6}$/i

/** True when `hex` is a paintable default (the same bar `set` applies). */
export const isPaintableHex = (hex: string): boolean => HEX_RE.test(hex)

/**
 * A paintable terminal default (fg=10, bg=11). `set(hex)` paints from a skin,
 * or clears back to the terminal's own default when `hex` is empty/invalid
 * (a skin without the key, e.g. reverting to `default`). Runtime writes go
 * through the async stream so they order cleanly with Ink's frames; the
 * exit-time restore rides `resetTerminalModes` (writeSync). No-op off a TTY.
 */
const defaultColorSlot = (osc: 10 | 11 | 12) => {
  const restore = `\x1b]1${osc}\x07`
  let painted = false

  const set = (hex: string, stream: ResettableStream = process.stdout): void => {
    if (!stream.isTTY) {
      return
    }

    try {
      if (HEX_RE.test(hex)) {
        stream.write(`\x1b]${osc};${hex}\x07`)
        painted = true
      } else if (painted) {
        stream.write(restore)
        painted = false
      }
    } catch {
      // Terminal that can't take it just keeps its default.
    }
  }

  return { restoreSeq: () => (painted ? restore : ''), set }
}

const foreground = defaultColorSlot(10)
const background = defaultColorSlot(11)
const cursorColor = defaultColorSlot(12)

export const setTerminalForeground = foreground.set
export const setTerminalBackground = background.set
export const setTerminalCursor = cursorColor.set

export function setSteadyBlockCursor(enabled = true, stream: ResettableStream = process.stdout): void {
  if (!stream.isTTY) {
    return
  }
  try {
    stream.write(enabled ? '\x1b[2 q' : '\x1b[0 q')
  } catch {
    // Ignore unsupported terminals.
  }
}

export function enableColorSchemeNotifications(
  enabled = true,
  stream: ResettableStream = process.stdout,
): void {
  if (!stream.isTTY) {
    return
  }
  try {
    stream.write(enabled ? '\x1b[?2031h\x1b[?996n' : '\x1b[?2031l')
  } catch {
    // Ignore unsupported terminals.
  }
}

function xterm256ToRgb(n: number): [number, number, number] {
  if (n < 16) {
    const basic: readonly [number, number, number][] = [
      [0, 0, 0],
      [170, 0, 0],
      [0, 170, 0],
      [170, 110, 0],
      [0, 85, 170],
      [170, 0, 170],
      [0, 170, 170],
      [170, 170, 170],
      [85, 85, 85],
      [255, 85, 85],
      [85, 255, 85],
      [255, 255, 85],
      [85, 170, 255],
      [255, 85, 255],
      [85, 255, 255],
      [255, 255, 255],
    ]
    return basic[Math.max(0, Math.min(15, n))]!
  }
  if (n >= 232) {
    const v = 8 + (n - 232) * 10
    return [v, v, v]
  }
  const idx = n - 16
  const r = Math.floor(idx / 36)
  const g = Math.floor((idx % 36) / 6)
  const b = idx % 6
  const levels = [0, 95, 135, 175, 215, 255]
  return [levels[r]!, levels[g]!, levels[b]!]
}

function rgbLuminance(r: number, g: number, b: number): number {
  return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
}

/**
 * Remap any ANSI SGR colors inside child-tool / external output onto the
 * grayscale tones so no chromatic hue escapes in monochrome skins.
 */
export function remapAnsiToMonochrome(text: string, isLight: boolean): string {
  if (!text.includes('\x1b[')) {
    return text
  }

  const gray = (code: number, tone: number) => `${code};2;${tone};${tone};${tone}`
  const monoFg = (lum: number) => {
    const ladder = isLight ? [0, 20, 82, 115] : [255, 235, 176, 120]
    const nearest = ladder.reduce((a, b) => (Math.abs(lum * 255 - a) <= Math.abs(lum * 255 - b) ? a : b))

    return gray(38, nearest)
  }
  const monoBg = (lum: number) => gray(48, isLight ? (lum > 0.97 ? 255 : 245) : (lum < 0.03 ? 0 : 13))

  // oxlint-disable-next-line no-control-regex
  return text.replace(/\x1b\[([0-9;:]*)m/g, (_match, rawParams: string) => {
    if (!rawParams) {
      return '\x1b[0m'
    }
    const parts = rawParams.split(';').flatMap(part => {
      const [code, mode, ...values] = part.split(':').map(Number)

      if (mode === undefined || ![38, 48, 58].includes(code!)) {
        return [code!]
      }

      // ISO 8613-6 can include a color-space ID before the RGB triple.
      return [code!, mode, ...values.slice(mode === 2 ? -3 : -1)]
    })
    const out: string[] = []
    for (let i = 0; i < parts.length; i++) {
      const code = parts[i]!
      if (Number.isNaN(code)) {
        continue
      }
      if (code >= 30 && code <= 37) {
        const [r, g, b] = xterm256ToRgb(code - 30)
        out.push(monoFg(rgbLuminance(r, g, b)))
      } else if (code >= 90 && code <= 97) {
        const [r, g, b] = xterm256ToRgb(8 + (code - 90))
        out.push(monoFg(rgbLuminance(r, g, b)))
      } else if (code >= 40 && code <= 47) {
        const [r, g, b] = xterm256ToRgb(code - 40)
        out.push(monoBg(rgbLuminance(r, g, b)))
      } else if (code >= 100 && code <= 107) {
        const [r, g, b] = xterm256ToRgb(8 + (code - 100))
        out.push(monoBg(rgbLuminance(r, g, b)))
      } else if (code === 38 || code === 48 || code === 58) {
        const isBg = code === 48
        const mode = parts[i + 1]
        if (mode === 5 && i + 2 < parts.length) {
          const [r, g, b] = xterm256ToRgb(Math.min(255, parts[i + 2] ?? 0))
          const lum = rgbLuminance(r, g, b)
          if (code !== 58) {
            out.push(isBg ? monoBg(lum) : monoFg(lum))
          }
          i += 2
        } else if (mode === 2 && i + 4 < parts.length) {
          const r = parts[i + 2] ?? 0
          const g = parts[i + 3] ?? 0
          const b = parts[i + 4] ?? 0
          const lum = rgbLuminance(r, g, b)
          if (code !== 58) {
            out.push(isBg ? monoBg(lum) : monoFg(lum))
          }
          i += 4
        }
      } else {
        out.push(String(code))
      }
    }
    return out.length ? `\x1b[${out.join(';')}m` : ''
  })
}

export function canvasGroundAnsi(bgHex: string, fgHex: string): string {
  if (HEX_RE.test(bgHex) && HEX_RE.test(fgHex)) {
    const br = Number.parseInt(bgHex.slice(1, 3), 16)
    const bg = Number.parseInt(bgHex.slice(3, 5), 16)
    const bb = Number.parseInt(bgHex.slice(5, 7), 16)
    const fr = Number.parseInt(fgHex.slice(1, 3), 16)
    const fg = Number.parseInt(fgHex.slice(3, 5), 16)
    const fb = Number.parseInt(fgHex.slice(5, 7), 16)
    return `\x1b[48;2;${br};${bg};${bb}m\x1b[38;2;${fr};${fg};${fb}m`
  }
  return ''
}

export function resetTerminalModes(stream: ResettableStream = process.stdout): boolean {
  if (!stream.isTTY) {
    return false
  }

  // Append default-color restores only for what we painted, so a normal
  // session never resets a terminal it didn't touch.
  const reset =
    TERMINAL_MODE_RESET + foreground.restoreSeq() + background.restoreSeq() + cursorColor.restoreSeq()
  const fd = typeof stream.fd === 'number' ? stream.fd : stream === process.stdout ? 1 : undefined

  if (fd !== undefined) {
    try {
      writeSync(fd, reset)

      return true
    } catch {
      // Fall through to stream.write for mocked or unusual TTY streams.
    }
  }

  try {
    stream.write(reset)

    return true
  } catch {
    return false
  }
}
