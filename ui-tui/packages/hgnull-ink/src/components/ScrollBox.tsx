import type { DOMElement } from 'ink'
import React, { forwardRef, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react'

import type { ScrollBoxHandle, ScrollFastPathStats } from '../types.js'

import { Box, type BoxProps } from './Box.js'

const MAX_BOUNDED_GEOMETRY = 1_000_000

export const scrollFastPathStats: ScrollFastPathStats = {
  captured: 0,
  declined: {
    heightDeltaMismatch: 0,
    noPrevScreen: 0,
    other: 0
  },
  taken: 0
}

function safeFinite(value: number | undefined): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return null
  }

  return value
}

function clampFiniteNonNegative(value: number, maxLimit = MAX_BOUNDED_GEOMETRY): number {
  if (!Number.isFinite(value) || value <= 0) {
    return 0
  }

  return Math.min(Math.floor(value), maxLimit)
}

interface LayoutCapableNode extends DOMElement {
  onComputeLayout?: () => void
}

function ensureYogaLayout(node: DOMElement | null): void {
  if (!node?.yogaNode) {
    return
  }

  try {
    const h = node.yogaNode.getComputedHeight()
    const dirty = typeof node.yogaNode.isDirty === 'function' ? node.yogaNode.isDirty() : false

    if (!Number.isNaN(h) && !dirty) {
      return
    }

    let root: LayoutCapableNode | null = node as LayoutCapableNode

    while (root?.parentNode) {
      root = root.parentNode as LayoutCapableNode
    }

    if (root?.onComputeLayout) {
      root.onComputeLayout()
    } else if (root?.yogaNode) {
      root.yogaNode.calculateLayout(undefined, undefined)
    }
  } catch {
    // Ignore layout errors on detached or uninitialized nodes.
  }
}

function measureNodeHeight(node: DOMElement | null): number {
  if (!node) {
    return 0
  }

  ensureYogaLayout(node)

  try {
    const raw = node.yogaNode?.getComputedHeight?.()

    return clampFiniteNonNegative(raw ?? 0)
  } catch {
    return 0
  }
}

function measureNodeTop(node: DOMElement | null): number {
  if (!node) {
    return 0
  }

  ensureYogaLayout(node)

  try {
    const raw = node.yogaNode?.getComputedTop?.()

    return clampFiniteNonNegative(raw ?? 0)
  } catch {
    return 0
  }
}

export interface ScrollBoxProps extends BoxProps {
  readonly stickyScroll?: boolean
}

