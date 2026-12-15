import { createContext, useContext, useSyncExternalStore } from 'react'

import type { Screen } from './screen.js'
import type { SelectionApi } from './types.js'

export interface SelectionPoint {
  row: number
  col: number
}

export interface SelectionState {
  anchor: SelectionPoint | null
  focus: SelectionPoint | null
  isDragging: boolean
  bgColor: string
}

function readRowText(screen: Screen, row: number, startCol: number, endCol: number): string {
  if (row < 0 || row >= screen.height) {
    return ''
  }

  const from = Math.max(0, Math.min(screen.width, startCol))
  const to = Math.max(from, Math.min(screen.width, endCol))
  let out = ''

  for (let c = from; c < to; c++) {
    const cell = screen.cells[row * screen.width + c]

    if (!cell || cell.width === 0) {
      continue
    }

    out += cell.char
  }

  return out.replace(/[ \t]+$/, '')
}

function emitOsc52Copy(stdout: NodeJS.WriteStream | null, text: string): void {
  if (!stdout || !text) {
    return
  }

  try {
    const b64 = Buffer.from(text, 'utf8').toString('base64')
    stdout.write(`\x1b]52;c;${b64}\x07`)
  } catch {
    // Ignore stream write failures on closed/mocked streams.
  }
}

export class SelectionStore implements SelectionApi {
  private state: SelectionState = {
    anchor: null,
    bgColor: '#FFFFFF',
    focus: null,
    isDragging: false
  }

  private ver = 0
  private readonly listeners = new Set<() => void>()
  private screen: Screen | null = null
  private stdout: NodeJS.WriteStream | null = null
  private scrolledAbove: string[] = []
  private scrolledBelow: string[] = []

  private emit(): void {
    this.ver += 1

    for (const cb of this.listeners) {
      cb()
    }
  }

  attachStdout(stdout: NodeJS.WriteStream | null): void {
    this.stdout = stdout
  }

  updateScreen(screen: Screen): void {
    this.screen = screen
  }

  getScreen(): Screen | null {
    return this.screen
  }

  isCellBlank(row: number, col: number): boolean {
    if (!this.screen || row < 0 || row >= this.screen.height || col < 0 || col >= this.screen.width) {
      return true
    }

    const cell = this.screen.cells[row * this.screen.width + col]

    return !cell || cell.char === '' || cell.char === ' '
  }

  startDrag(row: number, col: number): void {
    this.scrolledAbove = []
    this.scrolledBelow = []
    const pt = { col: Math.max(0, Math.floor(col)), row: Math.max(0, Math.floor(row)) }
    this.state = {
      ...this.state,
      anchor: pt,
      focus: pt,
      isDragging: true
    }
    this.emit()
  }

  updateDrag(row: number, col: number): void {
    if (!this.state.isDragging || !this.state.anchor) {
      return
    }

    const next = { col: Math.max(0, Math.floor(col)), row: Math.max(0, Math.floor(row)) }

    if (this.state.focus && this.state.focus.row === next.row && this.state.focus.col === next.col) {
      return
    }

    this.state = { ...this.state, focus: next }
    this.emit()
  }

  endDrag(row: number, col: number): boolean {
    if (!this.state.isDragging) {
      return false
    }

    const endPt = { col: Math.max(0, Math.floor(col)), row: Math.max(0, Math.floor(row)) }
    const anchor = this.state.anchor
    const moved = Boolean(anchor && (anchor.row !== endPt.row || anchor.col !== endPt.col))

    if (!moved) {
      this.state = { ...this.state, anchor: null, focus: null, isDragging: false }
      this.emit()

      return false
    }

    this.state = { ...this.state, focus: endPt, isDragging: false }
    this.emit()

    return true
  }

