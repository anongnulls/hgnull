import { Text as InkText } from 'ink'
import React from 'react'

import { remapAnsiToMonochrome, useMonochromeCanvas } from '../monochrome.js'

export interface AnsiProps {
  readonly children?: React.ReactNode
  readonly wrap?: 'wrap' | 'truncate' | 'truncate-start' | 'truncate-middle' | 'truncate-end'
}

export function Ansi({ children, wrap }: AnsiProps): React.ReactElement {
  const raw =
    typeof children === 'string'
      ? children
      : Array.isArray(children)
        ? children.map(c => (c == null ? '' : String(c))).join('')
        : children == null
          ? ''
          : String(children)

  const monoMode = useMonochromeCanvas()
  const rendered = monoMode ? remapAnsiToMonochrome(raw, monoMode) : raw

  return React.createElement(InkText, wrap ? { wrap } : null, rendered)
}
