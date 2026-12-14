import type { DOMElement } from 'ink'

import type { Screen } from './screen.js'
import type { SelectionStore } from './selection.js'
import type { ParsedMouseEvent } from './terminal.js'

export interface ElementBounds {
  readonly left: number
  readonly top: number
  readonly width: number
  readonly height: number
}

export interface MouseEvent {
  readonly button: number
  readonly col: number
  readonly row: number
  readonly localCol: number
  readonly localRow: number
  readonly shiftKey: boolean
  readonly ctrlKey: boolean
  readonly metaKey: boolean
  readonly altKey: boolean
  readonly cellIsBlank: boolean
  stopPropagation: () => void
  stopImmediatePropagation: () => void
  preventDefault: () => void
}

export interface BoxMouseHandlers {
  readonly onClick?: (event: MouseEvent) => void
  readonly onMouseDown?: (event: MouseEvent) => void
  readonly onMouseUp?: (event: MouseEvent) => void
  readonly onMouseDrag?: (event: MouseEvent) => void
  readonly onMouseMove?: (event: MouseEvent) => void
  readonly onMouseEnter?: (event: MouseEvent) => void
  readonly onMouseLeave?: (event: MouseEvent) => void
  readonly opaque?: boolean
  readonly noSelect?: boolean
}

interface RegisteredBox {
  readonly id: symbol
  readonly order: number
  readonly getElement: () => DOMElement | null
  readonly getHandlers: () => BoxMouseHandlers
}

interface HitTarget {
  readonly entry: RegisteredBox
  readonly bounds: ElementBounds
  readonly localCol: number
  readonly localRow: number
  readonly depth: number
}

export function computeElementBounds(el: DOMElement | null | undefined): ElementBounds | null {
  if (!el || !el.yogaNode) {
    return null
  }

  try {
    const width = Math.round(el.yogaNode.getComputedWidth())
    const height = Math.round(el.yogaNode.getComputedHeight())

    if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) {
      return null
    }

    let left = 0
    let top = 0
    let cur: DOMElement | undefined = el

    while (cur) {
      if (cur.yogaNode) {
        left += cur.yogaNode.getComputedLeft()
        top += cur.yogaNode.getComputedTop()
      }

      cur = cur.parentNode
    }

    return {
      height,
      left: Math.round(left),
      top: Math.round(top),
      width
    }
  } catch {
    return null
  }
}

function elementDepth(el: DOMElement): number {
  let depth = 0
  let cur: DOMElement | undefined = el.parentNode

  while (cur) {
    depth += 1
    cur = cur.parentNode
  }

  return depth
}

function createMouseEvent(
  ev: ParsedMouseEvent,
  localCol: number,
  localRow: number,
  cellIsBlank: boolean
): {
  event: MouseEvent
  isStopped: () => boolean
  isImmediateStopped: () => boolean
  isDefaultPrevented: () => boolean
} {
  let stopped = false
  let immediateStopped = false
  let prevented = false

  const event: MouseEvent = {
    altKey: ev.alt,
    button: ev.button,
    cellIsBlank,
    col: ev.col,
    ctrlKey: ev.ctrl,
    localCol,
    localRow,
    metaKey: ev.alt,
    preventDefault: () => {
      prevented = true
    },
    row: ev.row,
    shiftKey: ev.shift,
    stopImmediatePropagation: () => {
      immediateStopped = true
      stopped = true
    },
    stopPropagation: () => {
      stopped = true
    }
  }

  return {
    event,
    isDefaultPrevented: () => prevented,
    isImmediateStopped: () => immediateStopped,
    isStopped: () => stopped
  }
}

export class InteractionRegistry {
  private readonly entries = new Map<symbol, RegisteredBox>()
  private nextOrder = 0
  private activePress: {
    readonly entry: RegisteredBox
    readonly button: number
    readonly startCol: number
    readonly startRow: number
    dragged: boolean
  } | null = null
  private hoveredIds = new Set<symbol>()

  register(
    id: symbol,
    getElement: () => DOMElement | null,
    getHandlers: () => BoxMouseHandlers
  ): () => void {
    const order = (this.nextOrder += 1)
    this.entries.set(id, { getElement, getHandlers, id, order })

    return () => {
      this.entries.delete(id)
      this.hoveredIds.delete(id)

      if (this.activePress?.entry.id === id) {
        this.activePress = null
      }
    }
  }

  hitTest(row: number, col: number): HitTarget[] {
    const hits: HitTarget[] = []

    for (const entry of this.entries.values()) {
      const el = entry.getElement()

      if (!el) {
        continue
      }

      const bounds = computeElementBounds(el)

      if (!bounds) {
        continue
      }

      if (
        col >= bounds.left &&
        col < bounds.left + bounds.width &&
        row >= bounds.top &&
        row < bounds.top + bounds.height
      ) {
        hits.push({
          bounds,
          depth: elementDepth(el),
          entry,
          localCol: col - bounds.left,
          localRow: row - bounds.top
        })
      }
    }

    // Deepest nodes first; break ties by later registration (higher paint order).
    hits.sort((a, b) => (b.depth !== a.depth ? b.depth - a.depth : b.entry.order - a.entry.order))

    const filtered: HitTarget[] = []

    for (const hit of hits) {
      filtered.push(hit)

      if (hit.entry.getHandlers().opaque) {
        break
      }
    }

    return filtered
  }

  isPointNoSelect(row: number, col: number): boolean {
    const hits = this.hitTest(row, col)

    for (const hit of hits) {
      if (hit.entry.getHandlers().noSelect) {
        return true
      }
    }

    return false
  }

