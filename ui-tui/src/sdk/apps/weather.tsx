import { Text } from '@hgnull/ink'

import { Dialog } from '../../components/overlay.js'
import { defineWidgetApp } from '../registry.js'
import { isCtrl } from '../types.js'

const USAGE = 'usage: /weather (disabled)'
const DISABLED_MESSAGE = 'Weather is disabled. No forecast requested.'

type Phase = { kind: 'disabled'; message: string }

export interface WeatherState {
  location: string
  phase: Phase
}

export const weatherApp = defineWidgetApp<WeatherState>({
  id: 'weather',
  help: 'Weather is disabled',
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
