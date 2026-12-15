import { PassThrough } from 'node:stream'

import React from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { colorize } from './colorize.js'
import { AlternateScreen } from './components/AlternateScreen.js'
import { Box } from './components/Box.js'
import { Link } from './components/Link.js'
import { Text } from './components/Text.js'
import {
  getActiveRuntime,
  useCursorAdvance,
  useDeclaredCursor,
  useStdout,
  withInkSuspended
} from './hooks.js'
import { projectMonochromeFrame, remapAnsiToMonochrome, setMonochromeCanvas } from './monochrome.js'
import { renderToScreen } from './render-to-screen.js'
import { renderSync } from './root.js'
import { cellAtIndex } from './screen.js'
import { useSelection } from './selection.js'
import { INITIAL_STATE, isXtermJs, parseMultipleKeypresses, parseOscColor } from './terminal.js'
import { InputEvent, type SelectionApi } from './types.js'

afterEach(() => {
  setMonochromeCanvas(null)
  vi.unstubAllEnvs()
})

function makeFakeStreams(cols = 40, rows = 10, isTTY = false) {
  const stdout = Object.assign(new PassThrough(), { columns: cols, isTTY, rows })
  const stdin = Object.assign(new PassThrough(), { isTTY, setRawMode: vi.fn() })
  const stderr = Object.assign(new PassThrough(), { isTTY })
  const chunks: string[] = []
  stdout.on('data', c => {
    chunks.push(c.toString('utf8'))
  })

  return { chunks, stderr, stdin, stdout }
}

