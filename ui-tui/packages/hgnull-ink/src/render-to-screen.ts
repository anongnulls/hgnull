import { PassThrough } from 'node:stream'

import type React from 'react'

import { renderSync } from './root.js'
import { ansiToScreen, type Screen } from './screen.js'

export interface RenderToScreenResult {
  readonly ansi: string
  readonly height: number
  readonly screen: Screen
  readonly width: number
}

export function renderToScreen(node: React.ReactElement, columns = 80): RenderToScreenResult {
  const safeCols = Math.max(1, Math.floor(columns))
  const stdout = Object.assign(new PassThrough(), { columns: safeCols, isTTY: false, rows: 40 })
  const stdin = Object.assign(new PassThrough(), { isTTY: false })
  const stderr = Object.assign(new PassThrough(), { isTTY: false })
  let ansi = ''

  stdout.on('data', chunk => {
    const str = chunk.toString()
    if (str && str !== '\n') {
      ansi = str
    }
  })

  const inst = renderSync(node, {
    patchConsole: false,
    stderr: stderr as unknown as NodeJS.WriteStream,
    stdin: stdin as unknown as NodeJS.ReadStream,
    stdout: stdout as unknown as NodeJS.WriteStream
  })

  inst.unmount()
  inst.cleanup()

  const trimmed = ansi.endsWith('\n') ? ansi.slice(0, -1) : ansi
  const screen = ansiToScreen(trimmed, safeCols)

  return {
    ansi: trimmed,
    height: screen.height,
    screen,
    width: screen.width
  }
}
