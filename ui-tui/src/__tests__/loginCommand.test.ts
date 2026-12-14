import { beforeEach, describe, expect, it, vi } from 'vitest'

const runExternalSetupMock = vi.fn().mockResolvedValue(undefined)

vi.mock('../app/setupHandoff.js', () => ({
  runExternalSetup: (...args: unknown[]) => runExternalSetupMock(...args)
}))

import { createSlashHandler } from '../app/createSlashHandler.js'
import { findSlashCommand } from '../app/slash/registry.js'

function makeCtx() {
  const request = vi.fn().mockResolvedValue({})

  return {
    composer: {
      attachClipboardImage: vi.fn(),
      enqueue: vi.fn(),
      hasSelection: false,
      openEditor: vi.fn(),
      queueRef: { current: [] },
      selection: { copySelection: vi.fn() },
      setInput: vi.fn()
    },
    gateway: {
      gw: { isCanonical: true, request },
      rpc: vi.fn().mockResolvedValue({})
    },
    local: {
      catalog: null,
      getHistoryItems: () => [],
      getLastUserMsg: () => undefined
    },
    session: {
      die: vi.fn(),
      dieWithCode: vi.fn(),
      guardBusySessionSwitch: () => false,
      newLiveSession: vi.fn(),
      newSession: vi.fn()
    },
    slashFlightRef: { current: 0 },
    transcript: {
      page: vi.fn(),
      panel: vi.fn(),
      send: vi.fn(),
      setHistoryItems: vi.fn(),
      sys: vi.fn(),
      trimLastExchange: (items: unknown[]) => items
    }
  }
}

describe('/login slash command in ui-tui', () => {
  beforeEach(() => {
    runExternalSetupMock.mockClear()
  })

  it('registers /login locally so it never falls through to slash.exec', () => {
    const cmd = findSlashCommand('login')
    expect(cmd).toBeDefined()
    expect(cmd!.name).toBe('login')
    expect(cmd!.help?.toLowerCase() ?? '').not.toContain('nous')
  })

  it('launches `hgnull model` on bare /login', () => {
    const ctx = makeCtx()
    const handle = createSlashHandler(ctx as never)

    expect(handle('/login')).toBe(true)
    expect(ctx.gateway.gw.request).not.toHaveBeenCalled()
    expect(runExternalSetupMock).toHaveBeenCalledTimes(1)
    expect(runExternalSetupMock).toHaveBeenCalledWith(
      expect.objectContaining({
        args: ['model']
      })
    )
  })

  it('launches `hgnull auth add <provider>` when /login receives a provider arg', () => {
    const ctx = makeCtx()
    const handle = createSlashHandler(ctx as never)

    expect(handle('/login openai-codex')).toBe(true)
    expect(ctx.gateway.gw.request).not.toHaveBeenCalled()
    expect(runExternalSetupMock).toHaveBeenCalledWith(
      expect.objectContaining({
        args: ['auth', 'add', 'openai-codex']
      })
    )
  })
})
