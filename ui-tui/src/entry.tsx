#!/usr/bin/env -S node --max-old-space-size=8192 --expose-gc
// Must be first imports: install the Node.js egress policy before any network
// module or user widget can execute, then honor explicit truecolor opt-in.
import './lib/egressFirewall.js'
import './lib/forceTruecolor.js'

import { writeSync } from 'node:fs'

import type { FrameEvent } from '@hgnull/ink'

import { setRpcErrorLogSink } from './app/userMessages.js'
import { DASHBOARD_TUI_MODE, NATIVE_MODE, TERMUX_TUI_MODE } from './config/env.js'
import { GatewayClient } from './gatewayClient.js'
import { messages } from './i18n/runtime.js'
import { setupGracefulExit } from './lib/gracefulExit.js'
import { formatBytes, type HeapDumpResult, performHeapDump } from './lib/memory.js'
import { type MemorySnapshot, startMemoryMonitor } from './lib/memoryMonitor.js'
import { openExternalUrl } from './lib/openExternalUrl.js'
import { recordParentLifecycle } from './lib/parentLog.js'
import {
  clearProgramResumeOnExit,
  consumeProgramResumeEnv,
  markProgramResumeUserQuit,
  suppressProgramResumeClear
} from './lib/programResume.js'
import { clearProgramStatus } from './lib/programStatus.js'
import {
  clearNativeTuiFrame,
  enableColorSchemeNotifications,
  resetTerminalModes
} from './lib/terminalModes.js'

if (!process.stdin.isTTY) {
  console.log(messages().chatBits.entry.noTty)
  process.exit(0)
}

// Start from a clean slate. If a previous TUI crashed or was kill -9'd, the
// terminal tab can still have mouse/focus/paste modes enabled.
resetTerminalModes()

// Cache OSC 7577 token/owner metadata and strip it from process.env before spawning gateway/child procs.
consumeProgramResumeEnv()

// All exits, including process.exit() and failures before Ink mounts, must
// release the terminal synchronously even if the status stream has closed.
process.on('exit', () => {
  const fd = typeof process.stdout.fd === 'number' ? process.stdout.fd : 1

  try {
    clearProgramStatus(seq => writeSync(fd, seq))
    clearProgramResumeOnExit(seq => writeSync(fd, seq))
  } finally {
    resetTerminalModes()

    if (NATIVE_MODE) {
      clearNativeTuiFrame()
    }
  }
})

const gw = new GatewayClient()

// describeRpcError replaces raw wire errors with plain copy; keep the original in /logs.
setRpcErrorLogSink(line => gw.recordLog(line))

// Resolved at call time (never at import) so a locale installed later applies.
const dumpNotice = (snap: MemorySnapshot, dump: HeapDumpResult | null) =>
  `${messages().chatBits.entry.memoryDump(
    snap.level,
    formatBytes(snap.heapUsed),
    dump?.heapPath ?? dump?.diagPath ?? messages().chatBits.entry.dumpFailed
  )}\n`

let consecutiveDeadStreamErrors = 0

setupGracefulExit({
  cleanups: [
    () => {
      resetTerminalModes()

      return gw.kill('graceful-exit-cleanup')
    }
  ],
  onError: (scope, err) => {
    const message = err instanceof Error ? `${err.name}: ${err.message}\n${err.stack ?? ''}` : String(err)

    recordParentLifecycle(`${scope}: ${message.split('\n')[0]?.slice(0, 400) ?? ''}`)

    // A dead PTY (terminal tab closed, SSH dropped without SIGHUP) turns every
    // stdout/stderr write into EIO/EPIPE. Swallowing those here made the parent
    // a zombie: Ink's render loop throws once a second, each throw lands back
    // in this handler, and the crash log fills with `write EIO` forever while
    // the gateway child keeps running. Bail out for real after a few in a row.
    const code = (err as NodeJS.ErrnoException)?.code

    if (code === 'EIO' || code === 'EPIPE') {
      if (++consecutiveDeadStreamErrors >= 5) {
        suppressProgramResumeClear()
        recordParentLifecycle(`dead output stream (${code} x${consecutiveDeadStreamErrors}) → exiting`)
        void gw.kill('dead-output-stream')
        process.exit(1)
      }

      return
    }

    consecutiveDeadStreamErrors = 0

    try {
      process.stderr.write(`Terminal UI ${scope}: ${message.slice(0, 2000)}\n`)
    } catch {
      // stderr may be the dead stream itself.
    }
  },
  onSignal: signal => {
    if (signal === 'SIGHUP' || signal === 'SIGTERM') {
      suppressProgramResumeClear()
    } else if (signal === 'SIGINT') {
      markProgramResumeUserQuit() // Ctrl+C reaching us as a signal (raw mode off): the user quit
    }

    // The next line in the crash log is the child's `=== SIGTERM received ===`
    // (gw.kill forwards SIGTERM regardless of which signal hit us) — this is
    // what tells SIGHUP (terminal/SSH dropped) apart from a real SIGTERM.
    recordParentLifecycle(`graceful-exit received signal=${signal} → killing gateway`)
  },
  // The dashboard chat tab has no in-page restart path after the PTY child
  // exits. Ignore SIGINT there so Ctrl+C cannot kill the embedded TUI if raw
  // mode briefly drops and the terminal driver turns the keystroke into a
  // signal instead of input bytes. SIGTERM/SIGHUP still cleanly shut down.
  ignoredSignals: DASHBOARD_TUI_MODE ? ['SIGINT'] : []
})

