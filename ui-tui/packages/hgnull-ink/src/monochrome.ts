import { useSyncExternalStore } from 'react'

import type { MonochromeMode } from './types.js'
import { stringWidth } from './width.js'

let activeMonochromeMode: MonochromeMode = null
const listeners = new Set<(mode: MonochromeMode) => void>()

export function setMonochromeCanvas(mode: MonochromeMode): void {
  if (activeMonochromeMode === mode) {
    return
  }

  activeMonochromeMode = mode

  for (const listener of listeners) {
    listener(mode)
  }
}

export function getMonochromeCanvas(): MonochromeMode {
  return activeMonochromeMode
}

export function subscribeMonochromeCanvas(listener: (mode: MonochromeMode) => void): () => void {
  listeners.add(listener)

  return () => {
    listeners.delete(listener)
  }
}

export function useMonochromeCanvas(): MonochromeMode {
  return useSyncExternalStore(subscribeMonochromeCanvas, getMonochromeCanvas, getMonochromeCanvas)
}

export interface MonochromePalette {
  readonly bgRgb: string
  readonly bgHex: string
  readonly fgRgb: string
  readonly fgHex: string
  readonly mutedRgb: string
  readonly mutedHex: string
  readonly peakRgb: string
  readonly peakHex: string
}

export function getMonochromePalette(mode: Exclude<MonochromeMode, null>): MonochromePalette {
  if (mode === 'light') {
    return {
      bgHex: '#FFFFFF',
      bgRgb: '255;255;255',
      fgHex: '#141414',
      fgRgb: '20;20;20',
      mutedHex: '#737373',
      mutedRgb: '115;115;115',
      peakHex: '#000000',
      peakRgb: '0;0;0'
    }
  }

  return {
    bgHex: '#000000',
    bgRgb: '0;0;0',
    fgHex: '#EBEBEB',
    fgRgb: '235;235;235',
    mutedHex: '#787878',
    mutedRgb: '120;120;120',
    peakHex: '#FFFFFF',
    peakRgb: '255;255;255'
  }
}

export function relativeRgbLuminance(r: number, g: number, b: number): number {
  return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
}

const DARK_FG_TONES = [255, 235, 176, 120] as const
const LIGHT_FG_TONES = [0, 20, 82, 115] as const

export function snapMonochromeChannel(
  luminance: number,
  mode: Exclude<MonochromeMode, null>,
  role: 'foreground' | 'background'
): number {
  const clamped = Math.max(0, Math.min(1, luminance))

  if (role === 'background') {
    if (mode === 'light') {
      return clamped >= 0.98 ? 255 : clamped <= 0.15 ? 0 : 245
    }

    return clamped <= 0.04 ? 0 : clamped >= 0.85 ? 255 : 13
  }

  const tones = mode === 'light' ? LIGHT_FG_TONES : DARK_FG_TONES
  const target = clamped * 255
  let best: number = tones[0]
  let bestDist = Math.abs(target - best)

  for (let i = 1; i < tones.length; i++) {
    const candidate = tones[i]!
    const dist = Math.abs(target - candidate)

    if (dist < bestDist) {
      best = candidate
      bestDist = dist
    }
  }

  return best
}

export function channelToHex(channel: number): string {
  const c = Math.max(0, Math.min(255, Math.round(channel)))
  const hex = c.toString(16).padStart(2, '0')

  return `#${hex}${hex}${hex}`
}

export function xterm256ToRgb(index: number): readonly [number, number, number] {
  const n = Math.max(0, Math.min(255, Math.floor(index)))

  if (n < 16) {
    const basic: ReadonlyArray<readonly [number, number, number]> = [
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
      [255, 255, 255]
    ]

    return basic[n]!
  }

  if (n >= 232) {
    const v = 8 + (n - 232) * 10

    return [v, v, v]
  }

  const cube = n - 16
  const levels = [0, 95, 135, 175, 215, 255] as const

  return [levels[Math.floor(cube / 36)]!, levels[Math.floor((cube % 36) / 6)]!, levels[cube % 6]!]
}

