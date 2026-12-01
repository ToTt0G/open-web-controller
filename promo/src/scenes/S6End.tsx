import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame } from 'remotion';
import { clamp, easeInOut, easeOut, pop, prog } from '../anim';
import { C, F, REPO } from '../theme';
import { Backdrop, Dust, QuadRing, Sweep, Words } from '../ui/primitives';

import T from '../timings.json';

const EV = T.scenes.end.events;
const CHIPS = ['Open source', 'MIT', 'Windows · Linux', 'Up to 4 players', 'No app to install'];

export const S6End: React.FC = () => {
  const frame = useCurrentFrame();
  const draw = [0, 1, 2, 3].map((i) => prog(frame, 2 + i * 4, 12 + i * 4, easeOut));
  const spin = interpolate(pop(frame, 6, { damping: 20, stiffness: 60 }), [0, 1], [-270, 0]) + Math.sin(frame / 40) * 2;
  const ringIn = pop(frame, 0);
  const zoom = interpolate(frame, [0, 170], [1.0, 1.045], { ...clamp, easing: easeInOut });
  const lockup = pop(frame, 8, { damping: 18, stiffness: 120 });
  const typed = Math.floor(interpolate(frame, [EV.typeStart, EV.typeEnd], [0, REPO.length], clamp));
  const cta = pop(frame, EV.cta, { damping: 11, stiffness: 160 });
  const breathe = 0.5 + 0.5 * Math.sin((frame - 86) / 9);
  const shimmer = [0, 1, 2, 3].map((i) => 0.75 + 0.25 * Math.sin(frame / 8 - i * 1.3));
  return (
    <AbsoluteFill>
      <Backdrop glow={C.p1} glowStrength={0.32}>
        <Dust count={34} seed="e" opacity={0.3} speed={0.6} />
      </Backdrop>
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center', transform: `scale(${zoom})` }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 56, transform: `translateY(${(1 - lockup) * 30}px)` }}>
          <div style={{ transform: `scale(${ringIn})` }}>
            <QuadRing size={150} draw={draw} lit={draw.map((d, i) => d * shimmer[i])} rotate={spin} dot={pop(frame, 22, { damping: 9, stiffness: 220 })} />
          </div>
          <div style={{ fontFamily: F.display, fontWeight: 700, fontSize: 92, letterSpacing: '-0.02em', color: C.snow, opacity: Math.min(1, lockup * 1.4) }}>Open Web Controller</div>
        </div>
        <div style={{ marginTop: 40 }}>
          <Words text="Every phone is a controller." start={20} stagger={3} size={46} weight={500} font={F.text} color={C.fog200} tracking="0" align="center" />
        </div>
        <div style={{ display: 'flex', gap: 14, marginTop: 46 }}>
          {CHIPS.map((c, i) => {
            const s = pop(frame, 34 + i * 3, { damping: 15, stiffness: 200 });
            return (
              <div
                key={c}
                style={{
                  fontFamily: F.text,
                  fontWeight: 700,
                  fontSize: 22,
                  letterSpacing: '0.12em',
                  textTransform: 'uppercase',
                  color: C.fog200,
                  padding: '12px 22px',
                  borderRadius: 999,
                  background: C.ink800,
                  border: `1.5px solid ${C.ink600}`,
                  transform: `translateY(${(1 - s) * 26}px) scale(${0.8 + 0.2 * s})`,
                  opacity: Math.min(1, s * 1.4),
                }}
              >
                {c}
              </div>
            );
          })}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 40, marginTop: 58 }}>
          <div style={{ fontFamily: F.mono, fontWeight: 600, fontSize: 38, color: C.snow, opacity: prog(frame, 50, 56), minWidth: 860, textAlign: 'right' }}>
            {REPO.slice(0, typed)}
            <span style={{ color: C.fog400, opacity: frame % 16 < 8 || typed < REPO.length ? 1 : 0 }}>▍</span>
          </div>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 14,
              padding: '20px 34px',
              borderRadius: 999,
              background: C.volt,
              color: C.voltInk,
              fontFamily: F.display,
              fontWeight: 700,
              fontSize: 32,
              transform: `scale(${cta * (1 + (frame > 100 ? breathe * 0.03 : 0))})`,
              boxShadow: `0 0 ${30 + breathe * 40}px ${C.volt}${frame > 100 ? '66' : '00'}, 0 16px 40px rgba(0,0,0,0.5)`,
              opacity: Math.min(1, cta * 1.5),
              minWidth: 330,
              justifyContent: 'center',
            }}
          >
            <svg width="30" height="30" viewBox="0 0 24 24" fill={C.voltInk}>
              <path d="M12 2.5l2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.3 6.1 20.6l1.3-6.6L2.5 9.4l6.6-.8L12 2.5z" />
            </svg>
            Star it
          </div>
        </div>
      </AbsoluteFill>
      <Sweep at={60} dur={30} width={300} opacity={0.5} />
      <Sweep at={130} dur={30} width={300} opacity={0.4} />
    </AbsoluteFill>
  );
};