  dispatchMouse(
    ev: ParsedMouseEvent,
    opts: {
      readonly screen: Screen | null
      readonly selection: SelectionStore
      readonly onHyperlinkClick?: (url: string) => void
    }
  ): boolean {
    const cellIsBlank = opts.selection.isCellBlank(ev.row, ev.col)
    const hits = this.hitTest(ev.row, ev.col)
    let handled = false

    if (ev.action === 'down') {
      let consumed = false
      let pressTarget: RegisteredBox | null = null

      for (const hit of hits) {
        const handlers = hit.entry.getHandlers()

        if (!pressTarget && (handlers.onMouseDown || handlers.onMouseDrag || handlers.onMouseUp || handlers.onClick)) {
          pressTarget = hit.entry
        }

        if (handlers.onMouseDown) {
          const wrapped = createMouseEvent(ev, hit.localCol, hit.localRow, cellIsBlank)
          handlers.onMouseDown(wrapped.event)
          handled = true

          if (wrapped.isDefaultPrevented() || wrapped.isStopped()) {
            consumed = true
          }

          if (wrapped.isImmediateStopped() || wrapped.isStopped()) {
            break
          }
        }
      }

      this.activePress = pressTarget
        ? {
            button: ev.button,
            dragged: false,
            entry: pressTarget,
            startCol: ev.col,
            startRow: ev.row
          }
        : null

      if (ev.button === 0 && !consumed && !this.isPointNoSelect(ev.row, ev.col)) {
        opts.selection.startDrag(ev.row, ev.col)
        handled = true
      }

      return handled
    }

    if (ev.action === 'drag') {
      if (this.activePress) {
        if (ev.col !== this.activePress.startCol || ev.row !== this.activePress.startRow) {
          this.activePress.dragged = true
        }

        const handlers = this.activePress.entry.getHandlers()

        if (handlers.onMouseDrag) {
          const bounds = computeElementBounds(this.activePress.entry.getElement())
          const localCol = bounds ? ev.col - bounds.left : ev.col
          const localRow = bounds ? ev.row - bounds.top : ev.row
          const wrapped = createMouseEvent(ev, localCol, localRow, cellIsBlank)
          handlers.onMouseDrag(wrapped.event)
          handled = true
        }
      }

      if (opts.selection.getState().isDragging) {
        opts.selection.updateDrag(ev.row, ev.col)
        handled = true
      }

      return handled
    }

    if (ev.action === 'up') {
      const press = this.activePress
      this.activePress = null

      let clickSuppressed = false

      if (press) {
        const handlers = press.entry.getHandlers()

        if (handlers.onMouseUp) {
          const bounds = computeElementBounds(press.entry.getElement())
          const localCol = bounds ? ev.col - bounds.left : ev.col
          const localRow = bounds ? ev.row - bounds.top : ev.row
          const wrapped = createMouseEvent(ev, localCol, localRow, cellIsBlank)
          handlers.onMouseUp(wrapped.event)
          handled = true

          if (wrapped.isDefaultPrevented() || wrapped.isImmediateStopped()) {
            clickSuppressed = true
          }
        }
      }

      const wasSelectionDragging = opts.selection.getState().isDragging
      const draggedSelection = wasSelectionDragging
        ? opts.selection.endDrag(ev.row, ev.col)
        : false

      if (wasSelectionDragging) {
        handled = true
      }

      const isClick = !clickSuppressed && !draggedSelection && (!press || !press.dragged)

      if (isClick && (ev.button === 0 || ev.button === 3)) {
        let linkBlocked = false

        for (const hit of hits) {
          const handlers = hit.entry.getHandlers()

          if (handlers.onClick) {
            const wrapped = createMouseEvent(ev, hit.localCol, hit.localRow, cellIsBlank)
            handlers.onClick(wrapped.event)
            handled = true

            if (wrapped.isDefaultPrevented() || wrapped.isImmediateStopped() || wrapped.isStopped()) {
              linkBlocked = true
              break
            }
          }
        }

        if (!linkBlocked && opts.onHyperlinkClick && opts.screen?.links?.length) {
          for (const link of opts.screen.links) {
            if (ev.row === link.row && ev.col >= link.startCol && ev.col < link.endCol) {
              opts.onHyperlinkClick(link.url)
              handled = true
              break
            }
          }
        }
      }

      return handled
    }

    // Hover move
    const nextHovered = new Set<symbol>(hits.map(h => h.entry.id))

    for (const prevId of this.hoveredIds) {
      if (!nextHovered.has(prevId)) {
        const entry = this.entries.get(prevId)
        const onLeave = entry?.getHandlers().onMouseLeave

        if (onLeave) {
          const wrapped = createMouseEvent(ev, 0, 0, cellIsBlank)
          onLeave(wrapped.event)
          handled = true
        }
      }
    }

    for (const hit of hits) {
      const handlers = hit.entry.getHandlers()

      if (!this.hoveredIds.has(hit.entry.id) && handlers.onMouseEnter) {
        const wrapped = createMouseEvent(ev, hit.localCol, hit.localRow, cellIsBlank)
        handlers.onMouseEnter(wrapped.event)
        handled = true
      }

      if (handlers.onMouseMove) {
        const wrapped = createMouseEvent(ev, hit.localCol, hit.localRow, cellIsBlank)
        handlers.onMouseMove(wrapped.event)
        handled = true

        if (wrapped.isImmediateStopped() || wrapped.isStopped()) {
          break
        }
      }
    }

    this.hoveredIds = nextHovered

    return handled
  }
}
