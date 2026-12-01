import { Easing, interpolate, spring } from 'remotion';

export const FPS = 30;

export const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const;

// Brand eases (docs/brand.md > Motion)
export const easeStd = Easing.bezier(0.2, 0.8, 0.2, 1);
export const easeOut = Easing.bezier(0.16, 1, 0.3, 1);
export const easeInOut = Easing.bezier(0.65, 0, 0.35, 1);
export const easeIn = Easing.bezier(0.7, 0, 0.84, 0);

/** 0..1 between frames a and b with an ease. */
export const prog = (frame: number, a: number, b: number, ease = easeStd) =>
  interpolate(frame, [a, b], [0, 1], { ...clamp, easing: ease });

/** Physical spring starting at `delay` frames. */
export const pop = (frame: number, delay = 0, cfg: { damping?: number; stiffness?: number; mass?: number } = {}) =>
  spring({ frame: frame - delay, fps: FPS, config: { damping: 14, stiffness: 160, mass: 0.8, ...cfg } });

/** Snappy spring with no overshoot. */
export const snap = (frame: number, delay = 0) =>
  spring({ frame: frame - delay, fps: FPS, config: { damping: 200, stiffness: 180 } });

export const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

/** Fade in at [a,a+d], out at [b-d,b]. */
export const window01 = (frame: number, a: number, b: number, d = 8) =>
  Math.min(prog(frame, a, a + d), 1 - prog(frame, b - d, b));
