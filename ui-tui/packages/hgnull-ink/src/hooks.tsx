import { EventEmitter } from 'node:events'

import { type DOMElement, useApp as useInkApp, useStdin as useInkStdin } from 'ink'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useSyncExternalStore
} from 'react'

import { InteractionRegistry } from './interaction.js'
import type {
  InputEvent,
  InputHandler,
  MouseTrackingMode,
  RunExternalProcess,
  TerminalTitlePair
} from './types.js'

export interface DeclaredCursorSpec {
  readonly element: DOMElement | null
  readonly line: number
  readonly column: number
  readonly active: boolean
}

export interface HgnullInkRuntimeContextValue {
  readonly stdin: NodeJS.ReadStream
  readonly stdout: NodeJS.WriteStream
  readonly stderr: NodeJS.WriteStream
  readonly exitOnCtrlC: boolean
  readonly inputEmitter: EventEmitter
  readonly interactions: InteractionRegistry
  readonly setRawMode: (value: boolean) => void
  readonly isRawModeSupported: boolean
  readonly getFocus: () => boolean
  readonly subscribeFocus: (cb: () => void) => () => void
  readonly runSuspended: (run: RunExternalProcess) => Promise<void>
  readonly setAltScreenActive: (active: boolean) => void
  readonly setMouseTrackingMode: (mode: MouseTrackingMode) => void
  readonly setDeclaredCursor: (id: symbol, spec: DeclaredCursorSpec | null) => void
  readonly advanceDeclaredCursor: (dx: number, dy?: number) => void
}

const fallbackInputEmitter = new EventEmitter()
const fallbackInteractions = new InteractionRegistry()

const fallbackRuntime: HgnullInkRuntimeContextValue = {
  advanceDeclaredCursor: () => {},
  exitOnCtrlC: false,
  getFocus: () => true,
  inputEmitter: fallbackInputEmitter,
  interactions: fallbackInteractions,
  isRawModeSupported: false,
  runSuspended: async run => {
    await run()
  },
  setAltScreenActive: () => {},
  setDeclaredCursor: () => {},
  setMouseTrackingMode: () => {},
  setRawMode: () => {},
  stderr: process.stderr,
  stdin: process.stdin,
  stdout: process.stdout,
  subscribeFocus: () => () => {}
}

export const HgnullInkRuntimeContext = createContext<HgnullInkRuntimeContextValue | null>(null)

let activeRuntimeRef: HgnullInkRuntimeContextValue | null = null

export function setActiveRuntime(rt: HgnullInkRuntimeContextValue | null): void {
  activeRuntimeRef = rt
}

export function getActiveRuntime(): HgnullInkRuntimeContextValue | null {
  return activeRuntimeRef
}

export function useApp(): { readonly exit: (error?: Error) => void } {
  const app = useInkApp()

  return {
    exit: (error?: Error) => {
      app.exit(error)
    }
  }
}

export function useStdout(): {
  readonly stdout: NodeJS.WriteStream
  readonly write: (data: string) => boolean
} {
  const ctx = useContext(HgnullInkRuntimeContext)
  const target = ctx?.stdout ?? process.stdout

  const write = useCallback(
    (data: string): boolean => {
      try {
        return Boolean(target.write(data))
      } catch {
        return false
      }
    },
    [target]
  )

  return { stdout: target, write }
}

export function useStdin(): {
  readonly stdin: NodeJS.ReadStream
  readonly setRawMode: (value: boolean) => void
  readonly isRawModeSupported: boolean
  readonly exitOnCtrlC: boolean
  readonly inputEmitter: EventEmitter
  readonly querier: unknown
} {
  const ctx = useContext(HgnullInkRuntimeContext)
  const inkStdin = useInkStdin()

  if (ctx) {
    return {
      exitOnCtrlC: ctx.exitOnCtrlC,
      inputEmitter: ctx.inputEmitter,
      isRawModeSupported: ctx.isRawModeSupported,
      querier: null,
      setRawMode: ctx.setRawMode,
      stdin: ctx.stdin
    }
  }

  return {
    exitOnCtrlC: false,
    inputEmitter: fallbackInputEmitter,
    isRawModeSupported: Boolean(inkStdin?.isRawModeSupported),
    querier: null,
    setRawMode: inkStdin?.setRawMode ?? (() => {}),
    stdin: (inkStdin?.stdin ?? process.stdin) as NodeJS.ReadStream
  }
}

