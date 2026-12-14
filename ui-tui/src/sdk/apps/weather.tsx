import { Text } from '@hgnull/ink'

import { Dialog } from '../../components/overlay.js'
import { defineWidgetApp } from '../registry.js'
import { isCtrl } from '../types.js'

/**
 * Weather widget — disabled in hgnull to enforce zero unsolicited external
 * network egress (no remote geocoding, IP geolocation, or forecast fetches).
 */

const USAGE = 'usage: /weather   (disabled in hgnull — zero external egress)'
const DISABLED_MESSAGE = 'weather widget is disabled in hgnull (zero external egress)'

type Phase = { kind: 'disabled'; message: string }

export interface WeatherState {
  location: string
  phase: Phase
}

export const weatherApp = defineWidgetApp<WeatherState>({
  id: 'weather',
  help: 'disabled in hgnull (zero external egress)',
  mode: 'ambient',
  usage: USAGE,

  init(arg) {
    return {
      location: arg.trim(),
      phase: { kind: 'disabled', message: DISABLED_MESSAGE }
    }
  },

  reduce(state, { ch, key }) {
    if (key.escape || key.return || ch === 'q' || isCtrl(key, ch, 'c')) {
      return null
    }

    return state
  },

  render({ cols, state, t }) {
    return (
      <Dialog title="weather" width={Math.min(48, cols - 4)}>
        <Text color={t.color.muted}>{state.phase.message}</Text>
      </Dialog>
    )
  }
})
