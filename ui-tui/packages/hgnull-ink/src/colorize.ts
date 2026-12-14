import {
  channelToHex,
  getMonochromeCanvas,
  getMonochromePalette,
  relativeRgbLuminance,
  snapMonochromeChannel,
  xterm256ToRgb
} from './monochrome.js'

let dimFallbackColor: string | undefined

export function setDimFallbackColor(color: string | undefined): void {
  dimFallbackColor = color
}

export function getDimFallbackColor(): string | undefined {
  return dimFallbackColor
}

const NAMED_ANSI_RGB: Readonly<Record<string, readonly [number, number, number]>> = {
  black: [0, 0, 0],
  blackbright: [85, 85, 85],
  blue: [0, 85, 170],
  bluebright: [85, 170, 255],
  cyan: [0, 170, 170],
  cyanbright: [85, 255, 255],
  gray: [128, 128, 128],
  green: [0, 170, 0],
  greenbright: [85, 255, 85],
  grey: [128, 128, 128],
  magenta: [170, 0, 170],
  magentabright: [255, 85, 255],
  red: [170, 0, 0],
  redbright: [255, 85, 85],
  white: [170, 170, 170],
  whitebright: [255, 255, 255],
  yellow: [170, 110, 0],
  yellowbright: [255, 255, 85]
}

const NAMED_ANSI_CODE: Readonly<Record<string, readonly [number, number]>> = {
  black: [30, 40],
  blackbright: [90, 100],
  blue: [34, 44],
  bluebright: [94, 104],
  cyan: [36, 46],
  cyanbright: [96, 106],
  gray: [90, 100],
  green: [32, 42],
  greenbright: [92, 102],
  grey: [90, 100],
  magenta: [35, 45],
  magentabright: [95, 105],
  red: [31, 41],
  redbright: [91, 101],
  white: [37, 47],
  whitebright: [97, 107],
  yellow: [33, 43],
  yellowbright: [93, 103]
}

export function parseColorToRgb(color: string): readonly [number, number, number] | null {
  const trimmed = color.trim()

  if (!trimmed) {
    return null
  }

  const hexMatch = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(trimmed)

  if (hexMatch) {
    const raw = hexMatch[1]!

    if (raw.length === 3) {
      return [
        Number.parseInt(raw[0]! + raw[0]!, 16),
        Number.parseInt(raw[1]! + raw[1]!, 16),
        Number.parseInt(raw[2]! + raw[2]!, 16)
      ]
    }

    return [
      Number.parseInt(raw.slice(0, 2), 16),
      Number.parseInt(raw.slice(2, 4), 16),
      Number.parseInt(raw.slice(4, 6), 16)
    ]
  }

  const rgbMatch = /^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$/i.exec(trimmed)

  if (rgbMatch) {
    return [
      Math.max(0, Math.min(255, Number(rgbMatch[1]))),
      Math.max(0, Math.min(255, Number(rgbMatch[2]))),
      Math.max(0, Math.min(255, Number(rgbMatch[3])))
    ]
  }

  const ansi256Match = /^ansi256(?:\((\d{1,3})\)|:(\d{1,3}))$/i.exec(trimmed)

  if (ansi256Match) {
    return xterm256ToRgb(Number(ansi256Match[1] ?? ansi256Match[2]))
  }

  const normalized = trimmed.replace(/^ansi:/i, '').toLowerCase()

  return NAMED_ANSI_RGB[normalized] ?? null
}

/**
 * Resolve a color token for passing to Ink components, honoring the active
 * monochrome canvas mode when enabled.
 */
export function resolveInkColor(
  color: string | undefined,
  role: 'foreground' | 'background'
): string | undefined {
  if (!color) {
    return undefined
  }

  const monoMode = getMonochromeCanvas()
  const rgb = parseColorToRgb(color)

  if (monoMode) {
    if (rgb) {
      const channel = snapMonochromeChannel(relativeRgbLuminance(rgb[0], rgb[1], rgb[2]), monoMode, role)

      return channelToHex(channel)
    }

    return role === 'background'
      ? monoMode === 'light'
        ? '#FFFFFF'
        : '#000000'
      : monoMode === 'light'
        ? '#141414'
        : '#EBEBEB'
  }

  if (color.startsWith('ansi:')) {
    const bare = color.slice(5)

    return bare || undefined
  }

  const ansi256Match = /^ansi256(?:\((\d{1,3})\)|:(\d{1,3}))$/i.exec(color.trim())

  if (ansi256Match) {
    const [r, g, b] = xterm256ToRgb(Number(ansi256Match[1] ?? ansi256Match[2]))

    return `rgb(${r}, ${g}, ${b})`
  }

  return color
}

export function colorize(
  str: string,
  color: string | undefined,
  type: 'foreground' | 'background'
): string {
  if (!color || !str) {
    return str
  }

  const trimmed = color.trim()
  const isHex6 = /^#[0-9a-f]{6}$/i.test(trimmed)
  const isRgb = /^rgb\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\)$/i.test(trimmed)
  const ansi256Match = /^ansi256(?:\((\d{1,3})\)|:(\d{1,3}))$/i.exec(trimmed)
  const isAnsiNamed = /^ansi:[a-z]+$/i.test(trimmed)

  if (!isHex6 && !isRgb && !ansi256Match && !isAnsiNamed) {
    return str
  }

  const closeCode = type === 'foreground' ? '\x1b[39m' : '\x1b[49m'
  const monoMode = getMonochromeCanvas()
  const rgb = parseColorToRgb(trimmed)

  if (monoMode) {
    const pal = getMonochromePalette(monoMode)
    const [r, g, b] =
      rgb ?? (type === 'background' ? (monoMode === 'light' ? [255, 255, 255] : [0, 0, 0]) : [180, 180, 180])
    const channel = snapMonochromeChannel(relativeRgbLuminance(r, g, b), monoMode, type)
    const prefix = type === 'foreground' ? '38;2' : '48;2'
    const monoClose =
      type === 'foreground' ? `\x1b[38;2;${pal.fgRgb}m` : `\x1b[48;2;${pal.bgRgb}m`

    return `\x1b[${prefix};${channel};${channel};${channel}m${str}${monoClose}`
  }

  if (isHex6 || isRgb) {
    if (!rgb) {
      return str
    }

    const prefix = type === 'foreground' ? '38;2' : '48;2'

    return `\x1b[${prefix};${rgb[0]};${rgb[1]};${rgb[2]}m${str}${closeCode}`
  }

  if (ansi256Match) {
    const code = Math.max(0, Math.min(255, Number(ansi256Match[1] ?? ansi256Match[2])))
    const prefix = type === 'foreground' ? '38;5' : '48;5'

    return `\x1b[${prefix};${code}m${str}${closeCode}`
  }

  const normalized = trimmed.slice(5).toLowerCase()
  const pair = NAMED_ANSI_CODE[normalized]

  if (pair) {
    const open = type === 'foreground' ? pair[0] : pair[1]

    return `\x1b[${open}m${str}${closeCode}`
  }

  return str
}
