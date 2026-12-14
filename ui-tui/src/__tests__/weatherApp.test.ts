import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getOverlayState, resetOverlayState } from '../app/overlayStore.js'
import { weatherApp, type WeatherState } from '../sdk/apps/index.js'
import { launchWidget } from '../sdk/host.js'
import type { WidgetInput } from '../sdk/types.js'

const key = (overrides: Partial<WidgetInput['key']> = {}, ch = ''): WidgetInput =>
  ({ ch, key: { ctrl: false, escape: false, return: false, ...overrides } }) as WidgetInput

const activeState = () => getOverlayState().ambient.find(a => a.appId === 'weather')?.state as undefined | WeatherState

beforeEach(() => resetOverlayState())
afterEach(() => vi.unstubAllGlobals())

describe('weather app (zero-egress stub)', () => {
  it('stays strictly offline and makes zero fetch calls', () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    launchWidget('weather', 'Austin')
    expect(fetchMock).not.toHaveBeenCalled()
    expect(activeState()?.phase).toMatchObject({
      kind: 'disabled',
      message: expect.stringContaining('zero external egress')
    })
  })

  it('Esc/q/Enter close the widget cleanly', () => {
    const state: WeatherState = { location: 'x', phase: { kind: 'disabled', message: 'disabled' } }

    expect(weatherApp.reduce(state, key({ escape: true }))).toBeNull()
    expect(weatherApp.reduce(state, key({}, 'q'))).toBeNull()
    expect(weatherApp.reduce(state, key({ return: true }))).toBeNull()
  })
})
