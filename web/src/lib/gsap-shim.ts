/**
 * Minimal MIT-licensed tweening shim replacing the optional animation peer
 * imported by @nous-research/ui's `useSmoothControls` hook.
 *
 * Implements only the small surface required (`to` and `utils.random`) using
 * plain requestAnimationFrame interpolation.
 */

type TweenVars = {
  duration?: number;
  ease?: string;
  onUpdate?: () => void;
  onComplete?: () => void;
  [key: string]: unknown;
};

type TweenHandle = {
  kill: () => void;
};

const RESERVED_KEYS = new Set([
  "duration",
  "ease",
  "delay",
  "onUpdate",
  "onComplete",
  "onStart",
  "overwrite",
  "repeat",
  "yoyo",
]);

const activeTweens = new WeakMap<object, Map<string, () => void>>();

function applyEase(t: number, ease?: string): number {
  const clamped = Math.max(0, Math.min(1, t));
  if (ease === "circ.out") {
    const u = clamped - 1;
    return Math.sqrt(Math.max(0, 1 - u * u));
  }
  if (ease === "power2.out" || ease === "quad.out") {
    return 1 - (1 - clamped) * (1 - clamped);
  }
  return clamped;
}

function nowMs(): number {
  return typeof performance !== "undefined" && typeof performance.now === "function"
    ? performance.now()
    : Date.now();
}

function cancelExisting(target: object, keys: string[]): void {
  const byKey = activeTweens.get(target);
  if (!byKey) return;
  for (const key of keys) {
    const cancel = byKey.get(key);
    if (cancel) {
      cancel();
      byKey.delete(key);
    }
  }
}

export function to<T extends Record<string, unknown>>(
  target: T,
  vars: TweenVars,
): TweenHandle {
  if (!target || typeof target !== "object") {
    return { kill: () => undefined };
  }

  const numericTargets: Array<[string, number, number]> = [];
  for (const [key, endValue] of Object.entries(vars ?? {})) {
    if (RESERVED_KEYS.has(key)) continue;
    if (typeof endValue !== "number" || !Number.isFinite(endValue)) continue;
    const current = target[key];
    const startValue =
      typeof current === "number" && Number.isFinite(current) ? current : 0;
    numericTargets.push([key, startValue, endValue]);
  }

  const keys = numericTargets.map(([k]) => k);
  cancelExisting(target, keys);

  const durationSec = typeof vars?.duration === "number" ? vars.duration : 0.35;
  const durationMs = Math.max(0, durationSec * 1000);
  const canAnimate =
    durationMs > 0 &&
    numericTargets.length > 0 &&
    typeof globalThis.requestAnimationFrame === "function";

  let cancelled = false;
  let rafId: number | null = null;

  const cleanup = () => {
    const byKey = activeTweens.get(target);
    if (!byKey) return;
    for (const key of keys) {
      if (byKey.get(key) === kill) {
        byKey.delete(key);
      }
    }
  };

  const kill = () => {
    if (cancelled) return;
    cancelled = true;
    if (rafId !== null && typeof globalThis.cancelAnimationFrame === "function") {
      globalThis.cancelAnimationFrame(rafId);
      rafId = null;
    }
    cleanup();
  };

  if (!canAnimate) {
    for (const [key, , endValue] of numericTargets) {
      (target as Record<string, unknown>)[key] = endValue;
    }
    vars?.onUpdate?.();
    vars?.onComplete?.();
    return { kill };
  }

  let byKey = activeTweens.get(target);
  if (!byKey) {
    byKey = new Map();
    activeTweens.set(target, byKey);
  }
  for (const key of keys) {
    byKey.set(key, kill);
  }

  const startMs = nowMs();

  const step = (frameTime?: number) => {
    if (cancelled) return;
    const currentMs = typeof frameTime === "number" ? frameTime : nowMs();
    const rawProgress = Math.min(1, Math.max(0, (currentMs - startMs) / durationMs));
    const eased = applyEase(rawProgress, vars?.ease);

    for (const [key, startValue, endValue] of numericTargets) {
      (target as Record<string, unknown>)[key] =
        startValue + (endValue - startValue) * eased;
    }

    vars?.onUpdate?.();

    if (rawProgress >= 1) {
      rafId = null;
      cleanup();
      vars?.onComplete?.();
      return;
    }
    rafId = globalThis.requestAnimationFrame(step);
  };

  rafId = globalThis.requestAnimationFrame(step);
  return { kill };
}

function random(min: number, max: number, snapIncrement?: number): number;
function random<T>(values: readonly T[]): T;
function random<T>(
  minOrValues: number | readonly T[],
  max = 1,
  snapIncrement?: number,
): number | T {
  if (Array.isArray(minOrValues)) {
    const idx = Math.floor(Math.random() * minOrValues.length);
    return minOrValues[idx];
  }
  const min = Number(minOrValues);
  const lo = Math.min(min, max);
  const hi = Math.max(min, max);
  const value = lo + Math.random() * (hi - lo);
  if (typeof snapIncrement === "number" && snapIncrement > 0) {
    const snapped = Math.round(value / snapIncrement) * snapIncrement;
    return Math.max(lo, Math.min(hi, snapped));
  }
  return value;
}

export const utils = { random };

const gsapShim = { to, utils };
export default gsapShim;
