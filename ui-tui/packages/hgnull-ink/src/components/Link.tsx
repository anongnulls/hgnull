import React from 'react'

import { LINK_CLOSE_MARK, LINK_OPEN_MARK, LINK_SEP_MARK, sanitizeLinkUrl } from '../text-sanitize.js'

import { Text } from './Text.js'

export interface LinkProps {
  readonly children?: React.ReactNode
  readonly fallback?: React.ReactNode
  readonly url: string
}

export function Link({ children, fallback, url }: LinkProps): React.ReactElement {
  const safeUrl = sanitizeLinkUrl(url)
  const label = children ?? fallback ?? safeUrl

  return React.createElement(
    Text,
    null,
    `${LINK_OPEN_MARK}${safeUrl}${LINK_SEP_MARK}`,
    label,
    LINK_CLOSE_MARK
  )
}
