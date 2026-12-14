import type { DOMElement } from 'ink'
import React, { forwardRef } from 'react'

import { Box, type BoxProps } from './Box.js'

export const NoSelect = forwardRef<DOMElement, BoxProps>(function NoSelect(props, ref) {
  return React.createElement(Box, { ...props, noSelect: true, ref })
})
