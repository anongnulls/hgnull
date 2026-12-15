import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  __resetLinkTitleCache,
  fetchLinkTitle,
  hostPathLabel,
  isTitleFetchable,
  normalizeExternalUrl,
  urlSlugTitleLabel
} from '../lib/externalLink.js'

afterEach(() => {
  __resetLinkTitleCache()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('external link helpers', () => {
  it('formats URL fallbacks as host + path', () => {
    expect(
      hostPathLabel(
        'https://www.getyourguide.com/culebra-island-l145468/from-fajardo-full-day-cordillera-islands-catamaran-tour-t19894/'
      )
    ).toBe('getyourguide.com/culebra-island-l145468/from-fajardo-full-day-cordillera-islands-catamaran-tour-t19894')
  })

  it('derives readable title fallbacks from URL slugs', () => {
    expect(
      urlSlugTitleLabel(
        'https://www.getyourguide.com/fajardo-l882/from-fajardo-icacos-island-full-day-catamaran-trip-t19891/'
      )
    ).toBe('From Fajardo Icacos Island Full Day Catamaran Trip')
  })

  it('keeps x.com status fallbacks link-like instead of generic Status labels', () => {
    expect(urlSlugTitleLabel('https://x.com/grok/status/2056065022749479209')).toBe(
      'x.com/grok/status/2056065022749479209'
    )
  })

  it('normalizes scheme-less links', () => {
    expect(normalizeExternalUrl(' expedia.com/things-to-do/puerto-rico-el-yunque ')).toBe(
      'https://expedia.com/things-to-do/puerto-rico-el-yunque'
    )
  })

  it('filters out local/non-http targets for title fetches', () => {
    expect(isTitleFetchable('https://www.expedia.com/things-to-do/foo')).toBe(true)
    expect(isTitleFetchable('http://localhost:5174')).toBe(false)
    expect(isTitleFetchable('file:///tmp/demo.html')).toBe(false)
    expect(isTitleFetchable('mailto:hello@example.com')).toBe(false)
  })

  it('blocks private, link-local, and intranet hosts', () => {
    expect(isTitleFetchable('http://10.0.0.12/path')).toBe(false)
    expect(isTitleFetchable('http://172.22.5.4/path')).toBe(false)
    expect(isTitleFetchable('http://192.168.1.22/path')).toBe(false)
    expect(isTitleFetchable('http://169.254.169.254/latest/meta-data')).toBe(false)
    expect(isTitleFetchable('http://[fd00::1]/')).toBe(false)
    expect(isTitleFetchable('http://[fe80::1]/')).toBe(false)
    expect(isTitleFetchable('http://printer.local/status')).toBe(false)
    expect(isTitleFetchable('http://intranet/status')).toBe(false)
    expect(isTitleFetchable('https://8.8.8.8/status')).toBe(true)
  })

  it('never performs network fetches for remote or local URLs', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchLinkTitle('https://example.com/offers')).resolves.toBe('')
    await expect(fetchLinkTitle('http://localhost:3000/path')).resolves.toBe('')
    await expect(fetchLinkTitle('mailto:hello@example.com')).resolves.toBe('')
    await expect(fetchLinkTitle('file:///tmp/demo.html')).resolves.toBe('')
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
