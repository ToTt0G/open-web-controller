import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame } from 'remotion';
import { clamp, easeInOut, easeOut, pop, prog } from '../anim';
import { C, F } from '../theme';
import { Backdrop, Dust, QuadRing, Sweep, Words } from '../ui/primitives';

const WORDMARK = 'Open Web Controller';

// ~110 frames: ring draws quadrant by quadrant, spins once, settles; wordmark letters spring up; tagline.
export const S2Title: React.FC = () => {
  const frame = useCurrentFrame();
  const draw = [0, 1, 2, 3].map((i) => prog(frame, 2 + i * 5, 14 + i * 5, easeOut));
  const spin = interpolate(pop(frame, 18, { damping: 18, stiffness: 70 }), [0, 1], [-360, 0]);
  const ringIn = pop(frame, 0, { damping: 13, stiffness: 140 });
  const dot = pop(frame, 30, { damping: 9, stiffness: 220 });
  const zoom = interpolate(frame, [0, 110], [1.04, 1.0], { ...clamp, easing: easeInOut });
  const exit = prog(frame, 98, 110);
  const glowPulse = 0.25 + 0.1 * Math.sin(frame / 10);

  return (
    <AbsoluteFill>
      <Backdrop glow={C.p1} glowStrength={glowPulse}>
        <Dust count={28} seed="t" opacity={0.3} />
      </Backdrop>
      <AbsoluteFill
        style={{
          alignItems: 'center',
          justifyContent: 'center',
          transform: `scale(${zoom * (1 + exit * 0.12)})`,
          opacity: 1 - exit,
          filter: exit > 0 ? `blur(${exit * 10}px)` : undefined,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 64 }}>
          <div style={{ transform: `scale(${ringIn})` }}>
            <QuadRing size={190} draw={draw} lit={draw} rotate={spin} dot={dot} />
          </div>
          <div style={{ fontFamily: F.display, fontWeight: 700, fontSize: 104, letterSpacing: '-0.02em', color: C.snow, display: 'flex', whiteSpace: 'pre' }}>
            {WORDMARK.split('').map((ch, i) => {
              const s = pop(frame, 14 + i * 1.3, { damping: 15, stiffness: 190 });
              return (
                <span
                  key={i}
                  style={{
                    display: 'inline-block',
                    transform: `translateY(${(1 - s) * 70}px) scale(${0.6 + 0.4 * s})`,
                    opacity: Math.min(1, s * 1.4),
                    filter: s < 0.95 ? `blur(${(1 - s) * 8}px)` : undefined,
                  }}
                >
                  {ch}
                </span>
              );
            })}
          </div>
        </div>
        <div style={{ marginTop: 56, display: 'flex', justifyContent: 'center' }}>
          <Words text="Every phone is a controller." start={44} stagger={4} size={50} weight={500} font={F.text} color={C.fog200} tracking="0" align="center" />
        </div>
        <div style={{ marginTop: 30, opacity: prog(frame, 62, 76), transform: `translateY(${(1 - prog(frame, 62, 76, easeOut)) * 14}px)`, fontFamily: F.text, fontSize: 26, fontWeight: 700, letterSpacing: '0.14em', textTransform: 'uppercase', color: C.fog400 }}>
          Phones in · Xbox-style pad out · Windows & Linux
        </div>
      </AbsoluteFill>
      <Sweep at={36} dur={26} width={320} opacity={0.7} />
    </AbsoluteFill>
  );
};
