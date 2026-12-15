import { Box as InkBox, type BoxProps as InkBoxProps, type DOMElement } from 'ink'
import React, { forwardRef, useCallback, useContext, useLayoutEffect, useRef } from 'react'

import { resolveInkColor } from '../colorize.js'
import { HgnullInkRuntimeContext } from '../hooks.js'
import type { BoxMouseHandlers } from '../interaction.js'
import { useMonochromeCanvas } from '../monochrome.js'

export interface BoxProps extends Omit<InkBoxProps, 'backgroundColor' | 'borderColor'> {
  readonly children?: React.ReactNode
  readonly backgroundColor?: string
  readonly borderColor?: string
  readonly borderTopColor?: string
  readonly borderBottomColor?: string
  readonly borderLeftColor?: string
  readonly borderRightColor?: string
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  readonly onClick?: (event: any) => void
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  readonly onMouseDown?: (event: any) => void
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  readonly onMouseUp?: (event: any) => void
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  readonly onMouseDrag?: (event: any) => void
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  readonly onMouseMove?: (event: any) => void
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  readonly onMouseEnter?: (event: any) => void
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  readonly onMouseLeave?: (event: any) => void
  readonly opaque?: boolean
  readonly fromLeftEdge?: boolean
  readonly noSelect?: boolean
}

export const Box = forwardRef<DOMElement, BoxProps>(function Box(props, forwardedRef) {
  const {
    backgroundColor,
    borderBottomColor,
    borderColor,
    borderLeftColor,
    borderRightColor,
    borderTopColor,
    children,
    fromLeftEdge: _fromLeftEdge,
    noSelect,
    onClick,
    onMouseDown,
    onMouseDrag,
    onMouseEnter,
    onMouseLeave,
    onMouseMove,
    onMouseUp,
    opaque,
    ...rest
  } = props

  // Subscribe to monochrome canvas mode so live light/dark toggles repaint this box.
  useMonochromeCanvas()

  const runtime = useContext(HgnullInkRuntimeContext)
  const domRef = useRef<DOMElement | null>(null)
  const handlersRef = useRef<BoxMouseHandlers>({})

  handlersRef.current = {
    noSelect,
    onClick,
    onMouseDown,
    onMouseDrag,
    onMouseEnter,
    onMouseLeave,
    onMouseMove,
    onMouseUp,
    opaque
  }

  const isInteractive = Boolean(
    onClick ||
      onMouseDown ||
      onMouseDrag ||
      onMouseEnter ||
      onMouseLeave ||
      onMouseMove ||
      onMouseUp ||
      opaque ||
      noSelect
  )

  useLayoutEffect(() => {
    if (!runtime || !isInteractive) {
      return
    }

    const id = Symbol('hgnull-box')

    return runtime.interactions.register(
      id,
      () => domRef.current,
      () => handlersRef.current
    )
  }, [runtime, isInteractive])

  const mergedRef = useCallback(
    (node: DOMElement | null) => {
      domRef.current = node

      if (typeof forwardedRef === 'function') {
        forwardedRef(node)
      } else if (forwardedRef && typeof forwardedRef === 'object') {
        ;(forwardedRef as React.MutableRefObject<DOMElement | null>).current = node
      }
    },
    [forwardedRef]
  )

  const resolvedBg = resolveInkColor(backgroundColor, 'background')
  const resolvedBorder = resolveInkColor(borderColor, 'foreground')
  const resolvedBorderTop = resolveInkColor(borderTopColor, 'foreground')
  const resolvedBorderBottom = resolveInkColor(borderBottomColor, 'foreground')
  const resolvedBorderLeft = resolveInkColor(borderLeftColor, 'foreground')
  const resolvedBorderRight = resolveInkColor(borderRightColor, 'foreground')

  return React.createElement(
    InkBox,
    {
      ...rest,
      ...(resolvedBg !== undefined ? { backgroundColor: resolvedBg } : {}),
      ...(resolvedBorder !== undefined ? { borderColor: resolvedBorder } : {}),
      ...(resolvedBorderTop !== undefined ? { borderTopColor: resolvedBorderTop } : {}),
      ...(resolvedBorderBottom !== undefined ? { borderBottomColor: resolvedBorderBottom } : {}),
      ...(resolvedBorderLeft !== undefined ? { borderLeftColor: resolvedBorderLeft } : {}),
      ...(resolvedBorderRight !== undefined ? { borderRightColor: resolvedBorderRight } : {}),
      ref: mergedRef
    } as InkBoxProps,
    children
  )
})
