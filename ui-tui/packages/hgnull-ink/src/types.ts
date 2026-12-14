import type * as React from 'react'

export type MouseTrackingMode = 'off' | 'wheel' | 'buttons' | 'all'

export type MonochromeMode = 'dark' | 'light' | null

export type Key = {
  readonly ctrl: boolean
  readonly meta: boolean
  readonly super: boolean
  readonly shift: boolean
  readonly alt: boolean
  readonly upArrow: boolean
  readonly downArrow: boolean
  readonly leftArrow: boolean
  readonly rightArrow: boolean
  readonly return: boolean
  readonly backspace: boolean
  readonly delete: boolean
  readonly escape: boolean
  readonly tab: boolean
  readonly pageUp: boolean
  readonly pageDown: boolean
  readonly wheelUp: boolean
  readonly wheelDown: boolean
  readonly home: boolean
  readonly end: boolean
  readonly [key: string]: boolean
}

export interface KeypressData {
  readonly kind: 'key'
  readonly input: string
  readonly name?: string
  readonly raw?: string
  readonly ctrl?: boolean
  readonly meta?: boolean
  readonly super?: boolean
  readonly shift?: boolean
  readonly alt?: boolean
  readonly isPasted?: boolean
  readonly isControlChord?: boolean
  readonly wheelUp?: boolean
  readonly wheelDown?: boolean
}

export class InputEvent {
  readonly input: string
  readonly isControlChord: boolean
  readonly key: Key
  readonly keypress: { readonly isPasted?: boolean; readonly name?: string; readonly raw?: string }

  constructor(data: KeypressData) {
    const name = data.name ?? ''
    const ctrl = Boolean(data.ctrl)
    const meta = Boolean(data.meta)
    const alt = Boolean(data.alt ?? data.meta)
    const superKey = Boolean(data.super)
    const shift = Boolean(data.shift)

    this.input = data.input
    this.isControlChord = Boolean(data.isControlChord)
    this.keypress = {
      isPasted: data.isPasted,
      name: data.name,
      raw: data.raw
    }
    this.key = {
      alt,
      backspace: name === 'backspace',
      ctrl,
      delete: name === 'delete',
      downArrow: name === 'down',
      end: name === 'end',
      escape: name === 'escape',
      home: name === 'home',
      leftArrow: name === 'left',
      meta,
      pageDown: name === 'pageDown',
      pageUp: name === 'pageUp',
      return: name === 'return',
      rightArrow: name === 'right',
      shift,
      super: superKey,
      tab: name === 'tab',
      upArrow: name === 'up',
      wheelDown: Boolean(data.wheelDown) || name === 'wheelDown',
      wheelUp: Boolean(data.wheelUp) || name === 'wheelUp'
    }
  }
}

export type InputHandler = (input: string, key: Key, event: InputEvent) => void

export type FrameEvent = {
  readonly durationMs: number
  readonly phases?: {
    readonly renderer: number
    readonly diff: number
    readonly optimize: number
    readonly write: number
    readonly patches: number
    readonly optimizedPatches: number
    readonly writeBytes: number
    readonly backpressure: boolean
    readonly prevFrameDrainMs: number
    readonly yoga: number
    readonly commit: number
    readonly yogaVisited: number
    readonly yogaMeasured: number
    readonly yogaCacheHits: number
    readonly yogaLive: number
  }
  readonly flickers: ReadonlyArray<{
    readonly desiredHeight: number
    readonly availableHeight: number
    readonly reason: 'resize' | 'offscreen' | 'clear'
  }>
}

export type RenderOptions = {
  readonly stdin?: NodeJS.ReadStream
  readonly stdout?: NodeJS.WriteStream
  readonly stderr?: NodeJS.WriteStream
  readonly exitOnCtrlC?: boolean
  readonly patchConsole?: boolean
  readonly beforeFirstFrame?: Promise<void>
  readonly onFrame?: (event: FrameEvent) => void
  readonly onHyperlinkClick?: (url: string) => void
}

export type Instance = {
  readonly rerender: (node: React.ReactNode) => void
  readonly unmount: () => void
  readonly waitUntilExit: () => Promise<void>
  readonly cleanup: () => void
}

export type ScrollBoxHandle = {
  readonly adjustScrollTop: (dy: number) => void
  readonly scrollTo: (y: number) => void
  readonly scrollBy: (dy: number) => void
  readonly scrollToElement: (el: unknown, offset?: number) => void
  readonly scrollToBottom: () => void
  readonly getScrollTop: () => number
  readonly getPendingDelta: () => number
  readonly getScrollHeight: () => number
  readonly getFreshScrollHeight: () => number
  readonly getViewportHeight: () => number
  readonly getViewportTop: () => number
  readonly getLastManualScrollAt: () => number
  readonly isSticky: () => boolean
  readonly subscribe: (listener: () => void) => () => void
  readonly setClampBounds: (min: number | undefined, max: number | undefined) => void
}

export type ScrollFastPathStats = {
  captured: number
  taken: number
  declined: {
    noPrevScreen: number
    heightDeltaMismatch: number
    other: number
  }
  lastDeclineReason?: string
  lastHeightDelta?: number
  lastHintDelta?: number
  lastScrollHeight?: number
  lastPrevHeight?: number
}

export type EvictLevel = 'all' | 'half'

export type InkCacheSizes = {
  readonly lineWidth: number
  readonly slice: number
  readonly width: number
  readonly wrap: number
}

export type RunExternalProcess = () => Promise<void>

export interface TerminalTitlePair {
  tab?: string
  window?: string
}

export interface SelectionApi {
  readonly copySelection: () => Promise<string>
  readonly copySelectionNoClear: () => Promise<string>
  readonly clearSelection: () => void
  readonly hasSelection: () => boolean
  readonly getState: () => unknown
  readonly version: () => number
  readonly subscribe: (cb: () => void) => () => void
  readonly shiftAnchor: (dRow: number, minRow: number, maxRow: number) => void
  readonly shiftSelection: (dRow: number, minRow: number, maxRow: number) => void
  readonly moveFocus: (move: unknown) => void
  readonly captureScrolledRows: (firstRow: number, lastRow: number, side: 'above' | 'below') => void
  readonly setSelectionBgColor: (color: string) => void
}
