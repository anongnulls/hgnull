import { Text as InkText, type TextProps as InkTextProps, Transform } from 'ink'
import React, { createContext, isValidElement, useContext } from 'react'

import { getDimFallbackColor, parseColorToRgb, resolveInkColor } from '../colorize.js'
import { getMonochromePalette, remapAnsiToMonochrome, useMonochromeCanvas } from '../monochrome.js'
import { finalizeSanitizedText, LINK_CLOSE_MARK, LINK_OPEN_MARK, stripRawOsc8 } from '../text-sanitize.js'

const InsideTextContext = createContext(false)

export interface TextProps extends Omit<InkTextProps, 'color' | 'backgroundColor' | 'wrap'> {
  readonly children?: React.ReactNode
  readonly color?: string
  readonly backgroundColor?: string
  readonly dim?: boolean
  readonly wrap?: InkTextProps['wrap'] | 'wrap-trim'
}

interface OscScanState {
  // Trailing ESC waiting to see if the next text node starts an OSC-8 sequence.
  pendingEsc: boolean
  // Inside an unterminated raw OSC-8 payload waiting for BEL/ST.
  inOsc8: boolean
}

function scrubStreamText(raw: string, state: OscScanState): string {
  // Preserve trusted <Link> markers untouched.
  if (raw.includes(LINK_OPEN_MARK) || raw.includes(LINK_CLOSE_MARK)) {
    return raw
  }

  let s = raw

  if (state.pendingEsc) {
    state.pendingEsc = false

    if (s.startsWith(']8;')) {
      s = `\x1b${s}`
    } else if (!s) {
      state.pendingEsc = true

      return ''
    } else {
      s = `\x1b${s}`
    }
  }

  if (state.inOsc8) {
    const bel = s.indexOf('\x07')
    const st = s.indexOf('\x1b\\')
    const nl = s.indexOf('\n')
    const term =
      bel !== -1 && (st === -1 || bel < st)
        ? bel + 1
        : st !== -1
          ? st + 2
          : nl !== -1
            ? nl
            : -1

    if (term === -1) {
      return ''
    }

    state.inOsc8 = false
    s = s.slice(term)
  }

  s = stripRawOsc8(s)

  if (s.endsWith('\x1b')) {
    state.pendingEsc = true
    s = s.slice(0, -1)
  }

  return s
}

function sanitizeNodeTree(node: React.ReactNode, state: OscScanState): React.ReactNode {
  if (typeof node === 'string') {
    return scrubStreamText(node, state)
  }

  if (typeof node === 'number') {
    return scrubStreamText(String(node), state)
  }

  if (Array.isArray(node)) {
    return node.map(child => sanitizeNodeTree(child, state))
  }

  if (isValidElement<{ children?: React.ReactNode }>(node)) {
    if (node.props && 'children' in node.props && node.props.children !== undefined) {
      const nextChildren = sanitizeNodeTree(node.props.children, state)

      if (nextChildren !== node.props.children) {
        return React.cloneElement(node, undefined, nextChildren)
      }
    }
  }

  return node
}

export function Text(props: TextProps): React.ReactElement {
  const { backgroundColor, children, color, dim, dimColor, inverse, wrap, ...rest } = props
  const nested = useContext(InsideTextContext)
  const monoMode = useMonochromeCanvas()
  const effectiveDim = dimColor ?? dim

  let effectiveColor = color
  let forwardDimColor: boolean | undefined = effectiveDim

  if (monoMode) {
    const pal = getMonochromePalette(monoMode)

    if (effectiveDim) {
      // Snap dim onto muted tier instead of emitting raw SGR 2.
      effectiveColor = pal.mutedHex
      forwardDimColor = false
    } else if (rest.bold && !effectiveColor) {
      effectiveColor = pal.peakHex
    } else if (!nested && !effectiveColor) {
      effectiveColor = pal.fgHex
    }
  } else if (effectiveDim && !effectiveColor && getDimFallbackColor()) {
    effectiveColor = getDimFallbackColor()
  }

  const resolvedColor = resolveInkColor(effectiveColor, 'foreground')
  const resolvedBg = resolveInkColor(backgroundColor, 'background')
  const resolvedWrap = wrap === 'wrap-trim' ? 'wrap' : wrap

  const inkProps = {
    ...rest,
    ...(resolvedColor !== undefined ? { color: resolvedColor } : {}),
    ...(resolvedBg !== undefined ? { backgroundColor: resolvedBg } : {}),
    ...(forwardDimColor ? { dimColor: true } : {}),
    ...(resolvedWrap !== undefined ? { wrap: resolvedWrap } : {}),
    ...(nested && inverse !== undefined ? { inverse } : {})
  } as InkTextProps

  if (nested) {
    return React.createElement(InkText, inkProps, children)
  }

  const scanState: OscScanState = { inOsc8: false, pendingEsc: false }
  const cleanedChildren = sanitizeNodeTree(children, scanState)

  return React.createElement(
    InkText,
    inkProps,
    React.createElement(
      Transform,
      {
        transform: (output: string) => {
          const sanitized = finalizeSanitizedText(output)
          let mapped = monoMode ? remapAnsiToMonochrome(sanitized, monoMode) : sanitized

          if (monoMode) {
            const pal = getMonochromePalette(monoMode)
            const fgRgb = resolvedColor ? parseColorToRgb(resolvedColor) : null
            const bgRgb = resolvedBg ? parseColorToRgb(resolvedBg) : null
            const openParts: string[] = []
            const closeParts: string[] = []

            if (rest.bold) {
              openParts.push('1')
              closeParts.push('22')
            }

            if (fgRgb) {
              openParts.push(`38;2;${fgRgb[0]};${fgRgb[1]};${fgRgb[2]}`)
              closeParts.push(`38;2;${pal.fgRgb}`)
            }

            if (bgRgb) {
              openParts.push(`48;2;${bgRgb[0]};${bgRgb[1]};${bgRgb[2]}`)
              closeParts.push(`48;2;${pal.bgRgb}`)
            }

            if (openParts.length > 0) {
              mapped = `\x1b[${openParts.join(';')}m${mapped}\x1b[${closeParts.join(';')}m`
            }
          }

          return inverse ? `\x1b[7m${mapped}\x1b[27m` : mapped
        }
      },
      React.createElement(InsideTextContext.Provider, { value: true }, cleanedChildren)
    )
  )
}
