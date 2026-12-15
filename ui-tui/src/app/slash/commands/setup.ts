import { withInkSuspended } from '@hgnull/ink'

import { t } from '../../../i18n/runtime.js'
import { launchHermesCommand } from '../../../lib/externalCli.js'
import { runExternalSetup } from '../../setupHandoff.js'
import type { SlashCommand } from '../types.js'

export const setupCommands: SlashCommand[] = [
  {
    help: 'run full setup wizard (launches `hgnull setup`)',
    name: 'setup',
    run: (arg, ctx) =>
      void runExternalSetup({
        args: ['setup', ...arg.split(/\s+/).filter(Boolean)],
        ctx,
        done: t('slashCmd.setup.setup.done'),
        launcher: launchHermesCommand,
        suspend: withInkSuspended
      })
  },
  {
    help: 'sign in or configure an AI provider and model (launches `hgnull model`)',
    name: 'login',
    run: (arg, ctx) => {
      const extra = arg.split(/\s+/).filter(Boolean)
      const args = extra.length ? ['auth', 'add', ...extra] : ['model']

      void runExternalSetup({
        args,
        ctx,
        done: t('slashCmd.setup.setup.done'),
        launcher: launchHermesCommand,
        suspend: withInkSuspended
      })
    }
  }
]
