import { afterEach, describe, expect, it } from 'vitest'

import { computeWheelStep, initWheelAccel, readScrollSpeedBase } from '../lib/wheelAccel.js'

describe('wheelAccel', () => {
  const originalSpeed = process.env.HGNULL_TUI_SCROLL_SPEED

  afterEach(() => {
    if (originalSpeed === undefined) {
      delete process.env.HGNULL_TUI_SCROLL_SPEED
    } else {
      process.env.HGNULL_TUI_SCROLL_SPEED = originalSpeed
    }
  })

  it('returns configured base lines on the first tick', () => {
    const state = initWheelAccel(2)
    expect(computeWheelStep(state, 1, 1000)).toBe(2)
  })

  it('steps up monotonically during sustained rapid scrolling and respects cap', () => {
    const state = initWheelAccel(1)
    const steps: number[] = []
    for (let i = 0; i < 16; i += 1) {
      steps.push(computeWheelStep(state, 1, 1000 + i * 25))
    }
    expect(steps[0]).toBe(1)
    expect(steps[steps.length - 1]).toBeGreaterThan(steps[0]!)
    expect(steps[steps.length - 1]).toBeLessThanOrEqual(5)
    for (let i = 1; i < steps.length; i += 1) {
      expect(steps[i]).toBeGreaterThanOrEqual(steps[i - 1]!)
    }
  })

  it('resets streak after an idle pause', () => {
    const state = initWheelAccel(1)
    for (let i = 0; i < 10; i += 1) {
      computeWheelStep(state, 1, 1000 + i * 20)
    }
    expect(computeWheelStep(state, 1, 2000)).toBe(1)
  })

  it('resets streak immediately on direction reversal without dropping the tick', () => {
    const state = initWheelAccel(1)
    for (let i = 0; i < 10; i += 1) {
      computeWheelStep(state, 1, 1000 + i * 20)
    }
    expect(computeWheelStep(state, -1, 1210)).toBe(1)
  })

  it('reads and clamps HGNULL_TUI_SCROLL_SPEED', () => {
    delete process.env.HGNULL_TUI_SCROLL_SPEED
    expect(readScrollSpeedBase()).toBe(1)

    process.env.HGNULL_TUI_SCROLL_SPEED = '4'
    expect(readScrollSpeedBase()).toBe(4)

    process.env.HGNULL_TUI_SCROLL_SPEED = '999'
    expect(readScrollSpeedBase()).toBe(20)

    process.env.HGNULL_TUI_SCROLL_SPEED = '-2'
    expect(readScrollSpeedBase()).toBe(1)
  })
})