export function useInput(handler: InputHandler, options?: { readonly isActive?: boolean }): void {
  const isActive = options?.isActive ?? true
  const { inputEmitter, isRawModeSupported, setRawMode } = useStdin()
  const handlerRef = useRef(handler)

  handlerRef.current = handler

  useEffect(() => {
    if (!isActive) {
      return
    }

    if (isRawModeSupported) {
      try {
        setRawMode(true)
      } catch {
        // Ignore raw mode errors on non-TTY or mocked streams.
      }
    }

    const onEvent = (event: InputEvent) => {
      handlerRef.current(event.input, event.key, event)
    }

    inputEmitter.on('hgnull:keypress', onEvent)

    return () => {
      inputEmitter.off('hgnull:keypress', onEvent)
    }
  }, [inputEmitter, isActive, isRawModeSupported, setRawMode])
}

export function useTerminalFocus(): boolean {
  const ctx = useContext(HgnullInkRuntimeContext) ?? fallbackRuntime

  return useSyncExternalStore(ctx.subscribeFocus, ctx.getFocus, ctx.getFocus)
}

function sanitizeTitle(raw: string): string {
  // Strip control bytes so titles cannot inject terminal escape sequences.
  // oxlint-disable-next-line no-control-regex
  return raw.replace(/[\x00-\x1f\x7f\u0080-\u009f]/g, ' ').trim()
}

export function useTerminalTitle(title: string | TerminalTitlePair | null): void {
  const { stdout } = useStdout()

  useEffect(() => {
    if (!stdout?.isTTY || title === null) {
      return
    }

    try {
      if (typeof title === 'string') {
        const clean = sanitizeTitle(title)
        stdout.write(`\x1b]0;${clean}\x07`)
      } else {
        if (title.tab !== undefined) {
          stdout.write(`\x1b]1;${sanitizeTitle(title.tab)}\x07`)
        }

        if (title.window !== undefined) {
          stdout.write(`\x1b]2;${sanitizeTitle(title.window)}\x07`)
        }
      }
    } catch {
      // Ignore write failures on closed TTY streams.
    }
  }, [stdout, typeof title === 'string' ? title : title ? `${title.tab ?? ''}\0${title.window ?? ''}` : null])
}

export function useExternalProcess(): (run: RunExternalProcess) => Promise<void> {
  const ctx = useContext(HgnullInkRuntimeContext)

  return useCallback(
    async (run: RunExternalProcess) => {
      const target = ctx ?? activeRuntimeRef

      if (target) {
        await target.runSuspended(run)
      } else {
        await run()
      }
    },
    [ctx]
  )
}

export async function withInkSuspended(run: RunExternalProcess): Promise<void> {
  if (activeRuntimeRef) {
    await activeRuntimeRef.runSuspended(run)

    return
  }

  await run()
}

export function useDeclaredCursor(args: {
  readonly line: number
  readonly column: number
  readonly active: boolean
}): (el: unknown) => void {
  const ctx = useContext(HgnullInkRuntimeContext)
  const idRef = useRef<symbol | null>(null)
  const elRef = useRef<DOMElement | null>(null)
  const specRef = useRef(args)

  specRef.current = args

  if (!idRef.current) {
    idRef.current = Symbol('declared-cursor')
  }

  useLayoutEffect(() => {
    const id = idRef.current!

    if (!ctx) {
      return
    }

    if (args.active) {
      ctx.setDeclaredCursor(id, {
        active: true,
        column: args.column,
        element: elRef.current,
        line: args.line
      })
    } else {
      ctx.setDeclaredCursor(id, null)
    }

    return () => {
      ctx.setDeclaredCursor(id, null)
    }
  }, [ctx, args.active, args.column, args.line])

  return useCallback(
    (el: unknown) => {
      const dom = (el ?? null) as DOMElement | null
      elRef.current = dom

      if (!ctx || !idRef.current) {
        return
      }

      if (specRef.current.active && dom) {
        ctx.setDeclaredCursor(idRef.current, {
          active: true,
          column: specRef.current.column,
          element: dom,
          line: specRef.current.line
        })
      } else if (!dom) {
        ctx.setDeclaredCursor(idRef.current, null)
      }
    },
    [ctx]
  )
}

export function useCursorAdvance(): (dx: number, dy?: number) => void {
  const ctx = useContext(HgnullInkRuntimeContext)

  return useCallback(
    (dx: number, dy = 0) => {
      ctx?.advanceDeclaredCursor(dx, dy)
    },
    [ctx]
  )
}
