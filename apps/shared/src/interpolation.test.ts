import { expect, it } from 'vitest'

import { hasInterpolation, interpolations } from './interpolation.js'
import { normalizeBasePath } from './websocket-url.js'

it('preserves command offsets and refuses multiline and unfinished commands', () => {
  expect([...interpolations('a{!one}b{!two}')]).toEqual([
    { command: 'one', end: 7, start: 1 },
    { command: 'two', end: 14, start: 8 }
  ])
  expect(hasInterpolation('{!}')).toBe(false)
  expect(hasInterpolation('{!x\ny}')).toBe(false)
  expect(hasInterpolation('{!'.repeat(100_000))).toBe(false)
  expect(hasInterpolation('{!x\n{!y}')).toBe(true)
})

it('strips long trailing runs of slashes only', () => {
  expect(normalizeBasePath('a//b' + '/'.repeat(100_000))).toBe('/a//b')
  expect(normalizeBasePath('/')).toBe('')
})
