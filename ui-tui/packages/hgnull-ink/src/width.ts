import rawStringWidth from 'string-width'
import rawWrapAnsi from 'wrap-ansi'

import type { EvictLevel, InkCacheSizes } from './types.js'

const MAX_WIDTH_CACHE = 4096
const MAX_WRAP_CACHE = 1024

const widthCache = new Map<string, number>()
const wrapCache = new Map<string, string>()

function pruneMap<K, V>(map: Map<K, V>, level: EvictLevel): void {
  if (level === 'all') {
    map.clear()

    return
  }

  const target = Math.floor(map.size / 2)

  for (const key of map.keys()) {
    if (map.size <= target) {
      break
    }

    map.delete(key)
  }
}

export function stringWidth(input: string): number {
  if (!input) {
    return 0
  }

  const cached = widthCache.get(input)

  if (cached !== undefined) {
    return cached
  }

  const width = rawStringWidth(input)

  if (input.length <= 512) {
    if (widthCache.size >= MAX_WIDTH_CACHE) {
      pruneMap(widthCache, 'half')
    }

    widthCache.set(input, width)
  }

  return width
}

export type WrapAnsiOptions = Parameters<typeof rawWrapAnsi>[2]

export function wrapAnsi(input: string, columns: number, options?: WrapAnsiOptions): string {
  const safeCols = Number.isFinite(columns) && columns > 0 ? Math.floor(columns) : 80

  if (!input) {
    return ''
  }

  const cacheable = input.length <= 2048 && (!options || Object.keys(options).length <= 3)
  const key = cacheable
    ? `${safeCols}:${options?.hard ? 1 : 0}:${options?.wordWrap === false ? 0 : 1}:${options?.trim === false ? 0 : 1}:${input}`
    : ''

  if (cacheable) {
    const cached = wrapCache.get(key)

    if (cached !== undefined) {
      return cached
    }
  }

  const wrapped = rawWrapAnsi(input, safeCols, options)

  if (cacheable) {
    if (wrapCache.size >= MAX_WRAP_CACHE) {
      pruneMap(wrapCache, 'half')
    }

    wrapCache.set(key, wrapped)
  }

  return wrapped
}

export function evictInkCaches(level: EvictLevel = 'all'): InkCacheSizes {
  pruneMap(widthCache, level)
  pruneMap(wrapCache, level)

  return {
    lineWidth: 0,
    slice: 0,
    width: widthCache.size,
    wrap: wrapCache.size
  }
}