export const ScrollBox = forwardRef<ScrollBoxHandle, ScrollBoxProps>(function ScrollBox(props, ref) {
  const { children, stickyScroll = false, ...boxProps } = props

  const viewportRef = useRef<DOMElement | null>(null)
  const contentRef = useRef<DOMElement | null>(null)
  const listenersRef = useRef(new Set<() => void>())

  const scrollTopRef = useRef(0)
  const pendingDeltaRef = useRef(0)
  const drainTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const stickyRef = useRef(Boolean(stickyScroll))
  const lastManualScrollAtRef = useRef(0)
  const clampMinRef = useRef<number | undefined>(undefined)
  const clampMaxRef = useRef<number | undefined>(undefined)
  const cachedViewportHeightRef = useRef(
    typeof boxProps.height === 'number' && Number.isFinite(boxProps.height) ? clampFiniteNonNegative(boxProps.height) : 0
  )
  const cachedContentHeightRef = useRef(0)
  const cachedViewportTopRef = useRef(0)

  const [, setRenderTick] = useState(0)

  const emitChange = (forceRerender = true) => {
    for (const cb of listenersRef.current) {
      cb()
    }

    if (forceRerender) {
      setRenderTick(tick => tick + 1)
    }
  }

  const getRawMaxScroll = (contentHeight: number, viewportHeight: number): number =>
    Math.max(0, contentHeight - viewportHeight)

  const clampPhysical = (target: number, contentHeight: number, viewportHeight: number): number => {
    const rawMax = getRawMaxScroll(contentHeight, viewportHeight)

    return Math.max(0, Math.min(rawMax, Math.floor(target)))
  }

  const clampVisual = (target: number, contentHeight: number, viewportHeight: number): number => {
    const physical = clampPhysical(target, contentHeight, viewportHeight)
    const minBound =
      clampMinRef.current !== undefined && Number.isFinite(clampMinRef.current) && clampMinRef.current >= 0
        ? Math.floor(clampMinRef.current)
        : 0
    const maxBound =
      clampMaxRef.current !== undefined && Number.isFinite(clampMaxRef.current) && clampMaxRef.current >= 0
        ? Math.floor(clampMaxRef.current)
        : Number.POSITIVE_INFINITY

    return Math.max(minBound, Math.min(Math.max(minBound, maxBound), physical))
  }

  useLayoutEffect(() => {
    ensureYogaLayout(contentRef.current ?? viewportRef.current)
    const measuredViewport = measureNodeHeight(viewportRef.current)
    const measuredContent = measureNodeHeight(contentRef.current)
    const measuredTop = measureNodeTop(viewportRef.current)

    if (measuredViewport > 0) {
      cachedViewportHeightRef.current = measuredViewport
    } else if (typeof boxProps.height === 'number' && Number.isFinite(boxProps.height)) {
      cachedViewportHeightRef.current = clampFiniteNonNegative(boxProps.height)
    }

    if (measuredContent > 0 || cachedContentHeightRef.current === 0) {
      cachedContentHeightRef.current = measuredContent
    }

    cachedViewportTopRef.current = measuredTop

    if (stickyScroll && stickyRef.current) {
      const bottom = getRawMaxScroll(cachedContentHeightRef.current, cachedViewportHeightRef.current)

      if (scrollTopRef.current !== bottom) {
        scrollTopRef.current = bottom
        emitChange()
      }
    } else if (cachedContentHeightRef.current > 0) {
      const clamped = clampPhysical(
        scrollTopRef.current,
        cachedContentHeightRef.current,
        cachedViewportHeightRef.current
      )

      if (clamped !== scrollTopRef.current) {
        scrollTopRef.current = clamped
        emitChange()
      }
    }
  })

  useImperativeHandle(
    ref,
    () => ({
      adjustScrollTop(dy: number) {
        const delta = safeFinite(dy)

        if (delta === null || delta === 0) {
          return
        }

        const freshContent = measureNodeHeight(contentRef.current) || cachedContentHeightRef.current
        const viewport = measureNodeHeight(viewportRef.current) || cachedViewportHeightRef.current
        const next = clampPhysical(scrollTopRef.current + delta, freshContent, viewport)

        if (next !== scrollTopRef.current) {
          scrollTopRef.current = next
          emitChange()
        }
      },
      getFreshScrollHeight() {
        const fresh = measureNodeHeight(contentRef.current)

        if (fresh > 0) {
          cachedContentHeightRef.current = fresh
        }

        return cachedContentHeightRef.current
      },
      getLastManualScrollAt() {
        return lastManualScrollAtRef.current
      },
      getPendingDelta() {
        return pendingDeltaRef.current
      },
      getScrollHeight() {
        return cachedContentHeightRef.current
      },
      getScrollTop() {
        return scrollTopRef.current
      },
      getViewportHeight() {
        const measured = measureNodeHeight(viewportRef.current)

        if (measured > 0) {
          cachedViewportHeightRef.current = measured
        }

        return cachedViewportHeightRef.current
      },
      getViewportTop() {
        return cachedViewportTopRef.current
      },
      isSticky() {
        return stickyRef.current
      },
      scrollBy(dy: number) {
        const delta = safeFinite(dy)

        if (delta === null || delta === 0) {
          return
        }

        const freshContent = measureNodeHeight(contentRef.current) || cachedContentHeightRef.current
        const viewport = measureNodeHeight(viewportRef.current) || cachedViewportHeightRef.current
        const maxScroll = getRawMaxScroll(freshContent, viewport)
        const target = clampPhysical(scrollTopRef.current + pendingDeltaRef.current + delta, freshContent, viewport)
        const prevPending = pendingDeltaRef.current
        const prevSticky = stickyRef.current

        pendingDeltaRef.current = target - scrollTopRef.current
        lastManualScrollAtRef.current = Date.now()
        stickyRef.current = Boolean(stickyScroll) && target >= maxScroll

        if (pendingDeltaRef.current !== prevPending || stickyRef.current !== prevSticky) {
          emitChange(false)
        }

        if (!drainTimerRef.current) {
          drainTimerRef.current = setTimeout(() => {
            drainTimerRef.current = null
            const pending = pendingDeltaRef.current

            if (pending === 0) {
              return
            }

            pendingDeltaRef.current = 0
            const curContent = measureNodeHeight(contentRef.current) || cachedContentHeightRef.current
            const curViewport = measureNodeHeight(viewportRef.current) || cachedViewportHeightRef.current
            const next = clampPhysical(scrollTopRef.current + pending, curContent, curViewport)

            if (next !== scrollTopRef.current) {
              scrollTopRef.current = next
              emitChange()
            }
          }, 0)
        }
      },
      scrollTo(y: number) {
        const target = safeFinite(y)

        if (target === null) {
          return
        }

        if (drainTimerRef.current) {
          clearTimeout(drainTimerRef.current)
          drainTimerRef.current = null
        }

        const prevTop = scrollTopRef.current
        const prevSticky = stickyRef.current
        const prevPending = pendingDeltaRef.current

        pendingDeltaRef.current = 0
        const freshContent = measureNodeHeight(contentRef.current) || cachedContentHeightRef.current
        const viewport = measureNodeHeight(viewportRef.current) || cachedViewportHeightRef.current
        const maxScroll = getRawMaxScroll(freshContent, viewport)
        const next = clampPhysical(target, freshContent, viewport)

        lastManualScrollAtRef.current = Date.now()
        stickyRef.current = Boolean(stickyScroll) && next >= maxScroll && (maxScroll > 0 || target > 0)

        if (next !== prevTop || stickyRef.current !== prevSticky || prevPending !== 0) {
          scrollTopRef.current = next
          emitChange()
        }
      },
      scrollToBottom() {
        if (drainTimerRef.current) {
          clearTimeout(drainTimerRef.current)
          drainTimerRef.current = null
        }

        const prevTop = scrollTopRef.current
        const prevSticky = stickyRef.current
        const prevPending = pendingDeltaRef.current

        pendingDeltaRef.current = 0
        const freshContent = measureNodeHeight(contentRef.current) || cachedContentHeightRef.current
        const viewport = measureNodeHeight(viewportRef.current) || cachedViewportHeightRef.current
        const bottom = getRawMaxScroll(freshContent, viewport)

        stickyRef.current = Boolean(stickyScroll)

        if (bottom !== prevTop || stickyRef.current !== prevSticky || prevPending !== 0) {
          scrollTopRef.current = bottom
          emitChange()
        }
      },
      scrollToElement(el: unknown, offset = 0) {
        const node = el as DOMElement | null | undefined
        ensureYogaLayout(node ?? null)
        const top = safeFinite(node?.yogaNode?.getComputedTop?.())
        const extra = safeFinite(offset) ?? 0

        if (top === null) {
          return
        }

        const freshContent = measureNodeHeight(contentRef.current) || cachedContentHeightRef.current
        const viewport = measureNodeHeight(viewportRef.current) || cachedViewportHeightRef.current
        const next = clampPhysical(top + extra, freshContent, viewport)

        if (next !== scrollTopRef.current) {
          scrollTopRef.current = next
          emitChange()
        }
      },
      setClampBounds(min: number | undefined, max: number | undefined) {
        const validMin = min !== undefined && Number.isFinite(min) && min >= 0 ? Math.floor(min) : undefined
        const isOpenMax = max === undefined || max === Number.POSITIVE_INFINITY
        const validMax = !isOpenMax && Number.isFinite(max) && max >= 0 ? Math.floor(max) : undefined

        if (min !== undefined && validMin === undefined) {
          return
        }

        if (!isOpenMax && validMax === undefined) {
          return
        }

        clampMinRef.current = validMin
        clampMaxRef.current = validMax
      },
      subscribe(listener: () => void) {
        listenersRef.current.add(listener)

        return () => {
          listenersRef.current.delete(listener)
        }
      }
    }),
    [stickyScroll]
  )

  const scrollOffset =
    cachedContentHeightRef.current > 0
      ? clampVisual(scrollTopRef.current, cachedContentHeightRef.current, cachedViewportHeightRef.current)
      : clampFiniteNonNegative(scrollTopRef.current)

  return React.createElement(
    Box,
    {
      ...boxProps,
      flexDirection: boxProps.flexDirection ?? 'column',
      overflowY: 'hidden',
      ref: viewportRef
    },
    React.createElement(
      Box,
      {
        flexDirection: boxProps.flexDirection ?? 'column',
        flexShrink: 0,
        marginTop: scrollOffset > 0 ? -scrollOffset : 0,
        ref: contentRef,
        width: '100%'
      },
      children
    )
  )
})
