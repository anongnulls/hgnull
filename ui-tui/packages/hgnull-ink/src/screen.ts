import { stringWidth } from './width.js'

export interface ScreenCell {
  readonly char: string
  readonly width: number
  readonly styleId: number
}

export interface HyperlinkRegion {
  readonly row: number
  readonly startCol: number
  readonly endCol: number
  readonly url: string
}

export interface Screen {
  readonly width: number
  readonly height: number
  readonly cells: readonly ScreenCell[]
  readonly links?: readonly HyperlinkRegion[]
}

const EMPTY_CELL: ScreenCell = { char: ' ', styleId: 0, width: 1 }

// Match OSC sequences (including OSC-8 hyperlinks).
// oxlint-disable-next-line no-control-regex
const OSC_TOKEN_RE = /^\x1b\]([\s\S]*?)(?:\x07|\x1b\\)/

// Match CSI escape sequences (SGR and cursor/erase controls).
// oxlint-disable-next-line no-control-regex
const CSI_TOKEN_RE = /^\x1b\[([0-9;:?<>]*)([@-~])/

function updateBgStyle(params: string, hasBg: boolean): boolean {
  if (!params) {
    return false
  }

  const parts = params.split(';').map(s => Number(s.split(':')[0]))
  let next = hasBg

  for (let i = 0; i < parts.length; i++) {
    const code = parts[i]!

    if (code === 0 || code === 49) {
      next = false
    } else if ((code >= 40 && code <= 47) || (code >= 100 && code <= 107)) {
      next = true
    } else if (code === 48) {
      next = true
      const sub = parts[i + 1]
      i += sub === 5 ? 2 : sub === 2 ? 4 : 0
    } else if (code === 38 || code === 58) {
      const sub = parts[i + 1]
      i += sub === 5 ? 2 : sub === 2 ? 4 : 0
    }
  }

  return next
}

export function ansiToScreen(ansiText: string, width: number): Screen {
  const safeWidth = Math.max(1, Math.floor(width))
  const lines = ansiText ? ansiText.split('\n') : ['']
  const height = lines.length
  const cells: ScreenCell[] = new Array(safeWidth * height).fill(EMPTY_CELL)
  const links: HyperlinkRegion[] = []

  let hasBg = false
  let activeLinkUrl: string | null = null
  let activeLinkStartCol = 0

  for (let row = 0; row < height; row++) {
    const line = lines[row] ?? ''
    let col = 0
    let idx = 0

    if (activeLinkUrl) {
      activeLinkStartCol = 0
    }

    while (idx < line.length) {
      if (line[idx] === '\x1b') {
        const rest = line.slice(idx)
        const oscMatch = OSC_TOKEN_RE.exec(rest)

        if (oscMatch) {
          const payload = oscMatch[1] ?? ''

          if (payload.startsWith('8;')) {
            const sep = payload.indexOf(';', 2)
            const url = sep !== -1 ? payload.slice(sep + 1) : ''

            if (activeLinkUrl && col > activeLinkStartCol) {
              links.push({
                endCol: col,
                row,
                startCol: activeLinkStartCol,
                url: activeLinkUrl
              })
            }

            if (url) {
              activeLinkUrl = url
              activeLinkStartCol = col
            } else {
              activeLinkUrl = null
            }
          }

          idx += oscMatch[0].length
          continue
        }

        const csiMatch = CSI_TOKEN_RE.exec(rest)

        if (csiMatch) {
          if (csiMatch[2] === 'm') {
            hasBg = updateBgStyle(csiMatch[1] ?? '', hasBg)
          }

          idx += csiMatch[0].length
          continue
        }

        idx += 1
        continue
      }

      const cp = line.codePointAt(idx)!
      const chLen = cp > 0xffff ? 2 : 1
      const ch = line.slice(idx, idx + chLen)
      idx += chLen

      if (col >= safeWidth) {
        continue
      }

      const w = Math.max(0, stringWidth(ch))

      if (w === 0) {
        continue
      }

      const styleId = hasBg ? 1 : 0
      cells[row * safeWidth + col] = { char: ch, styleId, width: w }

      for (let pad = 1; pad < w && col + pad < safeWidth; pad++) {
        cells[row * safeWidth + col + pad] = { char: '', styleId, width: 0 }
      }

      col += w
    }

    if (activeLinkUrl && col > activeLinkStartCol) {
      links.push({
        endCol: col,
        row,
        startCol: activeLinkStartCol,
        url: activeLinkUrl
      })
    }
  }

  return { cells, height, links, width: safeWidth }
}

export function cellAtIndex(screen: Screen, index: number): ScreenCell {
  if (index < 0 || index >= screen.cells.length) {
    return EMPTY_CELL
  }

  return screen.cells[index] ?? EMPTY_CELL
}