// oxlint-disable-next-line no-control-regex
const SGR_RE = /\x1b\[([0-9;:]*)m/g

export function remapAnsiToMonochrome(text: string, mode: Exclude<MonochromeMode, null>): string {
  if (!text.includes('\x1b[')) {
    return text
  }

  const pal = getMonochromePalette(mode)

  const fgToken = (r: number, g: number, b: number) => {
    const v = snapMonochromeChannel(relativeRgbLuminance(r, g, b), mode, 'foreground')

    return `38;2;${v};${v};${v}`
  }

  const bgToken = (r: number, g: number, b: number) => {
    const v = snapMonochromeChannel(relativeRgbLuminance(r, g, b), mode, 'background')

    return `48;2;${v};${v};${v}`
  }

  return text.replace(SGR_RE, (_full, rawParams: string) => {
    if (!rawParams) {
      return `\x1b[0;38;2;${pal.fgRgb};48;2;${pal.bgRgb}m`
    }

    const parts = rawParams.split(';').flatMap(segment => {
      if (!segment) {
        return [0]
      }

      const nums = segment.split(':').map(Number)
      const head = nums[0]

      if (nums.length > 1 && (head === 38 || head === 48 || head === 58)) {
        const submode = nums[1]

        return [head, submode!, ...nums.slice(submode === 2 ? -3 : -1)]
      }

      return [head!]
    })

    const out: string[] = []
    let hasExplicitFg = false

    for (let i = 0; i < parts.length; i++) {
      const code = parts[i]!

      if (Number.isNaN(code)) {
        continue
      }

      if (code === 0) {
        out.push(`0;38;2;${pal.fgRgb};48;2;${pal.bgRgb}`)
      } else if (code === 1) {
        out.push('1')
        if (!hasExplicitFg) {
          out.push(`38;2;${pal.peakRgb}`)
        }
      } else if (code === 2) {
        // Snap dim onto the muted neutral tier instead of leaking raw SGR 2.
        out.push(`38;2;${pal.mutedRgb}`)
        hasExplicitFg = true
      } else if (code === 22) {
        out.push('22')
        if (!hasExplicitFg) {
          out.push(`38;2;${pal.fgRgb}`)
        }
      } else if (code === 39) {
        out.push(`38;2;${pal.fgRgb}`)
        hasExplicitFg = true
      } else if (code === 49) {
        out.push(`48;2;${pal.bgRgb}`)
      } else if (code >= 30 && code <= 37) {
        const [r, g, b] = xterm256ToRgb(code - 30)
        out.push(fgToken(r, g, b))
        hasExplicitFg = true
      } else if (code >= 90 && code <= 97) {
        const [r, g, b] = xterm256ToRgb(8 + (code - 90))
        out.push(fgToken(r, g, b))
        hasExplicitFg = true
      } else if (code >= 40 && code <= 47) {
        const [r, g, b] = xterm256ToRgb(code - 40)
        out.push(bgToken(r, g, b))
      } else if (code >= 100 && code <= 107) {
        const [r, g, b] = xterm256ToRgb(8 + (code - 100))
        out.push(bgToken(r, g, b))
      } else if (code === 38 || code === 48 || code === 58) {
        const submode = parts[i + 1]

        if (submode === 5 && i + 2 < parts.length) {
          const [r, g, b] = xterm256ToRgb(parts[i + 2] ?? 0)

          if (code === 38) {
            out.push(fgToken(r, g, b))
            hasExplicitFg = true
          } else if (code === 48) {
            out.push(bgToken(r, g, b))
          }

          i += 2
        } else if (submode === 2 && i + 4 < parts.length) {
          const r = parts[i + 2] ?? 0
          const g = parts[i + 3] ?? 0
          const b = parts[i + 4] ?? 0

          if (code === 38) {
            out.push(fgToken(r, g, b))
            hasExplicitFg = true
          } else if (code === 48) {
            out.push(bgToken(r, g, b))
          }

          i += 4
        }
      } else {
        out.push(String(code))
      }
    }

    return out.length > 0 ? `\x1b[${out.join(';')}m` : ''
  })
}

// Non-SGR CSI and OSC control prefixes that Ink emits for cursor/erase management.
// oxlint-disable-next-line no-control-regex
const LEADING_CTRL_RE = /^(?:(?:\x1b\[[0-9;:?<>]*[A-LN-Za-ln-z~])|(?:\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)))+/
// oxlint-disable-next-line no-control-regex
const ANSI_TOKEN_RE = /(?:\x1b\][^\x07\x1b]*(?:\x07|\x1b\\))|(?:\x1b\[[0-9;:?<>]*[@-~])/g

function visibleLineWidth(line: string): number {
  const plain = line.replace(ANSI_TOKEN_RE, '')

  return stringWidth(plain)
}

const MONO_EMOJI_MAP: ReadonlyArray<readonly [string, string]> = [
  ['\u2705', '✓'],
  ['\u274c', '×'],
  ['\u274e', '×'],
  ['\u26a0\ufe0f', '!'],
  ['\u26a0', '!'],
  ['\u2139\ufe0f', 'i'],
  ['\u2139', 'i'],
  ['\u2757', '!'],
  ['\u2755', '!'],
  ['\u2753', '?'],
  ['\u2754', '?'],
  ['\u26a1\ufe0f', '!'],
  ['\u26a1', '!'],
  ['\u23f3', '…'],
  ['\u231b', '…'],
  ['\u2728', '*'],
  ['\u2b50', '*'],
  ['\u{1f7e2}', '●'],
  ['\u{1f7e1}', '◐'],
  ['\u{1f7e0}', '◐'],
  ['\u{1f534}', '!'],
  ['\u{1f535}', '●'],
  ['\u26aa', '◌'],
  ['\u26ab', '●']
]

const CHROMATIC_EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}]\uFE0F?|\uFE0F/gu
const KEEP_MONO_GLYPHS = new Set(['✓', '✔', '✗', '✘', '✕', '✖', '×', '●', '◐', '◌', '○', '◉', '▸', '▾', '◂', '▴', '•', '─', '│', '▎', '▌'])