  extractSelectedText(): string {
    const { anchor, focus } = this.state

    if (!anchor || !focus || !this.screen) {
      return ''
    }

    if (anchor.row === focus.row && anchor.col === focus.col) {
      return ''
    }

    const forward =
      anchor.row < focus.row || (anchor.row === focus.row && anchor.col <= focus.col)
    const start = forward ? anchor : focus
    const end = forward ? focus : anchor
    const lines: string[] = []

    if (this.scrolledAbove.length > 0) {
      lines.push(...this.scrolledAbove)
    }

    for (let r = start.row; r <= end.row; r++) {
      const c0 = r === start.row ? start.col : 0
      const c1 = r === end.row ? end.col + 1 : this.screen.width
      lines.push(readRowText(this.screen, r, c0, c1))
    }

    if (this.scrolledBelow.length > 0) {
      lines.push(...this.scrolledBelow)
    }

    return lines.join('\n')
  }

  copySelection = async (): Promise<string> => {
    const text = this.extractSelectedText()

    if (text) {
      emitOsc52Copy(this.stdout, text)
    }

    this.clearSelection()

    return text
  }

  copySelectionNoClear = async (): Promise<string> => {
    const text = this.extractSelectedText()

    if (text) {
      emitOsc52Copy(this.stdout, text)
    }

    return text
  }

  clearSelection = (): void => {
    this.scrolledAbove = []
    this.scrolledBelow = []

    if (!this.state.anchor && !this.state.focus && !this.state.isDragging) {
      return
    }

    this.state = { ...this.state, anchor: null, focus: null, isDragging: false }
    this.emit()
  }

  hasSelection = (): boolean => {
    const { anchor, focus } = this.state

    if (!anchor || !focus) {
      return false
    }

    return anchor.row !== focus.row || anchor.col !== focus.col
  }

  getState = (): SelectionState => this.state

  version = (): number => this.ver

  subscribe = (cb: () => void): (() => void) => {
    this.listeners.add(cb)

    return () => {
      this.listeners.delete(cb)
    }
  }

  shiftAnchor = (dRow: number, minRow: number, maxRow: number): void => {
    if (!this.state.anchor || !Number.isFinite(dRow)) {
      return
    }

    const nextRow = Math.max(minRow, Math.min(maxRow, this.state.anchor.row + dRow))

    if (nextRow === this.state.anchor.row) {
      return
    }

    this.state = { ...this.state, anchor: { ...this.state.anchor, row: nextRow } }
    this.emit()
  }

  shiftSelection = (dRow: number, minRow: number, maxRow: number): void => {
    if (!Number.isFinite(dRow)) {
      return
    }

    const nextAnchor = this.state.anchor
      ? { ...this.state.anchor, row: Math.max(minRow, Math.min(maxRow, this.state.anchor.row + dRow)) }
      : null
    const nextFocus = this.state.focus
      ? { ...this.state.focus, row: Math.max(minRow, Math.min(maxRow, this.state.focus.row + dRow)) }
      : null

    this.state = { ...this.state, anchor: nextAnchor, focus: nextFocus }
    this.emit()
  }

  moveFocus = (move: unknown): void => {
    if (move && typeof move === 'object' && 'row' in move && 'col' in move) {
      const m = move as { row: number; col: number }

      if (Number.isFinite(m.row) && Number.isFinite(m.col)) {
        this.state = { ...this.state, focus: { col: m.col, row: m.row } }
        this.emit()
      }
    }
  }

  captureScrolledRows = (firstRow: number, lastRow: number, side: 'above' | 'below'): void => {
    if (!this.screen || !this.hasSelection()) {
      return
    }

    const captured: string[] = []

    for (let r = firstRow; r <= lastRow; r++) {
      captured.push(readRowText(this.screen, r, 0, this.screen.width))
    }

    if (side === 'above') {
      this.scrolledAbove.push(...captured)
    } else {
      this.scrolledBelow.unshift(...captured)
    }
  }

  setSelectionBgColor = (color: string): void => {
    if (this.state.bgColor === color) {
      return
    }

    this.state = { ...this.state, bgColor: color }
  }
}

const defaultSelectionStore = new SelectionStore()

export const SelectionContext = createContext<SelectionApi>(defaultSelectionStore)

export function useSelection(): SelectionApi {
  return useContext(SelectionContext)
}

export function useHasSelection(): boolean {
  const store = useSelection()

  return useSyncExternalStore(store.subscribe, store.hasSelection, store.hasSelection)
}
