import { EventEmitter } from 'node:events'
import { PassThrough, Stream } from 'node:stream'

import { render as inkRender } from 'ink'
import React, { useEffect, useState } from 'react'

import { MOUSE_OFF_SEQ, mouseTrackingEnableSeq } from './components/AlternateScreen.js'
import {
  type DeclaredCursorSpec,
  getActiveRuntime,
  HgnullInkRuntimeContext,
  type HgnullInkRuntimeContextValue,
  setActiveRuntime
} from './hooks.js'
import { computeElementBounds, InteractionRegistry } from './interaction.js'
import { getMonochromeCanvas, projectMonochromeFrame, subscribeMonochromeCanvas } from './monochrome.js'
import { ansiToScreen, type Screen } from './screen.js'
import { SelectionContext, SelectionStore } from './selection.js'
import {
  INITIAL_STATE,
  keypressToInputEvent,
  markTerminalColorQuerySent,
  notifyTerminalBackground,
  notifyTerminalColorScheme,
  notifyTerminalForeground,
  parseMultipleKeypresses,
  probeTerminalColors
} from './terminal.js'
import type { Instance, MouseTrackingMode, RenderOptions, RunExternalProcess } from './types.js'

interface MountedHandle {
  readonly redraw: () => void
  readonly stdout: NodeJS.WriteStream
}

const mountedByStdout = new WeakMap<NodeJS.WriteStream, MountedHandle>()

function normalizeOptions(options?: NodeJS.WriteStream | RenderOptions): RenderOptions {
  if (!options) {
    return {}
  }

  if (options instanceof Stream) {
    return { stdout: options as NodeJS.WriteStream }
  }

  return options
}

function DeferredMountGate({
  beforeFirstFrame,
  children,
  redrawSignal
}: {
  readonly beforeFirstFrame?: Promise<void>
  readonly children?: React.ReactNode
  readonly redrawSignal: number
}): React.ReactNode {
  const [ready, setReady] = useState(!beforeFirstFrame)

  useEffect(() => {
    if (!beforeFirstFrame || ready) {
      return
    }

    let cancelled = false

    void beforeFirstFrame.finally(() => {
      if (!cancelled) {
        setReady(true)
      }
    })

    return () => {
      cancelled = true
    }
  }, [beforeFirstFrame, ready])

  void redrawSignal

  return ready ? children : null
}