gw.start()

const stopMemoryMonitor = startMemoryMonitor({
  onCritical: (snap, dump) => {
    suppressProgramResumeClear()
    // process.exit(137) closes the child's stdin → the gateway logs a clean
    // EOF, NOT SIGTERM. Recording it here is the only way a crash report can
    // attribute a death to Node OOM rather than a signal-driven kill.
    recordParentLifecycle(
      `memory-critical process.exit(137) heap=${formatBytes(snap.heapUsed)} rss=${formatBytes(snap.rss)} dump=${dump?.heapPath ?? 'failed'}`
    )
    resetTerminalModes()
    process.stderr.write(
      `Terminal UI: memory critical exit heap=${formatBytes(snap.heapUsed)} rss=${formatBytes(snap.rss)}\n`
    )
    process.stderr.write(dumpNotice(snap, dump))
    process.stderr.write(`${messages().chatBits.entry.exitingOom}\n`)
    process.exit(137)
  },
  onHigh: (snap, dump) => process.stderr.write(dumpNotice(snap, dump)),
  // Sub-threshold abnormal heap growth (#34095). The TUI used to die silently
  // here — Node OOMs from a render-tree blowup well below the exit threshold,
  // so the only trace was a bare gateway `stdin EOF`. Persist a breadcrumb +
  // stderr line so the next such death is attributable instead of silent.
  onWarn: snap => {
    recordParentLifecycle(
      `memory-warning fast heap growth heap=${formatBytes(snap.heapUsed)} rss=${formatBytes(snap.rss)}`
    )
    process.stderr.write(`${messages().chatBits.entry.heapClimbing(formatBytes(snap.heapUsed))}\n`)
  }
})

if (process.env.HGNULL_HEAPDUMP_ON_START === '1') {
  void performHeapDump('manual')
}

process.on('beforeExit', () => stopMemoryMonitor())

const [ink, { App }, { reapplyTheme, startTerminalTheme }, { logFrameEvent }, { trackFrame }] = await Promise.all([
  import('@hgnull/ink'),
  import('./app.js'),
  import('./app/createGatewayEventHandler.js'),
  import('./lib/perfPane.js'),
  import('./lib/fpsStore.js')
])

const beforeFirstFrame = startTerminalTheme()
if (TERMUX_TUI_MODE || NATIVE_MODE) {
  process.stdout.write('\n')
}

process.on('SIGCONT', () => {
  enableColorSchemeNotifications(true)
  reapplyTheme()
})

// Both consumers are undefined when their env flags are off; only attach
// onFrame when at least one is on so ink skips timing in the default case.
const onFrame =
  logFrameEvent || trackFrame
    ? (event: FrameEvent) => {
        logFrameEvent?.(event)
        trackFrame?.(event.durationMs)
      }
    : undefined

ink.render(<App gw={gw} />, {
  beforeFirstFrame,
  exitOnCtrlC: false,
  onFrame,
  // Open URLs in the user's default browser when a link cell is clicked.
  // The TUI's mouse tracking captures click events before Terminal.app's
  // own URL detection can fire, so without this hook clicks on `<Link>`
  // do nothing in any terminal where mouseTracking is on.
  onHyperlinkClick: url => {
    openExternalUrl(url)
  }
})