export function sanitizeMonochromeSymbols(text: string): string {
  if (!text) {
    return text
  }

  let out = text

  for (const [emoji, replacement] of MONO_EMOJI_MAP) {
    if (out.includes(emoji)) {
      out = out.replaceAll(emoji, replacement)
    }
  }

  return out.replace(CHROMATIC_EMOJI_RE, match => {
    const base = match.replace(/\uFE0F/g, '')

    if (KEEP_MONO_GLYPHS.has(base)) {
      return base
    }

    if (match === '\uFE0F') {
      return ''
    }

    return ''
  })
}

/**
 * Post-process an Ink frame chunk while monochrome canvas mode is active:
 * - Rewrites SGR resets (0/39/49), dim/bold, and chromatic SGR codes to the active 24-bit neutral palette.
 * - Replaces chromatic Unicode emojis with monochrome glyphs.
 * - Prefixes every line with explicit 24-bit neutral foreground/background RGB.
 * - Pads every line to `columns` cells with explicit `48;2;0;0;0` (dark) or `48;2;255;255;255` (light).
 */
export function projectMonochromeFrame(
  frame: string,
  mode: Exclude<MonochromeMode, null>,
  columns: number
): string {
  if (!frame) {
    return frame
  }

  // Pass pure terminal control chunks (e.g. mode toggles, OSC 10/11/12, pure clear) through untouched.
  const strippedAll = frame.replace(ANSI_TOKEN_RE, '')

  if (!strippedAll) {
    return remapAnsiToMonochrome(frame, mode)
  }

  const pal = getMonochromePalette(mode)
  const baseSgr = `\x1b[38;2;${pal.fgRgb};48;2;${pal.bgRgb}m`
  const resetToBase = `\x1b[0;38;2;${pal.fgRgb};48;2;${pal.bgRgb}m`
  const safeCols = Math.max(1, Math.floor(columns))

  const hasTrailingNewline = frame.endsWith('\n')
  const body = hasTrailingNewline ? frame.slice(0, -1) : frame
  const lines = body.split('\n')

  const projected = lines.map(rawLine => {
    const leadMatch = LEADING_CTRL_RE.exec(rawLine)
    const lead = leadMatch ? leadMatch[0] : ''
    const rest = lead ? rawLine.slice(lead.length) : rawLine
    const mapped = sanitizeMonochromeSymbols(remapAnsiToMonochrome(rest, mode))
    const width = visibleLineWidth(mapped)
    const pad = Math.max(0, safeCols - width)
    const padding = pad > 0 ? `${resetToBase}${' '.repeat(pad)}` : ''

    return `${lead}${baseSgr}${mapped}${padding}${resetToBase}`
  })

  return projected.join('\n') + (hasTrailingNewline ? '\n' : '')
}
