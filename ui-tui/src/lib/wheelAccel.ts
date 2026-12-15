// Independent scroll-step helper for terminal mouse-wheel input.
//
// Translates raw wheel ticks into integer row deltas using a discrete
// consecutive-tick streak ladder anchored on HGNULL_TUI_SCROLL_SPEED.

const DEFAULT_BASE_LINES = 1
const MAX_BASE_LINES = 20
const STREAK_TIMEOUT_MS = 120
const MAX_STREAK = 12
const TICKS_PER_TIER = 3
const MIN_STEP_CAP = 5

export type WheelAccelState = {
  /** Baseline rows per tick configured for this session. */
  baseLines: number
  /** Previous scroll direction (-1 up, 1 down, 0 unset). */
  lastDirection: -1 | 0 | 1
  /** Timestamp (ms) of the previous wheel event. */
  lastTimestampMs: number
  /** Consecutive rapid ticks in the same direction. */
  streak: number
}

/** Parse HGNULL_TUI_SCROLL_SPEED (default 1, clamped to (0, 20]). */
export function readScrollSpeedBase(): number {
  const parsed = Number.parseFloat(process.env.HGNULL_TUI_SCROLL_SPEED ?? '')
  return Number.isFinite(parsed) && parsed > 0 ? Math.min(parsed, MAX_BASE_LINES) : DEFAULT_BASE_LINES
}

export function initWheelAccel(baseLines = DEFAULT_BASE_LINES): WheelAccelState {
  const normalized = Number.isFinite(baseLines) && baseLines > 0
    ? Math.min(baseLines, MAX_BASE_LINES)
    : DEFAULT_BASE_LINES
  return {
    baseLines: normalized,
    lastDirection: 0,
    lastTimestampMs: 0,
    streak: 0,
  }
}

export function initWheelAccelForHost(): WheelAccelState {
  return initWheelAccel(readScrollSpeedBase())
}

/** Return the positive integer row delta for one wheel tick, updating `state`. */
export function computeWheelStep(state: WheelAccelState, dir: -1 | 1, now: number): number {
  const sameDirection = state.lastDirection === dir
  const withinWindow = state.lastTimestampMs > 0 && now >= state.lastTimestampMs && now - state.lastTimestampMs <= STREAK_TIMEOUT_MS

  if (sameDirection && withinWindow) {
    state.streak = Math.min(state.streak + 1, MAX_STREAK)
  } else {
    state.streak = 0
  }

  state.lastDirection = dir
  state.lastTimestampMs = now

  const tierBoost = Math.floor(state.streak / TICKS_PER_TIER)
  const cap = Math.max(MIN_STEP_CAP, Math.ceil(state.baseLines * 3))
  return Math.max(1, Math.min(cap, Math.round(state.baseLines) + tierBoost))
}
