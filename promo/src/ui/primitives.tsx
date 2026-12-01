import React from 'react';
import { AbsoluteFill, interpolate, random, useCurrentFrame, useVideoConfig } from 'remotion';
import { clamp, easeOut, pop, prog } from '../anim';
import { C, F, PLAYERS } from '../theme';

/** Ink 900 stage with a dot grid, a rising glow and a vignette. */
export const Backdrop: React.FC<{ glow?: string; glowStrength?: number; grid?: number; children?: React.ReactNode }> = ({
  glow = C.p1,
  glowStrength = 0.35,
  grid = 0.035,
  children,
}) => {
  const frame = useCurrentFrame();
  const drift = (frame * 0.25) % 32;
  return (
    <AbsoluteFill style={{ background: C.ink900, overflow: 'hidden' }}>
      <AbsoluteFill
        style={{
          backgroundImage: `radial-gradient(rgba(255,255,255,${grid}) 1.4px, transparent 1.6px)`,
          backgroundSize: '32px 32px',
          backgroundPosition: `0px ${drift}px`,
          maskImage: 'radial-gradient(ellipse 75% 70% at 50% 50%, black 30%, transparent 100%)',
        }}
      />
      <AbsoluteFill
        style={{
          background: `radial-gradient(ellipse 70% 55% at 50% 112%, ${glow} 0%, transparent 70%)`,
          opacity: glowStrength,
        }}
      />
      {children}
      <AbsoluteFill
        style={{ background: `radial-gradient(ellipse 85% 85% at 50% 50%, transparent 55%, ${C.ink950} 100%)`, pointerEvents: 'none' }}
      />
    </AbsoluteFill>
  );
};