function mountInternal(
  node: React.ReactNode,
  rawOptions: NodeJS.WriteStream | RenderOptions | undefined,
  synchronous: boolean
): Instance {
  const opts = normalizeOptions(rawOptions)
  const stdout = opts.stdout ?? process.stdout
  const stdin = opts.stdin ?? process.stdin
  const stderr = opts.stderr ?? process.stderr
  const exitOnCtrlC = opts.exitOnCtrlC ?? false
  const patchConsole = opts.patchConsole ?? !synchronous

  const inputEmitter = new EventEmitter()
  inputEmitter.setMaxListeners(100)

  const selectionStore = new SelectionStore()
  selectionStore.attachStdout(stdout)
  const interactions = new InteractionRegistry()

  let lastScreen: Screen | null = null
  let altScreenActive = false
  let activeMouseTracking: MouseTrackingMode = 'off'

  const declaredCursors = new Map<symbol, DeclaredCursorSpec>()
  let cursorAdvanceDx = 0
  let cursorAdvanceDy = 0

  const getActiveCursorPosition = (): { row: number; col: number } | null => {
    let activeSpec: DeclaredCursorSpec | null = null

    for (const spec of declaredCursors.values()) {
      if (spec.active) {
        activeSpec = spec
      }
    }

    if (!activeSpec) {
      return null
    }

    const bounds = computeElementBounds(activeSpec.element)
    const baseTop = bounds ? bounds.top : 0
    const baseLeft = bounds ? bounds.left : 0
    const maxRows = stdout.rows && stdout.rows > 0 ? stdout.rows : 24
    const maxCols = stdout.columns && stdout.columns > 0 ? stdout.columns : 80
    const row = Math.max(0, Math.min(maxRows - 1, baseTop + activeSpec.line + cursorAdvanceDy))
    const col = Math.max(0, Math.min(maxCols - 1, baseLeft + activeSpec.column + cursorAdvanceDx))

    return { col, row }
  }

  const writeDeclaredCursor = () => {
    if (!stdout.isTTY) {
      return
    }

    const pos = getActiveCursorPosition()

    if (!pos) {
      return
    }

    try {
      stdout.write(`\x1b[${pos.row + 1};${pos.col + 1}H`)
    } catch {
      // Ignore write failures on closed TTY streams.
    }
  }

  let focused = true
  const focusListeners = new Set<() => void>()

  const isRawModeSupported = Boolean(stdin.isTTY && typeof stdin.setRawMode === 'function')
  let rawModeEnabled = false

  const setRawMode = (value: boolean) => {
    if (!isRawModeSupported) {
      return
    }

    try {
      stdin.setRawMode(value)
      rawModeEnabled = value
    } catch {
      // Ignore raw mode errors on mocked streams.
    }
  }

  let parserState = INITIAL_STATE
  let suspended = false

  const onStdinData = (chunk: Buffer | string) => {
    if (suspended) {
      return
    }

    const text = typeof chunk === 'string' ? chunk : chunk.toString('utf8')

    if (!text) {
      return
    }

    inputEmitter.emit('input', text)
    const [items, nextState] = parseMultipleKeypresses(parserState, text)
    parserState = nextState

    let emittedInput = false

    for (const item of items) {
      if (item.kind === 'osc-bg') {
        notifyTerminalBackground(item.value)
      } else if (item.kind === 'osc-fg') {
        notifyTerminalForeground(item.value)
      } else if (item.kind === 'color-scheme') {
        notifyTerminalColorScheme(item.value === 'light' ? 'light' : 'dark')
      } else if (item.kind === 'focus') {
        const nextFocus = item.value === 'in'

        if (nextFocus !== focused) {
          focused = nextFocus
          emittedInput = true

          for (const cb of focusListeners) {
            cb()
          }
        }
      } else if (item.kind === 'mouse') {
        const didHandle = interactions.dispatchMouse(item, {
          onHyperlinkClick: opts.onHyperlinkClick,
          screen: lastScreen,
          selection: selectionStore
        })

        if (didHandle) {
          emittedInput = true
        }
      } else if (item.kind === 'key') {
        const event = keypressToInputEvent(item)

        if (exitOnCtrlC && event.key.ctrl && event.input === 'c') {
          instance.unmount()

          return
        }

        emittedInput = true
        inputEmitter.emit('hgnull:keypress', event)
      }
    }

    if (synchronous && emittedInput && !tornDown) {
      inkInstance.rerender(wrapTree(currentNode, redrawSeq))
    }
  }

  const useReadable = typeof stdin.read === 'function'
  const onStdinReadable = () => {
    if (suspended) {
      return
    }

    let chunk: Buffer | string | null

    while ((chunk = stdin.read() as Buffer | string | null) !== null) {
      onStdinData(chunk)
    }
  }

  const attachStdin = () => {
    if (useReadable) {
      stdin.on('readable', onStdinReadable)
    } else {
      stdin.on('data', onStdinData)
    }
  }

  const detachStdin = () => {
    if (useReadable) {
      stdin.off('readable', onStdinReadable)
    } else {
      stdin.off('data', onStdinData)
    }
  }

  attachStdin()

  if (!synchronous && stdout.isTTY) {
    probeTerminalColors(stdout)
  } else {
    markTerminalColorQuerySent()
  }

  let currentNode = node
  let redrawSeq = 0

  const runSuspended = async (run: RunExternalProcess): Promise<void> => {
    const prevRaw = rawModeEnabled
    const wasAltScreen = altScreenActive
    const prevMouseTracking = activeMouseTracking

    suspended = true
    detachStdin()

    if (prevRaw) {
      setRawMode(false)
    }

    if (stdout.isTTY) {
      try {
        const leaveAlt = wasAltScreen ? '\x1b[?1049l' : ''
        stdout.write(`${MOUSE_OFF_SEQ}\x1b[?1004l\x1b[?2004l${leaveAlt}\x1b[?25h`)
      } catch {
        // Ignore stream errors during suspend.
      }
    }

    try {
      await run()
    } finally {
      suspended = false
      attachStdin()

      if (prevRaw) {
        setRawMode(true)
      }

      if (stdout.isTTY) {
        try {
          const enterAlt = wasAltScreen ? '\x1b[?1049h' : ''
          const mouseSeq = mouseTrackingEnableSeq(prevMouseTracking)
          stdout.write(`${enterAlt}\x1b[?2004h\x1b[?1004h${mouseSeq}`)
        } catch {
          // Ignore stream errors on resume.
        }
      }

      redraw()
    }
  }

  const runtimeValue: HgnullInkRuntimeContextValue = {
    advanceDeclaredCursor: (dx: number, dy = 0) => {
      cursorAdvanceDx += dx
      cursorAdvanceDy += dy
      writeDeclaredCursor()
    },
    exitOnCtrlC,
    getFocus: () => focused,
    inputEmitter,
    interactions,
    isRawModeSupported,
    runSuspended,
    setAltScreenActive: (active: boolean) => {
      altScreenActive = active
    },
    setDeclaredCursor: (id: symbol, spec: DeclaredCursorSpec | null) => {
      if (spec) {
        declaredCursors.set(id, spec)
      } else {
        declaredCursors.delete(id)
      }

      cursorAdvanceDx = 0
      cursorAdvanceDy = 0
      writeDeclaredCursor()
    },
    setMouseTrackingMode: (mode: MouseTrackingMode) => {
      activeMouseTracking = mode
    },
    setRawMode,
    stderr,
    stdin,
    stdout,
    subscribeFocus: cb => {
      focusListeners.add(cb)

      return () => {
        focusListeners.delete(cb)
      }
    }
  }

  setActiveRuntime(runtimeValue)

  const wrapTree = (inner: React.ReactNode, seq: number): React.ReactElement =>
    React.createElement(
      HgnullInkRuntimeContext.Provider,
      { value: runtimeValue },
      React.createElement(
        SelectionContext.Provider,
        { value: selectionStore },
        synchronous || !opts.beforeFirstFrame
          ? React.createElement(React.Fragment, { key: seq }, inner)
          : React.createElement(
              DeferredMountGate,
              { beforeFirstFrame: opts.beforeFirstFrame, redrawSignal: seq },
              inner
            )
      )
    )

  // Give Ink a private dummy stdin so Ink's internal App component never reads
  // from or races with our own stdin parser on `opts.stdin`.
  const dummyStdin = Object.assign(new PassThrough(), {
    isTTY: false,
    ref: () => {},
    setRawMode: () => {},
    unref: () => {}
  }) as unknown as NodeJS.ReadStream

  // During synchronous renders, avoid emitting empty "" chunks for null trees
  // and flush pending passive effects in a microtask after each commit so
  // React 19 LegacyRoot effects settle before the caller's next setImmediate tick.
  let tornDown = false
  let flushingPassive = false
  let passiveFlushScheduled = false
  let lastSyncChunk: string | null = null
  let inkInstanceRef: ReturnType<typeof inkRender> | null = null

  const schedulePassiveFlush = () => {
    if (!synchronous || tornDown || flushingPassive || passiveFlushScheduled) {
      return
    }

    passiveFlushScheduled = true
    queueMicrotask(() => {
      passiveFlushScheduled = false

      if (tornDown || flushingPassive || !inkInstanceRef) {
        return
      }

      flushingPassive = true

      try {
        inkInstanceRef.rerender(wrapTree(currentNode, redrawSeq))
      } finally {
        flushingPassive = false
      }
    })
  }

  const inkStdout = new Proxy(stdout, {
    get(target, prop, receiver) {
      if (prop === 'write') {
        return (chunk: unknown, ...args: unknown[]) => {
          if (chunk === '' || (Buffer.isBuffer(chunk) && chunk.length === 0)) {
            if (synchronous) {
              schedulePassiveFlush()
            }

            return true
          }

          const rawText =
            typeof chunk === 'string'
              ? chunk
              : Buffer.isBuffer(chunk)
                ? chunk.toString('utf8')
                : null

          if (synchronous && flushingPassive && rawText !== null && rawText === lastSyncChunk) {
            return true
          }

          let outChunk: unknown = chunk

          if (rawText !== null) {
            const cols = target.columns && target.columns > 0 ? target.columns : 80
            const trimmed = rawText.endsWith('\n') ? rawText.slice(0, -1) : rawText
            lastScreen = ansiToScreen(trimmed, cols)
            selectionStore.updateScreen(lastScreen)

            const monoMode = getMonochromeCanvas()

            if (monoMode) {
              outChunk = projectMonochromeFrame(rawText, monoMode, cols)
            }

            if (synchronous) {
              lastSyncChunk = rawText
              schedulePassiveFlush()
            }
          }

          const ok = (target.write as (...a: unknown[]) => boolean).call(target, outChunk, ...args)

          if (rawText !== null && target.isTTY) {
            writeDeclaredCursor()
          }

          return ok
        }
      }

      const val = Reflect.get(target, prop, receiver)

      return typeof val === 'function' ? val.bind(target) : val
    }
  })

  const startedAt = performance.now()
  const inkInstance = inkRender(wrapTree(currentNode, redrawSeq), {
    concurrent: false,
    debug: synchronous,
    exitOnCtrlC: false,
    maxFps: synchronous ? 1000 : 30,
    patchConsole,
    stderr,
    stdin: dummyStdin,
    stdout: inkStdout
  })
  inkInstanceRef = inkInstance

  if (opts.onFrame) {
    opts.onFrame({
      durationMs: Math.max(0, performance.now() - startedAt),
      flickers: []
    })
  }

  const redraw = () => {
    if (tornDown) {
      return
    }

    if (stdout.isTTY && altScreenActive) {
      try {
        stdout.write('\x1b[2J\x1b[H')
      } catch {
        // Ignore stream errors.
      }
    }

    redrawSeq += 1
    inkInstance.clear?.()
    inkInstance.rerender(wrapTree(currentNode, redrawSeq))
  }

  const unsubscribeMono = subscribeMonochromeCanvas(() => {
    if (!tornDown && !synchronous) {
      redraw()
    }
  })

  const handle: MountedHandle = { redraw, stdout }
  mountedByStdout.set(stdout, handle)

  const cleanupStreams = () => {
    if (tornDown) {
      return
    }

    tornDown = true
    unsubscribeMono()
    detachStdin()
    selectionStore.attachStdout(null)

    if (rawModeEnabled) {
      setRawMode(false)
    }

    if (getActiveRuntime() === runtimeValue) {
      setActiveRuntime(null)
    }

    if (mountedByStdout.get(stdout) === handle) {
      mountedByStdout.delete(stdout)
    }
  }

  const instance: Instance = {
    cleanup() {
      cleanupStreams()
      inkInstance.cleanup()
    },
    rerender(nextNode: React.ReactNode) {
      if (tornDown) {
        return
      }

      const t0 = performance.now()
      currentNode = nextNode
      inkInstance.rerender(wrapTree(currentNode, redrawSeq))

      if (opts.onFrame) {
        opts.onFrame({
          durationMs: Math.max(0, performance.now() - t0),
          flickers: []
        })
      }
    },
    unmount() {
      cleanupStreams()
      inkInstance.unmount()
    },
    waitUntilExit() {
      return inkInstance.waitUntilExit().then(() => undefined)
    }
  }

  return instance
}

export function render(node: React.ReactNode, options?: NodeJS.WriteStream | RenderOptions): Instance {
  return mountInternal(node, options, false)
}

export function renderSync(node: React.ReactNode, options?: NodeJS.WriteStream | RenderOptions): Instance {
  return mountInternal(node, options, true)
}

export function forceRedraw(stdout: NodeJS.WriteStream = process.stdout): boolean {
  const handle = mountedByStdout.get(stdout)

  if (!handle) {
    return false
  }

  handle.redraw()

  return true
}
