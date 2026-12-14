import { describe, expect, it } from 'vitest'

import { isHermesCloudUrl } from './hermes-cloud'

describe('isHermesCloudUrl', () => {
  it('returns false in local-only hgnull builds', () => {
    expect(isHermesCloudUrl('https://agent.example.invalid')).toBe(false)
    expect(isHermesCloudUrl('https://my-box.tailnet.ts.net')).toBe(false)
    expect(isHermesCloudUrl('not a url')).toBe(false)
    expect(isHermesCloudUrl(undefined)).toBe(false)
  })
})