/** Slow floating dust motes; deterministic. */
export const Dust: React.FC<{ count?: number; color?: string; speed?: number; seed?: string; opacity?: number }> = ({
  count = 60,
  color = C.fog200,
  speed = 1,
  seed = 'dust',
  opacity = 0.5,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  return (
    <AbsoluteFill style={{ pointerEvents: 'none' }}>
      {new Array(count).fill(0).map((_, i) => {
        const x0 = random(`${seed}x${i}`) * width;
        const y0 = random(`${seed}y${i}`) * height;
        const z = 0.3 + random(`${seed}z${i}`) * 0.7;
        const vy = (8 + 22 * z) * speed;
        const y = (((y0 - (frame * vy) / 30) % height) + height) % height;
        const x = x0 + Math.sin(frame / 40 + i) * 12 * z;
        const tw = 0.5 + 0.5 * Math.sin(frame / 12 + i * 1.7);
        const s = 1.5 + z * 3;
        return (
          <div
            key={i}
            style={{
              position: 'absolute',
              left: x,
              top: y,
              width: s,
              height: s,
              borderRadius: '50%',
              background: color,
              opacity: opacity * z * (0.4 + 0.6 * tw),
              filter: z > 0.85 ? 'blur(1.5px)' : undefined,
            }}
          />
        );
      })}
    </AbsoluteFill>
  );
};

const arcPath = (cx: number, cy: number, r: number, a0: number, a1: number) => {
  const p = (a: number) => [cx + r * Math.cos((a * Math.PI) / 180), cy + r * Math.sin((a * Math.PI) / 180)];
  const [x0, y0] = p(a0);
  const [x1, y1] = p(a1);
  return `M ${x0} ${y0} A ${r} ${r} 0 0 1 ${x1} ${y1}`;
};

// TL=P1, TR=P2, BL=P3, BR=P4 (svg angles, clockwise from +x)
const QUADS: Array<[number, number]> = [
  [180, 270],
  [270, 360],
  [90, 180],
  [0, 90],
];

/** The quadrant ring mark. `draw` = stroke progress per quadrant, `lit` = glow per quadrant. */
export const QuadRing: React.FC<{
  size: number;
  draw?: number[];
  lit?: number[];
  rotate?: number;
  stroke?: number;
  dot?: number;
  dim?: string;
}> = ({ size, draw = [1, 1, 1, 1], lit = [1, 1, 1, 1], rotate = 0, stroke = 0.13, dot = 0, dim = C.ink600 }) => {
  const r = 50 - (stroke * 100) / 2 - 2;
  const sw = stroke * 100;
  const gap = 14;
  return (
    <svg width={size} height={size} viewBox="0 0 100 100" style={{ overflow: 'visible', transform: `rotate(${rotate}deg)` }}>
      <defs>
        <filter id="ringGlow" x="-50%" y="-50%" width="200%" height="200%">
          <feGaussianBlur stdDeviation="3" />
        </filter>
      </defs>
      {QUADS.map(([a0, a1], i) => {
        const d = arcPath(50, 50, r, a0 + gap / 2, a1 - gap / 2);
        const len = ((a1 - a0 - gap) / 360) * 2 * Math.PI * r;
        const dr = Math.max(0, Math.min(1, draw[i] ?? 1));
        const l = Math.max(0, Math.min(1, lit[i] ?? 1));
        const dash = { strokeDasharray: `${len} ${len}`, strokeDashoffset: len * (1 - dr) };
        return (
          <g key={i}>
            <path d={d} stroke={dim} strokeWidth={sw} fill="none" strokeLinecap="round" opacity={dr > 0 ? 1 : 0} style={dash} />
            <path d={d} stroke={PLAYERS[i]} strokeWidth={sw} fill="none" strokeLinecap="round" opacity={l} style={dash} />
            <path d={d} stroke={PLAYERS[i]} strokeWidth={sw * 1.2} fill="none" strokeLinecap="round" opacity={l * 0.7} filter="url(#ringGlow)" style={dash} />
          </g>
        );
      })}
      {dot > 0 && <circle cx={50} cy={50} r={9 * dot} fill={C.volt} />}
    </svg>
  );
};

/** Word-by-word masked rise. */
export const Words: React.FC<{
  text: string;
  start: number;
  stagger?: number;
  size: number;
  weight?: number;
  font?: string;
  color?: string;
  accent?: Record<number, string>;
  tracking?: string;
  exitAt?: number;
  align?: 'left' | 'center';
  lineHeight?: number;
}> = ({ text, start, stagger = 3, size, weight = 700, font = F.display, color = C.snow, accent = {}, tracking = '-0.02em', exitAt, align = 'left', lineHeight = 1.08 }) => {
  const frame = useCurrentFrame();
  const lines = text.split('\n').map((l) => l.split(' '));
  let idx = 0;
  const words = lines.flatMap((l, li) => l.map((w, wi) => ({ w, i: idx++, br: li > 0 && wi === 0 })));
  return (
    <div
      style={{
        fontFamily: font,
        fontSize: size,
        fontWeight: weight,
        letterSpacing: tracking,
        lineHeight,
        color,
        display: 'flex',
        flexWrap: 'wrap',
        justifyContent: align === 'center' ? 'center' : 'flex-start',
        columnGap: '0.28em',
      }}
    >
      {words.map(({ w, i, br }) => {
        const s = pop(frame, start + i * stagger, { damping: 16, stiffness: 170 });
        const out = exitAt !== undefined ? prog(frame, exitAt + i * 1.5, exitAt + 8 + i * 1.5) : 0;
        const y = interpolate(s, [0, 1], [110, 0]) - out * 100;
        return (
          <React.Fragment key={i}>
          {br && <span style={{ flexBasis: '100%', height: 0 }} />}
          <span style={{ display: 'inline-block', overflow: 'hidden', paddingBottom: '0.12em', marginBottom: '-0.12em' }}>
            <span
              style={{
                display: 'inline-block',
                transform: `translateY(${y}%) rotate(${(1 - s) * 6}deg)`,
                transformOrigin: 'left bottom',
                color: accent[i] ?? color,
                opacity: Math.min(1, s * 1.5) * (1 - out),
              }}
            >
              {w}
            </span>
          </span>
          </React.Fragment>
        );
      })}
    </div>
  );
};

/** Small caps label: Figtree 700, uppercase, +0.12em. */
export const Label: React.FC<{ children: React.ReactNode; color?: string; size?: number; style?: React.CSSProperties }> = ({
  children,
  color = C.fog400,
  size = 22,
  style,
}) => (
  <div style={{ fontFamily: F.text, fontWeight: 700, fontSize: size, letterSpacing: '0.14em', textTransform: 'uppercase', color, ...style }}>
    {children}
  </div>
);

/** Diagonal light sweep, for use over text with mix-blend. */
export const Sweep: React.FC<{ at: number; dur?: number; width?: number; opacity?: number }> = ({ at, dur = 22, width = 260, opacity = 0.55 }) => {
  const frame = useCurrentFrame();
  const { width: W } = useVideoConfig();
  const t = interpolate(frame, [at, at + dur], [-width * 2, W + width], { ...clamp, easing: easeOut });
  if (frame < at || frame > at + dur) return null;
  return (
    <AbsoluteFill style={{ pointerEvents: 'none', mixBlendMode: 'overlay', overflow: 'hidden' }}>
      <div
        style={{
          position: 'absolute',
          top: -200,
          bottom: -200,
          left: t,
          width,
          transform: 'skewX(-18deg)',
          background: `linear-gradient(90deg, transparent, rgba(255,255,255,${opacity}), transparent)`,
        }}
      />
    </AbsoluteFill>
  );
};

/** Pill / chip. */
export const Pill: React.FC<{ children: React.ReactNode; bg?: string; fg?: string; border?: string; style?: React.CSSProperties }> = ({
  children,
  bg = C.ink800,
  fg = C.fog200,
  border = C.ink600,
  style,
}) => (
  <div
    style={{
      display: 'inline-flex',
      alignItems: 'center',
      gap: 14,
      padding: '14px 26px',
      borderRadius: 999,
      background: bg,
      color: fg,
      border: `1.5px solid ${border}`,
      boxShadow: `inset 0 1px 0 rgba(255,255,255,0.06), 0 10px 30px rgba(0,0,0,0.35)`,
      ...style,
    }}
  >
    {children}
  </div>
);
