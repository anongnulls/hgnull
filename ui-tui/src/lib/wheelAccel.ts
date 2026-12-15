// Clean-room velocity-based mouse-wheel and trackpad scroll step calculator.
//
// Translates raw terminal wheel ticks into smooth line counts based on
// inter-tick interval, direction stability, and host terminal cadence
// (native terminal emulators vs. xterm.js-backed terminals).

import { isXtermJs } from '@hgnull/ink'

// Native terminal velocity ramp parameters
const NATIVE_FAST_INTERVAL_MS = 45
const NATIVE_GAIN_PER_TICK = 0.35
const NATIVE_MAX_STEP = 6

// Mechanical scroll-wheel detent-bounce handling
const DETENT_BOUNCE_WINDOW_MS = 180
const DETENT_IDLE_RESET_MS = 1400
const DETENT_MAX_STEP = 14
const DETENT_RAMP_LIMIT = 3
const DETENT_TRACKPAD_BURST_THRESHOLD = 5

// xterm.js cadence smoothing parameters
const XTERM_BURST_MS = 5
const XTERM_IDLE_RESET_MS = 480
const XTERM_SLOW_INTERVAL_MS = 85
const XTERM_SLOW_CAP = 3
const XTERM_FAST_CAP = 6
const XTERM_DECAY_TAU_MS = 160
const XTERM_BOOST = 4.5

export type WheelAccelState = {
  time: number
  mult: number
  dir: 0 | 1 | -1
  xtermJs: boolean
  /** Carried fractional scroll remainder for sub-integer step accumulation. */
  frac: number
  /** User-configured baseline rows per tick. */
  base: number
  /** Pending opposite-direction tick awaiting confirmation vs. encoder bounce. */
  pendingFlip: boolean
  /** Mechanical detent wheel mode engaged after rapid flip-back bounce. */
  wheelMode: boolean
  /** Count of consecutive sub-burst-threshold ticks (trackpad disengage). */
  burstCount: number
}

export function initWheelAccel(xtermJs = false, base = 1): WheelAccelState {
  return {
    base,
    burstCount: 0,
    dir: 0,
    frac: 0,
    mult: base,
    pendingFlip: false,
    time: 0,
    wheelMode: false,
    xtermJs,
  }
}

/** Read HGNULL_TUI_SCROLL_SPEED multiplier (default 1, clamped to (0, 20]). */
export function readScrollSpeedBase(): number {
  const parsed = Number.parseFloat(process.env.HGNULL_TUI_SCROLL_SPEED ?? '')
  return Number.isFinite(parsed) && parsed > 0 ? Math.min(parsed, 20) : 1
}

export function initWheelAccelForHost(): WheelAccelState {
  return initWheelAccel(isXtermJs(), readScrollSpeedBase())
}

/** Compute lines to scroll for one wheel tick, mutating `state`. Returns 0
 *  when a single opposite-direction tick is held for encoder-bounce filtering. */
export function computeWheelStep(state: WheelAccelState, dir: -1 | 1, now: number): number {
  return state.xtermJs ? stepXterm(state, dir, now) : stepNative(state, dir, now)
}

function stepNative(state: WheelAccelState, dir: -1 | 1, now: number): number {
  const elapsed = now - state.time

  if (state.wheelMode && elapsed > DETENT_IDLE_RESET_MS) {
    state.wheelMode = false
    state.burstCount = 0
    state.mult = state.base
  }

  if (state.pendingFlip) {
    state.pendingFlip = false
    const confirmedReversal = dir !== state.dir || elapsed > DETENT_BOUNCE_WINDOW_MS
    if (confirmedReversal) {
      state.dir = dir
      state.time = now
      state.mult = state.base
      return Math.max(1, Math.floor(state.mult))
    }
    state.wheelMode = true
  }

  if (state.dir !== 0 && dir !== state.dir) {
    state.pendingFlip = true
    state.time = now
    return 0
  }

  state.dir = dir
  state.time = now

  if (state.wheelMode) {
    if (elapsed < XTERM_BURST_MS) {
      state.burstCount += 1
      if (state.burstCount >= DETENT_TRACKPAD_BURST_THRESHOLD) {
        state.wheelMode = false
        state.burstCount = 0
        state.mult = state.base
      } else {
        return 1
      }
    } else {
      state.burstCount = 0
    }
  }

  if (state.wheelMode) {
    const decay = Math.exp(-Math.max(0, elapsed) / XTERM_DECAY_TAU_MS)
    const ceiling = Math.max(DETENT_MAX_STEP, state.base * 2)
    const target = 1 + (state.mult - 1) * decay + DETENT_MAX_STEP * decay
    state.mult = Math.min(ceiling, target, state.mult + DETENT_RAMP_LIMIT)
    return Math.max(1, Math.floor(state.mult))
  }

  if (elapsed > NATIVE_FAST_INTERVAL_MS) {
    state.mult = state.base
  } else {
    const ceiling = Math.max(NATIVE_MAX_STEP, state.base * 2)
    state.mult = Math.min(ceiling, state.mult + NATIVE_GAIN_PER_TICK)
  }

  return Math.max(1, Math.floor(state.mult))
}

function stepXterm(state: WheelAccelState, dir: -1 | 1, now: number): number {
  const elapsed = now - state.time
  const continuing = dir === state.dir

  state.dir = dir
  state.time = now

  if (continuing && elapsed < XTERM_BURST_MS) {
    return 1
  }

  if (!continuing || elapsed > XTERM_IDLE_RESET_MS) {
    state.mult = 2
    state.frac = 0
  } else {
    const decay = Math.exp(-Math.max(0, elapsed) / XTERM_DECAY_TAU_MS)
    const ceiling = elapsed >= XTERM_SLOW_INTERVAL_MS ? XTERM_SLOW_CAP : XTERM_FAST_CAP
    state.mult = Math.min(ceiling, 1 + (state.mult - 1) * decay + XTERM_BOOST * decay)
  }

  const combined = state.mult + state.frac
  const rows = Math.floor(combined)
  state.frac = combined - rows
  return rows
}