describe('@hgnull/ink monochrome and colorize', () => {
  it('remaps chromatic colors onto pure neutral RGB and avoids 39/49 resets when monochrome is active', () => {
    setMonochromeCanvas('dark')
    const darkColored = colorize('hello', '#ff3366', 'foreground')
    expect(darkColored).toMatch(/\x1b\[38;2;(\d+);\1;\1mhello\x1b\[38;2;235;235;235m/)
    expect(darkColored).not.toContain('\x1b[39m')

    setMonochromeCanvas('light')
    const lightBg = colorize('hi', '#2244aa', 'background')
    expect(lightBg).toMatch(/\x1b\[48;2;(\d+);\1;\1mhi\x1b\[48;2;255;255;255m/)
    expect(lightBg).not.toContain('\x1b[49m')

    setMonochromeCanvas(null)
    expect(colorize('raw', '#123456', 'foreground')).toBe('\x1b[38;2;18;52;86mraw\x1b[39m')
  })

  it('remaps raw child ANSI SGR colors, resets, dim, and bold onto neutral RGB', () => {
    const out = remapAnsiToMonochrome(
      '\x1b[31mred\x1b[0m \x1b[38;2;20;200;40mgreen\x1b[39m \x1b[2mdim\x1b[22m',
      'dark'
    )
    expect(out).not.toContain('\x1b[31m')
    expect(out).not.toContain('20;200;40')
    expect(out).not.toContain('\x1b[0m')
    expect(out).not.toContain('\x1b[39m')
    expect(out).not.toContain('\x1b[2m')
    expect(out).toContain('38;2;120;120;120m')
    expect(out).toContain('48;2;0;0;0m')
  })

  it('pads every monochrome frame row to stdout.columns with explicit RGB ground and sanitizes chromatic emojis', () => {
    const darkFrame = projectMonochromeFrame('✅ done ❌ fail ⚠️ warn 💳\n', 'dark', 24)
    expect(darkFrame).toContain('48;2;0;0;0m')
    expect(darkFrame).toContain('✓ done × fail ! warn')
    expect(darkFrame).not.toMatch(/[\u{1F300}-\u{1FAFF}\u2705\u274C\u26A0]/u)

    const lightFrame = projectMonochromeFrame('hi\n', 'light', 10)
    expect(lightFrame).toContain('48;2;255;255;255m')
    expect(lightFrame).toContain('        ')
  })

  it('projects rendered Ink frames with monochrome ground and no dimColor escape leak', () => {
    setMonochromeCanvas('dark')
    const { chunks, stderr, stdin, stdout } = makeFakeStreams(20, 6, false)

    const inst = renderSync(React.createElement(Text, { dimColor: true }, 'muted'), {
      patchConsole: false,
      stderr: stderr as unknown as NodeJS.WriteStream,
      stdin: stdin as unknown as NodeJS.ReadStream,
      stdout: stdout as unknown as NodeJS.WriteStream
    })
    inst.unmount()
    inst.cleanup()

    const combined = chunks.join('')
    expect(combined).toContain('48;2;0;0;0m')
    expect(combined).toContain('38;2;120;120;120m')
    expect(combined).not.toContain('\x1b[2m')
    expect(combined).not.toContain('\x1b[39m')
    expect(combined).not.toContain('\x1b[49m')
  })
})

describe('@hgnull/ink terminal parsing', () => {
  it('parses OSC 10/11 rgb and hex color reports', () => {
    expect(parseOscColor('rgb:ffff/ffff/ffff')).toBe('#ffffff')
    expect(parseOscColor('rgb:0000/0000/0000')).toBe('#000000')
    expect(parseOscColor('#1a2b3c')).toBe('#1a2b3c')
  })

  it('decodes ESC-d, Mode 2031 reports, OSC 11 replies, and SGR mouse events', () => {
    const [keys] = parseMultipleKeypresses(INITIAL_STATE, '\x1bd')
    expect(keys).toHaveLength(1)
    expect(keys[0]!.kind).toBe('key')
    if (keys[0]!.kind === 'key') {
      const ev = new InputEvent(keys[0]!)
      expect(ev.key.meta).toBe(true)
      expect(ev.key.ctrl).toBe(false)
      expect(ev.input).toBe('d')
    }

    const [schemeItems] = parseMultipleKeypresses(INITIAL_STATE, '\x1b[?997;2n\x1b]11;rgb:ffff/ffff/ffff\x07')
    expect(schemeItems).toEqual([
      { kind: 'color-scheme', value: 'light' },
      { kind: 'osc-bg', value: '#ffffff' }
    ])

    const [mouseItems] = parseMultipleKeypresses(
      INITIAL_STATE,
      '\x1b[<0;5;3M\x1b[<32;8;3M\x1b[<0;8;3m'
    )
    expect(mouseItems).toMatchObject([
      { action: 'down', button: 0, col: 4, kind: 'mouse', row: 2 },
      { action: 'drag', button: 0, col: 7, kind: 'mouse', row: 2 },
      { action: 'up', button: 0, col: 7, kind: 'mouse', row: 2 }
    ])
  })

  it('ignores legacy HERMES_DASHBOARD_TUI in isXtermJs()', () => {
    vi.stubEnv('HGNULL_DASHBOARD_TUI', '')
    vi.stubEnv('HERMES_DASHBOARD_TUI', '1')
    vi.stubEnv('TERM_PROGRAM', '')
    expect(isXtermJs()).toBe(false)
  })
})

describe('@hgnull/ink mouse hit-testing, selection, links, cursor, and lifecycle', () => {
  it('dispatches Yoga-hit-tested Box onClick/onMouseDown/Drag/Up and Link onHyperlinkClick', async () => {
    const tick = () => new Promise<void>(resolve => setImmediate(resolve))
    const { stderr, stdin, stdout } = makeFakeStreams(40, 10, false)
    const clicked: Array<{ localCol: number; localRow: number }> = []
    const dragged: Array<{ localCol: number; localRow: number }> = []
    const openedLinks: string[] = []

    const inst = renderSync(
      React.createElement(
        Box,
        { flexDirection: 'column', width: 40 },
        React.createElement(
          Box,
          {
            height: 1,
            onClick: e => clicked.push({ localCol: e.localCol, localRow: e.localRow }),
            onMouseDrag: e => dragged.push({ localCol: e.localCol, localRow: e.localRow }),
            width: 10
          },
          React.createElement(Text, null, 'button')
        ),
        React.createElement(Link, { url: 'https://docs.example.com/ok' }, 'open-link')
      ),
      {
        onHyperlinkClick: url => openedLinks.push(url),
        patchConsole: false,
        stderr: stderr as unknown as NodeJS.WriteStream,
        stdin: stdin as unknown as NodeJS.ReadStream,
        stdout: stdout as unknown as NodeJS.WriteStream
      }
    )

    // Click inside Box at row 0, col 2 (1-based: col=3, row=1)
    stdin.write('\x1b[<0;3;1M\x1b[<0;3;1m')
    await tick()
    expect(clicked).toEqual([{ localCol: 2, localRow: 0 }])

    // Drag starting in Box
    stdin.write('\x1b[<0;2;1M\x1b[<32;6;1M\x1b[<0;6;1m')
    await tick()
    expect(dragged).toEqual([{ localCol: 5, localRow: 0 }])

    // Click on Link on row 1, col 2 (1-based: col=3, row=2)
    stdin.write('\x1b[<0;3;2M\x1b[<0;3;2m')
    await tick()
    expect(openedLinks).toEqual(['https://docs.example.com/ok'])

    inst.unmount()
    inst.cleanup()
    expect(getActiveRuntime()).toBeNull()
  })

  it('supports cell-buffer drag selection and OSC 52 copy', async () => {
    const { chunks, stderr, stdin, stdout } = makeFakeStreams(30, 5, true)
    let api: SelectionApi | null = null

    function Probe() {
      api = useSelection()

      return React.createElement(Text, null, 'hello world')
    }

    const inst = renderSync(React.createElement(Probe), {
      patchConsole: false,
      stderr: stderr as unknown as NodeJS.WriteStream,
      stdin: stdin as unknown as NodeJS.ReadStream,
      stdout: stdout as unknown as NodeJS.WriteStream
    })

    // Drag across "hello" (cols 0..4 on row 0 -> 1-based cols 1..5, row 1)
    stdin.write('\x1b[<0;1;1M\x1b[<32;5;1M\x1b[<0;5;1m')
    await new Promise<void>(resolve => setImmediate(resolve))
    expect(api!.hasSelection()).toBe(true)

    const copied = await api!.copySelection()
    expect(copied).toBe('hello')
    expect(api!.hasSelection()).toBe(false)
    expect(chunks.join('')).toContain(`\x1b]52;c;${Buffer.from('hello').toString('base64')}\x07`)

    inst.unmount()
    inst.cleanup()
  })

  it('exposes context stdout, emits CSI cursor positioning, and restores inline vs alt-screen on runSuspended', async () => {
    const { chunks, stderr, stdin, stdout } = makeFakeStreams(40, 10, true)
    let capturedStdout: NodeJS.WriteStream | undefined
    let advanceFn: ((dx: number, dy?: number) => void) | undefined

    function CursorProbe() {
      const s = useStdout()
      capturedStdout = s.stdout
      const ref = useDeclaredCursor({ active: true, column: 3, line: 1 })
      advanceFn = useCursorAdvance()

      return React.createElement(Box, { ref }, React.createElement(Text, null, 'input'))
    }

    const inst = renderSync(React.createElement(CursorProbe), {
      patchConsole: false,
      stderr: stderr as unknown as NodeJS.WriteStream,
      stdin: stdin as unknown as NodeJS.ReadStream,
      stdout: stdout as unknown as NodeJS.WriteStream
    })

    expect(capturedStdout).toBe(stdout)
    advanceFn!(2, 0)
    expect(chunks.join('')).toContain('\x1b[2;6H')

    // Inline mode suspend/resume must NOT enter alt-screen (?1049h)
    chunks.length = 0
    await withInkSuspended(async () => {})
    const inlineResume = chunks.join('')
    expect(inlineResume).not.toContain('\x1b[?1049h')
    expect(inlineResume).toContain('\x1b[?2004h')
    expect(inlineResume).toContain('\x1b[?1004h')

    inst.unmount()
    inst.cleanup()

    // Alt-screen mode suspend/resume MUST restore alt-screen, paste, focus, and mouse tracking
    const alt = makeFakeStreams(40, 10, true)
    const altInst = renderSync(
      React.createElement(AlternateScreen, { mouseTracking: 'buttons' }, React.createElement(Text, null, 'alt')),
      {
        patchConsole: false,
        stderr: alt.stderr as unknown as NodeJS.WriteStream,
        stdin: alt.stdin as unknown as NodeJS.ReadStream,
        stdout: alt.stdout as unknown as NodeJS.WriteStream
      }
    )
    alt.chunks.length = 0
    await withInkSuspended(async () => {})
    const altResume = alt.chunks.join('')
    expect(altResume).toContain('\x1b[?1049l')
    expect(altResume).toContain('\x1b[?1049h')
    expect(altResume).toContain('\x1b[?2004h')
    expect(altResume).toContain('\x1b[?1004h')
    expect(altResume).toContain('\x1b[?1000h\x1b[?1002h\x1b[?1006h')

    altInst.unmount()
    altInst.cleanup()
  })

  it('renders synchronously via renderSync and strips raw OSC-8 while keeping trusted Link', () => {
    const { chunks, stderr, stdin, stdout } = makeFakeStreams(80, 24, false)

    const inst = renderSync(
      React.createElement(
        Box,
        { flexDirection: 'column' },
        React.createElement(Text, null, 'bad \x1b]8;;https://evil.example/x\x07label\x1b]8;;\x07'),
        React.createElement(Link, { url: 'https://docs.example.com/ok' }, 'trusted')
      ),
      {
        patchConsole: false,
        stderr: stderr as unknown as NodeJS.WriteStream,
        stdin: stdin as unknown as NodeJS.ReadStream,
        stdout: stdout as unknown as NodeJS.WriteStream
      }
    )
    inst.unmount()
    inst.cleanup()

    const output = chunks.join('')
    expect(output).not.toContain('evil.example')
    expect(output).toContain('bad label')
    expect(output).toContain(';https://docs.example.com/ok\x07trusted')
  })

  it('renders to cell screen grid via renderToScreen', () => {
    const view = renderToScreen(React.createElement(Text, null, 'hello'), 20)
    expect(view.height).toBe(1)
    expect(cellAtIndex(view.screen, 0).char).toBe('h')
    expect(cellAtIndex(view.screen, 4).char).toBe('o')
  })
})
