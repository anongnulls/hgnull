import './enable-color.js'
import React from 'react'

export { colorize, getDimFallbackColor, parseColorToRgb, resolveInkColor, setDimFallbackColor } from './colorize.js'
export { AlternateScreen, type AlternateScreenProps } from './components/AlternateScreen.js'
export { Ansi, type AnsiProps } from './components/Ansi.js'
export { Box, type BoxProps } from './components/Box.js'
export { Link, type LinkProps } from './components/Link.js'
export { NoSelect } from './components/NoSelect.js'
export { ScrollBox, type ScrollBoxProps, scrollFastPathStats } from './components/ScrollBox.js'
export { Text, type TextProps } from './components/Text.js'
export {
  useApp,
  useCursorAdvance,
  useDeclaredCursor,
  useExternalProcess,
  useInput,
  useStdin,
  useStdout,
  useTerminalFocus,
  useTerminalTitle,
  withInkSuspended
} from './hooks.js'
export {
  getMonochromeCanvas,
  projectMonochromeFrame,
  remapAnsiToMonochrome,
  setMonochromeCanvas,
  subscribeMonochromeCanvas,
  useMonochromeCanvas
} from './monochrome.js'
export type { MouseEvent } from './interaction.js'
export { renderToScreen, type RenderToScreenResult } from './render-to-screen.js'
export { forceRedraw, render, renderSync } from './root.js'
export { ansiToScreen, cellAtIndex, type Screen, type ScreenCell } from './screen.js'
export { SelectionContext, SelectionStore, useHasSelection, useSelection } from './selection.js'
export {
  INITIAL_STATE,
  isXtermJs,
  onTerminalBackground,
  onTerminalColorScheme,
  onTerminalForeground,
  parseMultipleKeypresses,
  parseOscColor,
  terminalBackgroundHex,
  terminalColorQuerySent,
  terminalColorScheme,
  terminalForegroundHex
} from './terminal.js'
export { finalizeSanitizedText, stripRawOsc8 } from './text-sanitize.js'
export {
  type EvictLevel,
  type FrameEvent,
  type InkCacheSizes,
  InputEvent,
  type InputHandler,
  type Instance,
  type Key,
  type KeypressData,
  type MonochromeMode,
  type MouseTrackingMode,
  type RenderOptions,
  type RunExternalProcess,
  type ScrollBoxHandle,
  type ScrollFastPathStats,
  type SelectionApi,
  type TerminalTitlePair
} from './types.js'
export { evictInkCaches, stringWidth, wrapAnsi } from './width.js'

// Placeholder compatibility component for callers referencing TextInput by name.
export const TextInput: React.ComponentType<Record<string, unknown>> = () => null
