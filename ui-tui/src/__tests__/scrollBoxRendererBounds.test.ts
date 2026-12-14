import { PassThrough } from 'stream'

import { Box, renderSync, ScrollBox, type ScrollBoxHandle, Text } from '@hgnull/ink'
import React, { useLayoutEffect, useRef } from 'react'
import { describe, expect, it } from 'vitest'

import { useVirtualHistory } from '../hooks/useVirtualHistory.js'

interface Item {
  height: number
  heightAfterResize?: number
  key: string
  text?: string
}

interface Exposed {
  scroll: ScrollBoxHandle | null
  virtualHistory: ReturnType<typeof useVirtualHistory>
}

const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))

const makeStreams = () => {
  const stdout = new PassThrough()
  const stdin = new PassThrough()
  const stderr = new PassThrough()

  Object.assign(stdout, { columns: 80, isTTY: false, rows: 20 })
  Object.assign(stdin, { isTTY: false })
  Object.assign(stderr, { isTTY: false })
  stdout.on('data', () => {})

  return {
    stderr: stderr as unknown as NodeJS.WriteStream,
    stdin: stdin as unknown as NodeJS.ReadStream,
    stdout: stdout as unknown as NodeJS.WriteStream
  }
}

const itemHeightForColumns = (item: Item | undefined, columns: number) =>
  columns >= 80 ? (item?.heightAfterResize ?? item?.height ?? 1) : (item?.height ?? 1)

function Harness({
  columns = 80,
  expose,
  height = 10,
  generation = 0,
  initialHeights,
  items,
  maxMounted = 16
}: {
  columns?: number
  expose: React.MutableRefObject<Exposed | null>
  height?: number
  generation?: number
  initialHeights?: ReadonlyMap<string, number>
  items: readonly Item[]
  maxMounted?: number
}) {
  const scrollRef = useRef<ScrollBoxHandle | null>(null)

  const virtualHistory = useVirtualHistory(scrollRef, items, columns, {
    coldStartCount: 16,
    estimateHeight: index => itemHeightForColumns(items[index], columns),
    generation,
    initialHeights,
    maxMounted,
    overscan: 2
  })

  useLayoutEffect(() => {
    expose.current = { scroll: scrollRef.current, virtualHistory }
  })

  return React.createElement(
    ScrollBox,
    { flexDirection: 'column', height, ref: scrollRef, stickyScroll: true },
    React.createElement(
      Box,
      { flexDirection: 'column', width: '100%' },
      virtualHistory.topSpacer > 0 ? React.createElement(Box, { height: virtualHistory.topSpacer }) : null,
      ...items.slice(virtualHistory.start, virtualHistory.end).map(item =>
        React.createElement(
          Box,
          {
            height: itemHeightForColumns(item, columns),
            key: item.key,
            ref: virtualHistory.measureRef(item.key)
          },
          React.createElement(Text, null, item.text ?? item.key)
        )
      ),
      virtualHistory.bottomSpacer > 0 ? React.createElement(Box, { height: virtualHistory.bottomSpacer }) : null
    )
  )
}

describe('ScrollBox renderer bounds', () => {
  it('rejects invalid imperative geometry without poisoning scroll state', async () => {
    const items = Array.from({ length: 20 }, (_, index) => ({ height: 2, key: `item-${index}` }))
    const expose = { current: null as Exposed | null }
    const streams = makeStreams()

    const instance = renderSync(React.createElement(Harness, { expose, items }), {
      patchConsole: false,
      stderr: streams.stderr,
      stdin: streams.stdin,
      stdout: streams.stdout
    })

    try {
      await delay(20)
      const scroll = expose.current!.scroll!

      scroll.scrollTo(4)
      scroll.scrollTo(Number.NaN)
      scroll.scrollBy(Number.POSITIVE_INFINITY)
      scroll.adjustScrollTop(Number.NEGATIVE_INFINITY)
      scroll.setClampBounds(Number.NaN, Number.POSITIVE_INFINITY)
      await delay(20)

      expect(scroll.getScrollTop()).toBe(4)
      expect(scroll.getPendingDelta()).toBe(0)
      expect(Number.isFinite(scroll.getScrollHeight())).toBe(true)
      expect(scroll.getViewportHeight()).toBeGreaterThan(0)
    } finally {
      instance.unmount()
      instance.cleanup()
    }
  })

  it('clamps extreme negative and overflow scroll targets safely', async () => {
    const items = Array.from({ length: 12 }, (_, index) => ({ height: 2, key: `row-${index}` }))
    const expose = { current: null as Exposed | null }
    const streams = makeStreams()

    const instance = renderSync(React.createElement(Harness, { expose, height: 6, items }), {
      patchConsole: false,
      stderr: streams.stderr,
      stdin: streams.stdin,
      stdout: streams.stdout
    })

    try {
      await delay(20)
      const scroll = expose.current!.scroll!

      scroll.scrollTo(-500)
      expect(scroll.getScrollTop()).toBe(0)

      scroll.scrollTo(999_999)
      const maxExpected = Math.max(0, scroll.getFreshScrollHeight() - scroll.getViewportHeight())
      expect(scroll.getScrollTop()).toBe(maxExpected)
      expect(scroll.isSticky()).toBe(true)
    } finally {
      instance.unmount()
      instance.cleanup()
    }
  })
})
