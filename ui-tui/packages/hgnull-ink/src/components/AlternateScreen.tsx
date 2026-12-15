import React, { useContext, useEffect } from 'react'

import { HgnullInkRuntimeContext } from '../hooks.js'
import { getMonochromePalette, useMonochromeCanvas } from '../monochrome.js'
import type { MouseTrackingMode } from '../types.js'

import { Box } from './Box.js'

export const MOUSE_OFF_SEQ = '\x1b[?1003l\x1b[?1002l\x1b[?1000l\x1b[?1006l'

export function mouseTrackingEnableSeq(mode: MouseTrackingMode | undefined): string {
  switch (mode) {
    case 'wheel':
      return '\x1b[?1000h\x1b[?1006h'
    case 'buttons':
      return '\x1b[?1000h\x1b[?1002h\x1b[?1006h'
    case 'all':
      return '\x1b[?1000h\x1b[?1002h\x1b[?1003h\x1b[?1006h'
    case 'off':
    default:
      return ''
  }
}

export interface AlternateScreenProps {
  readonly children?: React.ReactNode
  readonly mouseTracking?: MouseTrackingMode
}

export function AlternateScreen({ children, mouseTracking = 'off' }: AlternateScreenProps): React.ReactElement {
  const runtime = useContext(HgnullInkRuntimeContext)
  const monoMode = useMonochromeCanvas()
  const stdout = runtime?.stdout ?? process.stdout

  useEffect(() => {
    runtime?.setAltScreenActive(true)

    if (!stdout?.isTTY) {
      return () => {
        runtime?.setAltScreenActive(false)
      }
    }

    try {
      stdout.write('\x1b[?1049h\x1b[?2004h\x1b[?1004h')
    } catch {
      // Ignore write errors on closed TTY streams.
    }

    return () => {
      runtime?.setAltScreenActive(false)

      try {
        stdout.write(`${MOUSE_OFF_SEQ}\x1b[?1004l\x1b[?2004l\x1b[?1049l`)
      } catch {
        // Ignore write errors during shutdown.
      }
    }
  }, [runtime, stdout])

  useEffect(() => {
    // Only emit mouse tracking sequences when mounted in a runtime that wires SGR mouse dispatch.
    if (!runtime) {
      return
    }

    runtime.setMouseTrackingMode(mouseTracking)

    if (!stdout?.isTTY) {
      return () => {
        runtime.setMouseTrackingMode('off')
      }
    }

    const enableSeq = mouseTrackingEnableSeq(mouseTracking)

    try {
      stdout.write(`${MOUSE_OFF_SEQ}${enableSeq}`)
    } catch {
      // Ignore write errors on closed TTY streams.
    }

    return () => {
      runtime.setMouseTrackingMode('off')

      try {
        stdout.write(MOUSE_OFF_SEQ)
      } catch {
        // Ignore write errors during shutdown.
      }
    }
  }, [runtime, stdout, mouseTracking])

  const columns = stdout?.columns && stdout.columns > 0 ? stdout.columns : undefined
  const rows = stdout?.rows && stdout.rows > 0 ? stdout.rows : undefined
  const bg = monoMode ? getMonochromePalette(monoMode).bgHex : undefined

  return React.createElement(
    Box,
    {
      flexDirection: 'column',
      ...(bg ? { backgroundColor: bg } : {}),
      ...(columns ? { width: columns } : {}),
      ...(rows ? { height: rows } : {})
    },
    children
  )
}
